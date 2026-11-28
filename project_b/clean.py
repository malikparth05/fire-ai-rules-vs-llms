"""The clean baseline: a reproducible definition of "clean", and the row counts
before and after.

Why a clean baseline exists at all
----------------------------------

Detection can only be *measured* against known ground truth, and ground truth
only exists if the batch the injector starts from has none of the 12 problems
in it already. The raw 2023 data has several of them naturally — 1.3% of rows
are exact duplicates, 0.24% have a `closed_date` before their `created_date`
(see `project_b/results/profile_raw.json`). If those rows stayed in, a
detector that flagged them would score as a false alarm when it was in fact
right, and every number in the results table would be wrong in a direction
that flatters the detectors.

So: **clean is defined by exclusion, every check is named, and the count of
rows failing each check is reported.** Clean does not mean "typical". It means
"free of the 12 problems, so that an injected problem is the only one present".
RESULTS_B.md reports false-alarm rates on the raw data as well as on this
baseline, precisely because the baseline is not typical.

What this module does
---------------------

1.  **Pass A, global.** Exact duplicates, near-duplicate pair membership,
    repeated `unique_key`, and the modal borough for each ZIP. These cannot be
    decided one part at a time.
2.  **Pass B, per part.** Applies every check, normalises whitespace in the
    categorical columns, casts to real types, and writes two splits:

    *   `reference` (40% of clean rows) — the only data
        `project_b/reference.py` is allowed to learn from: allowed
        complaint/descriptor pairs, per-agency null baselines, resolution
        templates.
    *   `benchmark` (60%) — the only data the injector draws batches from.

    The split is by a stable hash of `unique_key`, so it is identical on every
    run and on every machine. It exists so that a detector which consults the
    reference tables is tested on rows those tables never saw: a rare but
    valid complaint/descriptor pair in the benchmark split that is missing
    from the allowed-pair table is a **genuine** false alarm, and it gets
    counted as one.

3.  **Types.** The raw extract is all text on purpose (see `data/download.py`).
    The clean baseline is typed — `datetime64[ns]`, `float64`, `int64` — which
    is what makes problem type (b), a column arriving as strings, a real
    change the injector can make and a detector can notice.

Run: `python -m project_b.clean [--limit-parts N]`
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

import numpy as np
import pandas as pd

from project_b import keys, schema
from project_b.data.download import RAW_DIR, load_metadata, part_paths
from project_b.pii import PATTERNS
from project_b.profile import CLOSURE_PHRASES, PENDING_PHRASES

CLEAN_DIR = Path(__file__).resolve().parent / "data" / "clean"
RESULTS_DIR = Path(__file__).resolve().parent / "results"

# Split sizes. 40/60 rather than 50/50 because the reference tables need only
# enough rows to learn stable category frequencies, while the benchmark split
# is what every measured number comes from.
REFERENCE_SHARE_PCT = 40
SPLITS = ("reference", "benchmark")

# A ZIP is accepted as belonging to a borough when at least this share of its
# rows agree. Below it, the ZIP is treated as genuinely ambiguous and every
# row carrying it is excluded from the clean baseline rather than guessed at.
ZIP_BOROUGH_MIN_AGREEMENT = 0.98
ZIP_BOROUGH_MIN_ROWS = 50

DEFAULT_BATCH_SIZE = 10_000

TYPED_DTYPES: dict[str, str] = {
    "unique_key": "int64",
    "created_date": "datetime64[ns]",
    "closed_date": "datetime64[ns]",
    "resolution_action_updated_date": "datetime64[ns]",
    "latitude": "float64",
    "longitude": "float64",
    "x_coordinate_state_plane": "float64",
    "y_coordinate_state_plane": "float64",
}

WHITESPACE_RE = re.compile(r"\s+")


# ---------------------------------------------------------------------------
# Split assignment
# ---------------------------------------------------------------------------

def split_for_key(unique_key: int | str) -> str:
    """Which split a row belongs to, from a stable hash of its `unique_key`.

    `hash()` is salted per process in Python 3, so it would put the same row in
    different splits on different runs. blake2b does not.
    """
    digest = hashlib.blake2b(str(unique_key).encode(), digest_size=8).digest()
    return "reference" if int.from_bytes(digest, "big") % 100 < REFERENCE_SHARE_PCT else "benchmark"


def split_series(unique_keys: pd.Series) -> pd.Series:
    return unique_keys.astype(str).map(split_for_key)


# ---------------------------------------------------------------------------
# Pass A — the global scans
# ---------------------------------------------------------------------------

@dataclass
class GlobalScan:
    """What cannot be decided one part at a time."""

    repeated_unique_keys: set[int]
    repeated_content_hashes: set[np.uint64]
    near_duplicate_keys: set[int]
    zip_to_borough: dict[str, str]
    ambiguous_zips: dict[str, dict]
    near_duplicate_pairs: int

    def to_summary(self) -> dict:
        return {
            "repeated_unique_keys": len(self.repeated_unique_keys),
            "repeated_content_hashes": len(self.repeated_content_hashes),
            "rows_in_near_duplicate_pairs": len(self.near_duplicate_keys),
            "near_duplicate_pairs": self.near_duplicate_pairs,
            "zips_mapped": len(self.zip_to_borough),
            "zips_ambiguous": len(self.ambiguous_zips),
        }


def scan_global(paths: list[Path]) -> GlobalScan:
    key_chunks: list[np.ndarray] = []
    content_chunks: list[np.ndarray] = []
    group_chunks: list[np.ndarray] = []
    time_chunks: list[np.ndarray] = []
    zip_borough: Counter[tuple[str, str]] = Counter()

    for i, path in enumerate(paths, start=1):
        df = pd.read_parquet(path)
        key_chunks.append(keys.unique_key_ints(df))
        content_chunks.append(keys.content_hash(df))
        group_chunks.append(keys.near_dup_group_hash(df))
        time_chunks.append(keys.created_epoch_seconds(df))
        z = keys.as_text(df, "incident_zip")
        b = keys.as_text(df, "borough")
        ok = z.str.fullmatch(r"\d{5}").fillna(False) & b.isin(schema.BOROUGHS)
        zip_borough.update(zip(z[ok], b[ok]))
        print(f"  pass A [{i:>2}/{len(paths)}] {path.name}")
        del df

    all_keys = np.concatenate(key_chunks)
    repeated_keys = set(keys.repeated_values(all_keys).tolist())
    repeated_content = set(
        keys.repeated_values(np.concatenate(content_chunks)).tolist()
    )
    pairs = keys.near_duplicate_pairs(
        np.concatenate(group_chunks), np.concatenate(time_chunks), all_keys
    )
    near_keys = {k for a, b, _ in pairs for k in (a, b)}

    by_zip: dict[str, Counter[str]] = defaultdict(Counter)
    for (z, b), n in zip_borough.items():
        by_zip[z][b] += n
    mapping: dict[str, str] = {}
    ambiguous: dict[str, dict] = {}
    for z, counter in by_zip.items():
        total = sum(counter.values())
        borough, n = counter.most_common(1)[0]
        agreement = n / total
        if total >= ZIP_BOROUGH_MIN_ROWS and agreement >= ZIP_BOROUGH_MIN_AGREEMENT:
            mapping[z] = borough
        else:
            ambiguous[z] = {
                "rows": total,
                "modal_borough": borough,
                "agreement": round(agreement, 4),
                "counts": dict(counter.most_common()),
            }

    return GlobalScan(
        repeated_unique_keys=repeated_keys,
        repeated_content_hashes=repeated_content,
        near_duplicate_keys=near_keys,
        zip_to_borough=mapping,
        ambiguous_zips=ambiguous,
        near_duplicate_pairs=len(pairs),
    )


# ---------------------------------------------------------------------------
# Pass B — the checks
# ---------------------------------------------------------------------------

# Each check returns a boolean mask that is True for rows that FAIL it. The
# names are the ones reported in clean_report.json, and they map onto the 12
# problem types where that is the point of the check.
CHECK_ORDER = (
    "unique_key_missing_or_not_numeric",
    "unique_key_repeated",
    "created_date_not_canonical",
    "created_date_outside_2023",
    "closed_date_not_canonical",
    "closed_date_before_created_date",           # type (h)
    "resolution_updated_not_canonical",
    "status_unknown",
    "status_disagrees_with_closed_date",
    "resolution_description_empty",
    "resolution_text_contradicts_status",        # type (k)
    "agency_empty",
    "complaint_type_empty",
    "descriptor_empty",
    "borough_not_a_named_borough",
    "incident_zip_not_five_digits",
    "incident_zip_ambiguous_borough",
    "incident_zip_disagrees_with_borough",       # type (i)
    "incident_address_empty",
    "coordinates_missing",
    "coordinates_not_numeric",
    "coordinates_zeroed",
    "coordinates_outside_nyc_box",               # type (d)
    "state_plane_missing_or_not_numeric",
    "exact_duplicate_row",                       # type (e)
    "near_duplicate_row",                        # type (f)
    "personal_data_in_free_text",                # type (l)
)


def _canonical_dates(text: pd.Series) -> pd.Series:
    return pd.to_datetime(text, format=schema.CANONICAL_DATE_FORMAT, errors="coerce")


def failing_masks(df: pd.DataFrame, scan: GlobalScan) -> dict[str, pd.Series]:
    """A mask per named check, True where the row fails it."""
    t = {c: keys.as_text(df, c) for c in df.columns}
    uk_num = pd.to_numeric(t["unique_key"], errors="coerce")
    created = _canonical_dates(t["created_date"])
    closed = _canonical_dates(t["closed_date"])
    res_updated = _canonical_dates(t["resolution_action_updated_date"])
    lat = pd.to_numeric(t["latitude"].replace("", np.nan), errors="coerce")
    lon = pd.to_numeric(t["longitude"].replace("", np.nan), errors="coerce")
    x = pd.to_numeric(t["x_coordinate_state_plane"].replace("", np.nan), errors="coerce")
    y = pd.to_numeric(t["y_coordinate_state_plane"].replace("", np.nan), errors="coerce")
    res_lower = t["resolution_description"].str.lower()
    says_closed = res_lower.apply(lambda s: any(p in s for p in CLOSURE_PHRASES))
    says_pending = res_lower.apply(lambda s: any(p in s for p in PENDING_PHRASES))
    is_open = t["status"].isin(schema.OPEN_STATUSES)
    is_closed = t["status"].isin(schema.TERMINAL_STATUSES)
    key_ints = pd.Series(keys.unique_key_ints(df), index=df.index)
    content = pd.Series(keys.content_hash(df), index=df.index)
    zip_ok_shape = t["incident_zip"].str.fullmatch(r"\d{5}").fillna(False)
    mapped_borough = t["incident_zip"].map(scan.zip_to_borough)

    pii_hit = pd.Series(False, index=df.index)
    for c in schema.FREE_TEXT_COLUMNS:
        for pattern in PATTERNS.values():
            pii_hit |= t[c].str.contains(pattern, regex=True, na=False)

    m: dict[str, pd.Series] = {
        "unique_key_missing_or_not_numeric": uk_num.isna(),
        "unique_key_repeated": key_ints.isin(scan.repeated_unique_keys),
        "created_date_not_canonical": created.isna(),
        "created_date_outside_2023": created.notna()
        & (
            (created < pd.Timestamp("2023-01-01"))
            | (created >= pd.Timestamp("2024-01-01"))
        ),
        # An empty closed_date is allowed only for a non-terminal status, which
        # the status check below enforces; a *present* value must parse.
        "closed_date_not_canonical": (t["closed_date"] != "") & closed.isna(),
        "closed_date_before_created_date": created.notna()
        & closed.notna()
        & (closed < created),
        "resolution_updated_not_canonical": (
            t["resolution_action_updated_date"] != ""
        )
        & res_updated.isna(),
        "status_unknown": ~t["status"].isin(
            list(schema.OPEN_STATUSES) + list(schema.TERMINAL_STATUSES)
        ),
        "status_disagrees_with_closed_date": (is_open & (t["closed_date"] != ""))
        | (is_closed & (t["closed_date"] == "")),
        "resolution_description_empty": t["resolution_description"] == "",
        "resolution_text_contradicts_status": (is_open & says_closed & ~says_pending)
        | (is_closed & says_pending & ~says_closed),
        "agency_empty": t["agency"] == "",
        "complaint_type_empty": t["complaint_type"] == "",
        "descriptor_empty": t["descriptor"] == "",
        "borough_not_a_named_borough": ~t["borough"].isin(schema.BOROUGHS),
        "incident_zip_not_five_digits": ~zip_ok_shape,
        "incident_zip_ambiguous_borough": zip_ok_shape
        & t["incident_zip"].isin(scan.ambiguous_zips.keys()),
        "incident_zip_disagrees_with_borough": zip_ok_shape
        & mapped_borough.notna()
        & (mapped_borough != t["borough"]),
        "incident_address_empty": t["incident_address"] == "",
        "coordinates_missing": (t["latitude"] == "") | (t["longitude"] == ""),
        "coordinates_not_numeric": (t["latitude"] != "")
        & (t["longitude"] != "")
        & (lat.isna() | lon.isna()),
        "coordinates_zeroed": (lat == 0) & (lon == 0),
        "coordinates_outside_nyc_box": lat.notna()
        & lon.notna()
        & ~(
            lat.between(schema.NYC_LAT_MIN, schema.NYC_LAT_MAX)
            & lon.between(schema.NYC_LON_MIN, schema.NYC_LON_MAX)
        ),
        "state_plane_missing_or_not_numeric": x.isna() | y.isna(),
        "exact_duplicate_row": content.isin(scan.repeated_content_hashes),
        "near_duplicate_row": key_ints.isin(scan.near_duplicate_keys),
        "personal_data_in_free_text": pii_hit,
    }
    return {name: m[name].fillna(False) for name in CHECK_ORDER}


def normalise(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Strip and collapse whitespace in the categorical columns.

    Returns the frame and the number of rows where at least one value changed.
    Normalisation, not exclusion: trailing space in `descriptor` is a real
    defect (profile finding P15) but a harmless one to repair, and repairing it
    keeps it from showing up as noise in every category-based detector.
    """
    out = df.copy()
    changed = pd.Series(False, index=df.index)
    for c in schema.CATEGORICAL_COLUMNS:
        if c not in out.columns:
            continue
        before = out[c].fillna("").astype(str)
        after = before.str.strip().str.replace(WHITESPACE_RE, " ", regex=True)
        changed |= before != after
        out[c] = after
    return out, int(changed.sum())


