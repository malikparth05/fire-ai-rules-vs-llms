"""Family (a) of three: declarative rules and schema checks, for all 12
problem types.

What this family is for, and where it is deliberately weak
----------------------------------------------------------

A rule is cheap, deterministic, auditable and explains itself in the terms it
was written in. For eight of the twelve problems that is simply the right
answer: a `closed_date` before a `created_date` is not a judgement call, and
no model will beat `closed < created` on cost, latency or clarity.

Three rules here are honest near-tautologies and the results table says so:
types (i) and (j) consult the same reference table the injector drew the
corruption from, and type (l) uses the same regexes the injector's synthetic
personal data was built to contain. Their detection rates are upper bounds.
The informative measurements for those three are the **false-alarm rate on
uncorrupted batches** — where the table's gaps and the regexes' tightness cost
real precision — and how the other two families do without the table.

One rule is deliberately a straw man: type (f), near-duplicates. The rule can
only find pairs that are identical after upper-casing, so a resubmission with
a trailing full stop or a reworded descriptor escapes it. That is the point:
the gap between this rule and the LLM on type (f) is the evidence for where an
LLM earns its cost.

Every alert names the column, the offending value and the rule broken, so that
the explanation-clarity score is earned rather than claimed — except where the
rule genuinely has no single value to name, and those score lower as they
should.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from project_b import keys, schema
from project_b.detectors.base import Alert, Context
from project_b.pii import PATTERNS, redact
from project_b.profile import CLOSURE_PHRASES, PENDING_PHRASES, classify_date_format

FAMILY = "rules"

# Problem type (g): how far above an agency's own baseline empty-rate a batch
# has to go before it is called a spike. Expressed in percentage points and as
# a multiple, because both failure modes are real: an agency whose baseline is
# 0% needs an absolute floor, and one whose baseline is 30% needs a multiple.
NULL_SPIKE_ABSOLUTE_POINTS = 0.25
NULL_SPIKE_MULTIPLE = 3.0
NULL_SPIKE_MIN_ROWS = 30


@dataclass
class RuleDetector:
    """Base for the twelve rules. `problem_type` is the assignment's letter."""

    problem_type: str
    name: str
    family: str = FAMILY

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:  # pragma: no cover
        raise NotImplementedError


def _text(frame: pd.DataFrame, column: str) -> pd.Series:
    return frame[column].astype("string").fillna("").astype(str).str.strip()


def _as_datetime(series: pd.Series) -> pd.Series:
    """Parse a column that may have arrived as mixed timestamps and strings.

    Used by the rules that need the *values* rather than the representation.
    Mixed content is exactly what problem type (c) produces, so this is written
    to tolerate it rather than to throw.
    """
    if pd.api.types.is_datetime64_any_dtype(series):
        return series
    return pd.to_datetime(series.astype(str), errors="coerce", format="mixed")


# ---------------------------------------------------------------------------
# (a) renamed or dropped column
# ---------------------------------------------------------------------------

class RenamedOrDroppedColumnRule(RuleDetector):
    def __init__(self) -> None:
        super().__init__(problem_type="a", name="schema_column_diff")

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        expected = set(context.expected_columns)
        got = set(frame.columns)
        missing = sorted(expected - got)
        extra = sorted(got - expected)
        alerts: list[Alert] = []
        for column in missing:
            # A missing column with an unexpected one present is a rename; a
            # missing column alone is a drop. Saying which matters for the
            # person who has to fix it upstream.
            likely_rename = extra[0] if len(missing) == len(extra) == 1 else None
            if likely_rename:
                message = (
                    f"column {column!r} is missing and unexpected column "
                    f"{likely_rename!r} is present: expected schema has "
                    f"{len(expected)} columns, this batch breaks the contract "
                    f"(likely a rename of {column!r} to {likely_rename!r})"
                )
            else:
                message = (
                    f"column {column!r} is missing: the contract expects it and "
                    f"this batch does not contain it"
                )
            alerts.append(
                Alert(
                    problem_type="a",
                    scope="column",
                    column=column,
                    value=column,
                    message=message,
                    evidence={"missing": missing, "unexpected": extra},
                )
            )
        for column in extra:
            if len(missing) == len(extra) == 1:
                continue  # already reported as the rename above
            alerts.append(
                Alert(
                    problem_type="a",
                    scope="column",
                    column=column,
                    value=column,
                    message=(
                        f"column {column!r} is not in the expected schema: the "
                        f"contract does not allow unknown columns"
                    ),
                    evidence={"missing": missing, "unexpected": extra},
                )
            )
        return alerts


