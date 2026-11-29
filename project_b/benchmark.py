"""Task 4 — measure every detector on every problem type, and say what each
number's denominator is.

The metric definitions, fixed before any detector was benchmarked
-----------------------------------------------------------------

**Row-scope problems** — (d) (e) (f) (h) (i) (j) (k) (l). A detector's alerts
are matched against the injector's labels by `row_index` in the corrupted
frame. Precision, recall and F1 follow. Two conventions, both forced by the
data rather than chosen for convenience:

*   **Type (e) is scored per duplicate group, not per row.** A duplicate pair
    is two byte-identical rows; which one is "the copy" is undecidable from
    the frame. The injector labels the row it inserted and a detector may
    reasonably blame either, so both are mapped through the shared content
    hash before matching.
*   **A detector that cannot name rows is not given row credit.** The
    statistical monitor for type (e) flags the batch without naming rows; its
    row-level recall is therefore 0 and its batch-level detection is 1.0, and
    both are reported. That is a result, not a gap.

**Batch-scope problems** — (a) (b) column, (c) segment, (g) group. Detection
rate = corrupted batches with at least one alert / corrupted batches. There is
no row-level recall to report and none is invented.

**Three false-alarm denominators, not one.** They answer different questions
and are never averaged:

1.  *Clean batches* — the baseline the corruption was injected into. This is
    the cleanest measure of a detector's precision, and the most flattering,
    because the baseline excluded every one of the 12 problems by
    construction.
2.  *Raw batches* — the real 2023 data, typed but not cleaned. The raw data
    genuinely contains these problems, so an alert here may be a **true
    find**. Reported as `raw_alarm_rate`, never as a false-alarm rate.
3.  *Clean rows within clean batches* — the per-row rate, which is what
    decides whether a team drowns in alerts.

**Cost per million rows** is reported in three columns, never collapsed into
one, because the three families spend money in different ways and a single
number would hide which:

1.  `api_cost_per_million_rows_usd` — tokens actually spent, priced at the
    paid-tier list rates in `llm_client.PRICING`, extrapolated from the rows
    the model actually saw. Zero for rules and statistics, which make no call.
    Actual spend on the free tier is $0; this is the paid-tier equivalent.
2.  `compute_cost_per_million_rows_usd` — the measured wall clock multiplied
    by `COMPUTE_PRICE_USD_PER_CORE_HOUR`. That rate is a **declared
    parameter**, not a measurement: it is stated with its source so it can be
    substituted, which is the honest alternative to either inventing a price
    silently or reporting $0 and leaving the three families incomparable.
3.  `cost_per_million_rows_usd` — the sum, which is the figure the brief asks
    for and the only one on which an LLM can be said to beat a cheaper check.

The LLM family's compute cost is its wall-clock wait, which is latency rather
than CPU and is dominated by the API's own time; it is still included, because
a row waiting on a queue occupies a worker either way.

**Throughput** is rows/second of the frame the detector was handed, measured
with `time.perf_counter` around the `run` call only — fitting happens once,
beforehand, and is reported separately.

**Explanation clarity** is the mean of `score_explanation` over the alerts
raised, on the 0/1/2 rubric declared in `detectors/base.py`. A detector cannot
score itself.

Run: `python -m project_b.benchmark [--batches 10] [--rate 0.02]`
"""
from __future__ import annotations

import argparse
import json
import platform
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from collections import Counter

import numpy as np
import pandas as pd

from project_b import clean as clean_mod
from project_b import injector, keys
from project_b.clean import CLEAN_DIR, DEFAULT_BATCH_SIZE, RESULTS_DIR, iter_batches
from project_b.data.download import RAW_DIR, part_paths
from project_b.detectors import rules as rules_family
from project_b.detectors import stats_ml as stats_family
from project_b.detectors.base import Context, load_contract, score_explanation
from project_b.reference import Reference

DEFAULT_BATCHES = 10
DEFAULT_RATE = 0.02
BATCH_SCOPES = ("column", "segment", "group")


