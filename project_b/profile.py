"""Task 1 — profile the raw 2023 NYC 311 extract and document the quality
problems it already contains, with counts and examples.

How this is built, and why
--------------------------

*   **Streaming, two passes.** The extract is ~3.2 M rows of text across 22
    columns, on a machine with 8 GB of RAM. Pass 1 reads one weekly Parquet
    part at a time and keeps only aggregates (counters, crosstabs, and three
    fixed-width numpy arrays for the cross-part checks). Pass 2 re-reads the
    parts to pull *verified* examples for the findings that span parts —
    duplicates and near-duplicates — because a 64-bit hash collision is a
    cheap way to report a duplicate that is not one. Pass 2 confirms every
    duplicate example by comparing the actual field values.

*   **Every count carries its denominator**, and findings are separated into
    `defect` (the data is wrong), `known_unknown` (the data says it does not
    know — e.g. `borough = Unspecified`), and `shape` (true of the data, not a
    defect, but it constrains what a detector can assume — e.g. how much the
    per-agency null rate varies naturally).

*   **No external reference data.** ZIP-to-borough consistency is judged
    against a table derived from this same extract (see
    `project_b/reference.py`), because the assignment restricts sources to the
    ones it names. That makes the check circular for the *raw* profile — a ZIP
    whose rows disagree about the borough is reported as a disagreement, not
    as "the ZIP is wrong" — and the finding says so.

*   **Personal-data examples are redacted** by `project_b/pii.py` before they
    are written anywhere. Reporting the problem must not duplicate it.

Run: `python -m project_b.profile [--out project_b/results]`
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from project_b import keys, schema
from project_b.data.download import RAW_DIR, load_metadata, part_paths
from project_b.pii import PATTERNS, redact

MAX_EXAMPLES = 5
# How many duplicate groups pass 2 re-reads and confirms field by field.
# See _verify_cross_part_examples for why this is bounded.
VERIFY_SAMPLE_GROUPS = 2_000
NEAR_DUP_WINDOW_SECONDS = keys.NEAR_DUP_WINDOW_SECONDS
RESULTS_DIR = Path(__file__).resolve().parent / "results"

# Phrases that assert the request was dealt with. Used only to find rows whose
# resolution text contradicts a non-terminal status.
CLOSURE_PHRASES = (
    "was closed",
    "has been closed",
    "this complaint was",
    "the department of",
    "police department responded",
    "took action to fix",
    "inspection was performed",
    "violation was issued",
    "no further action",
    "the issue was resolved",
    "was corrected",
)
# Phrases that assert it is still outstanding.
PENDING_PHRASES = (
    "is still open",
    "will be inspected",
    "is scheduled",
    "has been assigned",
    "will respond",
    "under investigation",
    "in progress",
)


def classify_date_format(value: str) -> str:
    """Bucket a raw date string by its *shape*, without parsing it.

    Shape is what a date-format switch changes, so shape is what gets counted.
    """
    s = (value or "").strip()
    if s == "":
        return "empty"
    if re.fullmatch(schema.CANONICAL_DATE_REGEX, s):
        return "canonical ISO .mmm"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", s):
        return "ISO, no millis"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(\.\d+)?", s):
        return "ISO, space separator"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return "date only, ISO"
    if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}([ T]\d{1,2}:\d{2}(:\d{2})?( ?[AaPp]\.?[Mm]\.?)?)?", s):
        return "US slash M/D/Y"
    if re.fullmatch(r"\d{1,2}-\d{1,2}-\d{4}.*", s):
        return "D-M-Y dashes"
    if re.fullmatch(r"\d{10}", s):
        return "unix seconds"
    if re.fullmatch(r"\d{13}", s):
        return "unix millis"
    return "other"


@dataclass
class Finding:
    """One profiled quality problem, with its denominator and its evidence."""

    id: str
    title: str
    kind: str          # "defect" | "known_unknown" | "shape"
    scope: str         # "dataset" | "row" | "column" | "group"
    count: int
    denominator: int
    method: str
    examples: list[dict] = field(default_factory=list)
    note: str = ""
    detail: dict = field(default_factory=dict)
    count_unit: str = "rows"
    # What `count` counts. When it is not the same unit as `denominator`
    # (which is rows), count/denominator is not a rate and no percentage is
    # published for it. P09 counted candidate PAIRS over rows and printed
    # "9.3610%", which is a number with no meaning; P16 counted 14
    # agency-field pairs over 14 and printed "100%", which is vacuous.

    def to_dict(self) -> dict:
        comparable = self.count_unit == "rows"
        rate = (self.count / self.denominator) if (self.denominator and comparable) else None
        return {
            "id": self.id,
            "title": self.title,
            "kind": self.kind,
            "scope": self.scope,
            "count": self.count,
            "denominator": self.denominator,
            "rate": rate,
            "rate_pct": None if rate is None else round(100 * rate, 6),
            "method": self.method,
            "note": self.note,
            "examples": self.examples,
            "detail": self.detail,
        }


class RawProfiler:
    """Pass-1 accumulator. One instance sees every part exactly once."""

    def __init__(self) -> None:
        self.n_rows = 0
        self.n_parts = 0
        self.columns: list[str] = []
        self.empty_counts: Counter[str] = Counter()
        self.date_formats: dict[str, Counter[str]] = defaultdict(Counter)
        self.nonnumeric: dict[str, Counter[str]] = defaultdict(Counter)
        self.value_counts: dict[str, Counter[str]] = defaultdict(Counter)
        self.zip_borough: Counter[tuple[str, str]] = Counter()
        self.complaint_descriptor: Counter[tuple[str, str]] = Counter()
        self.status_closed: Counter[tuple[str, bool]] = Counter()
        self.agency_rows: Counter[str] = Counter()
        self.agency_empty: dict[str, Counter[str]] = defaultdict(Counter)
        self.pii_counts: dict[tuple[str, str], int] = Counter()
        self.pii_examples: list[dict] = []
        # (column, normalised hit text) -> rows. Used to separate a city
        # hotline printed in an agency template from a person's own number.
        self.pii_texts: Counter[tuple[str, str]] = Counter()
        self.pii_texts_truncated = False
        self.whitespace: Counter[str] = Counter()
        self.ws_examples: dict[str, list[dict]] = defaultdict(list)

        self.closed_before_created = 0
        self.closed_before_created_examples: list[dict] = []
        self.status_closed_disagreement_examples: list[dict] = []
        self.resolution_contradiction = 0
        self.resolution_contradiction_examples: list[dict] = []
        self.created_outside_2023 = 0
        self.created_outside_examples: list[dict] = []

        self.latlon = Counter()
        self.latlon_examples: dict[str, list[dict]] = defaultdict(list)
        self.lat_min = np.inf
        self.lat_max = -np.inf
        self.lon_min = np.inf
        self.lon_max = -np.inf

        self.zip_bad_shape = 0
        self.zip_bad_shape_examples: list[dict] = []

        # Cross-part arrays, one entry per row.
        self._key_hashes: list[np.ndarray] = []      # unique_key, as int
        self._content_hashes: list[np.ndarray] = []  # all columns but unique_key
        self._nd_group: list[np.ndarray] = []        # near-duplicate group hash
        self._nd_time: list[np.ndarray] = []         # created_date, epoch seconds
        self._nd_key: list[np.ndarray] = []          # unique_key, as int

    # -- helpers ----------------------------------------------------------
    @staticmethod
    def _txt(series: pd.Series) -> pd.Series:
        return series.fillna("").astype(str)

    @staticmethod
    def _add_example(bucket: list[dict], row: dict, limit: int = MAX_EXAMPLES) -> None:
        if len(bucket) < limit:
            bucket.append(row)

    # -- pass 1 -----------------------------------------------------------
    def update(self, df: pd.DataFrame) -> None:
        self.n_parts += 1
        self.n_rows += len(df)
        if not self.columns:
            self.columns = list(df.columns)

        text = {c: self._txt(df[c]).str.strip() for c in df.columns}
        uk = text["unique_key"]

        for c in df.columns:
            self.empty_counts[c] += int((text[c] == "").sum())

        # --- dates ---
        for c in schema.DATE_COLUMNS:
            self.date_formats[c].update(text[c].map(classify_date_format))

        created = pd.to_datetime(
            text["created_date"], format=schema.CANONICAL_DATE_FORMAT, errors="coerce"
        )
        closed = pd.to_datetime(
            text["closed_date"], format=schema.CANONICAL_DATE_FORMAT, errors="coerce"
        )

        out_of_year = created.notna() & (
            (created < pd.Timestamp("2023-01-01")) | (created >= pd.Timestamp("2024-01-01"))
        )
        self.created_outside_2023 += int(out_of_year.sum())
        for i in np.flatnonzero(out_of_year.to_numpy())[:MAX_EXAMPLES]:
            self._add_example(
                self.created_outside_examples,
                {"unique_key": uk.iat[i], "created_date": text["created_date"].iat[i]},
            )

        backwards = created.notna() & closed.notna() & (closed < created)
        self.closed_before_created += int(backwards.sum())
        for i in np.flatnonzero(backwards.to_numpy())[:MAX_EXAMPLES]:
            self._add_example(
                self.closed_before_created_examples,
                {
                    "unique_key": uk.iat[i],
                    "created_date": text["created_date"].iat[i],
                    "closed_date": text["closed_date"].iat[i],
                    "status": text["status"].iat[i],
                    "minutes_backwards": round(
                        (created.iat[i] - closed.iat[i]).total_seconds() / 60, 1
                    ),
                },
            )

        # --- status vs closed_date presence ---
        closed_present = text["closed_date"] != ""
        for st, cp in zip(text["status"], closed_present):
            self.status_closed[(st, bool(cp))] += 1
        # P05 was only ever a crosstab, so the finding carried a count with no
        # example and the write-up had to say so. Task 1 asks for counts AND
        # examples, so the same two conditions the crosstab sums are also used
        # to keep a few rows: a terminal status with no closed_date, or a
        # non-terminal status that has one.
        disagrees = (
            text["status"].isin(list(schema.TERMINAL_STATUSES)) & ~closed_present
        ) | (
            text["status"].isin(list(schema.OPEN_STATUSES)) & closed_present
        )
        for i in np.flatnonzero(disagrees.to_numpy())[:MAX_EXAMPLES]:
            self._add_example(
                self.status_closed_disagreement_examples,
                {
                    "unique_key": uk.iat[i],
                    "status": text["status"].iat[i],
                    "closed_date": text["closed_date"].iat[i] or "(empty)",
                    "reading": (
                        "terminal status with no closed_date"
                        if text["status"].iat[i] in schema.TERMINAL_STATUSES
                        else "open status that carries a closed_date"
                    ),
                },
            )

        # --- resolution text vs status ---
        res_lower = text["resolution_description"].str.lower()
        says_closed = res_lower.apply(lambda s: any(p in s for p in CLOSURE_PHRASES))
        says_pending = res_lower.apply(lambda s: any(p in s for p in PENDING_PHRASES))
        is_open = text["status"].isin(schema.OPEN_STATUSES)
        is_closed = text["status"].isin(schema.TERMINAL_STATUSES)
        contradiction = (is_open & says_closed & ~says_pending) | (
            is_closed & says_pending & ~says_closed
        )
        self.resolution_contradiction += int(contradiction.sum())
        for i in np.flatnonzero(contradiction.to_numpy())[:MAX_EXAMPLES]:
            self._add_example(
                self.resolution_contradiction_examples,
                {
                    "unique_key": uk.iat[i],
                    "status": text["status"].iat[i],
                    "resolution_description": text["resolution_description"].iat[i][:200],
                },
            )

        # --- numeric columns holding non-numbers ---
        for c in schema.NUMERIC_COLUMNS:
            nonempty = text[c] != ""
            parsed = pd.to_numeric(text[c].where(nonempty), errors="coerce")
            bad = nonempty & parsed.isna()
            if bad.any():
                self.nonnumeric[c].update(text[c][bad].head(50))

        # --- coordinates ---
        lat = pd.to_numeric(text["latitude"].replace("", np.nan), errors="coerce")
        lon = pd.to_numeric(text["longitude"].replace("", np.nan), errors="coerce")
        has_both = lat.notna() & lon.notna()
        self.latlon["rows"] += len(df)
        self.latlon["missing"] += int((~has_both).sum())
        if has_both.any():
            self.lat_min = min(self.lat_min, float(lat[has_both].min()))
            self.lat_max = max(self.lat_max, float(lat[has_both].max()))
            self.lon_min = min(self.lon_min, float(lon[has_both].min()))
            self.lon_max = max(self.lon_max, float(lon[has_both].max()))
        zeroed = has_both & (lat == 0) & (lon == 0)
        in_box = (
            has_both
            & lat.between(schema.NYC_LAT_MIN, schema.NYC_LAT_MAX)
            & lon.between(schema.NYC_LON_MIN, schema.NYC_LON_MAX)
        )
        # A swapped pair lands latitude in the longitude range and vice versa.
        swap_shaped = (
            has_both
            & lat.between(schema.NYC_LON_MIN, schema.NYC_LON_MAX)
            & lon.between(schema.NYC_LAT_MIN, schema.NYC_LAT_MAX)
        )
        self.latlon["zeroed"] += int(zeroed.sum())
        self.latlon["outside_box"] += int((has_both & ~in_box).sum())
        self.latlon["swap_shaped"] += int(swap_shaped.sum())
        for name, mask in (("zeroed", zeroed), ("outside_box", has_both & ~in_box), ("swap_shaped", swap_shaped)):
            for i in np.flatnonzero(mask.to_numpy())[:MAX_EXAMPLES]:
                self._add_example(
                    self.latlon_examples[name],
                    {
                        "unique_key": uk.iat[i],
                        "latitude": text["latitude"].iat[i],
                        "longitude": text["longitude"].iat[i],
                        "borough": text["borough"].iat[i],
                    },
                )
        # Coordinates missing while the state-plane pair is present (or the
        # reverse) means one of the two geo representations was lost.
        xy_present = (text["x_coordinate_state_plane"] != "") & (
            text["y_coordinate_state_plane"] != ""
        )
        self.latlon["latlon_missing_xy_present"] += int((~has_both & xy_present).sum())
        self.latlon["latlon_present_xy_missing"] += int((has_both & ~xy_present).sum())

        # --- ZIP ---
        z = text["incident_zip"]
        bad_zip = (z != "") & ~z.str.fullmatch(r"\d{5}")
        self.zip_bad_shape += int(bad_zip.sum())
        for i in np.flatnonzero(bad_zip.to_numpy())[:MAX_EXAMPLES]:
            self._add_example(
                self.zip_bad_shape_examples,
                {"unique_key": uk.iat[i], "incident_zip": z.iat[i], "borough": text["borough"].iat[i]},
            )
        good_zip = z.str.fullmatch(r"\d{5}").fillna(False)
        self.zip_borough.update(
            zip(z[good_zip], text["borough"][good_zip])
        )

        # --- categoricals, complaint/descriptor, agency null profile ---
        for c in schema.CATEGORICAL_COLUMNS:
            self.value_counts[c].update(text[c])
        self.complaint_descriptor.update(
            zip(text["complaint_type"], text["descriptor"])
        )
        self.agency_rows.update(text["agency"])
        for c in ("descriptor", "incident_zip", "latitude", "resolution_description", "closed_date"):
            empty = text[c] == ""
            if empty.any():
                self.agency_empty[c].update(text["agency"][empty])

        # --- whitespace / casing hygiene, on raw (unstripped) values ---
        for c in schema.CATEGORICAL_COLUMNS:
            raw = self._txt(df[c])
            lead_trail = raw != raw.str.strip()
            double_space = raw.str.contains(r"\s{2,}", regex=True, na=False)
            n = int((lead_trail | double_space).sum())
            if n:
                self.whitespace[c] += n
                for i in np.flatnonzero((lead_trail | double_space).to_numpy())[:MAX_EXAMPLES]:
                    self._add_example(
                        self.ws_examples[c],
                        {"unique_key": uk.iat[i], "value": repr(raw.iat[i])[:80]},
                    )

        # --- personal data in free text ---
        for c in schema.FREE_TEXT_COLUMNS:
            col = text[c]
            nonempty = col[col != ""]
            for kind, pattern in PATTERNS.items():
                hit = nonempty.str.contains(pattern, regex=True, na=False)
                n = int(hit.sum())
                if n:
                    self.pii_counts[(c, kind)] += n
                    if len(self.pii_texts) < 400_000:
                        self.pii_texts.update(
                            (c, t[:300]) for t in nonempty[hit]
                        )
                    else:
                        self.pii_texts_truncated = True
                    for idx in hit[hit].index[:MAX_EXAMPLES]:
                        self._add_example(
                            self.pii_examples,
                            {
                                "unique_key": text["unique_key"].loc[idx],
                                "column": c,
                                "kind": kind,
                                "redacted_value": redact(col.loc[idx])[:200],
                            },
                            limit=20,
                        )

        # --- cross-part arrays (definitions shared with clean.py and the
        # duplicate detectors; see project_b/keys.py) ---
        self._key_hashes.append(keys.unique_key_ints(df))
        self._content_hashes.append(keys.content_hash(df))
        self._nd_group.append(keys.near_dup_group_hash(df))
        self._nd_time.append(keys.created_epoch_seconds(df))
        self._nd_key.append(keys.unique_key_ints(df))

    # -- cross-part computation -------------------------------------------
    def duplicate_key_sets(self) -> tuple[set[int], set[int]]:
        """(unique_keys occurring more than once, content hashes occurring more than once)."""
        k = np.concatenate(self._key_hashes) if self._key_hashes else np.array([], dtype="int64")
        c = (
            np.concatenate(self._content_hashes)
            if self._content_hashes
            else np.array([], dtype="uint64")
        )
        return (
            set(keys.repeated_values(k).tolist()),
            set(keys.repeated_values(c).tolist()),
        )

    def repeat_stats(self) -> dict:
        """How many *rows* carry a repeated unique_key or a repeated content hash.

        The sets alone cannot say this: one key repeated three times is one set
        member but three rows.
        """
        out = {}
        for name, chunks in (
            ("unique_key", self._key_hashes),
            ("content_hash", self._content_hashes),
        ):
            values = np.concatenate(chunks) if chunks else np.array([], dtype="int64")
            if values.size:
                _, counts = np.unique(values, return_counts=True)
                out[f"rows_with_repeated_{name}"] = int(counts[counts > 1].sum())
                out[f"distinct_repeated_{name}"] = int((counts > 1).sum())
            else:
                out[f"rows_with_repeated_{name}"] = 0
                out[f"distinct_repeated_{name}"] = 0
        return out

    def near_duplicate_pairs(self) -> list[tuple[int, int, int]]:
        """Candidate near-duplicate pairs across the whole extract."""
        if not self._nd_group:
            return []
        return keys.near_duplicate_pairs(
            np.concatenate(self._nd_group),
            np.concatenate(self._nd_time),
            np.concatenate(self._nd_key),
        )


def _verify_cross_part_examples(
    paths: list[Path],
    dup_keys: set[int],
    dup_content: set[int],
    nd_pairs: list[tuple[int, int, int]],
) -> dict:
    """Pass 2: fetch and *verify* examples for the cross-part findings.

    A 64-bit content hash can collide. This pass re-reads the rows behind the
    repeated hashes and compares the actual field values, so the reported
    exact-duplicate count is a count of rows that really are identical.

    **Bounded on purpose.** The 2023 extract has tens of thousands of
    duplicate groups, and holding every one of them as Python dicts would cost
    more memory than this machine has. So confirmation runs on the first
    `VERIFY_SAMPLE_GROUPS` groups in hash order, and the finding reports how
    many it checked next to how many exist. A verified sample with its size
    stated is worth more than an unverified total presented as a fact.
    """
    sampled_content = set(sorted(dup_content)[:VERIFY_SAMPLE_GROUPS])
    sampled_keys = set(sorted(dup_keys)[:VERIFY_SAMPLE_GROUPS])
    wanted_nd = {k for a, b, _ in nd_pairs[:200] for k in (a, b)}
    rows_by_hash: dict[int, list[dict]] = defaultdict(list)
    nd_rows: dict[int, dict] = {}
    dup_key_rows: dict[int, list[dict]] = defaultdict(list)

    for path in paths:
        df = pd.read_parquet(path)
        text = {c: df[c].fillna("").astype(str) for c in df.columns}
        key_ints = pd.Series(keys.unique_key_ints(df))
        ch = keys.content_hash(df)

        if sampled_content:
            mask = np.isin(ch, np.fromiter(sampled_content, dtype="uint64"))
            for i in np.flatnonzero(mask):
                bucket = rows_by_hash[int(ch[i])]
                if len(bucket) < 4:
                    bucket.append({c: text[c].iat[i] for c in df.columns})
        if sampled_keys:
            mask = key_ints.isin(sampled_keys).to_numpy()
            for i in np.flatnonzero(mask):
                dup_key_rows[int(key_ints.iat[i])].append(
                    {c: text[c].iat[i] for c in df.columns}
                )
        if wanted_nd:
            mask = key_ints.isin(wanted_nd).to_numpy()
            for i in np.flatnonzero(mask):
                nd_rows[int(key_ints.iat[i])] = {c: text[c].iat[i] for c in df.columns}
        del df

    # Confirm exact duplicates field by field.
    confirmed_hashes = 0
    collisions = 0
    dup_examples: list[dict] = []
    for h, rows in rows_by_hash.items():
        if len(rows) < 2:
            continue
        first = {k: v for k, v in rows[0].items() if k != "unique_key"}
        if all({k: v for k, v in r.items() if k != "unique_key"} == first for r in rows[1:]):
            confirmed_hashes += 1
            if len(dup_examples) < MAX_EXAMPLES:
                dup_examples.append(
                    {
                        "unique_keys": [r["unique_key"] for r in rows],
                        "created_date": rows[0]["created_date"],
                        "agency": rows[0]["agency"],
                        "complaint_type": rows[0]["complaint_type"],
                        "descriptor": rows[0]["descriptor"],
                        "incident_address": rows[0]["incident_address"],
                    }
                )
        else:
            collisions += 1

    nd_examples: list[dict] = []
    nd_confirmed = 0
    for a, b, secs in nd_pairs:
        ra, rb = nd_rows.get(a), nd_rows.get(b)
        if not ra or not rb:
            continue
        differing = [c for c in ra if ra[c] != rb[c]]
        if differing == ["unique_key"]:
            continue  # that is an exact duplicate, already counted
        nd_confirmed += 1
        if len(nd_examples) < MAX_EXAMPLES:
            nd_examples.append(
                {
                    "unique_keys": [a, b],
                    "seconds_apart": secs,
                    "differing_columns": differing,
                    "complaint_type": ra["complaint_type"],
                    "descriptor_pair": [ra["descriptor"], rb["descriptor"]],
                    "incident_address": ra["incident_address"],
                }
            )

    return {
        "verification_sample_groups": VERIFY_SAMPLE_GROUPS,
        "exact_duplicate_groups_total": len(dup_content),
        "exact_duplicate_groups_verified": len(sampled_content),
        "exact_duplicate_groups_confirmed": confirmed_hashes,
        "exact_duplicate_hash_collisions": collisions,
        "exact_duplicate_rows": sum(
            len(r) for h, r in rows_by_hash.items() if len(r) > 1
        ),
        "exact_duplicate_examples": dup_examples,
        "duplicate_unique_key_examples": [
            {"unique_key": k, "rows": len(v)} for k, v in list(dup_key_rows.items())[:MAX_EXAMPLES]
        ],
        "near_duplicate_pairs_inspected": len(nd_pairs),
        "near_duplicate_pairs_confirmed_sample": nd_confirmed,
        "near_duplicate_examples": nd_examples,
    }


def build_findings(
    p: RawProfiler, verified: dict, nd_pairs_total: int, repeats: dict
) -> list[Finding]:
    n = p.n_rows
    out: list[Finding] = []

    # --- completeness -------------------------------------------------
    worst = sorted(p.empty_counts.items(), key=lambda kv: -kv[1])
    out.append(
        Finding(
            id="P01",
            title="Empty values by column",
            kind="shape",
            scope="column",
            count=sum(p.empty_counts.values()),
            denominator=n * len(p.columns),
            method="count of values that are empty or whitespace-only, per column, over every row",
            detail={
                c: {"empty": v, "rate_pct": round(100 * v / n, 4)}
                for c, v in worst
            },
            note=(
                "Emptiness is the baseline a null-spike detector has to beat. "
                "The per-agency breakdown in P16 is the part that matters: a "
                "global rate hides the fact that agencies differ by an order of "
                "magnitude."
            ),
        )
    )

    # --- dates --------------------------------------------------------
    for i, c in enumerate(schema.DATE_COLUMNS, start=1):
        counts = p.date_formats[c]
        noncanonical = sum(v for k, v in counts.items() if k not in ("canonical ISO .mmm", "empty"))
        out.append(
            Finding(
                id=f"P02.{i}",
                title=f"Date-format shapes in {c}",
                kind="defect" if noncanonical else "shape",
                scope="column",
                count=noncanonical,
                denominator=n,
                method="regex shape classification without parsing; see classify_date_format()",
                detail=dict(counts.most_common()),
                note=(
                    "All non-empty values share one shape, so a format switch in "
                    "this extract would be visible as a second shape appearing."
                    if not noncanonical
                    else "More than one shape is present in the raw data."
                ),
            )
        )

    out.append(
        Finding(
            id="P03",
            title="created_date outside calendar 2023",
            kind="defect",
            scope="row",
            count=p.created_outside_2023,
            denominator=n,
            method="parsed with the canonical format, compared against the 2023 boundaries",
            examples=p.created_outside_examples,
            note="The extract was filtered server-side on created_date, so a non-zero count would mean the filter and the stored value disagree.",
        )
    )

    out.append(
        Finding(
            id="P04",
            title="closed_date earlier than created_date",
            kind="defect",
            scope="row",
            count=p.closed_before_created,
            denominator=n,
            method="both parsed with the canonical format; counted where closed < created",
            examples=p.closed_before_created_examples,
            note="Problem type (h) occurs naturally in this data, which is why the (h) false-alarm rate is reported on the raw data as well as on the clean baseline.",
        )
    )

    status_rows = defaultdict(lambda: {"closed_date_present": 0, "closed_date_empty": 0})
    for (st, present), v in p.status_closed.items():
        status_rows[st]["closed_date_present" if present else "closed_date_empty"] += v
    contradictory = sum(
        v["closed_date_present"]
        for st, v in status_rows.items()
        if st in schema.OPEN_STATUSES
    ) + sum(
        v["closed_date_empty"]
        for st, v in status_rows.items()
        if st in schema.TERMINAL_STATUSES
    )
    out.append(
        Finding(
            id="P05",
            title="status disagrees with whether closed_date is set",
            kind="defect",
            scope="row",
            count=contradictory,
            denominator=n,
            method="crosstab of status against closed_date being non-empty",
            examples=p.status_closed_disagreement_examples,
            detail={k: dict(v) for k, v in sorted(status_rows.items())},
            note="A non-terminal status with a closed_date, or Closed with none. Counted separately from P06, which reads the resolution text.",
        )
    )

    out.append(
        Finding(
            id="P06",
            title="resolution_description contradicts status",
            kind="defect",
            scope="row",
            count=p.resolution_contradiction,
            denominator=n,
            method=(
                "phrase lists: an open status whose resolution text asserts closure, "
                "or a Closed status whose text asserts the work is still to come"
            ),
            examples=p.resolution_contradiction_examples,
            note=(
                "A keyword rule, so its own precision is the question problem type "
                "(k) exists to answer; this count is the rule's view of the raw "
                "data, not a verified ground truth."
            ),
        )
    )

    # --- identity -----------------------------------------------------
    out.append(
        Finding(
            id="P07",
            title="Repeated unique_key",
            kind="defect",
            scope="row",
            count=repeats["rows_with_repeated_unique_key"],
            denominator=n,
            method="exact integer comparison of every unique_key in the extract",
            examples=verified["duplicate_unique_key_examples"],
            detail={
                "distinct_keys_repeated": repeats["distinct_repeated_unique_key"],
                "rows_involved": repeats["rows_with_repeated_unique_key"],
            },
            note="unique_key is the dataset's primary key; a repeat would break every join downstream.",
        )
    )

    out.append(
        Finding(
            id="P08",
            title="Exact duplicate rows (identical in all 21 non-key columns)",
            kind="defect",
            scope="row",
            count=repeats["rows_with_repeated_content_hash"],
            denominator=n,
            method=(
                "64-bit content hash over the 21 non-key columns in pass 1; a second "
                "pass re-reads a bounded sample of the repeated-hash groups and "
                "compares every field, so the hash-based count can be checked "
                "against verified duplicates rather than assumed"
            ),
            examples=verified["exact_duplicate_examples"],
            detail={
                "distinct_duplicate_groups": repeats["distinct_repeated_content_hash"],
                "groups_verified_field_by_field": verified["exact_duplicate_groups_verified"],
                "groups_confirmed": verified["exact_duplicate_groups_confirmed"],
                "hash_collisions_rejected": verified["exact_duplicate_hash_collisions"],
                "rows_seen_in_verified_groups": verified["exact_duplicate_rows"],
            },
            note="Same report filed twice with two different unique_keys: the data already contains problem type (e).",
        )
    )

    out.append(
        Finding(
            id="P09",
            title="Near-duplicate candidate pairs",
            kind="defect",
            scope="row",
            count=nd_pairs_total,
            denominator=n,
            count_unit="candidate pairs",
            method=(
                "same (agency, complaint_type, descriptor, address, borough) and "
                f"created_date within {NEAR_DUP_WINDOW_SECONDS}s; rows with an empty "
                "address are excluded from grouping (project_b/keys.py)"
            ),
            examples=verified["near_duplicate_examples"],
            detail={
                "pairs_sampled_for_verification": verified["near_duplicate_pairs_inspected"],
                "confirmed_in_sample": verified["near_duplicate_pairs_confirmed_sample"],
            },
            note=(
                "Candidates, not confirmed defects: two genuine complaints about the "
                "same address within an hour are indistinguishable from one filed "
                "twice without reading the text. That ambiguity is the reason an LLM "
                "is worth measuring on type (f)."
            ),
        )
    )

    # --- geography ----------------------------------------------------
    out.append(
        Finding(
            id="P10",
            title="Coordinate problems",
            kind="defect",
            scope="row",
            count=p.latlon["zeroed"] + p.latlon["outside_box"],
            denominator=n,
            method=(
                f"parsed as float; box = lat [{schema.NYC_LAT_MIN}, {schema.NYC_LAT_MAX}], "
                f"lon [{schema.NYC_LON_MIN}, {schema.NYC_LON_MAX}]"
            ),
            detail={
                "missing_either": p.latlon["missing"],
                "zeroed": p.latlon["zeroed"],
                "outside_nyc_box": p.latlon["outside_box"],
                "swap_shaped": p.latlon["swap_shaped"],
                "latlon_missing_but_state_plane_present": p.latlon["latlon_missing_xy_present"],
                "latlon_present_but_state_plane_missing": p.latlon["latlon_present_xy_missing"],
                "observed_lat_range": [p.lat_min, p.lat_max],
                "observed_lon_range": [p.lon_min, p.lon_max],
            },
            examples=p.latlon_examples.get("outside_box", []) + p.latlon_examples.get("zeroed", []),
            note=(
                "`swap_shaped` counts rows where latitude falls in the longitude "
                "range and vice versa — the signature of problem type (d). A count "
                "of zero means a rule can flag a swap with no false alarms on this "
                "data, which is exactly the kind of finding that decides rules over "
                "an LLM."
            ),
        )
    )

    zip_total = sum(p.zip_borough.values())
    by_zip: dict[str, Counter[str]] = defaultdict(Counter)
    for (z, b), v in p.zip_borough.items():
        by_zip[z][b] += v
    minority = 0
    disagreeing: list[dict] = []
    for z, boroughs in by_zip.items():
        named = Counter({b: c for b, c in boroughs.items() if b in schema.BOROUGHS})
        if len(named) > 1:
            top, top_n = named.most_common(1)[0]
            rest = sum(named.values()) - top_n
            minority += rest
            disagreeing.append(
                {
                    "incident_zip": z,
                    "modal_borough": top,
                    "modal_rows": top_n,
                    "other": dict(named.most_common()[1:]),
                }
            )
    disagreeing.sort(key=lambda d: -sum(d["other"].values()))
    out.append(
        Finding(
            id="P11",
            title="ZIP code and borough disagree",
            kind="defect",
            scope="row",
            count=minority,
            denominator=zip_total,
            method=(
                "for each 5-digit ZIP, rows whose borough is not that ZIP's modal "
                "borough among the five named boroughs; derived from this extract "
                "only, with no external ZIP table"
            ),
            examples=disagreeing[:MAX_EXAMPLES],
            detail={"zips_with_disagreement": len(disagreeing), "distinct_zips": len(by_zip)},
            note=(
                "Circular by construction — the reference is the data. A real ZIP "
                "that genuinely straddles a borough line will appear here, so this "
                "is a disagreement count, not an error count. It is still the right "
                "baseline for type (i), because it is exactly what a detector with "
                "no external table can know."
            ),
        )
    )

    out.append(
        Finding(
            id="P12",
            title="incident_zip is not five digits",
            kind="defect",
            scope="row",
            count=p.zip_bad_shape,
            denominator=n,
            method="non-empty values failing ^[0-9]{5}$",
            examples=p.zip_bad_shape_examples,
        )
    )

    boroughs = p.value_counts["borough"]
    out.append(
        Finding(
            id="P13",
            title="borough is 'Unspecified'",
            kind="known_unknown",
            scope="row",
            count=boroughs.get(schema.BOROUGH_UNKNOWN, 0),
            denominator=n,
            method="exact match on the literal the dataset uses for an unknown borough",
            detail=dict(boroughs.most_common(10)),
            note="Declared missingness, not corruption. Counted separately so it never inflates a detection rate.",
        )
    )

    # --- categories ---------------------------------------------------
    pairs = p.complaint_descriptor
    singletons = [pair for pair, c in pairs.items() if c == 1]
    out.append(
        Finding(
            id="P14",
            title="complaint_type / descriptor pairs seen exactly once",
            kind="shape",
            scope="group",
            count=len(singletons),
            denominator=len(pairs),
            method="full crosstab of the two columns over the extract",
            examples=[
                {"complaint_type": a, "descriptor": b} for a, b in singletons[:MAX_EXAMPLES]
            ],
            detail={
                "distinct_complaint_types": len(p.value_counts["complaint_type"]),
                "distinct_descriptors": len(p.value_counts["descriptor"]),
                "distinct_pairs": len(pairs),
            },
            note=(
                "The long tail is why type (j) is hard: a detector that flags any "
                "unseen pair will flag genuine rare-but-valid pairs too. The "
                "frequency threshold used to build the allowed-pair table is in "
                "project_b/reference.py, and the benchmark reports what it costs."
            ),
        )
    )

    out.append(
        Finding(
            id="P15",
            title="Leading/trailing or doubled whitespace in categorical fields",
            kind="defect",
            scope="row",
            count=sum(p.whitespace.values()),
            denominator=n * len(schema.CATEGORICAL_COLUMNS),
            method="raw value differs from its stripped form, or contains two or more consecutive whitespace characters",
            detail=dict(p.whitespace.most_common()),
            examples=[
                {"column": c, **e} for c, es in p.ws_examples.items() for e in es[:2]
            ][:MAX_EXAMPLES],
            note="Harmless to a human, fatal to a GROUP BY. Cheap to normalise, so the clean baseline normalises it and records how many rows changed.",
        )
    )

    # --- agency null profile ------------------------------------------
    agency_detail = {}
    for col, counter in p.agency_empty.items():
        per_agency = {
            a: {
                "rows": p.agency_rows[a],
                "empty": counter.get(a, 0),
                "empty_pct": round(100 * counter.get(a, 0) / p.agency_rows[a], 3),
            }
            for a in p.agency_rows
            if p.agency_rows[a] >= 1000
        }
        top = sorted(per_agency.items(), key=lambda kv: -kv[1]["empty_pct"])[:8]
        agency_detail[col] = dict(top)
    out.append(
        Finding(
            id="P16",
            title="Empty-value rate per agency, per field (the null-spike baseline)",
            kind="shape",
            scope="group",
            count=len(p.agency_rows),
            denominator=len(p.agency_rows),
            count_unit="agencies profiled",
            method="emptiness by (agency, column) for agencies with at least 1,000 rows; the eight highest per column are shown",
            detail=agency_detail,
            note=(
                "Problem type (g) is a null spike *in one agency's records*, so the "
                "detector's threshold has to clear this natural spread. Agencies "
                "that legitimately never set a field are the reason a global null "
                "rate is the wrong baseline."
            ),
        )
    )

    # --- personal data -------------------------------------------------
    pii_by = defaultdict(dict)
    for (col, kind), v in p.pii_counts.items():
        pii_by[col][kind] = v

    # A regex cannot tell a city hotline from a tenant's mobile, but
    # repetition can: a contact detail that appears in thousands of identical
    # resolution texts is an agency template, not someone's personal data.
    TEMPLATE_MIN_ROWS = 100
    template_rows = sum(c for k, c in p.pii_texts.items() if c >= TEMPLATE_MIN_ROWS)
    oneoff_rows = sum(c for k, c in p.pii_texts.items() if c < TEMPLATE_MIN_ROWS)
    top_templates = [
        {"column": col, "rows": c, "redacted_text": redact(txt)[:300]}
        for (col, txt), c in p.pii_texts.most_common(5)
    ]
    oneoff_examples = [
        {"column": col, "rows": c, "redacted_text": redact(txt)[:300]}
        for (col, txt), c in p.pii_texts.most_common()
        if c < TEMPLATE_MIN_ROWS
    ][:MAX_EXAMPLES]
    all_hit_texts = (
        [
            {"column": col, "rows": c, "redacted_text": redact(txt)}
            for (col, txt), c in p.pii_texts.most_common()
        ]
        if len(p.pii_texts) <= 100
        else f"{len(p.pii_texts)} distinct texts — too many to list; see one_off_examples"
    )
    out.append(
        Finding(
            id="P17",
            title="Personal data in free-text fields",
            kind="defect",
            scope="row",
            count=sum(p.pii_counts.values()),
            denominator=n,
            method="tight regexes from project_b/pii.py over descriptor, resolution_description and incident_address",
            detail={
                "hits_by_column_and_kind": {k: dict(v) for k, v in pii_by.items()},
                "rows_in_recurring_templates": template_rows,
                "rows_with_one_off_text": oneoff_rows,
                "template_threshold_rows": TEMPLATE_MIN_ROWS,
                "distinct_hit_texts": len(p.pii_texts),
                "hit_text_counter_truncated": p.pii_texts_truncated,
                "top_recurring_templates": top_templates,
                "one_off_examples": oneoff_examples,
                # When the number of distinct hit texts is small enough to
                # read, every one is listed, so the claim "these are all
                # agency templates" can be checked rather than believed.
                "all_distinct_hit_texts": all_hit_texts,
            },
            examples=p.pii_examples[:MAX_EXAMPLES],
            note=(
                "Every example is redacted before it is written. Counts are hits, "
                "not rows, and the regexes are deliberately tight — a bare 10-digit "
                "run is not treated as a phone number because house numbers and "
                "unique_key would match. **The split in `detail` is the finding "
                "that matters:** most hits are the same agency boilerplate repeated "
                "thousands of times (a 311 or Health Department number printed in a "
                "resolution template), which is institutional contact detail and not "
                "personal data. A regex cannot tell the two apart; repetition can, "
                "and judging a one-off case still needs reading. That is the "
                "argument for measuring an LLM on type (l)."
            ),
        )
    )

    # --- declared types ------------------------------------------------
    out.append(
        Finding(
            id="P18",
            title="Numeric columns holding values that are not numbers",
            kind="defect",
            scope="column",
            count=sum(sum(c.values()) for c in p.nonnumeric.values()),
            denominator=n * len(schema.NUMERIC_COLUMNS),
            method="non-empty values in the five numeric columns that fail pandas numeric parsing",
            detail={c: dict(v.most_common(5)) for c, v in p.nonnumeric.items()},
            note=(
                "Everything was read as text on purpose (see download.py), so this "
                "is a statement about the data and not about a parser's defaults."
            ),
        )
    )
    return out


def profile(raw_dir: Path = RAW_DIR, out_dir: Path = RESULTS_DIR) -> dict:
    paths = part_paths(raw_dir)
    if not paths:
        raise FileNotFoundError(
            f"no Parquet parts in {raw_dir} — run `python -m project_b.data.download`"
        )
    meta = load_metadata(raw_dir)
    started = datetime.now(timezone.utc)

    p = RawProfiler()
    for i, path in enumerate(paths, start=1):
        df = pd.read_parquet(path)
        p.update(df)
        print(f"  pass 1 [{i:>2}/{len(paths)}] {path.name}: {len(df):,} rows")
        del df

    dup_keys, dup_content = p.duplicate_key_sets()
    nd_pairs = p.near_duplicate_pairs()
    print(
        f"  cross-part: {len(dup_keys):,} repeated unique_keys, "
        f"{len(dup_content):,} repeated content hashes, "
        f"{len(nd_pairs):,} near-duplicate candidate pairs"
    )
    verified = _verify_cross_part_examples(paths, dup_keys, dup_content, nd_pairs)

    repeats = p.repeat_stats()
    findings = build_findings(p, verified, len(nd_pairs), repeats)
    report = {
        "generated_at_utc": started.isoformat(),
        "extract": {
            "rows": p.n_rows,
            "parts": p.n_parts,
            "columns": p.columns,
            "rows_reported_by_socrata": meta.get("rows_reported_by_socrata"),
            "is_full_extract": meta.get("is_full_extract"),
            "retrieved_at_utc": meta.get("retrieved_at_utc"),
            "dataset_rows_updated_at": meta.get("dataset_rows_updated_at"),
        },
        "findings": [f.to_dict() for f in findings],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "profile_raw.json").write_text(json.dumps(report, indent=2) + "\n")
    (out_dir / "profile_raw.md").write_text(render_markdown(report))
    print(
        f"Profiled {p.n_rows:,} rows -> {out_dir / 'profile_raw.json'}\n"
        f"                            -> {out_dir / 'profile_raw.md'}"
    )
    return report


def render_markdown(report: dict) -> str:
    ex = report["extract"]
    lines = [
        "# Raw-data profile — NYC 311, created in calendar 2023",
        "",
        f"Rows profiled: **{ex['rows']:,}** in {ex['parts']} weekly part(s). "
        f"Socrata reported {ex['rows_reported_by_socrata']:,} rows for the same filter; "
        f"full extract: **{ex['is_full_extract']}**.",
        f"Retrieved {ex['retrieved_at_utc']}; dataset last updated {ex['dataset_rows_updated_at']}.",
        "",
        "`kind` separates three different things: **defect** (the value is wrong), ",
        "**known_unknown** (the data declares it does not know), and **shape** (true of ",
        "the data, not a defect, but it bounds what a detector may assume).",
        "",
        "| ID | Finding | Kind | Count | Denominator | Rate |",
        "|---|---|---|---:|---:|---:|",
    ]
    for f in report["findings"]:
        rate = "—" if f["rate"] is None else f"{f['rate_pct']:.4f}%"
        lines.append(
            f"| {f['id']} | {f['title']} | {f['kind']} | {f['count']:,} | "
            f"{f['denominator']:,} | {rate} |"
        )
    lines += ["", "## Detail", ""]
    for f in report["findings"]:
        lines += [
            f"### {f['id']} — {f['title']}",
            "",
            f"*Method:* {f['method']}",
            "",
        ]
        if f["note"]:
            lines += [f"*Reading:* {f['note']}", ""]
        if f["detail"]:
            lines += [
                "```json",
                json.dumps(f["detail"], indent=2)[:4000],
                "```",
                "",
            ]
        if f["examples"]:
            lines += [
                "Examples:",
                "",
                "```json",
                json.dumps(f["examples"], indent=2)[:4000],
                "```",
                "",
            ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--raw", type=Path, default=RAW_DIR)
    ap.add_argument("--out", type=Path, default=RESULTS_DIR)
    a = ap.parse_args(argv)
    profile(raw_dir=a.raw, out_dir=a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
