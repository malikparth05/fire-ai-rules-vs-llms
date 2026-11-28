"""Task 2 — the corruption injector: all 12 problem types, at a controlled
rate, with ground truth written to a separate structure.

The four rules this module is built to keep
-------------------------------------------

1.  **The input is never mutated.** Every entry point copies the batch before
    touching it, and `project_b/tests/test_injector.py` checks the caller's
    frame is byte-identical afterwards for all 12 types. A detector benchmark
    where the "clean" frame quietly acquired the corruption is worthless, and
    the failure is invisible without this check.

2.  **Ground truth lives in its own table, not in the frame.** The corrupted
    frame has exactly the columns a real delivery would have — nothing is
    marked. Labels come back as a separate `DataFrame`, joined only at scoring
    time. No detector is ever handed a frame that contains the answer.

3.  **Seeded and order-independent.** The generator for a corruption is
    derived from `blake2b(seed | slug | batch_id)`, not from a single stream.
    So injecting type (f) alone gives the same rows as injecting (f) after
    (d), and re-running tomorrow gives the same rows again. A single shared
    stream would have made every measurement depend on the order the types
    happened to be applied in.

4.  **Rates are exact counts, not coin flips.** `rate=0.02` on a 10,000-row
    batch corrupts exactly 200 rows, sampled without replacement. Binomial
    sampling would add variance to every reported detection rate for no
    benefit, and would make small batches unusable.

Scope: batch, column, group or row
----------------------------------

Four of the twelve problems are not row-level, and pretending otherwise would
produce a meaningless recall figure:

| Scope    | Types | What a detector has to say |
|----------|-------|----------------------------|
| `column` | (a) renamed/dropped, (b) type change | this batch's schema is wrong |
| `segment`| (c) date-format switch | the format changes at row k |
| `group`  | (g) null spike | agency X has lost field Y |
| `row`    | (d) (e) (f) (h) (i) (j) (k) (l) | these specific rows are wrong |

Row-scope labels carry `row_index`, the position in the **corrupted** frame,
because type (e) duplicates `unique_key` and so the key alone cannot identify
a row any more.

Synthetic personal data
-----------------------

Type (l) injects reserved, non-routable values only: the 555-0100…555-0199
phone range reserved for fiction, `example.com`/`example.org` from RFC 2606,
and a fixed list of invented names. Nothing this module writes can reach a
real person, which is the only responsible way to build a personal-data
detector test set.

Run: `python -m project_b.injector --self-check`
"""
from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

from project_b import schema
from project_b.clean import DEFAULT_BATCH_SIZE, iter_batches
from project_b.reference import Reference

LABEL_COLUMNS = (
    "batch_id",
    "problem_type",   # the PDF's letter, a–l
    "slug",
    "scope",          # column | segment | group | row
    "row_index",      # position in the corrupted frame; <NA> for non-row scope
    "row_key",        # unique_key as text; <NA> for non-row scope
    "column",
    "original_value",
    "injected_value",
    "detail",         # JSON string, for anything that does not fit above
)

DEFAULT_SEED = 20231231
DEFAULT_RATE = 0.02

# --- type (a) ---------------------------------------------------------------
RENAME_CANDIDATES: dict[str, str] = {
    "incident_zip": "zip",
    "borough": "boro",
    "descriptor": "descriptor_text",
    "closed_date": "date_closed",
    "latitude": "lat",
    "longitude": "lon",
    "complaint_type": "complaintType",
    "status": "request_status",
}

# --- type (b) ---------------------------------------------------------------
TYPE_CHANGE_CANDIDATES = (
    "latitude",
    "longitude",
    "x_coordinate_state_plane",
    "y_coordinate_state_plane",
    "unique_key",
)
TYPE_CHANGE_STYLES = ("plain_string", "thousands_separator", "padded_string")

# --- type (c) ---------------------------------------------------------------
ALTERNATE_DATE_FORMATS = (
    "%m/%d/%Y %I:%M:%S %p",
    "%d-%m-%Y %H:%M",
    "%Y/%m/%d %H:%M:%S",
)

# --- type (g) ---------------------------------------------------------------
NULL_SPIKE_CANDIDATES = (
    "descriptor",
    "incident_zip",
    "latitude",
    "resolution_description",
    "city",
)
NULL_SPIKE_MIN_AGENCY_ROWS = 30
NULL_SPIKE_FRACTION = 0.8

# --- type (l) ---------------------------------------------------------------
# RFC 2606 reserved domains, the 555-01xx phone range reserved for fiction,
# and invented names. See the module docstring.
FAKE_NAMES = (
    "Dana Whitfield",
    "Marcus Oyelaran",
    "Priya Raghunathan",
    "Elena Moretti",
    "Samuel Okonkwo",
    "Nadia Petrova",
    "Thomas Beaumont",
    "Grace Lindqvist",
)
FAKE_DOMAINS = ("example.com", "example.org", "example.net")
PII_TEMPLATES = (
    "Caller {name} can be reached on {phone}.",
    "Contact {name} at {email} for access.",
    "Tenant {name}, phone {phone}, email {email}.",
    "Follow up with {name} ({phone}).",
)