def cast_types(df: pd.DataFrame) -> pd.DataFrame:
    """Give the clean baseline real types. See module docstring, point 3."""
    out = df.copy()
    for c, dtype in TYPED_DTYPES.items():
        if c not in out.columns:
            continue
        text = keys.as_text(out, c)
        if dtype == "datetime64[ns]":
            out[c] = _canonical_dates(text)
        elif dtype == "int64":
            out[c] = pd.to_numeric(text, errors="coerce").astype("int64")
        else:
            # The astype is not redundant. pd.to_numeric returns int64 when
            # every value happens to be integral and nothing is missing, so
            # x_coordinate_state_plane came out int64 in a batch with no gaps
            # and float64 in one with a gap. The schema contract is derived
            # from these dtypes, so that instability made the type-change
            # detector raise a false alarm on the raw data for a difference
            # this module had introduced itself.
            out[c] = pd.to_numeric(text.replace("", np.nan), errors="coerce").astype(
                dtype
            )
    for c in out.columns:
        if c not in TYPED_DTYPES:
            out[c] = keys.as_text(out, c).astype("string")
    return out


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------

def build(
    raw_dir: Path = RAW_DIR,
    clean_dir: Path = CLEAN_DIR,
    results_dir: Path = RESULTS_DIR,
    limit_parts: int | None = None,
) -> dict:
    paths = part_paths(raw_dir)
    if not paths:
        raise FileNotFoundError(
            f"no Parquet parts in {raw_dir} — run `python -m project_b.data.download`"
        )
    if limit_parts:
        paths = paths[:limit_parts]
    started = datetime.now(timezone.utc)

    scan = scan_global(paths)

    for split in SPLITS:
        (clean_dir / split).mkdir(parents=True, exist_ok=True)
        for stale in (clean_dir / split).glob("part_*.parquet"):
            stale.unlink()

    rows_in = 0
    rows_out = 0
    failing: Counter[str] = Counter()
    rows_failing_any = 0
    rows_normalised = 0
    split_rows: Counter[str] = Counter()
    first_reason_hist: Counter[str] = Counter()

    for i, path in enumerate(paths, start=1):
        df = pd.read_parquet(path)
        rows_in += len(df)
        masks = failing_masks(df, scan)
        any_fail = pd.Series(False, index=df.index)
        for name, mask in masks.items():
            failing[name] += int(mask.sum())
            # "First reason" is only for human reading: it attributes each
            # excluded row to the earliest check it fails, so the reasons sum
            # to the exclusion count. The per-check counts above overlap.
            newly = mask & ~any_fail
            first_reason_hist[name] += int(newly.sum())
            any_fail |= mask
        rows_failing_any += int(any_fail.sum())

        clean = df[~any_fail]
        clean, changed = normalise(clean)
        rows_normalised += changed
        clean = cast_types(clean)
        rows_out += len(clean)

        assigned = split_series(clean["unique_key"])
        for split in SPLITS:
            part = clean[assigned.to_numpy() == split]
            split_rows[split] += len(part)
            if len(part):
                part.sort_values("created_date").reset_index(drop=True).to_parquet(
                    clean_dir / split / path.name, index=False, compression="snappy"
                )
        print(
            f"  pass B [{i:>2}/{len(paths)}] {path.name}: "
            f"{len(df):,} in -> {len(clean):,} clean"
        )
        del df, clean

    # Re-check the product against the guarantees, on the first part of each
    # split. This is cheap and it has caught real bugs: a check that silently
    # stopped matching would otherwise show up only as a strange detection
    # rate several stages later.
    verification = {}
    scan_zip = scan.zip_to_borough
    contract = None
    for split in SPLITS:
        parts = clean_part_paths(split, clean_dir)
        if parts:
            sample = pd.read_parquet(parts[0])
            verification[split] = {
                "rows_checked": len(sample),
                "violations": verify_clean(sample, scan_zip),
            }
            if split == "benchmark":
                # The schema contract: what a clean batch looks like. Problem
                # types (a) and (b) are breaches of it, and without it they
                # are undetectable by any detector family.
                from project_b.detectors.base import write_contract

                contract = write_contract(sample, DEFAULT_BATCH_SIZE)

    meta = load_metadata(raw_dir)
    report = {
        "generated_at_utc": started.isoformat(),
        "finished_at_utc": datetime.now(timezone.utc).isoformat(),
        "source": {
            "raw_dir": str(raw_dir),
            "parts_used": len(paths),
            "rows_reported_by_socrata": meta.get("rows_reported_by_socrata"),
            "is_full_extract": meta.get("is_full_extract"),
        },
        "rows_in": rows_in,
        "rows_excluded": rows_failing_any,
        "rows_out": rows_out,
        "retention_pct": round(100 * rows_out / rows_in, 4) if rows_in else None,
        "rows_whitespace_normalised": rows_normalised,
        "splits": {
            s: {
                "rows": split_rows[s],
                "share_pct": round(100 * split_rows[s] / rows_out, 3) if rows_out else None,
            }
            for s in SPLITS
        },
        "split_rule": (
            f"blake2b(unique_key) % 100 < {REFERENCE_SHARE_PCT} -> reference, "
            "else benchmark; stable across runs and machines"
        ),
        "checks": {
            name: {
                "rows_failing": failing[name],
                "pct_of_input": round(100 * failing[name] / rows_in, 4) if rows_in else None,
                "rows_where_this_was_the_first_failure": first_reason_hist[name],
            }
            for name in CHECK_ORDER
        },
        "checks_note": (
            "rows_failing counts overlap — a row can fail several checks. "
            "rows_where_this_was_the_first_failure partitions the excluded rows "
            "in CHECK_ORDER and therefore sums to rows_excluded."
        ),
        "global_scan": scan.to_summary(),
        "verification_of_written_output": verification,
        "schema_contract": contract,
        "zip_borough_rule": {
            "min_rows": ZIP_BOROUGH_MIN_ROWS,
            "min_agreement": ZIP_BOROUGH_MIN_AGREEMENT,
            "derived_from": "this extract only; no external ZIP table (the assignment restricts sources)",
            "zips_mapped": len(scan.zip_to_borough),
            "ambiguous_zips": scan.ambiguous_zips,
        },
    }
    results_dir.mkdir(parents=True, exist_ok=True)
    (results_dir / "clean_report.json").write_text(json.dumps(report, indent=2) + "\n")
    clean_dir.mkdir(parents=True, exist_ok=True)
    (clean_dir / "zip_to_borough.json").write_text(
        json.dumps(
            {
                "rule": report["zip_borough_rule"],
                "mapping": dict(sorted(scan.zip_to_borough.items())),
            },
            indent=2,
        )
        + "\n"
    )
    print(
        f"Clean baseline: {rows_in:,} rows in -> {rows_out:,} out "
        f"({report['retention_pct']}% retained)\n"
        f"      reference split {split_rows['reference']:,} rows, "
        f"benchmark split {split_rows['benchmark']:,} rows\n"
        f"      report -> {results_dir / 'clean_report.json'}"
    )
    return report


