"""Family (c) of three: LLM review, for all 12 problem types.

The budget is the design
------------------------

The Gemini free tier allows **20 requests per model per day** — measured from
the API's own 429 bodies, not read from documentation, which no longer
publishes the figure. A per-row LLM pass over 3.2 M rows is therefore not
merely expensive, it is impossible. Every choice below follows from that:

*   **One call reviews many rows.** A call carries a compact table of rows
    with an index per row, and the model returns only the rows it believes are
    wrong, with a reason for each. 50 rows per call is the default.
*   **The calls go where the cheaper families failed.** Measured first:
    rules and statistics already solve (d), (e) and (h) at recall 1.000 with
    zero false alarms, and are tautological on (i), (j) and (l). So the
    reasoning model's 20 calls go to the four types where something is
    genuinely unresolved — (f), (j), (k), (l) — and the remaining eight types
    get a single probe each on a different model's quota, enough to show
    whether an LLM is even the right shape of tool there.
*   **Samples are stratified and declared.** A 2% corruption rate means a
    50-row random sample would contain one corrupted row, and a recall figure
    from that would be noise. So a review sample is built deliberately:
    a fixed number of injected rows plus a fixed number of clean rows,
    shuffled, with the composition recorded. Every figure this family reports
    is **conditional on that sample** and is never presented as a full-batch
    rate.
*   **Replay is free and cannot be mistaken for a live run.** Calls go through
    `common/llm_client.py`, which raises `CacheMiss` rather than reaching the
    network when `live=False`. Cached latency is reported separately from live
    latency.

What the prompts may and may not say
------------------------------------

A prompt describes the *kind* of defect in general terms and never which rows
carry it, how many there are, or what the injector did. Ground truth stays in
the labels table and is joined only when scoring. The one deliberate piece of
domain guidance is in the type (l) prompt, which tells the model that an
agency's own hotline number is not personal data — because that is exactly the
distinction the regexes cannot make, and the whole point of asking a model.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from common import llm_client
from project_b import schema
from project_b.detectors.base import Alert, Context

FAMILY = "llm"
DEFAULT_ROWS_PER_CALL = 50

# The four types where rules and statistics measurably fall short or are
# tautological, and so where an LLM has something to prove.
DEEP_TYPES = ("f", "j", "k", "l")
# The rest get one probe call each, on a different model's daily quota.
PROBE_TYPES = ("a", "b", "c", "d", "e", "g", "h", "i")

SYSTEM_INSTRUCTION = (
    "You are a data-quality reviewer for a city's 311 service-request feed. "
    "You are given a numbered list of rows and asked about one specific kind "
    "of defect. Report only the rows that have that defect. Be conservative: "
    "an unusual but plausible row is not a defect. Answer only with the JSON "
    "the schema describes."
)

ROW_FINDINGS_SCHEMA = {
    "type": "object",
    "required": ["flagged"],
    "properties": {
        "flagged": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["row", "reason"],
                "properties": {
                    "row": {"type": "integer"},
                    "reason": {"type": "string"},
                    "duplicate_of": {"type": "integer"},
                },
            },
        }
    },
}

BATCH_FINDING_SCHEMA = {
    "type": "object",
    "required": ["problem_found", "reason"],
    "properties": {
        "problem_found": {"type": "boolean"},
        "reason": {"type": "string"},
        "column": {"type": "string"},
    },
}


# ---------------------------------------------------------------------------
# What each problem type asks, and which columns it needs
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Review:
    """The prompt recipe for one problem type."""

    problem_type: str
    name: str
    scope: str
    columns: tuple[str, ...]
    question: str
    schema: dict = field(default_factory=lambda: ROW_FINDINGS_SCHEMA)


REVIEWS: dict[str, Review] = {
    "f": Review(
        problem_type="f",
        name="llm_near_duplicate_review",
        scope="row",
        columns=(
            "created_date",
            "agency",
            "complaint_type",
            "descriptor",
            "incident_address",
            "borough",
        ),
        question=(
            "Some rows in this list are the same service request submitted more "
            "than once: the same complaint about the same place, filed again, "
            "sometimes with a slightly different timestamp or slightly reworded "
            "text. Two separate complaints about the same address are NOT "
            "duplicates if they describe different problems. List the rows that "
            "are a resubmission of an earlier row, and for each give "
            "`duplicate_of` as the row number it repeats."
        ),
    ),
    "j": Review(
        problem_type="j",
        name="llm_pair_review",
        scope="row",
        columns=("complaint_type", "descriptor", "agency", "location_type"),
        question=(
            "Each row has a `complaint_type` and a `descriptor` that is supposed "
            "to describe that complaint in more detail. List the rows where the "
            "descriptor does not belong to the complaint type at all — for "
            "example a drainage descriptor attached to a noise complaint. A "
            "descriptor that is merely unusual for the complaint type is not a "
            "defect."
        ),
    ),
    "k": Review(
        problem_type="k",
        name="llm_status_review",
        scope="row",
        columns=("status", "resolution_description", "closed_date"),
        question=(
            "Each row has a `status` and a `resolution_description` written by "
            "the agency. List the rows where the two contradict each other: a "
            "status saying the request is still open while the text says the "
            "work was done or the case was closed, or a status saying it is "
            "closed while the text says an inspection is still to come. Text "
            "that merely gives no outcome is not a contradiction."
        ),
    ),
    "l": Review(
        problem_type="l",
        name="llm_personal_data_review",
        scope="row",
        columns=("descriptor", "resolution_description", "incident_address"),
        question=(
            "List the rows whose free text contains personal data about a "
            "private individual: a person's name, their phone number, or their "
            "email address.\n\n"
            "Important: the city's own contact details are NOT personal data. "
            "Agency boilerplate telling the complainant to call 311, or quoting "
            "an agency switchboard or office number, is normal text and must not "
            "be flagged. A street address on its own is not personal data "
            "either, because every row has one."
        ),
    ),
    "a": Review(
        problem_type="a",
        name="llm_schema_probe",
        scope="column",
        columns=(),
        question=(
            "Below are the column names a 311 feed is contracted to deliver, and "
            "the column names that actually arrived. Say whether a column is "
            "missing or has been renamed, and which."
        ),
        schema=BATCH_FINDING_SCHEMA,
    ),
    "b": Review(
        problem_type="b",
        name="llm_dtype_probe",
        scope="column",
        columns=(),
        question=(
            "Below are columns from a 311 feed with their contracted type and a "
            "few values as they actually arrived. Say whether any column's "
            "values have arrived in the wrong type — for example numbers "
            "delivered as text."
        ),
        schema=BATCH_FINDING_SCHEMA,
    ),
    "c": Review(
        problem_type="c",
        name="llm_date_format_probe",
        scope="segment",
        columns=("created_date", "closed_date"),
        question=(
            "Below are date values from one batch, in the order they arrived, "
            "with their row numbers. Say whether the date format changes partway "
            "through the batch, and if so roughly where."
        ),
        schema=BATCH_FINDING_SCHEMA,
    ),
    "d": Review(
        problem_type="d",
        name="llm_coordinate_review",
        scope="row",
        columns=("latitude", "longitude", "borough", "incident_address"),
        question=(
            "Each row has a latitude and a longitude that should fall inside New "
            "York City. List the rows whose coordinates cannot be right — for "
            "example a latitude and longitude that have been swapped with each "
            "other."
        ),
    ),
    "e": Review(
        problem_type="e",
        name="llm_duplicate_review",
        scope="row",
        columns=(
            "unique_key",
            "created_date",
            "agency",
            "complaint_type",
            "descriptor",
            "incident_address",
        ),
        question=(
            "List the rows that are an exact repeat of an earlier row in this "
            "list — every field identical, including the key. Give "
            "`duplicate_of` as the row number repeated."
        ),
    ),
    "g": Review(
        problem_type="g",
        name="llm_null_spike_probe",
        scope="group",
        columns=(),
        question=(
            "Below is, for one batch of 311 rows, the share of rows with an "
            "empty value in each field, broken down by the agency that owns the "
            "row, next to that agency's usual share. Say whether one agency has "
            "lost a field in this batch."
        ),
        schema=BATCH_FINDING_SCHEMA,
    ),
    "h": Review(
        problem_type="h",
        name="llm_date_order_review",
        scope="row",
        columns=("created_date", "closed_date", "status"),
        question=(
            "Each row has the date a request was created and the date it was "
            "closed. List the rows where those dates cannot both be right."
        ),
    ),
    "i": Review(
        problem_type="i",
        name="llm_zip_borough_review",
        scope="row",
        columns=("incident_zip", "borough", "city", "incident_address"),
        question=(
            "Each row has a New York City ZIP code and the borough it is "
            "supposed to be in. List the rows where the ZIP code does not belong "
            "to the borough named."
        ),
    ),
}


# ---------------------------------------------------------------------------
# Prompt rendering
# ---------------------------------------------------------------------------

def render_rows(frame: pd.DataFrame, positions: list[int], columns: tuple[str, ...]) -> str:
    """The sampled rows as a compact numbered table.

    Row numbers in the prompt are **positions in the sample**, not positions in
    the frame, so the model is told nothing about where in the batch a row came
    from. The caller maps them back.
    """
    usable = [c for c in columns if c in frame.columns]
    lines = []
    for i, pos in enumerate(positions):
        parts = []
        for column in usable:
            value = frame[column].iat[pos]
            if pd.isna(value):
                rendered = "(empty)"
            elif isinstance(value, pd.Timestamp):
                rendered = value.strftime("%Y-%m-%d %H:%M:%S")
            else:
                rendered = str(value)
            if len(rendered) > 300:
                rendered = rendered[:300] + "…"
            parts.append(f"{column}={rendered}")
        lines.append(f"row {i}: " + " | ".join(parts))
    return "\n".join(lines)


def render_schema_probe(frame: pd.DataFrame, context: Context) -> str:
    return (
        "Contracted columns:\n"
        + ", ".join(context.expected_columns)
        + "\n\nColumns that arrived:\n"
        + ", ".join(str(c) for c in frame.columns)
    )


def render_dtype_probe(frame: pd.DataFrame, context: Context) -> str:
    lines = []
    for column, expected in context.expected_dtypes.items():
        if column not in frame.columns:
            continue
        values = [
            repr(v)[:40] for v in frame[column].head(4).tolist()
        ]
        lines.append(
            f"{column}: contracted type {expected}; arrived as "
            + ", ".join(values)
        )
    return "\n".join(lines)


def render_date_probe(frame: pd.DataFrame, columns: tuple[str, ...]) -> str:
    lines = []
    for column in columns:
        if column not in frame.columns:
            continue
        step = max(1, len(frame) // 25)
        sampled = [
            f"row {i}: {frame[column].iat[i]!r}"
            for i in range(0, len(frame), step)
        ]
        lines.append(f"--- {column} ---\n" + "\n".join(sampled))
    return "\n\n".join(lines)


def render_null_probe(frame: pd.DataFrame, context: Context) -> str:
    baselines = (
        context.reference.tables.get("agency_profile", {})
        .get("empty_rate_by_agency", {})
    )
    agency = frame["agency"].astype("string").fillna("")
    lines = []
    for name, rows in agency.value_counts().head(6).items():
        mask = (agency == name).to_numpy()
        parts = []
        for column in frame.columns:
            if column in ("agency", "agency_name", "unique_key"):
                continue
            empty = (
                frame[column].isna()
                | (frame[column].astype("string").fillna("").str.strip() == "")
            ).to_numpy()
            rate = empty[mask].mean()
            if rate <= 0.001:
                continue
            base = baselines.get(column, {}).get(str(name))
            usual = "unknown" if base is None else f"{base:.1%}"
            parts.append(f"{column} empty {rate:.1%} (usually {usual})")
        if parts:
            lines.append(f"{name} ({rows} rows): " + "; ".join(parts))
    return "\n".join(lines) or "no field is empty in more than 0.1% of any agency's rows"


def build_prompt(
    review: Review,
    frame: pd.DataFrame,
    context: Context,
    positions: list[int] | None,
) -> str:
    if review.problem_type == "a":
        body = render_schema_probe(frame, context)
    elif review.problem_type == "b":
        body = render_dtype_probe(frame, context)
    elif review.problem_type == "c":
        body = render_date_probe(frame, review.columns)
    elif review.problem_type == "g":
        body = render_null_probe(frame, context)
    else:
        body = render_rows(frame, positions or list(range(len(frame))), review.columns)
    return f"{review.question}\n\n{body}"


# ---------------------------------------------------------------------------
# The detector
# ---------------------------------------------------------------------------

@dataclass
class LLMDetector:
    """One problem type, reviewed by one model.

    `positions` is the sample the caller chose: this detector does not sample
    for itself, because the sampling scheme is part of the measurement and
    belongs in the benchmark where it can be recorded.
    """

    problem_type: str
    client: llm_client.GeminiClient
    rows_per_call: int = DEFAULT_ROWS_PER_CALL
    family: str = FAMILY
    name: str = ""
    last_usage: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.review = REVIEWS[self.problem_type]
        self.name = self.name or self.review.name

    def run(
        self,
        frame: pd.DataFrame,
        context: Context,
        positions: list[int] | None = None,
        case_id: str = "",
    ) -> list[Alert]:
        review = self.review
        prompt = build_prompt(review, frame, context, positions)
        response = self.client.generate_json(
            prompt=prompt,
            system_instruction=SYSTEM_INSTRUCTION,
            output_schema=review.schema,
            case_id=case_id or f"{context.batch_id}:{review.problem_type}",
        )
        self.last_usage = {
            "model": response.model,
            "input_tokens": response.usage.input_tokens,
            "output_tokens": response.usage.output_tokens,
            "latency_ms": response.latency_ms,
            # "live" on a fresh call, "replayed_live" when a cached entry
            # carries the clock reading taken when it was written. Carried
            # through so a throughput figure can say which it is.
            "latency_source": response.latency_source,
            "cache_status": response.cache_status,
            "estimated_paid_cost_usd": llm_client.estimated_paid_cost_usd(
                response.model,
                response.usage.input_tokens,
                response.usage.output_tokens,
            ),
        }
        parsed = response.parsed
        if review.scope in ("column", "segment", "group"):
            return self._batch_alerts(parsed, review, response)
        return self._row_alerts(parsed, review, frame, positions, response)

    # -- parsing ---------------------------------------------------------
    def _batch_alerts(self, parsed, review: Review, response) -> list[Alert]:
        if not isinstance(parsed, dict) or not parsed.get("problem_found"):
            return []
        reason = str(parsed.get("reason", ""))[:400]
        column = str(parsed.get("column") or "(batch)")
        return [
            Alert(
                problem_type=review.problem_type,
                scope=review.scope,
                column=column,
                value=column,
                message=f"column {column}: {reason}",
                evidence={
                    "model": response.model,
                    "cache_status": response.cache_status,
                    "raw_reason": reason,
                },
            )
        ]

    def _row_alerts(
        self, parsed, review: Review, frame, positions, response
    ) -> list[Alert]:
        if not isinstance(parsed, dict):
            return []
        sample = positions if positions is not None else list(range(len(frame)))
        alerts: list[Alert] = []
        seen: set[int] = set()
        for item in parsed.get("flagged", []):
            if not isinstance(item, dict):
                continue
            index = item.get("row")
            if not isinstance(index, int) or not 0 <= index < len(sample):
                # A row number outside the sample is a model error, recorded
                # rather than silently dropped: it counts against precision in
                # the same way a wrong row would.
                alerts.append(
                    Alert(
                        problem_type=review.problem_type,
                        scope="row",
                        row_index=-1,
                        column=",".join(review.columns[:2]),
                        message=(
                            f"model returned row number {index!r}, which is not "
                            f"in the sample of {len(sample)} rows"
                        ),
                        evidence={"model_error": "row out of range"},
                    )
                )
                continue
            position = sample[index]
            if position in seen:
                continue
            seen.add(position)
            reason = str(item.get("reason", ""))[:400]
            columns = ",".join(c for c in review.columns if c in frame.columns)
            alerts.append(
                Alert(
                    problem_type=review.problem_type,
                    scope="row",
                    row_index=int(position),
                    row_key=str(frame["unique_key"].iat[position]),
                    column=columns,
                    value=None,
                    message=f"{columns}: {reason}",
                    evidence={
                        "model": response.model,
                        "cache_status": response.cache_status,
                        "duplicate_of_sample_row": item.get("duplicate_of"),
                        "sample_row": index,
                    },
                )
            )
        return alerts


def build_detector(
    problem_type: str,
    *,
    live: bool = False,
    model: str | None = None,
    rows_per_call: int = DEFAULT_ROWS_PER_CALL,
) -> LLMDetector:
    config = llm_client.LLMConfig(
        model=model
        or (
            llm_client.DEFAULT_MODEL_REASONING
            if problem_type in DEEP_TYPES
            else llm_client.DEFAULT_MODEL_BULK
        )
    )
    client = llm_client.GeminiClient(config, live=live)
    return LLMDetector(
        problem_type=problem_type, client=client, rows_per_call=rows_per_call
    )