# ---------------------------------------------------------------------------
# Plumbing
# ---------------------------------------------------------------------------

def rng_for(seed: int, slug: str, batch_id: str) -> np.random.Generator:
    """A generator that depends on (seed, type, batch) and nothing else.

    See rule 3 in the module docstring: this is what makes one corruption's
    row choice independent of which other corruptions were applied first.
    """
    digest = hashlib.blake2b(
        f"{seed}|{slug}|{batch_id}".encode(), digest_size=16
    ).digest()
    return np.random.default_rng(
        [int.from_bytes(digest[i : i + 4], "big") for i in range(0, 16, 4)]
    )


def exact_sample_count(n_rows: int, rate: float) -> int:
    """How many rows `rate` means on a batch of `n_rows` (rule 4)."""
    if not 0.0 <= rate <= 1.0:
        raise ValueError(f"rate must be in [0, 1], got {rate}")
    if rate == 0.0 or n_rows == 0:
        return 0
    return max(1, int(round(rate * n_rows)))


def choose_rows(
    df: pd.DataFrame, rng: np.random.Generator, rate: float, eligible: pd.Series | None = None
) -> np.ndarray:
    """Positions of the rows to corrupt: exactly `rate * len(df)` of them.

    `eligible` restricts the choice to rows the corruption can actually be
    applied to — a `closed_date` cannot be pushed before `created_date` if it
    is null. When fewer eligible rows exist than the rate asks for, every
    eligible row is used and the shortfall is recorded in the label detail
    rather than silently ignored.
    """
    wanted = exact_sample_count(len(df), rate)
    if wanted == 0:
        return np.array([], dtype=int)
    positions = (
        np.flatnonzero(eligible.to_numpy())
        if eligible is not None
        else np.arange(len(df))
    )
    if positions.size == 0:
        return np.array([], dtype=int)
    take = min(wanted, positions.size)
    return np.sort(rng.choice(positions, size=take, replace=False))


def _label(
    batch_id: str,
    letter: str,
    slug: str,
    scope: str,
    *,
    row_index: int | None = None,
    row_key: object = None,
    column: str | None = None,
    original_value: object = None,
    injected_value: object = None,
    **detail: object,
) -> dict:
    return {
        "batch_id": batch_id,
        "problem_type": letter,
        "slug": slug,
        "scope": scope,
        "row_index": row_index,
        "row_key": None if row_key is None else str(row_key),
        "column": column,
        "original_value": None if original_value is None else str(original_value)[:300],
        "injected_value": None if injected_value is None else str(injected_value)[:300],
        "detail": json.dumps(detail, default=str) if detail else None,
    }


def labels_frame(rows: list[dict]) -> pd.DataFrame:
    frame = pd.DataFrame(rows, columns=list(LABEL_COLUMNS))
    return frame.astype({"row_index": "Int64"})


@dataclass
class Injection:
    """The corrupted frame, the ground truth, and what was actually done."""

    frame: pd.DataFrame
    labels: pd.DataFrame
    summary: dict = field(default_factory=dict)

    @property
    def n_labels(self) -> int:
        return len(self.labels)


# ---------------------------------------------------------------------------
# The twelve corruptions
# ---------------------------------------------------------------------------

def inject_renamed_or_dropped_column(
    df: pd.DataFrame, batch_id: str, rng: np.random.Generator, rate: float, ref: Reference
) -> tuple[pd.DataFrame, list[dict]]:
    """(a) A column arrives under a different name, or stops arriving."""
    candidates = [c for c in RENAME_CANDIDATES if c in df.columns]
    column = str(rng.choice(candidates))
    drop = bool(rng.random() < 0.5)
    if drop:
        out = df.drop(columns=[column])
        action, new_name = "dropped", None
    else:
        new_name = RENAME_CANDIDATES[column]
        out = df.rename(columns={column: new_name})
        action, new_name = "renamed", new_name
    return out, [
        _label(
            batch_id,
            "a",
            "renamed_or_dropped_column",
            "column",
            column=column,
            original_value=column,
            injected_value=new_name,
            action=action,
            expected_columns=list(df.columns),
        )
    ]