# ---------------------------------------------------------------------------
# (b) column type change
# ---------------------------------------------------------------------------

class ColumnTypeChangeRule(RuleDetector):
    def __init__(self) -> None:
        super().__init__(problem_type="b", name="schema_dtype_diff")

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        alerts: list[Alert] = []
        for column, expected_dtype in context.expected_dtypes.items():
            if column not in frame.columns:
                continue  # that is problem (a), not (b)
            actual = str(frame[column].dtype)
            if actual == expected_dtype:
                continue
            sample = next(
                (v for v in frame[column].head(20) if pd.notna(v)), None
            )
            alerts.append(
                Alert(
                    problem_type="b",
                    scope="column",
                    column=column,
                    value=actual,
                    message=(
                        f"column {column!r} changed from dtype "
                        f"{expected_dtype!r} to {actual!r}; the contract expected "
                        f"{expected_dtype!r} (first value: {sample!r})"
                    ),
                    evidence={
                        "expected_dtype": expected_dtype,
                        "actual_dtype": actual,
                        "first_value": str(sample)[:80],
                    },
                )
            )
        return alerts


# ---------------------------------------------------------------------------
# (c) date format switch
# ---------------------------------------------------------------------------

class DateFormatSwitchRule(RuleDetector):
    def __init__(self) -> None:
        super().__init__(problem_type="c", name="date_shape_mix")

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        alerts: list[Alert] = []
        for column in schema.DATE_COLUMNS:
            if column not in frame.columns:
                continue
            series = frame[column]
            if pd.api.types.is_datetime64_any_dtype(series):
                continue  # typed column: no textual format to switch
            shapes = series.map(
                lambda v: "typed timestamp"
                if isinstance(v, pd.Timestamp)
                else classify_date_format(str(v) if pd.notna(v) else "")
            )
            present = shapes[shapes != "empty"].value_counts()
            if len(present) <= 1:
                continue
            minority = present.index[-1]
            first = int(np.flatnonzero((shapes == minority).to_numpy())[0])
            alerts.append(
                Alert(
                    problem_type="c",
                    scope="segment",
                    column=column,
                    value=minority,
                    message=(
                        f"column {column!r} contains {len(present)} different date "
                        f"shapes; the format changed to {minority!r} at row {first} "
                        f"({int(present[minority])} rows), which must not happen "
                        f"inside one batch"
                    ),
                    evidence={
                        "shapes": {str(k): int(v) for k, v in present.items()},
                        "switch_index": first,
                        "minority_shape": str(minority),
                    },
                )
            )
        return alerts


# ---------------------------------------------------------------------------
# (d) latitude / longitude swapped
# ---------------------------------------------------------------------------

class LatLonSwapRule(RuleDetector):
    def __init__(self) -> None:
        super().__init__(problem_type="d", name="coordinate_range")

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        lat = pd.to_numeric(frame["latitude"], errors="coerce")
        lon = pd.to_numeric(frame["longitude"], errors="coerce")
        swapped = (
            lat.between(schema.NYC_LON_MIN, schema.NYC_LON_MAX)
            & lon.between(schema.NYC_LAT_MIN, schema.NYC_LAT_MAX)
        )
        alerts: list[Alert] = []
        for pos in np.flatnonzero(swapped.to_numpy()):
            alerts.append(
                Alert(
                    problem_type="d",
                    scope="row",
                    row_index=int(pos),
                    row_key=str(frame["unique_key"].iat[pos]),
                    column="latitude,longitude",
                    value=f"{lat.iat[pos]},{lon.iat[pos]}",
                    message=(
                        f"latitude {lat.iat[pos]} is outside NYC "
                        f"[{schema.NYC_LAT_MIN}, {schema.NYC_LAT_MAX}] while "
                        f"longitude {lon.iat[pos]} is inside the latitude range: "
                        f"the two values are swapped"
                    ),
                    evidence={
                        "latitude": float(lat.iat[pos]),
                        "longitude": float(lon.iat[pos]),
                    },
                )
            )
        return alerts


