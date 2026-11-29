"""Task 5 — the hybrid pipeline: cheap rules on every row, statistics per
batch, an LLM only where the measurements say the cheaper families fail.

Every routing decision below is a citation
------------------------------------------

The assignment's warning is that there is no prize for using the most AI, so
each stage assignment here points at the number in `results/benchmark.json`
that justifies it rather than at an intuition:

| Type | Stage | Why, from the measurements |
|---|---|---|
| (a) renamed/dropped | rules | schema diff names the column; the statistical version is blind to a rename, which preserves the column count |
| (b) type change | rules | dtype diff detects 1.000; the length z-test detects 0.333, missing any cast that preserves the rendering |
| (c) date-format switch | rules | shape mix detects 1.000 at a 2% switch; the decile changepoint detects 0.000 there and only reaches 1.000 at 20% |
| (d) lat/lon swap | rules | recall 1.000, zero clean false alarms, 13 M rows/s. The Isolation Forest matches recall at 0.633 precision and alarms on every clean batch |
| (e) exact duplicates | rules | recall 1.000 at 473 k rows/s; the statistical monitor cannot name rows at all |
| (f) near-duplicates | **statistics** | the rule recalls 0.550, TF-IDF cosine recalls 1.000. The one place statistics clearly wins |
| (g) null spike | rules | the per-agency margin raises no clean false alarms; the z-test alarms on 0.667 of clean batches |
| (h) closed before created | rules | recall 1.000, precision 1.000, 6.5 M rows/s. An ordering fact, not a distributional one |
| (i) ZIP vs borough | rules | recall 1.000 vs 0.917 for the smoothed probability, both at zero clean false alarms |
| (j) complaint/descriptor | rules **then LLM** | the table recalls 1.000 but raises false alarms on 0.333 of clean batches, because 173 of 922 pairs fall below the frequency threshold. The LLM adjudicates what the table flags |
| (k) status vs resolution | **LLM**, rules as pre-filter | the phrase rule recalls 0.470 and the classifier 0.660. Neither reads the sentence |
| (l) personal data | rules **then LLM** | the regexes recall 1.000 on injected data but the raw-year profile shows 112,123 of 113,339 hits are the city's own 311 number in agency boilerplate. The regex finds candidates; only a reader can tell a hotline from a tenant's mobile |

So the LLM touches three types out of twelve, and inside those three it sees
only rows a cheap check already flagged. That is the whole cost argument: the
LLM's bill scales with the *flag rate*, not with the row count.

The stages
----------

1.  **Rules, every row.** Nine types. Microseconds per row, no API cost, and
    an explanation that names the field, the value and the rule.
2.  **Statistics, per batch.** One type, (f), plus the fitted models that
    already exist. Blocked TF-IDF similarity at ~24 k rows/s.
3.  **LLM, on flagged or sampled rows only.** Types (j), (k) and (l). Rows
    come from stage 1's flags, capped per batch, plus a small random sample
    for (k) because (k) has no cheap trigger with usable recall — which is
    itself a measured finding, not an oversight.

The LLM stage is **replay-only by default**: with `live=False` a cache miss
raises rather than reaching the network, so the end-to-end numbers can be
reproduced without a key and without spending quota.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from common import llm_client
from project_b import clean as clean_mod
from project_b import injector, keys
from project_b.benchmark import clean_batches
from project_b.clean import CLEAN_DIR, RESULTS_DIR
from project_b.detectors import llm as llm_family
from project_b.detectors import rules as rules_family
from project_b.detectors import stats_ml as stats_family
from project_b.detectors.base import Alert, Context, load_contract, score_explanation
from project_b.reference import Reference

# Stage 1: every row, every batch.
RULES_TYPES = ("a", "b", "c", "d", "e", "g", "h", "i", "j", "l")
# Stage 2: per batch, statistical. (k) is here as a TRIGGER as much as a
# detector: the text classifier measured 0.660 recall at 0.971 precision,
# which is not good enough to alert on alone but is far better than a random
# sample at deciding which rows deserve a look. See the (k) note in stage 3.
STATS_TYPES = ("f", "k")
# Stage 3: LLM, on flagged or sampled rows only.
LLM_TYPES = ("j", "k", "l")

# At most this many rows per type go to the LLM in one batch. The cap is what
# turns "an LLM reviews flagged rows" into a bounded bill: without it, one
# pathological batch could put every row in front of the model.
LLM_ROWS_PER_TYPE = 40
# Type (k) has no RULE trigger worth using (the phrase rule recalls 0.470), so
# the statistical text classifier triggers it instead. The sample below is now
# only a fallback for a batch where the classifier flags nothing, so that (k)
# is never completely unwatched.
LLM_SAMPLE_ROWS_FOR_K = 25
SAMPLE_SEED = 5150



def _stable_seed(text: str) -> int:
    """A process-independent 31-bit seed for a batch id."""
    return int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:4],
                          "big") % (2**31)


@dataclass
class StageCost:
    seconds: float = 0.0
    rows: int = 0
    alerts: int = 0
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_paid_cost_usd: float = 0.0

    def to_dict(self) -> dict:
        return {
            "seconds": round(self.seconds, 4),
            "rows": self.rows,
            "alerts": self.alerts,
            "llm_calls": self.llm_calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "estimated_paid_cost_usd": self.estimated_paid_cost_usd,
            "actual_spend_usd": 0.0,
            "rows_per_second": (self.rows / self.seconds) if self.seconds else None,
        }


@dataclass
class PipelineResult:
    batch_id: str
    alerts: list[Alert] = field(default_factory=list)
    stages: dict[str, StageCost] = field(default_factory=dict)
    llm_inputs: dict[str, list[int]] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def by_type(self) -> dict[str, list[Alert]]:
        out: dict[str, list[Alert]] = {}
        for alert in self.alerts:
            out.setdefault(alert.problem_type, []).append(alert)
        return out


class HybridPipeline:
    """The three stages, wired in the order the measurements justify."""

    def __init__(
        self,
        reference: Reference,
        contract: dict,
        stats_models: stats_family.StatsModels,
        *,
        live_llm: bool = False,
        llm_rows_per_type: int = LLM_ROWS_PER_TYPE,
        llm_model: str | None = None,
    ) -> None:
        self.reference = reference
        self.contract = contract
        self.rules = {d.problem_type: d for d in rules_family.DETECTORS}
        self.stats = stats_family.by_type(stats_models)
        self.llm = {
            letter: llm_family.build_detector(
                letter,
                live=live_llm,
                # The pipeline's LLM stage runs on the bulk model. The
                # reasoning model's daily quota is spent on the Task 4
                # comparison, and an end-to-end demo that cannot run because
                # the comparison used up the budget would be a worse outcome
                # than one that runs on the cheaper model and says so.
                model=llm_model or llm_client.DEFAULT_MODEL_BULK,
            )
            for letter in LLM_TYPES
        }
        self.llm_rows_per_type = llm_rows_per_type
        self.llm_model = llm_model or llm_client.DEFAULT_MODEL_BULK

    def run(self, batch_id: str, frame: pd.DataFrame) -> PipelineResult:
        result = PipelineResult(batch_id=batch_id)
        context = Context.from_contract(batch_id, self.reference, self.contract)

        # --- stage 1: rules on every row -----------------------------
        stage = StageCost(rows=len(frame))
        t0 = time.perf_counter()
        for letter in RULES_TYPES:
            result.alerts.extend(self.rules[letter].run(frame, context))
        stage.seconds = time.perf_counter() - t0
        stage.alerts = len(result.alerts)
        result.stages["1_rules_every_row"] = stage

        # --- stage 2: statistics per batch ---------------------------
        stage2 = StageCost(rows=len(frame))
        t0 = time.perf_counter()
        before = len(result.alerts)
        for letter in STATS_TYPES:
            result.alerts.extend(self.stats[letter].run(frame, context))
        stage2.seconds = time.perf_counter() - t0
        stage2.alerts = len(result.alerts) - before
        result.stages["2_statistics_per_batch"] = stage2

        # --- stage 3: LLM on flagged or sampled rows -----------------
        stage3 = StageCost()
        flagged_by_type: dict[str, list[int]] = {}
        for alert in result.alerts:
            if alert.problem_type in LLM_TYPES and alert.row_index is not None:
                flagged_by_type.setdefault(alert.problem_type, []).append(
                    alert.row_index
                )

        # NOT `hash(batch_id)`: Python salts str hashing per process unless
        # PYTHONHASHSEED is pinned, so the "seeded" sample came out different
        # on every run. Two things broke quietly. The type (k) sample was never
        # reproducible, which a repo whose whole claim is reproducibility
        # cannot have. And because the cache key covers the prompt, and the
        # prompt carries the sampled rows, the LLM stage for (k) missed the
        # cache every single run - so it could never replay, and each run
        # spent free-tier calls writing entries the next run would not use.
        rng = np.random.default_rng([SAMPLE_SEED, _stable_seed(batch_id)])
        for letter in LLM_TYPES:
            rows = sorted(set(flagged_by_type.get(letter, [])))
            if letter == "k" and not rows:
                # The classifier found nothing in this batch. Fall back to a
                # random sample rather than skipping the type entirely: a
                # trigger that is silent is indistinguishable from a clean
                # batch, and those are not the same finding.
                sample = rng.choice(
                    len(frame), size=min(LLM_SAMPLE_ROWS_FOR_K, len(frame)), replace=False
                )
                rows = sorted({int(p) for p in sample})
                result.notes.append(
                    f"({letter}) classifier flagged nothing; fell back to a "
                    f"{len(rows)}-row random sample"
                )
            if not rows:
                result.notes.append(f"({letter}) nothing flagged, no LLM call made")
                continue
            if len(rows) > self.llm_rows_per_type:
                result.notes.append(
                    f"({letter}) {len(rows)} rows flagged, capped at "
                    f"{self.llm_rows_per_type} for the LLM stage"
                )
                rows = rows[: self.llm_rows_per_type]
            detector = self.llm[letter]
            t0 = time.perf_counter()
            try:
                alerts = detector.run(
                    frame, context, positions=rows, case_id=f"{batch_id}:{letter}:pipeline"
                )
            except llm_client.LLMError as exc:
                result.notes.append(
                    f"({letter}) LLM stage not completed: {type(exc).__name__}: {exc}"
                )
                continue
            stage3.seconds += time.perf_counter() - t0
            stage3.rows += len(rows)
            stage3.llm_calls += 1
            usage = detector.last_usage
            stage3.input_tokens += usage.get("input_tokens", 0)
            stage3.output_tokens += usage.get("output_tokens", 0)
            stage3.estimated_paid_cost_usd += usage.get("estimated_paid_cost_usd", 0.0)
            stage3.alerts += len(alerts)
            result.llm_inputs[letter] = rows
            # The LLM adjudicates only the rows it actually saw. A row the
            # cheap stage flagged and the model never reviewed KEEPS its
            # alert, marked unreviewed.
            #
            # The first version of this dropped every flagged row the model
            # had not confirmed, which turned the per-batch review cap into a
            # recall ceiling: type (j)'s catch rate fell from the rule's 1.000
            # to 0.085, because 584 of 624 correctly flagged rows were
            # silently downgraded to clean. That is the exact failure mode the
            # scale design in RESULTS_B.md calls untrustworthy, so it is
            # written down here as well as fixed.
            if letter in ("j", "l"):
                reviewed = set(rows)
                confirmed = {a.row_index for a in alerts}
                rejected = reviewed - confirmed
                kept_alerts = []
                for existing in result.alerts:
                    if (
                        existing.problem_type == letter
                        and existing.row_index in rejected
                    ):
                        continue  # the model looked and said no
                    if (
                        existing.problem_type == letter
                        and existing.row_index is not None
                        and existing.row_index not in reviewed
                    ):
                        existing = replace(
                            existing,
                            message=existing.message + " [not yet LLM-reviewed]",
                            evidence={**existing.evidence, "llm_reviewed": False},
                        )
                    kept_alerts.append(existing)
                result.alerts = kept_alerts
                result.notes.append(
                    f"({letter}) {len(reviewed)} rows reviewed, "
                    f"{len(confirmed)} confirmed, {len(rejected)} rejected by the "
                    f"model; rows flagged but not reviewed keep their alert"
                )
            result.alerts.extend(
                a for a in alerts if a.problem_type == letter and a.row_index is not None
            )
        result.stages["3_llm_flagged_rows"] = stage3
        return result


# ---------------------------------------------------------------------------
# End-to-end measurement
# ---------------------------------------------------------------------------

# A realistic delivery has several things wrong at once, so the end-to-end run
# injects a mix rather than one problem per batch.
MIXED_TYPES = ("d", "e", "f", "h", "i", "j", "k", "l")


def measure(
    batches: int = 3,
    rate: float = 0.02,
    seed: int = injector.DEFAULT_SEED,
    batch_size: int = 10_000,
    live_llm: bool = False,
    clean_dir: Path = CLEAN_DIR,
    out_dir: Path = RESULTS_DIR,
    llm_model: str | None = None,
) -> dict:
    started = datetime.now(timezone.utc)
    reference = Reference.load()
    contract = load_contract()
    print("Fitting the statistical stage on the clean reference split")
    reference_frame = clean_mod.load_split("reference", clean_dir=clean_dir, max_parts=2)
    models = stats_family.StatsModels.fit(reference_frame)
    del reference_frame

    pipeline = HybridPipeline(
        reference, contract, models, live_llm=live_llm, llm_model=llm_model
    )
    batch_set = clean_batches(batches, batch_size=batch_size, clean_dir=clean_dir)

    per_type = {
        letter: {"injected": 0, "caught": 0, "false_positives": 0}
        for letter in MIXED_TYPES
    }
    totals = {
        "rows": 0,
        "batches": 0,
        "alerts": 0,
        "llm_calls": 0,
        "llm_rows": 0,
        "seconds": 0.0,
        "input_tokens": 0,
        "output_tokens": 0,
        "estimated_paid_cost_usd": 0.0,
    }
    stage_totals: dict[str, StageCost] = {}
    explanation_scores: list[int] = []
    notes: list[str] = []

    for batch_id, batch in batch_set:
        injected = injector.inject(
            batch, batch_id, list(MIXED_TYPES), rate=rate, seed=seed, reference=reference
        )
        result = pipeline.run(batch_id, injected.frame)

        truth = injected.labels
        alerts_by_type = result.by_type()
        # Any row carrying any injected label. Used for false positives: in a
        # batch with eight problems injected together, a row injected as an
        # exact duplicate that gets flagged as a near-duplicate is not a false
        # alarm — it really is a duplicate — so "false positive" here means
        # "a row with nothing wrong with it".
        all_injected_rows = {
            int(i) for i in truth[truth["scope"] == "row"]["row_index"]
        }
        groups = keys.content_hash(injected.frame)
        for letter in MIXED_TYPES:
            rows = truth[(truth["problem_type"] == letter) & (truth["scope"] == "row")]
            injected_rows = {int(i) for i in rows["row_index"]}
            flagged = {
                a.row_index for a in alerts_by_type.get(letter, []) if a.row_index is not None
            }
            if injector.BY_LETTER[letter].scope != "row":
                per_type[letter]["injected"] += 1
                per_type[letter]["caught"] += 1 if alerts_by_type.get(letter) else 0
                continue
            per_type[letter]["injected"] += len(injected_rows)
            if letter == "e":
                # Which member of an identical pair is "the copy" is
                # undecidable from the frame, so this is scored per duplicate
                # group, exactly as benchmark.py does it — and the same applies
                # to false positives: flagging the original instead of the copy
                # is not a false alarm, it is the same finding reported against
                # the other half of the pair.
                injected_groups = {groups[i] for i in injected_rows}
                flagged_groups = {groups[i] for i in flagged}
                per_type[letter]["caught"] += len(injected_groups & flagged_groups)
                clean_groups = {
                    groups[i] for i in flagged if i not in all_injected_rows
                }
                per_type[letter]["false_positives"] += len(
                    clean_groups - injected_groups
                )
            else:
                per_type[letter]["caught"] += len(injected_rows & flagged)
                per_type[letter]["false_positives"] += len(
                    flagged - all_injected_rows
                )

        totals["rows"] += len(injected.frame)
        totals["batches"] += 1
        totals["alerts"] += len(result.alerts)
        explanation_scores.extend(score_explanation(a) for a in result.alerts)
        for name, stage in result.stages.items():
            running = stage_totals.setdefault(name, StageCost())
            running.seconds += stage.seconds
            running.rows += stage.rows
            running.alerts += stage.alerts
            running.llm_calls += stage.llm_calls
            running.input_tokens += stage.input_tokens
            running.output_tokens += stage.output_tokens
            running.estimated_paid_cost_usd += stage.estimated_paid_cost_usd
            totals["seconds"] += stage.seconds
        stage3 = result.stages.get("3_llm_flagged_rows")
        if stage3:
            totals["llm_calls"] += stage3.llm_calls
            totals["llm_rows"] += stage3.rows
            totals["input_tokens"] += stage3.input_tokens
            totals["output_tokens"] += stage3.output_tokens
            totals["estimated_paid_cost_usd"] += stage3.estimated_paid_cost_usd
        notes.extend(f"{batch_id}: {n}" for n in result.notes)
        print(
            f"  {batch_id}: {len(result.alerts):>4} alerts, "
            f"{stage3.llm_calls if stage3 else 0} LLM call(s) on "
            f"{stage3.rows if stage3 else 0} rows"
        )

    rows = totals["rows"] or 1
    report = {
        "generated_at_utc": started.isoformat(),
        "finished_at_utc": datetime.now(timezone.utc).isoformat(),
        "configuration": {
            "batches": batches,
            "batch_size": batch_size,
            "injection_rate": rate,
            "types_injected_together": list(MIXED_TYPES),
            "seed": seed,
            "live_llm": live_llm,
            "llm_model": pipeline.llm_model,
            "llm_rows_per_type_cap": LLM_ROWS_PER_TYPE,
            "llm_sample_rows_for_k": LLM_SAMPLE_ROWS_FOR_K,
        },
        "routing": {
            "stage_1_rules_every_row": list(RULES_TYPES),
            "stage_2_statistics_per_batch": list(STATS_TYPES),
            "stage_3_llm_flagged_or_sampled": list(LLM_TYPES),
        },
        "per_type": {
            letter: {
                **counts,
                "catch_rate": (counts["caught"] / counts["injected"])
                if counts["injected"]
                else None,
                "scope": injector.BY_LETTER[letter].scope,
            }
            for letter, counts in per_type.items()
        },
        "totals": totals,
        "stages": {name: stage.to_dict() for name, stage in stage_totals.items()},
        "end_to_end": {
            "rows": totals["rows"],
            "alerts": totals["alerts"],
            "alerts_per_1000_rows": 1000 * totals["alerts"] / rows,
            "seconds_per_million_rows": 1_000_000 * totals["seconds"] / rows,
            "llm_calls_per_million_rows": 1_000_000 * totals["llm_calls"] / rows,
            "llm_rows_reviewed_share": totals["llm_rows"] / rows,
            "estimated_paid_llm_cost_per_million_rows_usd": (
                1_000_000 * totals["estimated_paid_cost_usd"] / rows
            ),
            "actual_spend_usd": 0.0,
            "mean_explanation_score": (
                sum(explanation_scores) / len(explanation_scores)
                if explanation_scores
                else None
            ),
        },
        "notes": notes,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "pipeline.json").write_text(json.dumps(report, indent=2) + "\n")
    e2e = report["end_to_end"]
    print(
        f"\nEnd to end over {e2e['rows']:,} rows: {e2e['alerts']:,} alerts "
        f"({e2e['alerts_per_1000_rows']:.1f} per 1,000 rows), "
        f"{e2e['seconds_per_million_rows']:.0f}s per million rows, "
        f"{e2e['llm_calls_per_million_rows']:.0f} LLM calls per million rows, "
        f"{e2e['llm_rows_reviewed_share']:.2%} of rows seen by the model\n"
        f"      -> {out_dir / 'pipeline.json'}"
    )
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--batches", type=int, default=3)
    ap.add_argument("--batch-size", type=int, default=10_000)
    ap.add_argument("--rate", type=float, default=0.02)
    ap.add_argument("--seed", type=int, default=injector.DEFAULT_SEED)
    ap.add_argument(
        "--live-llm",
        action="store_true",
        help="let stage 3 make real API calls; without it the cache is replayed",
    )
    ap.add_argument("--clean", type=Path, default=CLEAN_DIR)
    ap.add_argument("--out", type=Path, default=RESULTS_DIR)
    ap.add_argument(
        "--llm-model",
        default=None,
        help="model for stage 3; quota is per model per day, so this gets overridden",
    )
    a = ap.parse_args(argv)
    measure(
        batches=a.batches,
        rate=a.rate,
        seed=a.seed,
        batch_size=a.batch_size,
        live_llm=a.live_llm,
        clean_dir=a.clean,
        out_dir=a.out,
        llm_model=a.llm_model,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