# ---------------------------------------------------------------------------
# Batch sources
# ---------------------------------------------------------------------------

def clean_batches(
    n: int, batch_size: int = DEFAULT_BATCH_SIZE, clean_dir: Path = CLEAN_DIR
) -> list[tuple[str, pd.DataFrame]]:
    return list(
        iter_batches(
            "benchmark", batch_size=batch_size, clean_dir=clean_dir, max_batches=n
        )
    )


def raw_batches(
    n: int, batch_size: int = DEFAULT_BATCH_SIZE, raw_dir: Path = RAW_DIR
) -> Iterator[tuple[str, pd.DataFrame]]:
    """The real 2023 data, typed but **not** cleaned.

    Casting is unavoidable: the detectors are written against the typed
    contract, and an all-text frame would fail them for the wrong reason. The
    cast is the only change made — no row is dropped and no value repaired —
    but note that casting itself turns an unparseable date into a null, so a
    malformed value arrives at the detector as a missing one. That is a real
    limitation of this measurement and it is stated in the results.
    """
    produced = 0
    for path in part_paths(raw_dir):
        frame = pd.read_parquet(path)
        week = path.stem.split("_", 2)[-1]
        for start in range(0, len(frame) - batch_size + 1, batch_size):
            piece = frame.iloc[start : start + batch_size].reset_index(drop=True)
            yield f"raw:{week}:{start // batch_size:03d}", clean_mod.cast_types(piece)
            produced += 1
            if produced >= n:
                return
        del frame


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

def _group_ids(frame: pd.DataFrame) -> np.ndarray:
    """Content hashes, used to score type (e) per duplicate group."""
    return keys.content_hash(frame)


# ---------------------------------------------------------------------------
# The one price in this file that is not measured here.
# ---------------------------------------------------------------------------
# A DECLARED PARAMETER, not a measurement. $0.0363/hour is the on-demand rate
# for an AWS c7g.medium (1 vCPU, 2 GiB, Graviton3) in us-east-1 — chosen
# because arm64 is the architecture these numbers were measured on, so the
# multiplication is at least like for like. Retrieved 2026-11-29 from
# third-party price aggregators (doit.com, holori.com, economize.cloud, which
# agree on $0.0363; vantage.sh and devzero.io round it to $0.036), because
# AWS's own price list is not one of the sources this assignment names.
#
# Treat it as a dial. Every compute-cost figure in results/benchmark.json is
# linear in it, and `COMPUTE_PRICE_NOTE` travels with the number so a reader
# can substitute their own rate without re-running anything.
COMPUTE_PRICE_USD_PER_CORE_HOUR = 0.0363
COMPUTE_PRICE_NOTE = (
    "declared parameter, not measured: AWS c7g.medium on-demand, 1 vCPU, "
    "us-east-1, $0.0363/core-hour, retrieved 2026-11-29 from third-party "
    "price aggregators. Every compute cost is linear in this rate."
)


def compute_cost_per_million_rows_usd(
    seconds_per_million_rows: float | None,
    price_per_core_hour: float = COMPUTE_PRICE_USD_PER_CORE_HOUR,
) -> float | None:
    """Measured wall clock -> dollars, on one core, at the declared rate."""
    if not seconds_per_million_rows:
        return None
    return seconds_per_million_rows / 3600 * price_per_core_hour


