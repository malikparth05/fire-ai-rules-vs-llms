"""Tests for the clean baseline.

The central test is `test_every_check_fires_on_exactly_the_planted_rows`: the
raw fixture plants one defect per named check, and each check must flag those
rows and no others. That is what stops the clean definition from drifting —
a check that silently stopped matching would otherwise show up only as a
strange detection rate three stages later, and a check that matched too much
would quietly shrink the baseline.
"""
from __future__ import annotations

import pandas as pd
import pytest

from project_b import clean, keys, schema
from project_b.tests import fixtures


@pytest.fixture(scope="module")
def raw():
    return fixtures.raw_frame()


@pytest.fixture(scope="module")
def scan(raw):
    frame, _ = raw
    return _scan_of(frame)


def _scan_of(frame: pd.DataFrame) -> clean.GlobalScan:
    """`clean.scan_global` without going through Parquet files."""
    import numpy as np

    key_ints = keys.unique_key_ints(frame)
    content = keys.content_hash(frame)
    group = keys.near_dup_group_hash(frame)
    when = keys.created_epoch_seconds(frame)
    pairs = keys.near_duplicate_pairs(group, when, key_ints)
    return clean.GlobalScan(
        repeated_unique_keys=set(keys.repeated_values(key_ints).tolist()),
        repeated_content_hashes=set(keys.repeated_values(content).tolist()),
        near_duplicate_keys={k for a, b, _ in pairs for k in (a, b)},
        zip_to_borough=dict(fixtures.FIXTURE_ZIP_TO_BOROUGH),
        ambiguous_zips={},
        near_duplicate_pairs=len(pairs),
    )


def test_every_check_fires_on_exactly_the_planted_rows(raw, scan):
    frame, planted = raw
    masks = clean.failing_masks(frame, scan)
    keys_text = frame["unique_key"].astype(str)

    for check, expected_keys in planted.items():
        flagged = set(keys_text[masks[check]])
        assert flagged == set(expected_keys), (
            f"{check}: flagged {sorted(flagged)}, planted {sorted(expected_keys)}"
        )


def test_no_check_is_missing_from_the_report_order(raw, scan):
    frame, _ = raw
    masks = clean.failing_masks(frame, scan)
    assert list(masks) == list(clean.CHECK_ORDER)


def test_planted_defects_cover_most_checks(raw):
    """A reminder in test form: a check with no planted row is untested."""
    _, planted = raw
    uncovered = set(clean.CHECK_ORDER) - set(planted)
    # These four cannot be planted in a small text fixture: a repeated
    # unique_key is global, and the three "not canonical" variants for
    # resolution_action_updated_date / ambiguous ZIP need a whole extract to
    # be meaningful. They are exercised on the real data instead, and their
    # counts appear in clean_report.json.
    assert uncovered <= {
        "unique_key_repeated",
        "resolution_updated_not_canonical",
        "incident_zip_ambiguous_borough",
    }, uncovered


def test_clean_rows_survive_every_check(raw, scan):
    """The 40 fixture rows that were not tampered with must all be kept."""
    frame, planted = raw
    planted_keys = {k for group in planted.values() for k in group}
    masks = clean.failing_masks(frame, scan)
    any_fail = pd.Series(False, index=frame.index)
    for mask in masks.values():
        any_fail |= mask
    survivors = set(frame["unique_key"].astype(str)[~any_fail])
    expected = set(frame["unique_key"].astype(str)) - planted_keys
    assert survivors == expected


# ---------------------------------------------------------------------------
# Splits
# ---------------------------------------------------------------------------

def test_split_is_stable_and_not_salted():
    """Python's `hash()` is salted per process; this must not be."""
    assert clean.split_for_key(70000000) == clean.split_for_key("70000000")
    assert clean.split_for_key(70000000) == clean.split_for_key(70000000)
    assigned = [clean.split_for_key(k) for k in range(70_000_000, 70_002_000)]
    reference_share = assigned.count("reference") / len(assigned)
    assert reference_share == pytest.approx(clean.REFERENCE_SHARE_PCT / 100, abs=0.04)