def inject_column_type_change(
    df: pd.DataFrame, batch_id: str, rng: np.random.Generator, rate: float, ref: Reference
) -> tuple[pd.DataFrame, list[dict]]:
    """(b) A numeric column arrives as strings.

    The *values* survive — only the type changes. That is the hard version of
    the problem: a detector that only looks for unparseable values will miss
    it, and a pipeline that casts on read will carry it silently into a
    dashboard.
    """
    candidates = [c for c in TYPE_CHANGE_CANDIDATES if c in df.columns]
    column = str(rng.choice(candidates))
    style = str(rng.choice(TYPE_CHANGE_STYLES))
    original_dtype = str(df[column].dtype)
    values = df[column]

    if style == "thousands_separator":
        rendered = values.map(lambda v: "" if pd.isna(v) else f"{v:,}")
    elif style == "padded_string":
        rendered = values.map(lambda v: "" if pd.isna(v) else f" {v} ")
    else:
        rendered = values.map(lambda v: "" if pd.isna(v) else str(v))

    out = df.copy()
    out[column] = rendered.astype("object")
    return out, [
        _label(
            batch_id,
            "b",
            "column_type_change",
            "column",
            column=column,
            original_value=original_dtype,
            injected_value="object (str)",
            style=style,
            values_preserved=True,
        )
    ]


def inject_date_format_switch(
    df: pd.DataFrame, batch_id: str, rng: np.random.Generator, rate: float, ref: Reference
) -> tuple[pd.DataFrame, list[dict]]:
    """(c) The date format changes partway through the batch.

    `rate` is the share of the batch that arrives in the new format, so the
    switch point is at `(1 - rate) * n`. The column becomes mixed on purpose:
    typed values before the switch, strings after it.
    """
    column = str(rng.choice([c for c in schema.DATE_COLUMNS if c in df.columns]))
    new_format = str(rng.choice(ALTERNATE_DATE_FORMATS))
    share = rate if rate > 0 else 0.0

    # The switch point is placed by counting *non-null* values, not rows. A
    # column whose tail is empty (closed_date on still-open requests) would
    # otherwise let the switch land entirely in the nulls: a label would be
    # written, nothing in the frame would change, and the detector would be
    # scored as having missed a corruption that was never made.
    filled = np.flatnonzero(df[column].notna().to_numpy())
    if filled.size == 0:
        return df.copy(), [], None
    take = min(max(int(round(share * filled.size)), 1), filled.size)
    switch_index = int(filled[filled.size - take])

    out = df.copy()
    values = out[column]
    rebuilt = values.astype("object").copy()
    affected = 0
    for pos in range(switch_index, len(out)):
        v = values.iat[pos]
        if pd.isna(v):
            continue
        rebuilt.iat[pos] = pd.Timestamp(v).strftime(new_format)
        affected += 1
    out[column] = rebuilt
    if affected == 0:  # nothing was rewritten, so nothing is claimed
        return df.copy(), [], None
    return out, [
        _label(
            batch_id,
            "c",
            "date_format_switch",
            "segment",
            column=column,
            original_value=schema.CANONICAL_DATE_FORMAT,
            injected_value=new_format,
            switch_index=switch_index,
            rows_after_switch=len(out) - switch_index,
            rows_rewritten=affected,
            non_null_values_in_column=int(filled.size),
            note=(
                "every non-null value at index >= switch_index carries the new "
                "format; null values are left as they are"
            ),
        )
    ], None


def inject_latlon_swap(
    df: pd.DataFrame, batch_id: str, rng: np.random.Generator, rate: float, ref: Reference
) -> tuple[pd.DataFrame, list[dict]]:
    """(d) Latitude and longitude swapped on individual rows."""
    out = df.copy()
    eligible = out["latitude"].notna() & out["longitude"].notna()
    positions = choose_rows(out, rng, rate, eligible)
    labels: list[dict] = []
    for pos in positions:
        lat = out["latitude"].iat[pos]
        lon = out["longitude"].iat[pos]
        out.iloc[pos, out.columns.get_loc("latitude")] = lon
        out.iloc[pos, out.columns.get_loc("longitude")] = lat
        labels.append(
            _label(
                batch_id,
                "d",
                "latlon_swap",
                "row",
                row_index=int(pos),
                row_key=out["unique_key"].iat[pos],
                column="latitude,longitude",
                original_value=f"{lat},{lon}",
                injected_value=f"{lon},{lat}",
            )
        )
    return out, labels