@dataclass
class TypeFamilyResult:
    """Every measurement for one (problem type, family, injection rate) cell."""

    problem_type: str
    family: str
    detector: str
    scope: str
    rate: float = DEFAULT_RATE
    poor_fit: bool = False
    poor_fit_reason: str = ""

    corrupted_batches: int = 0
    corrupted_batches_flagged: int = 0
    injected_rows: int = 0
    true_positives: int = 0
    false_positives: int = 0
    alerts_raised: int = 0

    clean_batches: int = 0
    clean_batches_flagged: int = 0
    clean_rows: int = 0
    clean_rows_flagged: int = 0

    raw_batches: int = 0
    raw_batches_flagged: int = 0
    raw_rows: int = 0
    raw_rows_flagged: int = 0

    rows_processed: int = 0
    seconds: float = 0.0
    # Paid-tier equivalent of the tokens this cell actually spent. Stays 0.0
    # for the rules and statistical families, which never call an API.
    api_cost_usd: float = 0.0
    explanation_scores: list[int] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    variants: dict = field(default_factory=dict)

    # -- derived ---------------------------------------------------------
    @property
    def batch_detection_rate(self) -> float | None:
        if not self.corrupted_batches:
            return None
        return self.corrupted_batches_flagged / self.corrupted_batches

    @property
    def recall(self) -> float | None:
        if self.scope in BATCH_SCOPES or not self.injected_rows:
            return None
        return self.true_positives / self.injected_rows

    @property
    def precision(self) -> float | None:
        if self.scope in BATCH_SCOPES:
            return None
        flagged = self.true_positives + self.false_positives
        return self.true_positives / flagged if flagged else None

    @property
    def f1(self) -> float | None:
        p, r = self.precision, self.recall
        if p is None or r is None or (p + r) == 0:
            return None
        return 2 * p * r / (p + r)

    @property
    def clean_batch_false_alarm_rate(self) -> float | None:
        if not self.clean_batches:
            return None
        return self.clean_batches_flagged / self.clean_batches

    @property
    def clean_row_false_alarm_rate(self) -> float | None:
        if not self.clean_rows:
            return None
        return self.clean_rows_flagged / self.clean_rows

    @property
    def raw_batch_alarm_rate(self) -> float | None:
        if not self.raw_batches:
            return None
        return self.raw_batches_flagged / self.raw_batches

    @property
    def raw_row_alarm_rate(self) -> float | None:
        if not self.raw_rows:
            return None
        return self.raw_rows_flagged / self.raw_rows

    @property
    def rows_per_second(self) -> float | None:
        return self.rows_processed / self.seconds if self.seconds else None

    @property
    def seconds_per_million_rows(self) -> float | None:
        rps = self.rows_per_second
        return 1_000_000 / rps if rps else None

    @property
    def api_cost_per_million_rows_usd(self) -> float:
        """Extrapolated from the rows the detector was actually given.

        For the LLM family those are sampled rows, so this is what a full pass
        at the same rows-per-call would cost — not what the sampled pipeline
        costs. The hybrid pipeline's own figure, which is the one that matters
        for a shipping design, is measured separately in `pipeline.py` against
        the flag rate.
        """
        if not self.rows_processed:
            return 0.0
        return self.api_cost_usd / self.rows_processed * 1_000_000

    @property
    def compute_cost_per_million_rows_usd(self) -> float | None:
        return compute_cost_per_million_rows_usd(self.seconds_per_million_rows)

    @property
    def cost_per_million_rows_usd(self) -> float | None:
        compute = self.compute_cost_per_million_rows_usd
        if compute is None:
            return self.api_cost_per_million_rows_usd or None
        return self.api_cost_per_million_rows_usd + compute

    @property
    def mean_explanation_score(self) -> float | None:
        return (
            sum(self.explanation_scores) / len(self.explanation_scores)
            if self.explanation_scores
            else None
        )

    def to_dict(self) -> dict:
        return {
            "problem_type": self.problem_type,
            "family": self.family,
            "detector": self.detector,
            "scope": self.scope,
            "injection_rate": self.rate,
            "poor_fit": self.poor_fit,
            "poor_fit_reason": self.poor_fit_reason,
            "counts": {
                "corrupted_batches": self.corrupted_batches,
                "corrupted_batches_flagged": self.corrupted_batches_flagged,
                "injected_rows": self.injected_rows,
                "true_positives": self.true_positives,
                "false_positives": self.false_positives,
                "alerts_raised": self.alerts_raised,
                "clean_batches": self.clean_batches,
                "clean_batches_flagged": self.clean_batches_flagged,
                "clean_rows": self.clean_rows,
                "clean_rows_flagged": self.clean_rows_flagged,
                "raw_batches": self.raw_batches,
                "raw_batches_flagged": self.raw_batches_flagged,
                "raw_rows": self.raw_rows,
                "raw_rows_flagged": self.raw_rows_flagged,
                "rows_processed": self.rows_processed,
            },
            "metrics": {
                "batch_detection_rate": self.batch_detection_rate,
                "precision": self.precision,
                "recall": self.recall,
                "f1": self.f1,
                "clean_batch_false_alarm_rate": self.clean_batch_false_alarm_rate,
                "clean_row_false_alarm_rate": self.clean_row_false_alarm_rate,
                "raw_batch_alarm_rate": self.raw_batch_alarm_rate,
                "raw_row_alarm_rate": self.raw_row_alarm_rate,
                "rows_per_second": self.rows_per_second,
                "seconds_per_million_rows": self.seconds_per_million_rows,
                "mean_explanation_score": self.mean_explanation_score,
                "api_cost_per_million_rows_usd":
                    self.api_cost_per_million_rows_usd,
                "compute_cost_per_million_rows_usd":
                    self.compute_cost_per_million_rows_usd,
                "cost_per_million_rows_usd": self.cost_per_million_rows_usd,
            },
            "cost_basis": {
                "api_cost_usd_measured": self.api_cost_usd,
                "compute_price_usd_per_core_hour":
                    COMPUTE_PRICE_USD_PER_CORE_HOUR,
                "compute_price_note": COMPUTE_PRICE_NOTE,
                "actual_spend_usd": 0.0,
            },
            "seconds_measured": self.seconds,
            "variants_exercised": {
                name: dict(counter) for name, counter in self.variants.items()
            },
            "notes": self.notes,
        }