# ---------------------------------------------------------------------------
# Reading the clean data back
# ---------------------------------------------------------------------------

def clean_part_paths(split: str, clean_dir: Path = CLEAN_DIR) -> list[Path]:
    if split not in SPLITS:
        raise ValueError(f"split must be one of {SPLITS}, got {split!r}")
    return sorted((clean_dir / split).glob("part_*.parquet"))


def load_split(
    split: str, clean_dir: Path = CLEAN_DIR, max_parts: int | None = None
) -> pd.DataFrame:
    paths = clean_part_paths(split, clean_dir)
    if not paths:
        raise FileNotFoundError(
            f"no clean parts for split {split!r} in {clean_dir} — run `python -m project_b.clean`"
        )
    if max_parts:
        paths = paths[:max_parts]
    return pd.concat([pd.read_parquet(p) for p in paths], ignore_index=True)


def iter_batches(
    split: str = "benchmark",
    batch_size: int = DEFAULT_BATCH_SIZE,
    clean_dir: Path = CLEAN_DIR,
    max_batches: int | None = None,
) -> Iterator[tuple[str, pd.DataFrame]]:
    """Clean batches, in `created_date` order within each weekly part.

    A batch is what the detectors and the injector both work on, and its id is
    derived from the part it came from and its index inside that part — so a
    batch id means the same rows on every run. Batches never straddle two
    weekly parts: a batch is meant to stand in for "one delivery of data", and
    mixing two weeks would hide a date-format switch behind a week boundary.
    """
    produced = 0
    for path in clean_part_paths(split, clean_dir):
        df = pd.read_parquet(path)
        week = path.stem.split("_", 2)[-1]
        for start in range(0, len(df) - batch_size + 1, batch_size):
            batch = df.iloc[start : start + batch_size].reset_index(drop=True)
            yield f"{split}:{week}:{start // batch_size:03d}", batch
            produced += 1
            if max_batches is not None and produced >= max_batches:
                return
        del df