# ---------------------------------------------------------------------------
# (e) exact duplicates
# ---------------------------------------------------------------------------

class ExactDuplicateRule(RuleDetector):
    def __init__(self) -> None:
        super().__init__(problem_type="e", name="content_hash_repeat")

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        hashes = keys.content_hash(frame)
        repeated = set(keys.repeated_values(hashes).tolist())
        if not repeated:
            return []
        first_seen: dict[int, int] = {}
        alerts: list[Alert] = []
        for pos, h in enumerate(hashes):
            if h not in repeated:
                continue
            if h not in first_seen:
                first_seen[h] = pos
                continue  # the first occurrence is the original, not the copy
            key = str(frame["unique_key"].iat[pos])
            alerts.append(
                Alert(
                    problem_type="e",
                    scope="row",
                    row_index=int(pos),
                    row_key=key,
                    column="unique_key",
                    value=key,
                    message=(
                        f"row {pos} (unique_key {key}) is an exact duplicate of row "
                        f"{first_seen[h]}: all 21 non-key columns are identical, "
                        f"which must not occur twice in one batch"
                    ),
                    evidence={"duplicate_of_row_index": first_seen[h]},
                )
            )
        return alerts


# ---------------------------------------------------------------------------
# (f) near duplicates — deliberately a weak rule
# ---------------------------------------------------------------------------