def score_batch(
    result: TypeFamilyResult,
    frame: pd.DataFrame,
    alerts: list,
    labels: pd.DataFrame | None,
) -> None:
    """Fold one batch's alerts into `result`.

    `labels` is None for a clean or raw batch, where nothing was injected.
    """
    result.alerts_raised += len(alerts)
    result.explanation_scores.extend(score_explanation(a) for a in alerts)
    flagged_rows = {a.row_index for a in alerts if a.row_index is not None}

    if labels is None:
        return

    if result.scope in BATCH_SCOPES:
        result.corrupted_batches_flagged += 1 if alerts else 0
        return

    row_labels = labels[labels["scope"] == "row"]
    injected = {int(i) for i in row_labels["row_index"]}
    result.injected_rows += len(injected)
    result.corrupted_batches_flagged += 1 if alerts else 0

    if result.problem_type == "e":
        # Scored per duplicate group: see the module docstring.
        groups = _group_ids(frame)
        injected_groups = {groups[i] for i in injected}
        flagged_groups = {groups[i] for i in flagged_rows}
        result.true_positives += len(injected_groups & flagged_groups)
        result.false_positives += len(flagged_groups - injected_groups)
        return

    result.true_positives += len(injected & flagged_rows)
    result.false_positives += len(flagged_rows - injected)


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------