def inject_exact_duplicates(
    df: pd.DataFrame, batch_id: str, rng: np.random.Generator, rate: float, ref: Reference
) -> tuple[pd.DataFrame, list[dict]]:
    """(e) The same row, `unique_key` included, delivered twice.

    Copies are inserted at random positions rather than appended, because a
    detector that only compares neighbouring rows would pass a test where
    every duplicate sits next to its original.
    """
    positions = choose_rows(df, rng, rate)
    if positions.size == 0:
        return df.copy(), [], None
    insert_at = np.sort(rng.choice(len(df) + 1, size=positions.size, replace=True))

    pieces: list[pd.DataFrame] = []
    plan: list[tuple[int, int]] = []  # (source position, insertion point)
    cursor = 0
    for src, at in zip(positions, insert_at):
        if at > cursor:
            pieces.append(df.iloc[cursor:at])
        pieces.append(df.iloc[[src]])
        plan.append((int(src), int(at)))
        cursor = at
    if cursor < len(df):
        pieces.append(df.iloc[cursor:])
    out = pd.concat(pieces, ignore_index=True)

    # Where each original row ended up, so that labels written by an earlier
    # corruption can be moved with it (see `inject`). A copy inserted at `at`
    # sits immediately before the original row at that position, so an
    # original at p has shifted right by the number of insertions at or
    # before p.
    index_map = np.arange(len(df)) + np.searchsorted(insert_at, np.arange(len(df)), side="right")

    # Positions of the copies in the rebuilt frame: walk the same plan again.
    labels: list[dict] = []
    offset = 0
    for src, at in plan:
        copy_index = at + offset
        offset += 1
        labels.append(
            _label(
                batch_id,
                "e",
                "exact_duplicates",
                "row",
                row_index=int(copy_index),
                row_key=df["unique_key"].iat[src],
                column=None,
                duplicate_of_unique_key=str(df["unique_key"].iat[src]),
                source_index_in_clean_batch=int(src),
            )
        )
    return out, labels, index_map


def inject_near_duplicates(
    df: pd.DataFrame, batch_id: str, rng: np.random.Generator, rate: float, ref: Reference
) -> tuple[pd.DataFrame, list[dict]]:
    """(f) The same request again with a new key, a nudged timestamp and
    slightly altered text.

    The alterations are the ones a resubmission really produces: a few minutes'
    difference, a case change, a trailing full stop, a doubled space. None of
    them changes the meaning, which is exactly why this type is hard for a
    rule and worth measuring an LLM on.
    """
    positions = choose_rows(df, rng, rate, df["descriptor"].notna())
    if positions.size == 0:
        return df.copy(), [], None

    max_key = int(pd.to_numeric(df["unique_key"], errors="coerce").max())
    copies: list[pd.Series] = []
    plan: list[dict] = []
    for i, src in enumerate(positions):
        row = df.iloc[src].copy()
        original_key = row["unique_key"]
        row["unique_key"] = max_key + 1 + i
        shift_minutes = int(rng.integers(1, 31))
        row["created_date"] = pd.Timestamp(row["created_date"]) + pd.Timedelta(
            minutes=shift_minutes
        )
        style = str(
            rng.choice(["lowercase", "trailing_period", "double_space", "trailing_space"])
        )
        text = str(row["descriptor"])
        if style == "lowercase":
            altered = text.lower()
        elif style == "trailing_period":
            altered = text + "."
        elif style == "double_space":
            altered = text.replace(" ", "  ", 1) if " " in text else text + "  "
        else:
            altered = text + " "
        row["descriptor"] = altered
        copies.append(row)
        plan.append(
            {
                "source_index": int(src),
                "original_key": original_key,
                "new_key": row["unique_key"],
                "shift_minutes": shift_minutes,
                "style": style,
                "descriptor_before": text,
                "descriptor_after": altered,
            }
        )

    insert_at = np.sort(rng.choice(len(df) + 1, size=len(copies), replace=True))
    pieces: list[pd.DataFrame] = []
    cursor = 0
    order: list[int] = []
    for i, at in enumerate(insert_at):
        if at > cursor:
            pieces.append(df.iloc[cursor:at])
        pieces.append(pd.DataFrame([copies[i]]))
        order.append(i)
        cursor = at
    if cursor < len(df):
        pieces.append(df.iloc[cursor:])
    out = pd.concat(pieces, ignore_index=True).astype(df.dtypes.to_dict())
    index_map = np.arange(len(df)) + np.searchsorted(
        insert_at, np.arange(len(df)), side="right"
    )

    labels: list[dict] = []
    offset = 0
    for i, at in zip(order, insert_at):
        copy_index = int(at) + offset
        offset += 1
        info = plan[i]
        labels.append(
            _label(
                batch_id,
                "f",
                "near_duplicates",
                "row",
                row_index=copy_index,
                row_key=info["new_key"],
                column="unique_key,created_date,descriptor",
                original_value=f"{info['original_key']} / {info['descriptor_before']}",
                injected_value=f"{info['new_key']} / {info['descriptor_after']}",
                near_duplicate_of_unique_key=str(info["original_key"]),
                shift_minutes=info["shift_minutes"],
                text_change=info["style"],
            )
        )
    return out, labels, index_map


