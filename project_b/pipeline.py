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
| (j) complaint/descriptor | rules **then LLM** | the table recalls 1.000 but raises false alarms on 0.333 of clean batches, because 173 of 922 pairs fall below the frequency threshold. The LLM adjudicates what the table flags — see the caveat below |
| (k) status vs resolution | **statistics**, no LLM | the phrase rule recalls 0.470 and the classifier 0.660; neither reads the sentence. An LLM review was added, measured and REMOVED - it reached 0 rows the classifier had missed. See `SHIPPED_LLM_TYPES` |
| (l) personal data | rules **then LLM** | the regexes recall 1.000 on injected data but the raw-year profile shows 112,123 of 113,339 hits are the city's own 311 number in agency boilerplate. The regex finds candidates; only a reader can tell a hotline from a tenant's mobile |

So the LLM touches two types out of twelve, and inside those two it sees only
rows a cheap check already flagged. That is the whole cost argument: the LLM's
bill scales with the *flag rate*, not with the row count. Section 9 of
RESULTS_B.md prices a per-row LLM pass at $21-$43 per million rows; this
pipeline's stage 3 costs $0.38.

The caveat the measurements force, stated here and not only in the write-up
------------------------------------------------------------------------------
`measure()` runs three arms on the same batches: stage 3 off, the shipped
(j)+(l), and the wider (j)+(k)+(l). **On this benchmark the shipped arm is
worse than having no LLM at all** - (j) 1.000 -> 0.981, (l) 1.000 -> 0.995,
every false-positive count unchanged. Classifying the 70 rejected rows against
the labels: 15 were real defects the model threw away and 0 were genuine false
alarms.

The cause is the benchmark, not the model. `clean.py` builds the baseline by
EXCLUDING every row the 12 checks fire on, so the rows adjudication exists for
were removed before any corruption was injected. The raw-data experiment in
`experiment_pii.py` says those rows are 112,123 of the real year, and there the
regexes raise 40 of 40 false alarms against the model's 0.

Two measurements that disagree, both published. Stage 3 is kept on the strength
of the raw-data one. What is missing - and it is the first thing to build next -
is a baseline that KEEPS the hard cases, on which these three arms could settle
it either way.

The stages
----------

1.  **Rules, every row.** Nine types. Microseconds per row, no API cost, and
    an explanation that names the field, the value and the rule.
2.  **Statistics, per batch.** Two types: (f), where TF-IDF cosine clearly
    beats the rule, and (k), where the text classifier is the best available
    answer rather than a good one. Blocked TF-IDF similarity at ~15 k rows/s.