def _measure(
    result: TypeFamilyResult,
    detector,
    corruption,
    clean_set: list[tuple[str, pd.DataFrame]],
    raw_set: list[tuple[str, pd.DataFrame]],
    reference: Reference,
    contract: dict,
    rate: float,
    seed: int,
) -> None:
    """Run one detector over the three conditions and fold in the results.

    Timing covers the `run` call only, across all three conditions, because
    throughput is a property of the detector and not of the condition.
    """
    # --- corrupted batches ---
    for batch_id, batch in clean_set:
        injected = injector.inject(
            batch, batch_id, corruption.slug, rate=rate, seed=seed, reference=reference
        )
        if injected.n_labels == 0:
            result.notes.append(f"batch {batch_id}: nothing injected, batch skipped")
            continue
        # Which *variant* of the corruption this batch got. Type (a) is either
        # a rename or a drop, and the statistical detector can only see a drop
        # — so a run where every batch happened to get a drop would report
        # 1.000 for a detector that is blind to half the problem. Recording the
        # variants is what makes that visible instead of flattering.
        for detail in injected.labels["detail"].dropna():
            parsed = json.loads(detail)
            for field_name in ("action", "style", "direction"):
                if field_name in parsed:
                    result.variants.setdefault(field_name, Counter())[
                        str(parsed[field_name])
                    ] += 1
        context = Context.from_contract(batch_id, reference, contract)
        t0 = time.perf_counter()
        alerts = detector.run(injected.frame, context)
        result.seconds += time.perf_counter() - t0
        result.rows_processed += len(injected.frame)
        result.corrupted_batches += 1
        score_batch(result, injected.frame, alerts, injected.labels)

    # --- clean batches: the false-alarm denominator the corruption used ---
    for batch_id, batch in clean_set:
        context = Context.from_contract(batch_id, reference, contract)
        t0 = time.perf_counter()
        alerts = detector.run(batch, context)
        result.seconds += time.perf_counter() - t0
        result.rows_processed += len(batch)
        result.clean_batches += 1
        result.clean_rows += len(batch)
        result.clean_batches_flagged += 1 if alerts else 0
        result.clean_rows_flagged += len(
            {a.row_index for a in alerts if a.row_index is not None}
        )
        score_batch(result, batch, alerts, None)

    # --- raw batches: an alert here may be a true find ---
    for batch_id, batch in raw_set:
        context = Context.from_contract(batch_id, reference, contract)
        t0 = time.perf_counter()
        alerts = detector.run(batch, context)
        result.seconds += time.perf_counter() - t0
        result.rows_processed += len(batch)
        result.raw_batches += 1
        result.raw_rows += len(batch)
        result.raw_batches_flagged += 1 if alerts else 0
        result.raw_rows_flagged += len(
            {a.row_index for a in alerts if a.row_index is not None}
        )
        score_batch(result, batch, alerts, None)

def hardware() -> dict:
    return {
        "platform": platform.platform(),
        "machine": platform.machine(),
        # platform.processor() is routinely empty on macOS. It used to fall
        # back to the literal "Apple M3", which meant a run on anyone else's
        # machine recorded a CPU it had never touched - an invented value in
        # the field that exists so the throughput figures can be read in
        # context. run_all.py records the same thing without a fallback.
        "processor": platform.processor() or "unknown",
        "python": platform.python_version(),
    }