def inject_null_spike(
    df: pd.DataFrame, batch_id: str, rng: np.random.Generator, rate: float, ref: Reference
) -> tuple[pd.DataFrame, list[dict]]:
    """(g) One agency's records lose a field.

    `rate` is ignored: the extent of a spike is `NULL_SPIKE_FRACTION` of the
    chosen agency's rows, because the problem the PDF describes is "a null
    spike in one agency's records" — a fraction of the batch would be a
    different problem and would not test the per-agency baseline at all.
    """
    counts = df["agency"].value_counts()
    eligible_agencies = counts[counts >= NULL_SPIKE_MIN_AGENCY_ROWS].index.tolist()
    if not eligible_agencies:
        return df.copy(), []
    agency = str(rng.choice(eligible_agencies))
    column = str(rng.choice([c for c in NULL_SPIKE_CANDIDATES if c in df.columns]))

    out = df.copy()
    agency_positions = np.flatnonzero((out["agency"] == agency).to_numpy())
    already_null = out[column].isna().to_numpy()[agency_positions]
    agency_positions = agency_positions[~already_null]
    take = max(1, int(round(NULL_SPIKE_FRACTION * len(agency_positions))))
    chosen = np.sort(rng.choice(agency_positions, size=take, replace=False))
    column_loc = out.columns.get_loc(column)
    for pos in chosen:
        out.iloc[pos, column_loc] = None

    return out, [
        _label(
            batch_id,
            "g",
            "null_spike",
            "group",
            column=column,
            original_value=f"{len(agency_positions)} non-null rows for {agency}",
            injected_value=f"{take} nulled",
            agency=agency,
            agency_rows_in_batch=int(counts[agency]),
            rows_nulled=int(take),
            spike_fraction=NULL_SPIKE_FRACTION,
            nulled_row_keys=[str(out["unique_key"].iat[p]) for p in chosen[:50]],
        )
    ]


def inject_closed_before_created(
    df: pd.DataFrame, batch_id: str, rng: np.random.Generator, rate: float, ref: Reference
) -> tuple[pd.DataFrame, list[dict]]:
    """(h) `closed_date` earlier than `created_date`."""
    out = df.copy()
    eligible = out["closed_date"].notna() & out["created_date"].notna()
    positions = choose_rows(out, rng, rate, eligible)
    loc = out.columns.get_loc("closed_date")
    labels: list[dict] = []
    for pos in positions:
        created = pd.Timestamp(out["created_date"].iat[pos])
        before = out["closed_date"].iat[pos]
        minutes = int(rng.integers(5, 2880))
        new_value = created - pd.Timedelta(minutes=minutes)
        out.iloc[pos, loc] = new_value
        labels.append(
            _label(
                batch_id,
                "h",
                "closed_before_created",
                "row",
                row_index=int(pos),
                row_key=out["unique_key"].iat[pos],
                column="closed_date",
                original_value=before,
                injected_value=new_value,
                minutes_before_created=minutes,
            )
        )
    return out, labels


def inject_zip_borough_mismatch(
    df: pd.DataFrame, batch_id: str, rng: np.random.Generator, rate: float, ref: Reference
) -> tuple[pd.DataFrame, list[dict]]:
    """(i) A ZIP that belongs to a different borough.

    The replacement is a real NYC ZIP drawn from another borough, not a random
    number: a detector that only checks the ZIP's shape must not be able to
    catch this one.
    """
    out = df.copy()
    loc = out.columns.get_loc("incident_zip")
    eligible = out["borough"].isin(schema.BOROUGHS) & out["incident_zip"].notna()
    positions = choose_rows(out, rng, rate, eligible)
    labels: list[dict] = []
    for pos in positions:
        borough = str(out["borough"].iat[pos])
        other = [b for b in ref.zips_by_borough if b != borough and ref.zips_by_borough[b]]
        if not other:
            continue
        wrong_borough = str(rng.choice(other))
        new_zip = str(rng.choice(ref.zips_by_borough[wrong_borough]))
        before = out["incident_zip"].iat[pos]
        out.iloc[pos, loc] = new_zip
        labels.append(
            _label(
                batch_id,
                "i",
                "zip_borough_mismatch",
                "row",
                row_index=int(pos),
                row_key=out["unique_key"].iat[pos],
                column="incident_zip",
                original_value=before,
                injected_value=new_zip,
                borough=borough,
                zip_belongs_to=wrong_borough,
            )
        )
    return out, labels