# ---------------------------------------------------------------------------
# Verifying a clean frame
# ---------------------------------------------------------------------------

def verify_clean(df: pd.DataFrame, zip_to_borough: dict[str, str]) -> dict[str, int]:
    """Count violations of the clean guarantees in an already-typed frame.

    `failing_masks` judges the *raw* text extract; this judges the finished
    product. The two are deliberately separate: this one is what the injector
    and every detector are entitled to assume, so it is what the tests check
    and what `build()` re-checks on the data it has just written. An empty
    result is the guarantee; anything else is a bug in the cleaner, not a
    finding about the data.
    """
    v: dict[str, int] = {}
    v["unique_key_not_int"] = int(df["unique_key"].isna().sum())
    v["unique_key_repeated"] = int(df["unique_key"].duplicated().sum())
    for col in schema.DATE_COLUMNS:
        v[f"{col}_not_datetime"] = int(
            0 if pd.api.types.is_datetime64_any_dtype(df[col]) else len(df)
        )
    v["created_date_missing"] = int(df["created_date"].isna().sum())
    v["created_date_outside_2023"] = int(
        (
            (df["created_date"] < pd.Timestamp("2023-01-01"))
            | (df["created_date"] >= pd.Timestamp("2024-01-01"))
        ).sum()
    )
    v["closed_before_created"] = int(
        (df["closed_date"].notna() & (df["closed_date"] < df["created_date"])).sum()
    )
    v["status_unknown"] = int(
        (~df["status"].isin(list(schema.OPEN_STATUSES) + list(schema.TERMINAL_STATUSES))).sum()
    )
    v["borough_not_named"] = int((~df["borough"].isin(schema.BOROUGHS)).sum())
    v["zip_not_five_digits"] = int(
        (~df["incident_zip"].astype("string").str.fullmatch(r"\d{5}").fillna(False)).sum()
    )
    mapped = df["incident_zip"].astype("string").map(zip_to_borough)
    v["zip_disagrees_with_borough"] = int(
        (mapped.notna() & (mapped != df["borough"])).sum()
    )
    v["coordinates_missing"] = int(
        (df["latitude"].isna() | df["longitude"].isna()).sum()
    )
    v["coordinates_outside_box"] = int(
        (
            ~(
                df["latitude"].between(schema.NYC_LAT_MIN, schema.NYC_LAT_MAX)
                & df["longitude"].between(schema.NYC_LON_MIN, schema.NYC_LON_MAX)
            )
        ).sum()
    )
    for col in ("agency", "complaint_type", "descriptor", "resolution_description", "incident_address"):
        v[f"{col}_empty"] = int((df[col].fillna("").astype(str).str.strip() == "").sum())
    v["exact_duplicate_rows"] = int(
        len(df) - len(np.unique(keys.content_hash(df)))
    )
    pii_hits = 0
    for col in schema.FREE_TEXT_COLUMNS:
        text = df[col].fillna("").astype(str)
        for pattern in PATTERNS.values():
            pii_hits += int(text.str.contains(pattern, regex=True, na=False).sum())
    v["personal_data_hits"] = pii_hits
    return {name: count for name, count in v.items() if count}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--raw", type=Path, default=RAW_DIR)
    ap.add_argument("--clean", type=Path, default=CLEAN_DIR)
    ap.add_argument("--out", type=Path, default=RESULTS_DIR)
    ap.add_argument(
        "--limit-parts",
        type=int,
        default=None,
        help="use only the first N weekly parts (development aid; recorded in the report)",
    )
    a = ap.parse_args(argv)
    build(raw_dir=a.raw, clean_dir=a.clean, results_dir=a.out, limit_parts=a.limit_parts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