def run(
    batches: int = DEFAULT_BATCHES,
    rates: tuple[float, ...] = (DEFAULT_RATE,),
    seed: int = injector.DEFAULT_SEED,
    batch_size: int = DEFAULT_BATCH_SIZE,
    clean_dir: Path = CLEAN_DIR,
    raw_dir: Path = RAW_DIR,
    out_dir: Path = RESULTS_DIR,
    families: tuple[str, ...] = ("rules", "stats_ml"),
) -> dict:
    started = datetime.now(timezone.utc)
    reference = Reference.load()
    contract = load_contract()

    print(f"Loading {batches} clean benchmark batches of {batch_size:,} rows")
    clean_set = clean_batches(batches, batch_size=batch_size, clean_dir=clean_dir)
    if not clean_set:
        raise RuntimeError("no clean benchmark batches — run `python -m project_b.clean`")
    print(f"Loading {batches} raw batches (typed, not cleaned)")
    raw_set = list(raw_batches(batches, batch_size=batch_size, raw_dir=raw_dir))

    detectors: dict[str, dict] = {}
    fit_seconds = {}
    if "rules" in families:
        detectors["rules"] = {d.problem_type: d for d in rules_family.DETECTORS}
    if "stats_ml" in families:
        print("Fitting the statistical family on the clean reference split")
        t0 = time.perf_counter()
        reference_frame = clean_mod.load_split("reference", clean_dir=clean_dir, max_parts=2)
        models = stats_family.StatsModels.fit(reference_frame)
        fit_seconds["stats_ml"] = time.perf_counter() - t0
        print(
            f"  fitted on {models.fitted_rows:,} rows in "
            f"{fit_seconds['stats_ml']:.1f}s; notes: {models.notes}"
        )
        detectors["stats_ml"] = stats_family.by_type(models)
        del reference_frame

    results: list[TypeFamilyResult] = []
    for rate in rates:
        print(f"\n--- injection rate {rate} ---")
        for corruption in injector.CORRUPTIONS:
            for family, by_type in detectors.items():
                detector = by_type[corruption.letter]
                result = TypeFamilyResult(
                    problem_type=corruption.letter,
                    family=family,
                    detector=detector.name,
                    scope=corruption.scope,
                    rate=rate,
                    poor_fit=getattr(detector, "poor_fit", False),
                    poor_fit_reason=getattr(detector, "poor_fit_reason", ""),
                )
                _measure(
                    result, detector, corruption, clean_set, raw_set, reference,
                    contract, rate, seed,
                )
                results.append(result)
                print(
                    f"  ({corruption.letter}) {family:9s} {detector.name:28s} "
                    f"detect={_fmt(result.batch_detection_rate)} "
                    f"recall={_fmt(result.recall)} "
                    f"prec={_fmt(result.precision)} "
                    f"clean_FAR={_fmt(result.clean_batch_false_alarm_rate)} "
                    f"raw_alarm={_fmt(result.raw_batch_alarm_rate)} "
                    f"{result.rows_per_second or 0:,.0f} rows/s"
                )

    report = {
        "generated_at_utc": started.isoformat(),
        "finished_at_utc": datetime.now(timezone.utc).isoformat(),
        "configuration": {
            "batches_per_condition": batches,
            "batch_size": batch_size,
            "injection_rates": list(rates),
            "seed": seed,
            "families": list(detectors),
            "clean_batch_ids": [b for b, _ in clean_set],
            "raw_batch_ids": [b for b, _ in raw_set],
            "fit_seconds": fit_seconds,
        },
        "hardware": hardware(),
        "llm_family": {
            "status": "not completed",
            "reason": (
                "no LLM detector has been run, so no LLM cell appears in the "
                "table below. The Gemini free tier allows 20 requests per model "
                "per day (measured from the API's own 429 bodies), which forces a "
                "batched design and a declared sample rather than a full-suite "
                "measurement."
            ),
        },
        "cells": [r.to_dict() for r in results],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "benchmark.json").write_text(json.dumps(report, indent=2) + "\n")
    cells = len({(r.problem_type, r.family) for r in results})
    print(
        f"\nWrote {out_dir / 'benchmark.json'}: {cells} of the 36 "
        f"(problem type x family) cells, each measured at "
        f"{len(rates)} injection rate(s) -> {len(results)} rows"
    )
    return report


def _fmt(value: float | None) -> str:
    return " n/a " if value is None else f"{value:5.3f}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--batches", type=int, default=DEFAULT_BATCHES)
    ap.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    ap.add_argument(
        "--rates",
        default=str(DEFAULT_RATE),
        help=(
            "comma-separated injection rates. Several are worth measuring: a "
            "detector that needs a large share of the batch to be corrupted "
            "before it notices is a different proposition from one that does not."
        ),
    )
    ap.add_argument("--seed", type=int, default=injector.DEFAULT_SEED)
    ap.add_argument("--clean", type=Path, default=CLEAN_DIR)
    ap.add_argument("--raw", type=Path, default=RAW_DIR)
    ap.add_argument("--out", type=Path, default=RESULTS_DIR)
    ap.add_argument(
        "--families",
        default="rules,stats_ml",
        help="comma-separated: rules, stats_ml",
    )
    a = ap.parse_args(argv)
    run(
        batches=a.batches,
        rates=tuple(float(r) for r in a.rates.split(",") if r.strip()),
        seed=a.seed,
        batch_size=a.batch_size,
        clean_dir=a.clean,
        raw_dir=a.raw,
        out_dir=a.out,
        families=tuple(f.strip() for f in a.families.split(",") if f.strip()),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