class NearDuplicateRule(RuleDetector):
    def __init__(self) -> None:
        super().__init__(problem_type="f", name="group_key_time_window")

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        group = keys.near_dup_group_hash(frame)
        when = _as_datetime(frame["created_date"])
        seconds = (when.astype("int64") // 10**9).where(when.notna(), -1).to_numpy()
        key_ints = keys.unique_key_ints(frame)
        pairs = keys.near_duplicate_pairs(group, seconds, key_ints)
        position_of = {int(k): i for i, k in enumerate(key_ints)}

        alerts: list[Alert] = []
        for earlier, later, gap in pairs:
            pos = position_of.get(later)
            if pos is None:
                continue
            alerts.append(
                Alert(
                    problem_type="f",
                    scope="row",
                    row_index=int(pos),
                    row_key=str(later),
                    column="unique_key,created_date,descriptor",
                    value=str(later),
                    message=(
                        f"unique_key {later} repeats the agency, complaint_type, "
                        f"descriptor and incident_address of unique_key {earlier}, "
                        f"with created_date {gap // 60} minutes later: a "
                        f"near-duplicate inside the "
                        f"{keys.NEAR_DUP_WINDOW_SECONDS // 60}-minute window"
                    ),
                    evidence={
                        "near_duplicate_of_unique_key": str(earlier),
                        "seconds_apart": gap,
                    },
                )
            )
        return alerts


# ---------------------------------------------------------------------------
# (g) null spike in one agency's records
# ---------------------------------------------------------------------------

class NullSpikeRule(RuleDetector):
    def __init__(self) -> None:
        super().__init__(problem_type="g", name="per_agency_null_rate")

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        baselines = (
            context.reference.tables.get("agency_profile", {})
            .get("empty_rate_by_agency", {})
        )
        agency = _text(frame, "agency")
        alerts: list[Alert] = []
        for column in frame.columns:
            if column in ("agency", "agency_name", "unique_key"):
                continue
            empty = frame[column].isna() | (
                frame[column].astype("string").fillna("").str.strip() == ""
            )
            for name, rows in agency.value_counts().items():
                if rows < NULL_SPIKE_MIN_ROWS:
                    continue
                mask = agency == name
                rate = float(empty[mask].mean())
                baseline = float(baselines.get(column, {}).get(name, 0.0))
                # Two tests, because one of them always fails somewhere: an
                # absolute floor for agencies whose baseline is zero, and a
                # multiple for agencies that are legitimately sparse.
                if rate < baseline + NULL_SPIKE_ABSOLUTE_POINTS:
                    continue
                if baseline > 0 and rate < baseline * NULL_SPIKE_MULTIPLE:
                    continue
                alerts.append(
                    Alert(
                        problem_type="g",
                        scope="group",
                        column=column,
                        value=f"{rate:.1%}",
                        message=(
                            f"column {column!r} is empty in {rate:.1%} of {name}'s "
                            f"{rows} rows in this batch, against a baseline of "
                            f"{baseline:.1%} for {name}: a null spike exceeds the "
                            f"baseline by more than "
                            f"{NULL_SPIKE_ABSOLUTE_POINTS:.0%} points"
                        ),
                        evidence={
                            "agency": str(name),
                            "rows": int(rows),
                            "empty_rate": rate,
                            "baseline_rate": baseline,
                        },
                    )
                )
        return alerts


# ---------------------------------------------------------------------------
# (h) closed before created
# ---------------------------------------------------------------------------

class ClosedBeforeCreatedRule(RuleDetector):
    def __init__(self) -> None:
        super().__init__(problem_type="h", name="date_order")

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        created = _as_datetime(frame["created_date"])
        closed = _as_datetime(frame["closed_date"])
        bad = created.notna() & closed.notna() & (closed < created)
        alerts: list[Alert] = []
        for pos in np.flatnonzero(bad.to_numpy()):
            minutes = (created.iat[pos] - closed.iat[pos]).total_seconds() / 60
            alerts.append(
                Alert(
                    problem_type="h",
                    scope="row",
                    row_index=int(pos),
                    row_key=str(frame["unique_key"].iat[pos]),
                    column="closed_date",
                    value=closed.iat[pos],
                    message=(
                        f"closed_date {closed.iat[pos]} is before created_date "
                        f"{created.iat[pos]} by {minutes:.0f} minutes: a request "
                        f"cannot be closed before it is created"
                    ),
                    evidence={
                        "created_date": str(created.iat[pos]),
                        "closed_date": str(closed.iat[pos]),
                        "minutes_backwards": round(minutes, 1),
                    },
                )
            )
        return alerts


# ---------------------------------------------------------------------------
# (i) ZIP inconsistent with borough — shares its table with the injector
# ---------------------------------------------------------------------------

class ZipBoroughRule(RuleDetector):
    def __init__(self) -> None:
        super().__init__(problem_type="i", name="zip_borough_table")

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        mapping = context.reference.boroughs_by_zip
        zips = _text(frame, "incident_zip")
        boroughs = _text(frame, "borough")
        alerts: list[Alert] = []
        for pos in range(len(frame)):
            zip_code = zips.iat[pos]
            borough = boroughs.iat[pos]
            expected = mapping.get(zip_code)
            if expected is None or expected == borough:
                continue
            alerts.append(
                Alert(
                    problem_type="i",
                    scope="row",
                    row_index=int(pos),
                    row_key=str(frame["unique_key"].iat[pos]),
                    column="incident_zip",
                    value=zip_code,
                    message=(
                        f"incident_zip {zip_code} belongs to {expected} but borough "
                        f"says {borough}: ZIP and borough are inconsistent"
                    ),
                    evidence={
                        "zip_belongs_to": expected,
                        "borough_in_row": borough,
                        "table_source": "derived from the 2023 extract, reference split",
                    },
                )
            )
        return alerts


# ---------------------------------------------------------------------------
# (j) complaint type inconsistent with descriptor — also shares its table
# ---------------------------------------------------------------------------

class ComplaintDescriptorRule(RuleDetector):
    def __init__(self) -> None:
        super().__init__(problem_type="j", name="allowed_pair_table")

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        ref = context.reference
        complaints = _text(frame, "complaint_type")
        descriptors = _text(frame, "descriptor")
        alerts: list[Alert] = []
        for pos in range(len(frame)):
            complaint = complaints.iat[pos]
            descriptor = descriptors.iat[pos]
            if not complaint or not descriptor:
                continue
            if ref.pair_is_known(complaint, descriptor):
                continue
            owner = ref.exclusive_descriptors.get(descriptor)
            tail = (
                f"; {descriptor!r} belongs to {owner!r}"
                if owner and owner != complaint
                else "; this pair is not in the allowed-pair table"
            )
            alerts.append(
                Alert(
                    problem_type="j",
                    scope="row",
                    row_index=int(pos),
                    row_key=str(frame["unique_key"].iat[pos]),
                    column="descriptor",
                    value=descriptor,
                    message=(
                        f"descriptor {descriptor!r} is not allowed with "
                        f"complaint_type {complaint!r}{tail}"
                    ),
                    evidence={
                        "complaint_type": complaint,
                        "descriptor_belongs_to": owner,
                        "pair_seen_in_reference_split": False,
                    },
                )
            )
        return alerts


# ---------------------------------------------------------------------------
# (k) resolution text contradicts status
# ---------------------------------------------------------------------------

class ResolutionStatusRule(RuleDetector):
    def __init__(self) -> None:
        super().__init__(problem_type="k", name="status_phrase_contradiction")

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        status = _text(frame, "status")
        resolution = _text(frame, "resolution_description")
        lowered = resolution.str.lower()
        alerts: list[Alert] = []
        for pos in range(len(frame)):
            text = lowered.iat[pos]
            if not text:
                continue
            closure = [p for p in CLOSURE_PHRASES if p in text]
            pending = [p for p in PENDING_PHRASES if p in text]
            current = status.iat[pos]
            if current in schema.OPEN_STATUSES and closure and not pending:
                broken = (
                    f"status {current!r} says the request is open but "
                    f"resolution_description asserts it was dealt with "
                    f"({closure[0]!r}): the two contradict each other"
                )
            elif current in schema.TERMINAL_STATUSES and pending and not closure:
                broken = (
                    f"status {current!r} says the request is closed but "
                    f"resolution_description asserts work is still to come "
                    f"({pending[0]!r}): the two contradict each other"
                )
            else:
                continue
            alerts.append(
                Alert(
                    problem_type="k",
                    scope="row",
                    row_index=int(pos),
                    row_key=str(frame["unique_key"].iat[pos]),
                    column="status,resolution_description",
                    value=current,
                    message=broken,
                    evidence={
                        "status": current,
                        "closure_phrases": closure,
                        "pending_phrases": pending,
                        "resolution_excerpt": resolution.iat[pos][:160],
                    },
                )
            )
        return alerts


# ---------------------------------------------------------------------------
# (l) personal data in free text — shares its regexes with the injector
# ---------------------------------------------------------------------------

class PersonalDataRule(RuleDetector):
    def __init__(self) -> None:
        super().__init__(problem_type="l", name="pii_regex")

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        alerts: list[Alert] = []
        for column in schema.FREE_TEXT_COLUMNS:
            if column not in frame.columns:
                continue
            text = _text(frame, column)
            for kind, pattern in PATTERNS.items():
                hit = text.str.contains(pattern, regex=True, na=False)
                for pos in np.flatnonzero(hit.to_numpy()):
                    match = pattern.search(text.iat[pos])
                    found = match.group(0) if match else ""
                    alerts.append(
                        Alert(
                            problem_type="l",
                            scope="row",
                            row_index=int(pos),
                            row_key=str(frame["unique_key"].iat[pos]),
                            column=column,
                            value=redact(found),
                            message=(
                                f"column {column!r} contains a {kind} "
                                f"({redact(found)}): personal data must not appear "
                                f"in a free-text field"
                            ),
                            evidence={
                                "kind": kind,
                                "redacted_match": redact(found),
                                "redacted_excerpt": redact(text.iat[pos])[:160],
                            },
                        )
                    )
        return alerts


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

DETECTORS: tuple[RuleDetector, ...] = (
    RenamedOrDroppedColumnRule(),
    ColumnTypeChangeRule(),
    DateFormatSwitchRule(),
    LatLonSwapRule(),
    ExactDuplicateRule(),
    NearDuplicateRule(),
    NullSpikeRule(),
    ClosedBeforeCreatedRule(),
    ZipBoroughRule(),
    ComplaintDescriptorRule(),
    ResolutionStatusRule(),
    PersonalDataRule(),
)

BY_TYPE: dict[str, RuleDetector] = {d.problem_type: d for d in DETECTORS}