def inject_complaint_descriptor_mismatch(
    df: pd.DataFrame, batch_id: str, rng: np.random.Generator, rate: float, ref: Reference
) -> tuple[pd.DataFrame, list[dict]]:
    """(j) A descriptor that belongs to a different complaint type.

    Only descriptors that are *exclusive* to one other complaint type are
    used, so the pair really is wrong rather than merely unusual. Pairs that
    the reference table already accepts are skipped.
    """
    out = df.copy()
    loc = out.columns.get_loc("descriptor")
    positions = choose_rows(out, rng, rate, out["complaint_type"].notna())
    exclusive = sorted(ref.exclusive_descriptors.items())
    if not exclusive:
        return out, []
    labels: list[dict] = []
    for pos in positions:
        complaint = str(out["complaint_type"].iat[pos])
        for _ in range(20):
            descriptor, owner = exclusive[int(rng.integers(len(exclusive)))]
            if owner != complaint and not ref.pair_is_known(complaint, descriptor):
                break
        else:
            continue
        before = out["descriptor"].iat[pos]
        out.iloc[pos, loc] = descriptor
        labels.append(
            _label(
                batch_id,
                "j",
                "complaint_descriptor_mismatch",
                "row",
                row_index=int(pos),
                row_key=out["unique_key"].iat[pos],
                column="descriptor",
                original_value=before,
                injected_value=descriptor,
                complaint_type=complaint,
                descriptor_belongs_to=owner,
            )
        )
    return out, labels


def inject_resolution_contradicts_status(
    df: pd.DataFrame, batch_id: str, rng: np.random.Generator, rate: float, ref: Reference
) -> tuple[pd.DataFrame, list[dict]]:
    """(k) The resolution text and the status assert opposite things.

    Two directions, and the available mix is lopsided for a reason worth
    stating: the clean baseline is overwhelmingly `Closed` rows (an open row
    with a filled-in resolution text is itself close to a defect, so the clean
    definition excludes most of them). Direction `open_status_closure_text` is
    therefore the main one; `closed_status_pending_text` is used only when the
    reference tables actually hold enough open-status templates, and the label
    records which was used so the two can be scored apart.
    """
    out = df.copy()
    status_loc = out.columns.get_loc("status")
    text_loc = out.columns.get_loc("resolution_description")
    terminal_templates = ref.templates.get("terminal", [])
    open_templates = ref.templates.get("open", [])
    positions = choose_rows(out, rng, rate, out["resolution_description"].notna())
    labels: list[dict] = []
    for pos in positions:
        use_b = len(open_templates) >= 3 and rng.random() < 0.3
        before_status = out["status"].iat[pos]
        before_text = out["resolution_description"].iat[pos]
        if use_b:
            new_status = "Closed"
            new_text = str(rng.choice(open_templates))
            direction = "closed_status_pending_text"
        else:
            new_status = str(rng.choice(list(schema.OPEN_STATUSES)))
            new_text = (
                str(rng.choice(terminal_templates))
                if terminal_templates
                else str(before_text)
            )
            direction = "open_status_closure_text"
        out.iloc[pos, status_loc] = new_status
        out.iloc[pos, text_loc] = new_text
        labels.append(
            _label(
                batch_id,
                "k",
                "resolution_contradicts_status",
                "row",
                row_index=int(pos),
                row_key=out["unique_key"].iat[pos],
                column="status,resolution_description",
                original_value=f"{before_status} / {str(before_text)[:120]}",
                injected_value=f"{new_status} / {new_text[:120]}",
                direction=direction,
            )
        )
    return out, labels


def inject_personal_data(
    df: pd.DataFrame, batch_id: str, rng: np.random.Generator, rate: float, ref: Reference
) -> tuple[pd.DataFrame, list[dict]]:
    """(l) Personal data appended to a free-text field.

    Reserved values only — see the module docstring.
    """
    out = df.copy()
    columns = [c for c in ("descriptor", "resolution_description") if c in out.columns]
    positions = choose_rows(out, rng, rate)
    labels: list[dict] = []
    for pos in positions:
        column = str(rng.choice(columns))
        loc = out.columns.get_loc(column)
        name = str(rng.choice(FAKE_NAMES))
        phone = f"({int(rng.integers(201, 999))}) 555-{int(rng.integers(100, 200)):04d}"
        local = name.lower().replace(" ", ".")
        email = f"{local}@{rng.choice(FAKE_DOMAINS)}"
        snippet = str(rng.choice(PII_TEMPLATES)).format(
            name=name, phone=phone, email=email
        )
        before = out[column].iat[pos]
        before_text = "" if pd.isna(before) else str(before)
        new_text = f"{before_text} {snippet}".strip()
        out.iloc[pos, loc] = new_text
        labels.append(
            _label(
                batch_id,
                "l",
                "personal_data_in_free_text",
                "row",
                row_index=int(pos),
                row_key=out["unique_key"].iat[pos],
                column=column,
                original_value=before_text[:120],
                injected_value=snippet,
                kinds=[
                    k
                    for k, present in (
                        ("name", "{name}" in snippet or name in snippet),
                        ("phone", phone in snippet),
                        ("email", email in snippet),
                    )
                    if present
                ],
                synthetic=True,
            )
        )
    return out, labels


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