3.  **LLM, on flagged rows only.** Types (j) and (l) — `SHIPPED_LLM_TYPES`.
    Rows come from stage 1's flags, capped at `LLM_ROWS_PER_TYPE` per batch.
    A rejection may clear an alert for these two (`ADJUDICATED_TYPES`) because
    their cheap checks are strong on recall and weak on precision. A flagged
    row the model never reached keeps its alert, marked unreviewed — never
    downgraded to clean.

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
#
# SHIPPED_LLM_TYPES is the routing this project would ship. COMPARED_LLM_TYPES
# is the routing it was chosen over, and both are measured on the same batches
# in the same run so the choice is evidence rather than assertion.
#
# (k) is in the compared arm and not the shipped one. The measurement that
# decides it, in results/pipeline.json -> llm_contribution:
#   * the LLM reviewed 120 (k) rows across 3 batches and alerted on 57,
#   * of which rows_new_to_the_model = 0, because stage 3 is only ever shown
#     rows a cheap stage already flagged,
#   * so (k)'s catch rate is 0.696 with the LLM and 0.696 without it.
# Sampling cannot rescue it either, and the arithmetic is in
# `k_sampling_arithmetic` below: at 2% corruption the classifier's misses are
# 0.61% of the unflagged rows, so adding 0.10 to (k)'s catch rate would mean
# putting ~73% of every batch in front of the model. That is the opposite of a
# hybrid design.
SHIPPED_LLM_TYPES = ("j", "l")
COMPARED_LLM_TYPES = ("j", "k", "l")
# Kept as the union so a detector exists for every type either arm may route.
LLM_TYPES = COMPARED_LLM_TYPES
# Of those, the types where the model's verdict is allowed to CLEAR an alert.
#
# The split is not cosmetic, and it follows from Task 4 rather than from taste.
# For (j) and (l) the cheap check shares a reference table or a regex set with
# the injector, so it is near-perfect on recall and its weakness is precision -
# it cannot tell a 311 hotline from a tenant's mobile, and it treats a pair
# missing from the table as wrong. There the model is an ADJUDICATOR: a
# rejection removes the alert.
#
# For (k) the cheap checks measured 0.499 (phrase rule) and 0.699 (classifier)
# recall at ~0.999 precision. The weakness is recall, not precision, so a
# rejection carries almost no information and letting it clear an alert would
# trade a measured strength for an unmeasured one. There the model is a SECOND
# OPINION: additive only.
#
# The consequence is reported rather than hidden. Because stage 3 is only ever
# shown rows a cheap stage flagged, a second opinion on (k) CANNOT raise the
# catch rate - every row it could alert on is already alerted. That is the
# measured negative result in `llm_contribution`, and it is an argument against
# spending the call, not for it.
ADJUDICATED_TYPES = ("j", "l")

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
    # What stage 3 actually changed, per problem type. Without this the LLM's
    # contribution is invisible: its alerts are simply appended, so a model
    # that re-flags rows a cheap stage had already flagged looks identical in
    # the totals to one that found something new. See `llm_contribution`.
    llm_contribution: dict[str, dict] = field(default_factory=dict)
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
        llm_types: tuple[str, ...] = SHIPPED_LLM_TYPES,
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
            for letter in llm_types
        }
        self.llm_types = tuple(llm_types)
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
            if alert.problem_type in self.llm_types and alert.row_index is not None:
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
        for letter in self.llm_types:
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
            # Rows the model alerted on that no cheap stage had alerted on for
            # this type. This is the whole question "did the LLM add anything?"
            # reduced to a number, and for type (k) the answer is 0 by
            # construction: the model is only shown rows the classifier
            # flagged, so it cannot reach a row the classifier missed.
            already_flagged = set(flagged_by_type.get(letter, []))
            model_rows = {
                a.row_index for a in alerts
                if a.problem_type == letter and a.row_index is not None
            }
            contribution = {
                "rows_flagged_by_cheap_stage": len(already_flagged),
                "rows_shown_to_model": len(rows),
                "rows_the_model_alerted": len(model_rows),
                "rows_new_to_the_model": len(model_rows - already_flagged),
                "role": ("adjudicator" if letter in ADJUDICATED_TYPES
                         else "second_opinion"),
            }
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
            if letter in ADJUDICATED_TYPES:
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
                contribution["llm_confirmed"] = len(confirmed)
                contribution["llm_rejected"] = len(rejected)
                contribution["alerts_removed_by_rejection"] = len(rejected)
                # The row indices, so the scoring loop can say what each
                # rejection actually cost. Without this the headline reads as
                # a contradiction: 67 (j) alerts cleared but only 12 catches
                # lost, which needs the labels to explain.
                contribution["rejected_row_indices"] = sorted(rejected)
                result.notes.append(
                    f"({letter}) {len(reviewed)} rows reviewed, "
                    f"{len(confirmed)} confirmed, {len(rejected)} rejected by the "
                    f"model; rows flagged but not reviewed keep their alert"
                )
            else:
                # Not adjudicated: the model's verdict is additive, so say
                # plainly how much it added rather than letting the alert
                # count imply it added something.
                result.notes.append(
                    f"({letter}) {len(rows)} rows reviewed, "
                    f"{contribution['rows_the_model_alerted']} alerted by the "
                    f"model, {contribution['rows_new_to_the_model']} of them on "
                    f"rows no cheaper stage had flagged. Not adjudicated: this "
                    f"type's cheap check is weak on recall, not precision, so a "
                    f"rejection is not trusted to clear an alert"
                )
            result.llm_contribution[letter] = contribution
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


