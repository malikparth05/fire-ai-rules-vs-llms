"""Benchmark the three implementations on identical inputs, plus the parser.

Reports exactly what PDF Task 4 asks for: rupee-exact accuracy, whether the
answer repeats over ten runs, latency, cost per 1,000 requests, and whether
every rupee traces to a clause.

Two honesty rules are built in rather than left to the write-up:

* An implementation that cannot run is reported as `not_completed` with the
  reason. It never scores 0% accuracy, because "could not be measured" and
  "measured and wrong" are different findings.
* Latency from a cache replay is reported in its own field and never mixed with
  live latency. A replay is not a benchmark of the API.

Run:  python project_a/benchmark.py            # replay; no key needed
      python project_a/benchmark.py --live     # real calls, updates the cache
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import statistics
import sys
import time
from pathlib import Path
from typing import Callable

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

from auditability import audit                                    # noqa: E402
from common.llm_client import (DEFAULT_MODEL_BULK,                 # noqa: E402
                               DEFAULT_MODEL_REASONING, GeminiClient,
                               LLMConfig, estimated_paid_cost_usd)
from rules_engine import compute as rules_compute, load_config    # noqa: E402
from schema import Status, TaxInput, TaxOutput                    # noqa: E402

log = logging.getLogger(__name__)
DATA = HERE / "tests" / "data"
OUT_JSON = HERE / "benchmark_results.json"

DETERMINISM_RUNS = 10
# A fixed, seeded subset for the LLM determinism repeats, so the quota cost is
# 10 x 20 rather than 10 x 207. The ids are listed in the output so nobody can
# mistake this for a full-suite figure.
DETERMINISM_SUBSET_SIZE = 2        # 10 runs each = 20 calls = one model-day
SUBSET_SEED = 20241129

# The free tier allows 20 requests per model per day (measured; see
# IMPLEMENTATION_PLAN.md 6.1). Every LLM experiment is therefore a declared
# sample of this size, and the chosen case ids are written into the results.
LLM_SAMPLE_SIZE = 20

INT_FIELDS = {
    "age", "gross_salary", "basic_salary", "da_forming_part", "hra_received",
    "rent_paid", "deduction_80c", "deduction_80ccd_1b", "premium_80d_self",
    "premium_80d_parents", "medical_80d_self", "medical_80d_parents",
    "preventive_80d", "home_loan_interest",
}
BOOL_FIELDS = {"parents_are_senior", "home_loan_qualifying"}


def row_to_input(row: dict) -> TaxInput:
    kw: dict = {"case_id": row["case_id"], "fy": row["fy"]}
    for key, raw in row.items():
        if key in INT_FIELDS:
            if raw in ("", None):
                kw[key] = None if key in ("gross_salary", "age") else 0
            else:
                kw[key] = int(raw)
        elif key in BOOL_FIELDS:
            kw[key] = raw == "True"
        elif key == "city":
            kw[key] = raw
    return TaxInput(**kw)


def load_cases(fy: str = "2024-25") -> list[dict]:
    suffix = "" if fy == "2024-25" else f"_{fy.replace('-', '_')}"
    with (DATA / f"cases{suffix}.csv").open(encoding="utf-8") as fh:
        return [r for r in csv.DictReader(fh) if r["category"] != "invalid_input"]


def determinism_subset(cases: list[dict]) -> list[dict]:
    import random
    rng = random.Random(SUBSET_SEED)
    return rng.sample(cases, min(DETERMINISM_SUBSET_SIZE, len(cases)))


# The 20 cases Implementations B and the parser are measured on. Hand-picked,
# not sampled at random: with 20 calls a day, a uniform draw would spend most of
# them on ordinary income levels and could miss the surcharge thresholds
# altogether. These are the cases where a wrong reading of the statute actually
# shows up - thresholds exactly on the boundary, the rebate cliff, marginal
# relief, each deduction cap, each HRA limb, and the new-regime surcharge cap.
#
# Listed here and echoed into benchmark_results.json so a reader can see
# exactly what the sampled figures cover.
LLM_SAMPLE_CASES: tuple[tuple[str, str], ...] = (
    ("OSB-002", "old regime exactly on the Rs 2,50,000 exemption"),
    ("OSB-005", "old regime exactly on Rs 5,00,000, where 5% becomes 20%"),
    ("OSB-008", "old regime exactly on Rs 10,00,000, where 20% becomes 30%"),
    ("OSB-011", "senior citizen Rs 3,00,000 exemption"),
    ("OSB-020", "super senior Rs 5,00,000 exemption, and no 5% band"),
    ("NSB-005", "new regime exactly on Rs 7,00,000"),
    ("NSB-011", "new regime exactly on Rs 12,00,000"),
    ("RT-003", "s.87A old regime exactly at the Rs 5,00,000 limit"),
    ("RT-005", "s.87A old regime just over - the cliff, no marginal relief"),
    ("RT-009", "s.87A new regime exactly at Rs 7,00,000"),
    ("RT-015", "s.87A new regime inside the marginal-relief band"),
    ("ST-002", "surcharge threshold Rs 50,00,000 exactly"),
    ("ST-004", "surcharge marginal relief just above Rs 50,00,000"),
    ("ST-017", "above Rs 5 crore: old regime 37%, new regime capped at 25%"),
    ("DC-011", "s.80C and s.80CCD(1B) both maxed - the Rs 2,00,000 question"),
    ("DC-014", "s.80D at its Rs 1,00,000 maximum"),
    ("HC-002", "HRA where limb (b) binds, metro"),
    ("HC-004", "HRA where limb (c) binds, non-metro at two-fifths"),
    ("HLC-010", "non-qualifying home loan, the Rs 30,000 cap"),
    ("IS-030", "high income with the full relief stack"),
)


def stratified_sample(cases: list[dict], size: int = LLM_SAMPLE_SIZE
                      ) -> list[dict]:
    """The hand-picked sample above, trimmed or extended to `size`.

    Deterministic. If `size` exceeds the curated list, the remainder is filled
    round-robin across categories so every category still appears.
    """
    by_id = {row["case_id"]: row for row in cases}
    missing = [cid for cid, _ in LLM_SAMPLE_CASES if cid not in by_id]
    if missing:
        raise SystemExit(
            f"benchmark sample names case ids that are not in cases.csv: "
            f"{missing}. Fix LLM_SAMPLE_CASES rather than silently sampling "
            f"something else.")

    picked = [by_id[cid] for cid, _ in LLM_SAMPLE_CASES][:size]
    if len(picked) >= size:
        return picked

    chosen = {row["case_id"] for row in picked}
    by_category: dict[str, list[dict]] = {}
    for row in cases:
        if row["case_id"] not in chosen:
            by_category.setdefault(row["category"], []).append(row)
    round_no = 0
    while len(picked) < size:
        added = False
        for category in sorted(by_category):
            rows = by_category[category]
            if round_no < len(rows) and len(picked) < size:
                picked.append(rows[round_no])
                added = True
        if not added:
            break
        round_no += 1
    return picked[:size]


def sample_reasons() -> dict[str, str]:
    return {cid: why for cid, why in LLM_SAMPLE_CASES}


# ---------------------------------------------------------------------------
def score(name: str, runner: Callable[[TaxInput], TaxOutput], cases: list[dict],
          registry: dict, *, determinism_cases: list[dict],
          cost_model: str | None,
          variant_runner: Callable[[TaxInput, int], TaxOutput] | None = None
          ) -> dict:
    """Run one implementation over every case and measure it."""
    results: list[TaxOutput] = []
    latencies_live: list[float] = []
    latencies_cached: list[float] = []
    wall_ms: list[float] = []
    tokens_in = tokens_out = 0
    status_counts: dict[str, int] = {}
    wrong: list[dict] = []

    for row in cases:
        inp = row_to_input(row)
        started = time.perf_counter()
        out = runner(inp)
        wall_ms.append((time.perf_counter() - started) * 1000)
        results.append(out)
        status_counts[out.status.value] = status_counts.get(out.status.value, 0) + 1

        meta = out.meta or {}
        tokens_in += meta.get("input_tokens", 0) or 0
        tokens_out += meta.get("output_tokens", 0) or 0
        if meta.get("cache_status") == "live":
            latencies_live.append(meta.get("latency_ms", 0.0))
        elif meta.get("cache_status") == "hit":
            latencies_cached.append(meta.get("latency_ms", 0.0))

        if out.has_tax_figure:
            expected_old = int(row["expected_tax_old"])
            expected_new = int(row["expected_tax_new"])
            if (out.old.tax_payable != expected_old
                    or out.new.tax_payable != expected_new
                    or out.recommended_regime != row["expected_recommended_regime"]):
                wrong.append({
                    "case_id": row["case_id"], "note": row["note"],
                    "expected_old": expected_old, "got_old": out.old.tax_payable,
                    "expected_new": expected_new, "got_new": out.new.tax_payable,
                    "expected_regime": row["expected_recommended_regime"],
                    "got_regime": out.recommended_regime,
                })

    answered = [r for r in results if r.has_tax_figure]
    if not answered:
        reasons: dict[str, int] = {}
        for r in results:
            # Only blocking issues explain a missing answer; warnings ride along
            # on a refusal and would otherwise look like causes.
            for issue in r.issues:
                if issue.severity == "error":
                    reasons[issue.code] = reasons.get(issue.code, 0) + 1
        return {
            "implementation": name,
            "measured": False,
            "status": "not_completed",
            "reason": "no case produced a tax figure",
            "status_counts": status_counts,
            "failure_codes": reasons,
            "cases_attempted": len(cases),
        }

    exact = len(answered) - len(wrong)
    report: dict = {
        "implementation": name,
        "measured": True,
        "cases_attempted": len(cases),
        "cases_answered": len(answered),
        "status_counts": status_counts,
        # Denominator stated explicitly: accuracy is over cases that produced an
        # answer. `answer_rate` carries the cases that did not.
        "rupee_exact_accuracy_pct": round(100 * exact / len(answered), 2),
        "accuracy_denominator": "cases that produced a tax figure",
        "answer_rate_pct": round(100 * len(answered) / len(cases), 2),
        "wrong_cases": wrong[:25],
        "wrong_case_count": len(wrong),
        "wall_latency_ms": _latency(wall_ms),
    }
    if latencies_live:
        report["api_latency_ms_live"] = _latency(latencies_live)
    if latencies_cached:
        report["api_latency_ms_cached_replay"] = _latency(latencies_cached)
        report["cached_replay_note"] = (
            "a cache replay is not a measurement of API latency")

    if cost_model:
        report["api_latency_ms_live_from_call_log"] = \
            live_latency_from_call_log(cost_model)
    report["determinism"] = _determinism(runner, determinism_cases,
                                         variant_runner)
    report["auditability"] = audit(answered, registry)
    report["cost"] = _cost(name, cost_model, tokens_in, tokens_out, len(answered))
    return report


def live_latency_from_call_log(model: str) -> dict:
    """Live API latency, read from common/logs/api_calls.jsonl.

    The response cache stores what the model said, not how long it took, so a
    replay cannot report API latency - and inventing one from the replay would
    be reporting a cache lookup as a network call. The call log does record it
    per call, so that is where this comes from. Reported separately and
    labelled, never merged with the wall-clock figures above.
    """
    log_path = Path(__file__).resolve().parents[1] / "common" / "logs" / "api_calls.jsonl"
    if not log_path.exists():
        return {"measured": False, "reason": "no call log"}
    samples = []
    for line in log_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if (record.get("model") == model
                and record.get("cache_status") == "live"
                and record.get("latency_ms")):
            samples.append(record["latency_ms"])
    if not samples:
        return {"measured": False, "reason": f"no live calls logged for {model}"}
    return {"measured": True, "source": "common/logs/api_calls.jsonl",
            **_latency(samples)}


def _latency(samples: list[float]) -> dict:
    if not samples:
        return {}
    ordered = sorted(samples)
    p95 = ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))]
    return {"n": len(samples), "mean": round(statistics.fmean(samples), 3),
            "median": round(statistics.median(samples), 3),
            "p95": round(p95, 3)}


def _determinism(runner: Callable[[TaxInput], TaxOutput], cases: list[dict],
                 variant_runner: Callable[[TaxInput, int], TaxOutput] | None
                 = None) -> dict:
    """Ten runs on identical input.

    For an LLM path this MUST use `variant_runner`, which varies the cache key
    so each run is a separate call. Re-running through the ordinary cached path
    would serve run 2 from run 1 and report 100% determinism by construction.
    """
    if not cases:
        # Not run is not the same as 0%. Say so rather than printing a figure.
        return {"measured": False, "status": "not_run",
                "reason": "determinism phase not selected"}
    # Two questions, and conflating them loses the answer to both:
    #   figure-stable  - did every run produce the same tax?
    #   output-stable  - was the whole response byte-identical?
    # An LLM can be perfectly stable on the first and never stable on the
    # second, which is exactly what was measured here.
    figure_stable = output_stable = 0
    figure_failures: list[str] = []
    output_failures: list[str] = []
    partial: list[dict] = []
    for row in cases:
        inp = row_to_input(row)
        shots: set[str] = set()
        figures: set[str] = set()
        completed = 0
        for run in range(DETERMINISM_RUNS):
            out = (variant_runner(inp, run) if variant_runner is not None
                   else runner(inp))
            if not out.has_tax_figure:
                # A run that never got an answer says nothing about whether
                # the answers agree. Counting it as a disagreement would
                # report a quota outage as non-determinism.
                continue
            completed += 1
            payload = out.as_dict()
            payload.pop("meta", None)       # latency and request id always differ
            shots.add(json.dumps(payload, sort_keys=True))
            figures.add(json.dumps([out.old.tax_payable, out.new.tax_payable,
                                    out.recommended_regime]))
        if completed < DETERMINISM_RUNS:
            partial.append({"case_id": row["case_id"], "runs_completed": completed})
        if completed == 0:
            continue
        if len(figures) == 1:
            figure_stable += 1
        else:
            figure_failures.append(row["case_id"])
        if len(shots) == 1:
            output_stable += 1
        else:
            output_failures.append(row["case_id"])
    identical = output_stable
    failures = output_failures
    return {
        "measured": True,
        "runs_per_case": DETERMINISM_RUNS,
        "cases": len(cases),
        "cases_scored": len(cases) - sum(1 for p in partial
                                         if p["runs_completed"] == 0),
        "identical_tax_figure_pct": (round(100 * figure_stable / len(cases), 2)
                                     if cases else 0),
        "identical_output_pct": round(100 * identical / len(cases), 2) if cases else 0,
        "cases_where_the_figure_moved": figure_failures[:20],
        "non_deterministic_cases": failures[:20],
        "cases_with_fewer_than_ten_runs": partial,
        "separate_calls": variant_runner is not None,
        "note": (f"meta (latency, request id) excluded from the comparison; "
                 f"subset of {len(cases)} cases chosen with seed {SUBSET_SEED}"
                 + ("; each run is a separate API call (cache key varied)"
                    if variant_runner is not None
                    else "; no API involved")),
    }


def _cost(name: str, model: str | None, tokens_in: int, tokens_out: int,
          requests: int) -> dict:
    if model is None or (tokens_in == 0 and tokens_out == 0):
        return {
            "actual_spend_usd": 0.0,
            "actual_spend_label": "MEASURED",
            "llm_calls": 0,
            "note": "no LLM call on this path, so no API cost at all. CPU time "
                    "is in wall_latency_ms.",
        }
    per_request_in = tokens_in / requests
    per_request_out = tokens_out / requests
    per_1000 = estimated_paid_cost_usd(model, int(per_request_in * 1000),
                                       int(per_request_out * 1000))
    return {
        "actual_spend_usd": 0.0,
        "actual_spend_label": "MEASURED - Gemini free tier",
        "equivalent_paid_cost_per_1000_requests_usd": round(per_1000, 4),
        "equivalent_paid_cost_label": "ESTIMATED",
        "model_priced": model,
        "mean_input_tokens_per_request": round(per_request_in, 1),
        "mean_output_tokens_per_request": round(per_request_out, 1),
        "method": "measured tokens x official paid list price; see "
                  "common.llm_client.Pricing for the URL and retrieval date",
    }


# ---------------------------------------------------------------------------
def parser_metrics(live: bool, sample: int = LLM_SAMPLE_SIZE,
                   model: str | None = None) -> dict:
    """The four parser metrics defined in tests/data/nl_cases.json."""
    from parser import parse

    payload = json.loads((DATA / "nl_cases.json").read_text(encoding="utf-8"))
    client = GeminiClient(LLMConfig(model=model or DEFAULT_MODEL_BULK),
                          live=live)

    # Keep the extract/clarify balance of the full set, and keep the Hinglish
    # share, so the sampled rates mean something.
    all_cases = payload["cases"]
    wanted_extract = max(1, round(sample * sum(
        1 for c in all_cases if c["expected_outcome"] == "extract") / len(all_cases)))
    chosen: list[dict] = []
    for outcome, quota in (("extract", wanted_extract),
                           ("clarify", sample - wanted_extract)):
        pool = [c for c in all_cases if c["expected_outcome"] == outcome]
        hinglish = [c for c in pool if c["language_style"] != "english"]
        english = [c for c in pool if c["language_style"] == "english"]
        take_h = min(len(hinglish), round(quota * len(hinglish) / max(1, len(pool))))
        chosen += hinglish[:take_h] + english[:quota - take_h]
    payload = {**payload, "cases": chosen}

    extract_cases = [c for c in payload["cases"] if c["expected_outcome"] == "extract"]
    clarify_cases = [c for c in payload["cases"] if c["expected_outcome"] == "clarify"]

    fields_total = fields_right = 0
    unnecessary = correct_clarifications = wrong_guesses = 0
    failed: list[str] = []
    per_case: list[dict] = []

    for case in payload["cases"]:
        result = parse(case["text"], client, case_id=case["case_id"])
        per_case.append({"case_id": case["case_id"],
                         "expected": case["expected_outcome"],
                         "got": result.status,
                         "questions": len(result.questions)})
        if result.status == "failed":
            failed.append(case["case_id"])
            continue
        if case["expected_outcome"] == "extract":
            for key, want in case["expected_fields"].items():
                fields_total += 1
                if result.extracted_fields.get(key) == want:
                    fields_right += 1
            if result.status == "clarify":
                unnecessary += 1
        else:
            if result.status == "clarify":
                correct_clarifications += 1
            else:
                wrong_guesses += 1

    attempted_extract = len(extract_cases) - sum(
        1 for c in extract_cases if c["case_id"] in failed)
    attempted_clarify = len(clarify_cases) - sum(
        1 for c in clarify_cases if c["case_id"] in failed)

    if not attempted_extract and not attempted_clarify:
        return {"measured": False, "status": "not_completed",
                "reason": "every parse failed", "failed_cases": len(failed),
                "cases": len(payload["cases"]),
                "per_case": per_case[:5]}

    def pct(num: int, den: int) -> float | None:
        return round(100 * num / den, 2) if den else None

    return {
        "measured": True,
        "model": client.config.model,
        "cases": len(payload["cases"]),
        "sampled_from": 50,
        "sampled_case_ids": [c["case_id"] for c in payload["cases"]],
        "failed_parses": len(failed),
        "field_extraction_accuracy_pct": pct(fields_right, fields_total),
        "fields_compared": fields_total,
        "correct_clarification_rate_pct": pct(correct_clarifications,
                                              attempted_clarify),
        "wrong_guess_rate_pct": pct(wrong_guesses, attempted_clarify),
        "unnecessary_clarification_rate_pct": pct(unnecessary, attempted_extract),
        "denominators": {
            "field_extraction": "expected fields across 'extract' cases",
            "clarification_rates": "'clarify' cases that did not fail",
            "unnecessary_clarification": "'extract' cases that did not fail",
        },
        "per_case": per_case,
    }


# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--fy", default="2024-25",
                        help="financial year to benchmark")
    parser.add_argument("--skip-llm", action="store_true",
                        help="rules engine only")
    parser.add_argument("--sample", type=int, default=LLM_SAMPLE_SIZE,
                        help="how many cases the LLM implementations run on "
                             "(free tier allows 20 per model per day). "
                             "Implementation A always runs on all of them.")
    parser.add_argument("--llm-model", default=None,
                        help="override the model for Implementation B")
    parser.add_argument("--parser-model", default=None,
                        help="override the model for the parser")
    parser.add_argument(
        "--parser-sample", type=int, default=None,
        help=(
            "how many plain-language descriptions the parser runs on, when "
            "that differs from --sample. It does: the parser's cached run is "
            "19 cases, not 20, because one of the day's 20 free-tier calls "
            "went on finding out which models still answer. Passing 20 here "
            "adds a 20th case with no cached response, which replays as a "
            "failed parse - correctly, since nothing has ever asked a model "
            "that one."
        ))
    parser.add_argument(
        "--out", type=Path, default=None,
        help=(
            "where to write the results JSON. Default overwrites "
            "benchmark_results.json for FY 2024-25, which is why "
            "project_a/results_archive exists: the figures in RESULTS_A.md come "
            "from several runs, because no single run fits inside a 20-request "
            "daily quota. run_all.py passes the canonical committed path, so "
            "that the artifact DECISION_MATRIX cites is refreshed by the one "
            "command; it used to pass a per-run path under runs/, which is "
            "gitignored, and the committed file went stale unnoticed."
        ))
    parser.add_argument("--phases", default="accuracy,parser,determinism",
                        help="comma-separated: accuracy, parser, determinism. "
                             "Ordered so that if a daily quota runs out, the "
                             "most valuable measurement is already done.")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    cfg = load_config(args.fy)
    cases = load_cases(args.fy)
    llm_cases = stratified_sample(cases, args.sample)
    subset = determinism_subset(llm_cases)
    registry = cfg.clause_registry
    log.info("%d computable cases; LLM sample of %d; determinism subset of %d",
             len(cases), len(llm_cases), len(subset))

    phases = {p.strip() for p in args.phases.split(",") if p.strip()}
    reports = [score("A_rules", lambda i: rules_compute(i, cfg), cases, registry,
                     determinism_cases=cases if "determinism" in phases else [],
                     cost_model=None)]

    if not args.skip_llm and "accuracy" in phases:
        from llm_compiled import compute as compiled_compute
        from llm_query import compute as query_compute

        model_b = args.llm_model or DEFAULT_MODEL_REASONING
        client = GeminiClient(LLMConfig(model=model_b), live=args.live)
        reports.append(score(
            "B_llm_query", lambda i: query_compute(i, client), llm_cases, registry,
            determinism_cases=subset if "determinism" in phases else [],
            cost_model=model_b,
            variant_runner=lambda i, v: query_compute(i, client, variant=v)))
        reports.append(score(
            "C_llm_compiled", compiled_compute, cases, registry,
            determinism_cases=subset if "determinism" in phases else [],
            cost_model=None))

    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "mode": "live" if args.live else "replay",
        "fy": args.fy,
        "config": cfg.path.name,
        "cases": len(cases),
        "llm_sample_size": len(llm_cases),
        "llm_sample_case_ids": [c["case_id"] for c in llm_cases],
        "llm_sample_reasons": sample_reasons(),
        "sampling_note": (
            "Implementation A and C run on every case. Implementation B runs on "
            "a FIXED, HAND-PICKED list of the hardest boundary cases - not a "
            "stratified or random sample - listed in llm_sample_case_ids with a "
            "reason each; the parser's sample is stratified to preserve the "
            "extract/clarify and English/Hinglish proportions. Both are sampled "
            "because the Gemini free tier allows 20 requests per model per day "
            "(measured). A sampled figure is never a full-suite figure, and B's "
            "accuracy is NOT like-for-like with A's or C's: B is scored on the "
            "twenty cases chosen to be hardest, they are scored on all of them."),
        "determinism_subset_case_ids": ([c["case_id"] for c in subset]
                                        if "determinism" in phases else []),
        "phases_run": sorted(phases),
        "implementations": reports,
        "parser": ({"measured": False, "status": "skipped"}
                   if args.skip_llm or "parser" not in phases
                   else parser_metrics(args.live,
                                       args.parser_sample or args.sample,
                                       args.parser_model)),
    }
    out = args.out or (
        OUT_JSON if args.fy == "2024-25" else
        OUT_JSON.with_name(f"benchmark_results_{args.fy.replace('-', '_')}.json"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    log.info("")
    log.info("%-16s %-9s %-10s %-9s %-11s %s", "implementation", "answered",
             "accuracy", "fig/out", "clause_sup", "cost/1k")
    for r in reports:
        if not r["measured"]:
            log.info("%-16s %-9s %s", r["implementation"], "0",
                     f"NOT COMPLETED - {r['reason']} "
                     f"({', '.join(r['failure_codes'])})")
            continue
        cost = r["cost"].get("equivalent_paid_cost_per_1000_requests_usd")
        log.info("%-16s %-9d %-10s %-9s %-11s %s", r["implementation"],
                 r["cases_answered"], f"{r['rupee_exact_accuracy_pct']}%",
                 (f"{r['determinism']['identical_tax_figure_pct']}/"
                  f"{r['determinism']['identical_output_pct']}%"
                  if r["determinism"].get("measured") else "not run"),
                 f"{r['auditability']['clause_supports_pct']}%",
                 "$0.00 (no LLM)" if cost is None else f"${cost} (est.)")
    p = payload["parser"]
    log.info("")
    log.info("parser: %s", "measured" if p.get("measured")
             else f"NOT COMPLETED - {p.get('reason', p.get('status'))}")
    log.info("wrote %s", out.name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