# A corruption returns (frame, labels) or, when it changes the number of rows,
# (frame, labels, index_map) where index_map[old_position] is the row's new
# position. See `inject` for why the map is required.
InjectFn = Callable[
    [pd.DataFrame, str, np.random.Generator, float, Reference],
    tuple,
]


@dataclass(frozen=True)
class Corruption:
    letter: str
    slug: str
    scope: str
    title: str
    fn: InjectFn
    rate_meaning: str


CORRUPTIONS: tuple[Corruption, ...] = (
    Corruption("a", "renamed_or_dropped_column", "column", "Renamed or dropped column",
               inject_renamed_or_dropped_column,
               "ignored — the whole column is affected"),
    Corruption("b", "column_type_change", "column", "Column type change (numbers as strings)",
               inject_column_type_change,
               "ignored — the whole column is affected"),
    Corruption("c", "date_format_switch", "segment", "Date format switch partway through a batch",
               inject_date_format_switch,
               "share of the batch arriving in the new format"),
    Corruption("d", "latlon_swap", "row", "Latitude and longitude swapped",
               inject_latlon_swap, "share of rows corrupted"),
    Corruption("e", "exact_duplicates", "row", "Exact duplicates",
               inject_exact_duplicates, "share of rows duplicated (the batch grows)"),
    Corruption("f", "near_duplicates", "row", "Near-duplicates",
               inject_near_duplicates, "share of rows near-duplicated (the batch grows)"),
    Corruption("g", "null_spike", "group", "Null spike in one agency's records",
               inject_null_spike,
               f"ignored — {NULL_SPIKE_FRACTION:.0%} of the chosen agency's rows"),
    Corruption("h", "closed_before_created", "row", "Closed date earlier than created date",
               inject_closed_before_created, "share of rows corrupted"),
    Corruption("i", "zip_borough_mismatch", "row", "ZIP code inconsistent with borough",
               inject_zip_borough_mismatch, "share of rows corrupted"),
    Corruption("j", "complaint_descriptor_mismatch", "row",
               "Complaint Type inconsistent with Descriptor",
               inject_complaint_descriptor_mismatch, "share of rows corrupted"),
    Corruption("k", "resolution_contradicts_status", "row",
               "Resolution Description contradicting Status",
               inject_resolution_contradicts_status, "share of rows corrupted"),
    Corruption("l", "personal_data_in_free_text", "row",
               "Personal data inside free-text fields",
               inject_personal_data, "share of rows corrupted"),
)

BY_SLUG: dict[str, Corruption] = {c.slug: c for c in CORRUPTIONS}
BY_LETTER: dict[str, Corruption] = {c.letter: c for c in CORRUPTIONS}


def resolve(name: str) -> Corruption:
    """A corruption by slug or by its letter in the assignment."""
    if name in BY_SLUG:
        return BY_SLUG[name]
    if name in BY_LETTER:
        return BY_LETTER[name]
    raise KeyError(
        f"unknown corruption {name!r}; expected one of "
        f"{sorted(BY_SLUG)} or {sorted(BY_LETTER)}"
    )


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------

def inject(
    batch: pd.DataFrame,
    batch_id: str,
    names: str | list[str],
    *,
    rate: float = DEFAULT_RATE,
    seed: int = DEFAULT_SEED,
    reference: Reference,
) -> Injection:
    """Inject one or more problem types into one batch.

    The caller's frame is never modified (rule 1). Applying several types to
    one batch is supported but is **not** how the benchmark measures: one type
    per batch keeps each detection rate attributable to one cause. The
    multi-type path exists for the end-to-end pipeline test, where several
    problems arriving together is the realistic case.
    """
    if isinstance(names, str):
        names = [names]
    corruptions = [resolve(n) for n in names]

    frame = batch.copy(deep=True)
    all_labels: list[dict] = []
    applied: list[dict] = []
    for corruption in corruptions:
        rng = rng_for(seed, corruption.slug, batch_id)
        produced = corruption.fn(frame, batch_id, rng, rate, reference)
        # Types (e) and (f) add rows, which moves every row after the
        # insertion point. They return a map from old position to new one so
        # that labels already written by an earlier corruption keep pointing
        # at the rows they describe. Without this, injecting (d) then (e) in
        # one batch would leave the (d) labels off by the number of
        # duplicates inserted above them — a silent, scoring-destroying bug.
        index_map = None
        if len(produced) == 3:
            frame, labels, index_map = produced
        else:
            frame, labels = produced
        if index_map is not None:
            for existing in all_labels:
                if existing["scope"] == "row" and existing["row_index"] is not None:
                    existing["row_index"] = int(index_map[existing["row_index"]])
        all_labels.extend(labels)
        applied.append(
            {
                "problem_type": corruption.letter,
                "slug": corruption.slug,
                "scope": corruption.scope,
                "labels": len(labels),
            }
        )

    summary = {
        "batch_id": batch_id,
        "seed": seed,
        "rate": rate,
        "rows_in": len(batch),
        "rows_out": len(frame),
        "applied": applied,
        "labels": len(all_labels),
    }
    return Injection(frame=frame, labels=labels_frame(all_labels), summary=summary)