def model_from_committed_run(out_dir: Path = RESULTS_DIR) -> str | None:
    """The stage-3 model the committed pipeline result was measured on.

    The cache key covers the model id, so replaying on a different model is a
    total miss. The committed run used whichever model had free-tier quota
    left that day, which is not the module default - so `python -m
    project_b.pipeline` with no flags used to replay with ZERO LLM calls and
    still print a pipeline result, quietly reporting a two-stage pipeline as
    the three-stage one.

    Reading the model back out of the artifact makes the committed result
    reproducible by the command the write-up actually gives. A run that made
    no calls is not a record of which model worked, so it is not inherited.
    """
    path = out_dir / "pipeline.json"
    if not path.exists():
        return None
    try:
        previous = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    if not (previous.get("totals") or {}).get("llm_calls"):
        return None
    return (previous.get("configuration") or {}).get("llm_model")


def _measure_arm(
    *,
    reference: Reference,
    contract: dict,
    models: stats_family.StatsModels,
    batch_set: list,
    llm_types: tuple[str, ...],
    batches: int,
    rate: float,
    seed: int,
    batch_size: int,
    live_llm: bool,
    llm_model: str | None,
    started: datetime,
) -> dict:
    """Measure the pipeline end to end with one stage-3 routing.

    Factored out so the shipped routing and the arm it was chosen over are
    measured on identical batches, identical fits and identical labels in the
    same process. A routing decision justified against a differently-seeded
    run is not justified at all.
    """
    pipeline = HybridPipeline(
        reference, contract, models, live_llm=live_llm, llm_model=llm_model,
        llm_types=llm_types,
    )

    per_type = {
        letter: {"injected": 0, "caught": 0, "false_positives": 0}
        for letter in MIXED_TYPES
    }
    llm_contribution: dict[str, dict] = {}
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
        for letter, contribution in result.llm_contribution.items():
            running = llm_contribution.setdefault(
                letter, {"batches": 0, "role": contribution["role"]})
            running["batches"] += 1
            rejected_rows = contribution.pop("rejected_row_indices", None)
            if rejected_rows is not None:
                # What each rejection cost, against the labels. Three buckets,
                # because they mean three different things:
                #   * injected_for_this_type - a real detection the model
                #     threw away. This is the only bucket that lowers the
                #     catch rate.
                #   * injected_for_another_type - the row is genuinely broken,
                #     just not in this way. Clearing it is arguably right and
                #     the scoring counts it as neither caught nor false.
                #   * nothing_injected - a true false alarm the model cleared,
                #     which is what adjudication is *for*.
                this_type = {
                    int(i) for i in truth[
                        (truth["problem_type"] == letter)
                        & (truth["scope"] == "row")
                    ]["row_index"]
                }
                cost = running.setdefault("rejections_by_what_the_row_was", {
                    "injected_for_this_type": 0,
                    "injected_for_another_type": 0,
                    "nothing_injected": 0,
                })
                for row in rejected_rows:
                    if row in this_type:
                        cost["injected_for_this_type"] += 1
                    elif row in all_injected_rows:
                        cost["injected_for_another_type"] += 1
                    else:
                        cost["nothing_injected"] += 1
            for field_name, value in contribution.items():
                if field_name == "role":
                    continue
                running[field_name] = running.get(field_name, 0) + value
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
            "stage_3_llm_flagged_or_sampled": list(llm_types),
            "stage_3_adjudicated": [
                letter for letter in llm_types if letter in ADJUDICATED_TYPES
            ],
            "stage_3_second_opinion_only": [
                letter for letter in llm_types if letter not in ADJUDICATED_TYPES
            ],
        },
        "llm_contribution": {
            "what_this_answers": (
                "Did stage 3 change the outcome, per problem type? An "
                "adjudicated type can clear a cheap stage's alert; a "
                "second-opinion type can only add. Because stage 3 sees only "
                "rows a cheap stage already flagged, rows_new_to_the_model is "
                "the ceiling on what the LLM can add to the catch rate - and "
                "for a second-opinion type it is structurally 0."
            ),
            "per_type": llm_contribution,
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
    return report


def _arm_summary(report: dict) -> dict:
    """The few numbers on which the two routings are compared."""
    e2e = report["end_to_end"]
    return {
        "stage_3_types": report["routing"]["stage_3_llm_flagged_or_sampled"],
        "catch_rate_per_type": {
            letter: counts["catch_rate"]
            for letter, counts in report["per_type"].items()
        },
        "false_positives_per_type": {
            letter: counts["false_positives"]
            for letter, counts in report["per_type"].items()
        },
        "alerts": e2e["alerts"],
        "alerts_per_1000_rows": e2e["alerts_per_1000_rows"],
        "llm_calls_per_million_rows": e2e["llm_calls_per_million_rows"],
        "llm_rows_reviewed_share": e2e["llm_rows_reviewed_share"],
        "estimated_paid_llm_cost_per_million_rows_usd":
            e2e["estimated_paid_llm_cost_per_million_rows_usd"],
        "llm_contribution": report["llm_contribution"]["per_type"],
    }


def _measured(path: Path, pick) -> float | None:
    """Read one measured figure out of a committed artifact, or None.

    Used so the (k) arithmetic below composes numbers this project actually
    measured rather than numbers typed into a default argument, which is how
    a derived figure quietly stops matching the table above it.
    """
    try:
        return pick(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError,
            StopIteration):
        return None


def measured_classifier_recall_for_k(results_dir: Path = RESULTS_DIR
                                    ) -> float | None:
    def pick(report):
        cells = report["cells"]
        base = min(c["injection_rate"] for c in cells)
        return next(
            c["metrics"]["recall"] for c in cells
            if c["problem_type"] == "k" and c["family"] == "stats_ml"
            and c["injection_rate"] == base
        )
    return _measured(results_dir / "benchmark.json", pick)


def measured_llm_recall_for_k(results_dir: Path = RESULTS_DIR) -> float | None:
    def pick(report):
        return next(
            c["metrics"]["recall"] for c in report["cells"]
            if c["problem_type"] == "k"
        )
    return _measured(results_dir / "benchmark_llm.json", pick)


def k_sampling_arithmetic(
    batch_size: int = 10_000,
    rate: float = 0.02,
    classifier_recall: float | None = None,
    classifier_rows_flagged: int | None = None,
    llm_recall_on_reviewed: float | None = None,
    target_catch_rate_gain: float = 0.10,
    results_dir: Path = RESULTS_DIR,
) -> dict:
    """Could a SAMPLE of unflagged rows let the LLM add recall on (k)?

    Stage 3 only sees rows a cheap stage flagged, so on (k) it cannot reach a
    row the classifier missed - measured as rows_new_to_the_model = 0. The
    obvious repair is to show the model some unflagged rows too. This says what
    that would cost, from measured inputs only (the classifier's recall and
    flag count from benchmark.json, the LLM's recall on reviewed rows from
    benchmark_llm.json).

    The answer is the argument: the classifier's misses are a fraction of a
    percent of the unflagged rows, so a sample big enough to matter is most of
    the batch, at which point "an LLM on sampled rows" has become "an LLM on
    every row" with extra steps.
    """
    # Fall back to the committed measurements, then to figures that are
    # labelled as such, so this never silently invents an input.
    sources = {}
    if classifier_recall is None:
        classifier_recall = measured_classifier_recall_for_k(results_dir)
        sources["classifier_recall"] = "results/benchmark.json"
    if llm_recall_on_reviewed is None:
        llm_recall_on_reviewed = measured_llm_recall_for_k(results_dir)
        sources["llm_recall_on_reviewed"] = "results/benchmark_llm.json"
    if classifier_recall is None or llm_recall_on_reviewed is None:
        return {
            "not_computed": (
                "needs the measured (k) recall from benchmark.json and "
                "benchmark_llm.json; run both before this arithmetic means "
                "anything"
            )
        }

    injected = batch_size * rate
    missed = injected * (1 - classifier_recall)
    if classifier_rows_flagged is None:
        # The classifier's own flag count on a batch this size, from its
        # measured recall and precision rather than a remembered number.
        classifier_rows_flagged = int(round(injected * classifier_recall))
        sources["classifier_rows_flagged"] = (
            "derived: injected x measured classifier recall"
        )
    unflagged = batch_size - classifier_rows_flagged
    needle = missed / unflagged if unflagged else 0.0
    must_find = target_catch_rate_gain * injected
    must_be_shown = must_find / llm_recall_on_reviewed
    sample_needed = must_be_shown / needle if needle else float("inf")
    return {
        "inputs": {
            "batch_size": batch_size,
            "injection_rate": rate,
            "classifier_recall_measured": classifier_recall,
            "classifier_rows_flagged_measured": classifier_rows_flagged,
            "llm_recall_on_reviewed_rows_measured": llm_recall_on_reviewed,
            "target_catch_rate_gain": target_catch_rate_gain,
            "where_each_input_came_from": sources,
        },
        "injected_rows_per_batch": injected,
        "rows_the_classifier_misses": missed,
        "unflagged_rows": unflagged,
        "injected_share_of_unflagged_rows": needle,
        "rows_the_model_must_find": must_find,
        "rows_the_model_must_be_shown": must_be_shown,
        "unflagged_rows_that_must_be_sampled": sample_needed,
        "share_of_batch_the_model_would_review": min(sample_needed / batch_size, 1.0),
        "conclusion": (
            "Estimated, composed from measured inputs: adding "
            f"{target_catch_rate_gain:.2f} to (k)'s catch rate by sampling "
            f"unflagged rows means reviewing about "
            f"{min(sample_needed / batch_size, 1.0):.0%} of every batch. The "
            "LLM is therefore dropped from (k) in the shipped routing; the "
            "statistical classifier keeps the type at its measured 0.696."
        ),
    }


def measure(
    batches: int = 3,
    rate: float = 0.02,
    seed: int = injector.DEFAULT_SEED,
    batch_size: int = 10_000,
    live_llm: bool = False,
    clean_dir: Path = CLEAN_DIR,
    out_dir: Path = RESULTS_DIR,
    llm_model: str | None = None,
    compare_routings: bool = True,
) -> dict:
    """Measure the shipped pipeline, and the routing it was chosen over.

    Both arms run on the same batches, the same statistical fit and the same
    injected labels, in this one process, so the difference between them is the
    routing and nothing else.
    """
    started = datetime.now(timezone.utc)
    inherited_model = None
    if llm_model is None:
        inherited_model = model_from_committed_run(out_dir)
        if inherited_model:
            llm_model = inherited_model
            print(f"Stage-3 model read back from the committed "
                  f"results/pipeline.json: {inherited_model}")
    reference = Reference.load()
    contract = load_contract()
    print("Fitting the statistical stage on the clean reference split")
    reference_frame = clean_mod.load_split("reference", clean_dir=clean_dir, max_parts=2)
    models = stats_family.StatsModels.fit(reference_frame)
    del reference_frame
    batch_set = clean_batches(batches, batch_size=batch_size, clean_dir=clean_dir)

    common = dict(
        reference=reference, contract=contract, models=models,
        batch_set=batch_set, batches=batches, rate=rate, seed=seed,
        batch_size=batch_size, live_llm=live_llm, llm_model=llm_model,
        started=started,
    )

    print(f"\nShipped routing, stage 3 on {list(SHIPPED_LLM_TYPES)}")
    report = _measure_arm(llm_types=SHIPPED_LLM_TYPES, **common)

    if compare_routings:
        print(f"\nWider routing, stage 3 on {list(COMPARED_LLM_TYPES)}")
        wider = _measure_arm(llm_types=COMPARED_LLM_TYPES, **common)
        print("\nNo-LLM routing, stage 3 switched off entirely")
        no_llm = _measure_arm(llm_types=(), **common)
        report["routing_comparison"] = {
            "what_this_answers": (
                "What does stage 3 buy, per type? Three arms ran on the same "
                "batches, the same statistical fit and the same injected "
                "labels in one process, so the only difference between them is "
                "which types the LLM reviews. `no_llm` is the floor the other "
                "two have to beat: it is the pipeline with the model deleted."
            ),
            "how_to_read_it": (
                "Compare a type's catch rate and false positives across the "
                "three arms. (j) and (l) are reviewed in both LLM arms, so "
                "`no_llm` is what their cheap checks manage alone and the "
                "difference is what adjudication is worth. (k) is reviewed "
                "only in `wider`, so `shipped` vs `wider` isolates it."
            ),
            "no_llm": _arm_summary(no_llm),
            "shipped": _arm_summary(report),
            "wider": _arm_summary(wider),
            # Kept under the old key as well: the tests and the write-up refer
            # to the (j)+(k)+(l) arm as `compared`, and renaming a published
            # field silently is how a document stops matching its data.
            "compared": _arm_summary(wider),
            "k_sampling_arithmetic": k_sampling_arithmetic(
                batch_size=batch_size, rate=rate),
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
    ap.add_argument(
        "--no-compare-routings",
        action="store_true",
        help="measure only the shipped routing, not the one it was chosen over",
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
        compare_routings=not a.no_compare_routings,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
