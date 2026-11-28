"""Tests for the learned reference tables.

The property that matters most here is the split discipline: the tables are
built from the clean `reference` split and used to judge the `benchmark`
split. `test_reference_build_reads_only_the_reference_split` is what keeps
that honest — if `build()` ever started reading benchmark rows, every
false-alarm rate in RESULTS_B.md would be optimistic and nothing else would
complain.
"""
from __future__ import annotations

import json

import pandas as pd
import pytest

from project_b import clean, reference
from project_b.tests import fixtures


def test_reference_lookups(ref=None):
    ref = ref or fixtures.reference()
    assert ref.pair_is_known("Noise - Residential", "Loud Music/Party")
    assert not ref.pair_is_known("Noise - Residential", "Pothole")
    assert ref.boroughs_by_zip["11201"] == "BROOKLYN"
    assert "10001" in ref.zips_by_borough["MANHATTAN"]
    assert ref.exclusive_descriptors["Pothole"] == "Street Condition"
    assert ref.templates["terminal"]


def test_every_borough_has_zips_so_a_mismatch_is_always_possible():
    ref = fixtures.reference()
    for borough, zips in ref.zips_by_borough.items():
        assert zips, borough
    assert len(ref.zips_by_borough) >= 2


@pytest.fixture
def clean_splits(tmp_path):
    """A clean reference split and a benchmark split with disjoint contents."""
    batch = fixtures.clean_batch(n_rows=600)
    assigned = clean.split_series(batch["unique_key"])
    for split in clean.SPLITS:
        (tmp_path / split).mkdir(parents=True)
        part = batch[assigned.to_numpy() == split]
        part.to_parquet(tmp_path / split / "part_000_2023-03-01.parquet", index=False)
    # Something that appears ONLY in the benchmark split, so the test can see
    # whether build() read it.
    benchmark_path = tmp_path / "benchmark" / "part_000_2023-03-01.parquet"
    benchmark = pd.read_parquet(benchmark_path)
    benchmark.loc[benchmark.index[:10], "descriptor"] = "BENCHMARK ONLY DESCRIPTOR"
    benchmark.to_parquet(benchmark_path, index=False)
    return tmp_path


def test_reference_build_reads_only_the_reference_split(clean_splits, tmp_path):
    out = tmp_path / "ref"
    tables = reference.build(clean_dir=clean_splits, out_dir=out)

    assert tables["built_from"]["split"] == "reference"
    blob = json.dumps(tables)
    assert "BENCHMARK ONLY DESCRIPTOR" not in blob, (
        "the reference tables were built from benchmark rows — every "
        "false-alarm rate measured against them would be optimistic"
    )
    assert (out / "reference_tables.json").exists()


def test_pair_threshold_excludes_rare_pairs(clean_splits, tmp_path):
    """A pair below the threshold is left out, and the count is reported."""
    part = clean_splits / "reference" / "part_000_2023-03-01.parquet"
    frame = pd.read_parquet(part)
    frame.loc[frame.index[0], "descriptor"] = "SEEN ONCE ONLY"
    frame.to_parquet(part, index=False)

    tables = reference.build(clean_dir=clean_splits, out_dir=tmp_path / "ref2")
    assert "Noise - Residential||SEEN ONCE ONLY" not in tables["allowed_pairs"]
    assert tables["pairs_below_threshold"] >= 1
    assert tables["thresholds"]["min_pair_rows"] == reference.MIN_PAIR_ROWS


def test_reference_load_fails_loudly_without_the_tables(tmp_path):
    with pytest.raises(FileNotFoundError):
        reference.Reference.load(reference_dir=tmp_path, clean_dir=tmp_path)


def test_build_fails_loudly_without_clean_data(tmp_path):
    with pytest.raises(FileNotFoundError):
        reference.build(clean_dir=tmp_path, out_dir=tmp_path)