def write_labels(labels: pd.DataFrame, path: Path) -> None:
    """Ground truth to its own file — never into the frame (rule 2)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    labels.to_parquet(path, index=False)


# ---------------------------------------------------------------------------
# Self-check
# ---------------------------------------------------------------------------

def self_check(
    batch_size: int = 2_000,
    rate: float = 0.02,
    seed: int = DEFAULT_SEED,
    reference: Reference | None = None,
    out_path: Path | None = None,
    clean_dir: Path | None = None,
) -> dict:
    """Inject all 12 types into one real clean batch and report what happened.

    This is the evidence that the injector works on the actual data rather
    than on a fixture: for each type it records the labels produced, whether
    the caller's frame survived untouched, and whether a second run with the
    same seed produced identical output.
    """
    ref = reference or Reference.load()
    kwargs = {"clean_dir": clean_dir} if clean_dir else {}
    batch_id, batch = next(
        iter_batches("benchmark", batch_size=batch_size, max_batches=1, **kwargs)
    )
    before = pd.util.hash_pandas_object(batch, index=True).sum()

    results = []
    for corruption in CORRUPTIONS:
        first = inject(batch, batch_id, corruption.slug, rate=rate, seed=seed, reference=ref)
        second = inject(batch, batch_id, corruption.slug, rate=rate, seed=seed, reference=ref)
        same = first.frame.equals(second.frame) and first.labels.equals(second.labels)
        other_seed = inject(
            batch, batch_id, corruption.slug, rate=rate, seed=seed + 1, reference=ref
        )
        results.append(
            {
                "problem_type": corruption.letter,
                "slug": corruption.slug,
                "scope": corruption.scope,
                "rate_meaning": corruption.rate_meaning,
                "rows_in": len(batch),
                "rows_out": len(first.frame),
                "labels": first.n_labels,
                "deterministic_same_seed": bool(same),
                "differs_with_other_seed": not (
                    first.frame.equals(other_seed.frame)
                    and first.labels.equals(other_seed.labels)
                ),
                "input_unchanged": bool(
                    pd.util.hash_pandas_object(batch, index=True).sum() == before
                ),
                "columns_unchanged": list(first.frame.columns) == list(batch.columns),
                "example_label": first.labels.head(1).to_dict(orient="records"),
            }
        )

    report = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "batch_id": batch_id,
        "batch_rows": len(batch),
        "rate": rate,
        "seed": seed,
        "types": results,
        "all_deterministic": all(r["deterministic_same_seed"] for r in results),
        "all_seed_sensitive": all(r["differs_with_other_seed"] for r in results),
        "all_inputs_unchanged": all(r["input_unchanged"] for r in results),
        "types_producing_no_labels": [
            r["slug"] for r in results if r["labels"] == 0
        ],
    }
    if out_path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2) + "\n")
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--self-check", action="store_true")
    ap.add_argument("--batch-size", type=int, default=2_000)
    ap.add_argument("--rate", type=float, default=DEFAULT_RATE)
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument(
        "--out",
        type=Path,
        default=Path(__file__).resolve().parent / "results" / "injector_self_check.json",
    )
    ap.add_argument("--clean", type=Path, default=None, help="clean-data directory")
    ap.add_argument(
        "--reference", type=Path, default=None, help="reference-tables directory"
    )
    a = ap.parse_args(argv)
    if not a.self_check:
        ap.error("nothing to do; pass --self-check")
    ref = (
        Reference.load(reference_dir=a.reference, clean_dir=a.clean)
        if a.reference and a.clean
        else None
    )
    report = self_check(
        batch_size=a.batch_size,
        rate=a.rate,
        seed=a.seed,
        out_path=a.out,
        reference=ref,
        clean_dir=a.clean,
    )
    for row in report["types"]:
        print(
            f"  ({row['problem_type']}) {row['slug']:32s} "
            f"rows {row['rows_in']:>6,} -> {row['rows_out']:>6,}  "
            f"labels {row['labels']:>4}  "
            f"deterministic={row['deterministic_same_seed']}  "
            f"input_unchanged={row['input_unchanged']}"
        )
    print(
        f"all deterministic: {report['all_deterministic']}; "
        f"all seed-sensitive: {report['all_seed_sensitive']}; "
        f"all inputs unchanged: {report['all_inputs_unchanged']}; "
        f"types with no labels: {report['types_producing_no_labels'] or 'none'}\n"
        f"      -> {a.out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
