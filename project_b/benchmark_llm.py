"""Task 4, LLM family — a declared sample, with the call budget fixed in code
before any call is made.

Why this is a separate module from `benchmark.py`
-------------------------------------------------

The other two families are measured on whole batches, offline, deterministically,
as often as you like. The LLM family cannot be: 20 requests per model per day,
measured from the API's own 429 bodies. Mixing the two protocols in one module
would invite a full-batch figure and a 50-row figure into the same column.

So this module measures something narrower and says so in every number it
writes. `sample_conditional` appears in the output next to each rate, and the
report never prints an LLM figure without the sample size beside it.

The protocol
------------

Per **deep type** — (f), (j), (k), (l), the four where rules and statistics
measurably fall short or are tautological — 5 calls:

*   4 calls on **stratified corrupted samples**: each 50 rows, built as
    `INJECTED_PER_SAMPLE` injected rows plus clean rows, shuffled with a fixed
    seed. Stratified because a 2% corruption rate puts one corrupted row in a
    random 50, and a recall figure from one row is noise.
*   1 call on a **pure clean sample** of 50 rows, which is the false-alarm
    measurement.

Per **probe type** — the other eight — 1 call on a corrupted batch, on a
different model's daily quota. Enough to see whether an LLM is the right shape
of tool there at all, and not enough to claim a rate; `calls` in the output is
1 and every figure is marked as a probe.

Budget: 4 x 5 = 20 calls on the reasoning model and 8 x 1 = 8 on the bulk
model, against 20 per model per day. `--dry-run` prints the plan and the
prompts without calling anything.

Run: `python -m project_b.benchmark_llm --live` (default replays the cache)
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from common import llm_client
from project_b import injector
from project_b.clean import CLEAN_DIR, RESULTS_DIR
from project_b.benchmark import clean_batches, score_batch, TypeFamilyResult
from project_b.detectors import llm as llm_family
from project_b.detectors.base import Context, load_contract, score_explanation
from project_b.reference import Reference

ROWS_PER_SAMPLE = 50
INJECTED_PER_SAMPLE = 10
CORRUPTED_SAMPLES_PER_DEEP_TYPE = 4
CLEAN_SAMPLES_PER_DEEP_TYPE = 1
SAMPLE_SEED = 90210
INJECTION_RATE = 0.02
BATCH_SIZE = 10_000


PARTNER_KEYS = ("duplicate_of_unique_key", "near_duplicate_of_unique_key")


def partner_positions(frame: pd.DataFrame, labels: pd.DataFrame) -> dict[int, int]:
    """For duplicate problems, where each injected row's partner row sits.

    Types (e) and (f) are relational: a row is only a duplicate *of another
    row*. If the partner is not in the sample, the defect is not present in
    what the model is shown, and a recall figure measured that way would be
    measuring the sampler rather than the model. So the partner is pulled in
    deliberately.
    """
    rows = labels[labels["scope"] == "row"]
    if rows.empty or rows["detail"].isna().all():
        return {}
    keys = frame["unique_key"].astype(str)
    # All positions per key, not just the first. For type (e) the copy carries
    # the same unique_key as its original, so "the position of the partner" is
    # "the other position with this key" — and when the copy was inserted
    # above its original, the first occurrence is the copy itself.
    positions_of: dict[str, list[int]] = {}
    for position, key in enumerate(keys):
        positions_of.setdefault(key, []).append(position)

    found: dict[int, int] = {}
    for _, row in rows.iterrows():
        if not row["detail"]:
            continue
        detail = json.loads(row["detail"])
        partner = next(
            (str(detail[k]) for k in PARTNER_KEYS if detail.get(k) is not None), None
        )
        if partner is None:
            continue
        here = int(row["row_index"])
        candidates = [p for p in positions_of.get(partner, []) if p != here]
        if candidates:
            found[here] = candidates[0]
    return found


def stratified_sample(
    labels: pd.DataFrame,
    n_rows: int,
    injected: int,
    rng: np.random.Generator,
    frame_len: int,
    partners: dict[int, int] | None = None,
) -> tuple[list[int], dict]:
    """`injected` labelled rows plus clean rows, shuffled; plus its composition.

    The composition is returned, not just the positions, because a sampled
    recall figure is uninterpretable without it.
    """
    labelled = sorted({int(i) for i in labels[labels["scope"] == "row"]["row_index"]})
    take_injected = min(injected, len(labelled))
    chosen_injected = (
        sorted(rng.choice(labelled, size=take_injected, replace=False).tolist())
        if take_injected
        else []
    )
    chosen_injected = [int(p) for p in chosen_injected]

    # Relational problems: bring each chosen row's partner with it.
    partner_rows: list[int] = []
    if partners:
        partner_rows = sorted(
            {partners[p] for p in chosen_injected if p in partners}
            - set(chosen_injected)
        )

    excluded = np.array(sorted(set(labelled) | set(partner_rows)), dtype=int)
    clean_pool = np.setdiff1d(np.arange(frame_len), excluded)
    take_clean = min(n_rows - take_injected - len(partner_rows), len(clean_pool))
    take_clean = max(take_clean, 0)
    chosen_clean = sorted(
        int(p) for p in rng.choice(clean_pool, size=take_clean, replace=False)
    )
    positions = chosen_injected + partner_rows + chosen_clean
    rng.shuffle(positions)
    return [int(p) for p in positions], {
        "rows_in_sample": len(positions),
        "injected_rows_in_sample": take_injected,
        "partner_rows_in_sample": len(partner_rows),
        "clean_rows_in_sample": take_clean,
        "injected_rows_available": len(labelled),
        "stratified": True,
        "note": (
            "Not a random sample of the batch. Recall and precision below are "
            "conditional on this composition and are not batch-level rates. "
            "For the duplicate problems the partner row of each sampled "
            "duplicate is included, because a duplicate with no partner in the "
            "sample is not a defect the model could see."
        ),
    }


def plan(
    deep_types=llm_family.DEEP_TYPES,
    probe_types=llm_family.PROBE_TYPES,
    deep_model: str | None = None,
    probe_model: str | None = None,
) -> dict:
    deep_calls = len(deep_types) * (
        CORRUPTED_SAMPLES_PER_DEEP_TYPE + CLEAN_SAMPLES_PER_DEEP_TYPE
    )
    return {
        "deep_types": list(deep_types),
        "probe_types": list(probe_types),
        "rows_per_sample": ROWS_PER_SAMPLE,
        "injected_per_sample": INJECTED_PER_SAMPLE,
        "calls_on_reasoning_model": deep_calls,
        "calls_on_bulk_model": len(probe_types),
        "deep_model": deep_model or llm_client.DEFAULT_MODEL_REASONING,
        "probe_model": probe_model or llm_client.DEFAULT_MODEL_BULK,
        "measured_daily_limit_per_model": 20,
        "model_substitution": (
            None
            if (deep_model or llm_client.DEFAULT_MODEL_REASONING)
            == llm_client.DEFAULT_MODEL_REASONING
            else (
                "The reasoning model's daily quota was already exhausted by "
                "Project A, and gemini-4-hydrogen returned 503 UNAVAILABLE, so "
                "these cells were measured on a flash-lite model instead. That "
                "makes every LLM figure here a LOWER bound on what the family "
                "can do: a weaker model, chosen by what had quota left rather "
                "than by what suits the task."
            )
        ),
        "why_this_split": (
            "Rules and statistics already reach recall 1.000 with zero clean "
            "false alarms on (d), (e) and (h), and are tautological on (i), (j) "
            "and (l) because they share a table or a regex set with the "
            "injector. The unresolved types are (f), (j), (k) and (l), so the "
            "reasoning model's whole daily quota goes there. (j) is included "
            "despite being tautological for the rules family precisely because "
            "an LLM has no table to consult."
        ),
    }


def models_from_committed_run(out_dir: Path = RESULTS_DIR
                              ) -> tuple[str | None, str | None]:
    """The models the committed results were measured on, read back from them.

    Why this exists: the cache key covers the model id, so replaying with a
    different model is a total cache miss, not a near miss. The committed
    results were measured on whatever had free-tier quota left that day, which
    is not the module default — so `python -m project_b.benchmark_llm` with no
    flags used to fail all 28 cells while reporting it as a result.

    A measurement that cannot be replayed by the command the write-up gives is
    not reproducible, so the artifact is made to describe itself: the models
    live in `plan` and the replay reads them from there.

    Precedence: an explicit flag wins; otherwise the committed artifact;
    otherwise the module default (which is what a first live run uses).
    """
    path = out_dir / "benchmark_llm.json"
    if not path.exists():
        return None, None
    try:
        previous = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None, None
    budget = previous.get("plan") or {}
    if not previous.get("calls_made"):
        # A run that made no calls is a failed replay, not a record of which
        # models worked. Do not inherit its models.
        return None, None
    return budget.get("deep_model"), budget.get("probe_model")


def run(
    live: bool = False,
    dry_run: bool = False,
    clean_dir: Path = CLEAN_DIR,
    out_dir: Path = RESULTS_DIR,
    seed: int = injector.DEFAULT_SEED,
    deep_model: str | None = None,
    probe_model: str | None = None,
) -> dict:
    started = datetime.now(timezone.utc)
    inherited: tuple[str | None, str | None] = (None, None)
    if not live and (deep_model is None or probe_model is None):
        inherited = models_from_committed_run(out_dir)
        deep_model = deep_model or inherited[0]
        probe_model = probe_model or inherited[1]
    budget = plan(deep_model=deep_model, probe_model=probe_model)
    budget["models_inherited_from_committed_run"] = (
        not live and any(inherited)
    )
    print(
        f"Plan: {budget['calls_on_reasoning_model']} calls on "
        f"{budget['deep_model']} and {budget['calls_on_bulk_model']} on "
        f"{budget['probe_model']}, against a measured 20 per model per day. "
        f"live={live}"
    )
    if budget.get("models_inherited_from_committed_run"):
        print("  models read back from the committed results/benchmark_llm.json, "
              "so this replay reproduces them rather than missing the cache")
    if budget["model_substitution"]:
        print(f"  ! {budget['model_substitution']}")

    reference = Reference.load()
    contract = load_contract()
    needed = CORRUPTED_SAMPLES_PER_DEEP_TYPE + CLEAN_SAMPLES_PER_DEEP_TYPE
    batches = clean_batches(needed, batch_size=BATCH_SIZE, clean_dir=clean_dir)
    if len(batches) < needed:
        raise RuntimeError(
            f"need {needed} clean batches, found {len(batches)} — run `python -m project_b.clean`"
        )

    cells: list[dict] = []
    calls_made = 0
    failures: list[dict] = []

    # ---- the four deep types -------------------------------------------
    for letter in llm_family.DEEP_TYPES:
        corruption = injector.BY_LETTER[letter]
        detector = llm_family.build_detector(letter, live=live, model=deep_model)
        result = TypeFamilyResult(
            problem_type=letter,
            family="llm",
            detector=detector.name,
            scope=corruption.scope,
            rate=INJECTION_RATE,
        )
        samples: list[dict] = []
        usage: list[dict] = []
        rng = np.random.default_rng([SAMPLE_SEED, ord(letter)])

        for batch_id, batch in batches[:CORRUPTED_SAMPLES_PER_DEEP_TYPE]:
            injected = injector.inject(
                batch, batch_id, corruption.slug, rate=INJECTION_RATE,
                seed=seed, reference=reference,
            )
            positions, composition = stratified_sample(
                injected.labels, ROWS_PER_SAMPLE, INJECTED_PER_SAMPLE, rng,
                len(injected.frame),
                partners=partner_positions(injected.frame, injected.labels),
            )
            context = Context.from_contract(batch_id, reference, contract)
            if dry_run:
                prompt = llm_family.build_prompt(
                    detector.review, injected.frame, context, positions
                )
                print(f"\n=== ({letter}) {batch_id} prompt, {len(prompt)} chars ===")
                print(prompt[:1200])
                samples.append(composition | {"dry_run": True})
                continue
            try:
                alerts = detector.run(
                    injected.frame, context, positions=positions,
                    case_id=f"{batch_id}:{letter}:corrupted",
                )
                calls_made += 1
            except llm_client.LLMError as exc:
                failures.append(
                    {"problem_type": letter, "batch_id": batch_id,
                     "error": type(exc).__name__, "detail": str(exc)[:300]}
                )
                print(f"  ! ({letter}) {batch_id}: {type(exc).__name__}: {exc}")
                continue
            usage.append(detector.last_usage)
            # Score against the sample, not the batch: only the sampled rows
            # were shown to the model, so only they can count.
            sample_labels = injected.labels[
                injected.labels["row_index"].isin(positions)
            ]
            result.corrupted_batches += 1
            result.rows_processed += len(positions)
            result.seconds += detector.last_usage.get("latency_ms", 0) / 1000
            result.api_cost_usd += detector.last_usage.get(
                "estimated_paid_cost_usd", 0.0)
            score_batch(result, injected.frame, alerts, sample_labels)
            samples.append(composition)

        for batch_id, batch in batches[CORRUPTED_SAMPLES_PER_DEEP_TYPE:needed]:
            rng_clean = np.random.default_rng([SAMPLE_SEED, ord(letter), 7])
            positions = sorted(
                rng_clean.choice(len(batch), size=ROWS_PER_SAMPLE, replace=False).tolist()
            )
            context = Context.from_contract(batch_id, reference, contract)
            if dry_run:
                samples.append({"clean_sample_rows": len(positions), "dry_run": True})
                continue
            try:
                alerts = detector.run(
                    batch, context, positions=[int(p) for p in positions],
                    case_id=f"{batch_id}:{letter}:clean",
                )
                calls_made += 1
            except llm_client.LLMError as exc:
                failures.append(
                    {"problem_type": letter, "batch_id": batch_id,
                     "error": type(exc).__name__, "detail": str(exc)[:300]}
                )
                print(f"  ! ({letter}) {batch_id} clean: {type(exc).__name__}: {exc}")
                continue
            usage.append(detector.last_usage)
            result.clean_batches += 1
            result.clean_rows += len(positions)
            result.rows_processed += len(positions)
            result.seconds += detector.last_usage.get("latency_ms", 0) / 1000
            result.api_cost_usd += detector.last_usage.get(
                "estimated_paid_cost_usd", 0.0)
            result.clean_batches_flagged += 1 if alerts else 0
            result.clean_rows_flagged += len(
                {a.row_index for a in alerts if a.row_index is not None}
            )
            result.explanation_scores.extend(score_explanation(a) for a in alerts)
            samples.append({"clean_sample_rows": len(positions)})

        cell = result.to_dict()
        cell["llm"] = {
            "kind": "deep",
            "calls": len(usage),
            "samples": samples,
            "usage": usage,
            "total_input_tokens": sum(u.get("input_tokens", 0) for u in usage),
            "total_output_tokens": sum(u.get("output_tokens", 0) for u in usage),
            "estimated_paid_cost_usd": sum(
                u.get("estimated_paid_cost_usd", 0.0) for u in usage
            ),
            "actual_spend_usd": 0.0,
            "cache_statuses": [u.get("cache_status") for u in usage],
            "latency_sources": sorted(
                {u.get("latency_source", "none") for u in usage}),
            "mean_latency_ms": (
                sum(u.get("latency_ms", 0.0) for u in usage) / len(usage)
                if usage else None
            ),
            "sample_conditional": True,
        }
        cells.append(cell)
        print(
            f"  ({letter}) llm {detector.name:28s} calls={len(usage)} "
            f"recall={result.recall if result.recall is not None else 'n/a'} "
            f"prec={result.precision if result.precision is not None else 'n/a'} "
            f"clean_rows_flagged={result.clean_rows_flagged}/{result.clean_rows}"
        )

    # ---- the eight probes ----------------------------------------------
    for letter in llm_family.PROBE_TYPES:
        corruption = injector.BY_LETTER[letter]
        detector = llm_family.build_detector(letter, live=live, model=probe_model)
        result = TypeFamilyResult(
            problem_type=letter,
            family="llm",
            detector=detector.name,
            scope=corruption.scope,
            rate=INJECTION_RATE,
        )
        batch_id, batch = batches[0]
        injected = injector.inject(
            batch, batch_id, corruption.slug, rate=INJECTION_RATE,
            seed=seed, reference=reference,
        )
        rng = np.random.default_rng([SAMPLE_SEED, ord(letter), 1])
        positions, composition = stratified_sample(
            injected.labels, ROWS_PER_SAMPLE, INJECTED_PER_SAMPLE, rng,
            len(injected.frame),
            partners=partner_positions(injected.frame, injected.labels),
        )
        context = Context.from_contract(batch_id, reference, contract)
        if dry_run:
            prompt = llm_family.build_prompt(
                detector.review, injected.frame, context, positions
            )
            print(f"\n=== probe ({letter}) prompt, {len(prompt)} chars ===")
            print(prompt[:900])
            continue
        try:
            alerts = detector.run(
                injected.frame, context, positions=positions,
                case_id=f"{batch_id}:{letter}:probe",
            )
            calls_made += 1
        except llm_client.LLMError as exc:
            failures.append(
                {"problem_type": letter, "batch_id": batch_id,
                 "error": type(exc).__name__, "detail": str(exc)[:300]}
            )
            print(f"  ! probe ({letter}): {type(exc).__name__}: {exc}")
            cell = result.to_dict()
            cell["llm"] = {
                "kind": "probe",
                "calls": 0,
                "status": "not_completed",
                "failure": type(exc).__name__,
            }
            cells.append(cell)
            continue
        sample_labels = injected.labels[injected.labels["row_index"].isin(positions)]
        result.corrupted_batches += 1
        result.rows_processed += len(positions)
        result.seconds += detector.last_usage.get("latency_ms", 0) / 1000
        result.api_cost_usd += detector.last_usage.get(
            "estimated_paid_cost_usd", 0.0)
        score_batch(
            result, injected.frame, alerts,
            sample_labels if corruption.scope == "row" else injected.labels,
        )
        cell = result.to_dict()
        cell["llm"] = {
            "kind": "probe",
            "calls": 1,
            "samples": [composition],
            "usage": [detector.last_usage],
            "estimated_paid_cost_usd": detector.last_usage.get(
                "estimated_paid_cost_usd", 0.0
            ),
            "actual_spend_usd": 0.0,
            "latency_sources": [detector.last_usage.get("latency_source", "none")],
            "mean_latency_ms": detector.last_usage.get("latency_ms"),
            "sample_conditional": True,
            "note": (
                "One call. Enough to show whether an LLM is the right shape of "
                "tool for this problem type, not enough to claim a rate."
            ),
        }
        cells.append(cell)
        print(
            f"  ({letter}) llm probe {detector.name:24s} "
            f"alerts={result.alerts_raised} "
            f"detect={result.batch_detection_rate} "
            f"recall={result.recall if result.recall is not None else 'n/a'}"
        )

    report = {
        "generated_at_utc": started.isoformat(),
        "finished_at_utc": datetime.now(timezone.utc).isoformat(),
        "live": live,
        "dry_run": dry_run,
        "plan": budget,
        # `calls_made` counts the calls this report's numbers rest on. In
        # replay every one of them is a cached answer from an earlier live
        # call, so the split is spelled out rather than left to be inferred
        # from `live` - a replay must never read as fresh API spend.
        "calls_made": calls_made,
        "calls_live_this_run": calls_made if live else 0,
        "calls_replayed_from_cache": 0 if live else calls_made,
        "failures": failures,
        "protocol": {
            "rows_per_sample": ROWS_PER_SAMPLE,
            "injected_per_sample": INJECTED_PER_SAMPLE,
            "sample_seed": SAMPLE_SEED,
            "injection_rate": INJECTION_RATE,
            "batch_size": BATCH_SIZE,
            "sampling": (
                "stratified: a fixed number of injected rows plus clean rows, "
                "shuffled. Every rate here is conditional on that composition "
                "and is not a batch-level rate."
            ),
        },
        "cells": cells,
    }
    if not dry_run:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "benchmark_llm.json").write_text(json.dumps(report, indent=2) + "\n")
        print(
            f"\n{calls_made} call(s) made, {len(failures)} failure(s) -> "
            f"{out_dir / 'benchmark_llm.json'}"
        )
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--live", action="store_true",
        help="make real API calls; without it the committed cache is replayed",
    )
    ap.add_argument(
        "--dry-run", action="store_true",
        help="print the plan and the prompts, call nothing",
    )
    ap.add_argument("--clean", type=Path, default=CLEAN_DIR)
    ap.add_argument("--out", type=Path, default=RESULTS_DIR)
    ap.add_argument(
        "--deep-model",
        default=None,
        help="override the model for the four deep types (quota is per model per day)",
    )
    ap.add_argument("--probe-model", default=None, help="override the probe model")
    a = ap.parse_args(argv)
    run(
        live=a.live,
        dry_run=a.dry_run,
        clean_dir=a.clean,
        out_dir=a.out,
        deep_model=a.deep_model,
        probe_model=a.probe_model,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