def test_splits_do_not_overlap():
    batch = fixtures.clean_batch()
    assigned = clean.split_series(batch["unique_key"])
    in_reference = set(batch["unique_key"][assigned == "reference"])
    in_benchmark = set(batch["unique_key"][assigned == "benchmark"])
    assert not in_reference & in_benchmark
    assert len(in_reference) + len(in_benchmark) == len(batch)


# ---------------------------------------------------------------------------
# Normalisation and typing
# ---------------------------------------------------------------------------

def test_normalise_strips_and_collapses_whitespace():
    frame = pd.DataFrame(
        {
            "descriptor": ["Noise:  lawn care", " Loud Music ", "Pothole"],
            "complaint_type": ["Noise", "Noise", "Street Condition"],
            "unique_key": ["1", "2", "3"],
        }
    )
    out, changed = clean.normalise(frame)
    assert list(out["descriptor"]) == ["Noise: lawn care", "Loud Music", "Pothole"]
    assert changed == 2
    # The input is untouched.
    assert frame["descriptor"].iat[0] == "Noise:  lawn care"


def test_cast_types_gives_real_types(raw):
    frame, planted = raw
    good = frame[~frame["unique_key"].isin(
        [k for group in planted.values() for k in group]
    )]
    typed = clean.cast_types(good)
    assert typed["unique_key"].dtype == "int64"
    assert pd.api.types.is_datetime64_any_dtype(typed["created_date"])
    assert typed["latitude"].dtype == "float64"
    assert typed["borough"].dtype.name == "string"


def test_verify_clean_is_silent_on_a_clean_frame():
    batch = fixtures.clean_batch()
    assert clean.verify_clean(batch, fixtures.FIXTURE_ZIP_TO_BOROUGH) == {}


def test_verify_clean_catches_a_broken_frame():
    batch = fixtures.clean_batch()
    broken = batch.copy()
    broken.loc[0, "closed_date"] = broken.loc[0, "created_date"] - pd.Timedelta(hours=1)
    broken.loc[1, "borough"] = "Unspecified"
    broken.loc[2, "latitude"] = 51.5
    violations = clean.verify_clean(broken, fixtures.FIXTURE_ZIP_TO_BOROUGH)
    assert violations["closed_before_created"] == 1
    assert violations["borough_not_named"] == 1
    assert violations["coordinates_outside_box"] == 1


# ---------------------------------------------------------------------------
# Batching
# ---------------------------------------------------------------------------

def test_iter_batches_yields_whole_batches_in_time_order(tmp_path):
    batch = fixtures.clean_batch(n_rows=250)
    part_dir = tmp_path / "benchmark"
    part_dir.mkdir(parents=True)
    batch.to_parquet(part_dir / "part_000_2023-03-01.parquet", index=False)

    produced = list(clean.iter_batches("benchmark", batch_size=100, clean_dir=tmp_path))
    assert [len(b) for _, b in produced] == [100, 100]  # the 50-row remainder is dropped
    assert [bid for bid, _ in produced] == [
        "benchmark:2023-03-01:000",
        "benchmark:2023-03-01:001",
    ]
    for _, part in produced:
        assert part["created_date"].is_monotonic_increasing
    # Batch ids are stable across runs.
    again = list(clean.iter_batches("benchmark", batch_size=100, clean_dir=tmp_path))
    assert [bid for bid, _ in again] == [bid for bid, _ in produced]
    assert produced[0][1].equals(again[0][1])


def test_iter_batches_rejects_an_unknown_split(tmp_path):
    with pytest.raises(ValueError):
        clean.clean_part_paths("holdout", tmp_path)


def test_missing_clean_data_fails_loudly(tmp_path):
    with pytest.raises(FileNotFoundError):
        clean.load_split("benchmark", clean_dir=tmp_path)
