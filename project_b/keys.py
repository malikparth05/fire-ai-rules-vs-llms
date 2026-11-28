"""One definition each of "same row", "same request" and "when", shared by the
profiler, the clean baseline, the injector's self-check and the duplicate
detectors.

This module exists because those four places must not disagree. If the
profiler counted duplicates one way and the detector another, the measured
detection rate would be an artefact of the mismatch rather than of the
detector, and nothing in the results table would mean what it says.

Two deliberate choices:

*   **Exact duplicate** = identical in every column except `unique_key`. Two
    rows that differ only by their key are the same report filed twice, which
    is what problem type (e) is. Compared by a 64-bit hash for speed, and the
    callers that report counts re-read the candidate rows and compare the
    actual values, because a hash collision would otherwise be reported as a
    duplicate.
*   **Near-duplicate group** = same agency, complaint type, descriptor,
    address and borough, with the text upper-cased so that a case change does
    not hide the match. Rows with an empty address are excluded from grouping
    (`group == 0`): an empty address would collide thousands of unrelated rows
    into one group and invent near-duplicates that are not in the data.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from project_b import schema

# Rows this far apart or less, inside one near-duplicate group, are a candidate
# pair. One hour: long enough to catch a resubmission, short enough that two
# genuine complaints about one address usually fall outside it.
NEAR_DUP_WINDOW_SECONDS = 3600

NEAR_DUP_GROUP_COLUMNS = (
    "agency",
    "complaint_type",
    "descriptor",
    "incident_address",
    "borough",
)

# Group hash reserved for "not groupable" (empty address).
NO_GROUP = np.uint64(0)


def as_text(df: pd.DataFrame, column: str) -> pd.Series:
    """A column as stripped text, with nulls as the empty string."""
    return df[column].fillna("").astype(str).str.strip()


def content_hash(df: pd.DataFrame) -> np.ndarray:
    """64-bit hash of every column except `unique_key`, one value per row."""
    content_cols = [c for c in df.columns if c != "unique_key"]
    return pd.util.hash_pandas_object(
        df[content_cols].fillna(""), index=False
    ).to_numpy()


def near_dup_group_hash(df: pd.DataFrame) -> np.ndarray:
    """64-bit group hash per row; `NO_GROUP` where the address is empty."""
    address = as_text(df, "incident_address")
    frame = pd.DataFrame(
        {
            col: (
                as_text(df, col).str.upper()
                if col in ("descriptor", "incident_address")
                else as_text(df, col)
            )
            for col in NEAR_DUP_GROUP_COLUMNS
        }
    )
    hashes = pd.util.hash_pandas_object(frame, index=False).to_numpy()
    return np.where(address.to_numpy() != "", hashes, NO_GROUP)


def created_epoch_seconds(df: pd.DataFrame) -> np.ndarray:
    """`created_date` as epoch seconds, or -1 where it does not parse.

    Parsed with the canonical format only. A value in some other format is
    deliberately treated as unparseable here rather than guessed at, because
    guessing is what a date-format switch exploits.
    """
    parsed = pd.to_datetime(
        as_text(df, "created_date"),
        format=schema.CANONICAL_DATE_FORMAT,
        errors="coerce",
    )
    seconds = parsed.astype("int64") // 10**9
    return seconds.where(parsed.notna(), -1).to_numpy()


def unique_key_ints(df: pd.DataFrame) -> np.ndarray:
    """`unique_key` as int64, or -1 where it is missing or not a number."""
    return (
        pd.to_numeric(as_text(df, "unique_key"), errors="coerce")
        .fillna(-1)
        .astype("int64")
        .to_numpy()
    )


def repeated_values(values: np.ndarray) -> np.ndarray:
    """The distinct values that occur more than once."""
    if values.size == 0:
        return values
    uniq, counts = np.unique(values, return_counts=True)
    return uniq[counts > 1]


def near_duplicate_pairs(
    group: np.ndarray,
    when: np.ndarray,
    key: np.ndarray,
    window_seconds: int = NEAR_DUP_WINDOW_SECONDS,
) -> list[tuple[int, int, int]]:
    """Candidate pairs `(earlier_key, later_key, seconds_apart)`.

    Candidates only. Whether a pair is really one report filed twice, rather
    than two genuine complaints about the same address within the hour, cannot
    be settled without reading the rows — which is the whole reason problem
    type (f) is worth measuring an LLM on.
    """
    keep = (group != NO_GROUP) & (when >= 0)
    g, t, k = group[keep], when[keep], key[keep]
    if g.size < 2:
        return []
    order = np.lexsort((t, g))
    g, t, k = g[order], t[order], k[order]
    same_group = g[1:] == g[:-1]
    delta = t[1:] - t[:-1]
    near = same_group & (delta <= window_seconds) & (k[1:] != k[:-1])
    return [
        (int(k[i]), int(k[i + 1]), int(delta[i])) for i in np.flatnonzero(near)
    ]
