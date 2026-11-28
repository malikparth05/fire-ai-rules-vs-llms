"""Tests for the raw-data profiler and for the download module's pure parts.

The profiler's job is to count things and to state the denominator it counted
against, so that is what these tests check: that each finding counts the rows
that were planted, that the three `kind`s are kept apart, and that the
cross-part duplicate machinery confirms its candidates instead of trusting a
hash.
"""
from __future__ import annotations

import json

import pandas as pd
import pytest

from project_b import profile
from project_b.data import download
from project_b.tests import fixtures


# ---------------------------------------------------------------------------
# Date-shape classification — the basis of problem type (c)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "value,shape",
    [
        ("2023-01-01T00:32:00.000", "canonical ISO .mmm"),
        ("2023-01-01T00:32:00", "ISO, no millis"),
        ("2023-01-01 00:32:00", "ISO, space separator"),
        ("2023-01-01", "date only, ISO"),
        ("01/01/2023 12:32:00 AM", "US slash M/D/Y"),
        ("1/1/2023", "US slash M/D/Y"),
        ("01-01-2023 00:32", "D-M-Y dashes"),
        ("1672533120", "unix seconds"),
        ("1672533120000", "unix millis"),
        ("", "empty"),
        ("   ", "empty"),
        ("not a date", "other"),
    ],
)
def test_date_shapes(value, shape):
    assert profile.classify_date_format(value) == shape


def test_a_format_switch_shows_up_as_a_second_shape():
    values = ["2023-01-01T00:00:00.000"] * 8 + ["01/01/2023 12:00:00 AM"] * 2
    shapes = {profile.classify_date_format(v) for v in values}
    assert shapes == {"canonical ISO .mmm", "US slash M/D/Y"}


# ---------------------------------------------------------------------------
# The profiler on a frame with known contents
# ---------------------------------------------------------------------------

@pytest.fixture(scope="module")
def report(tmp_path_factory):
    frame, planted = fixtures.raw_frame()
    raw_dir = tmp_path_factory.mktemp("raw")
    frame.to_parquet(raw_dir / "part_000_2023-03-01.parquet", index=False)
    (raw_dir / "METADATA.json").write_text(
        json.dumps(
            {
                "rows_reported_by_socrata": len(frame),
                "is_full_extract": True,
                "retrieved_at_utc": "test",
                "dataset_rows_updated_at": "test",
            }
        )
    )
    out_dir = tmp_path_factory.mktemp("out")
    return profile.profile(raw_dir=raw_dir, out_dir=out_dir), planted, frame


def finding(report, id_):
    return next(f for f in report["findings"] if f["id"] == id_)


def test_every_finding_carries_a_denominator_and_a_method(report):
    rep, _, _ = report
    for f in rep["findings"]:
        assert f["denominator"] > 0, f["id"]
        assert f["method"].strip(), f["id"]
        assert f["kind"] in {"defect", "known_unknown", "shape"}, f["id"]
        if f["rate"] is not None:
            assert 0.0 <= f["rate"] <= 1.0, f["id"]


def test_counts_match_the_planted_defects(report):
    rep, planted, _ = report
    assert finding(rep, "P04")["count"] == len(planted["closed_date_before_created_date"])
    assert finding(rep, "P06")["count"] == len(planted["resolution_text_contradicts_status"])
    assert finding(rep, "P12")["count"] == len(planted["incident_zip_not_five_digits"])
    assert finding(rep, "P08")["count"] == len(planted["exact_duplicate_row"])
    assert finding(rep, "P03")["count"] == len(planted["created_date_outside_2023"])


def test_unspecified_borough_is_a_known_unknown_not_a_defect(report):
    rep, _, _ = report
    p13 = finding(rep, "P13")
    assert p13["kind"] == "known_unknown"
    assert p13["count"] == 1


def test_date_format_variants_are_reported(report):
    rep, _, _ = report
    p02 = finding(rep, "P02.1")  # created_date
    assert p02["count"] == 1  # the planted US-slash row
    assert p02["detail"]["US slash M/D/Y"] == 1


def test_exact_duplicates_are_confirmed_field_by_field(report):
    rep, _, _ = report
    p08 = finding(rep, "P08")
    assert p08["detail"]["groups_confirmed"] == 1
    assert p08["detail"]["hash_collisions_rejected"] == 0
    assert p08["examples"], "a confirmed duplicate must come with evidence"


def test_personal_data_examples_are_redacted(report):
    rep, _, _ = report
    p17 = finding(rep, "P17")
    assert p17["count"] >= 1
    blob = json.dumps(p17)
    assert "555-0188" not in blob, "a real-looking phone number reached the report"
    assert "redacted" in blob


def test_coordinate_detail_separates_the_failure_modes(report):
    rep, _, _ = report
    detail = finding(rep, "P10")["detail"]
    assert detail["zeroed"] == 1
    assert detail["outside_nyc_box"] == 2  # the zeroed pair and the London pair
    assert detail["swap_shaped"] == 0


def test_markdown_renders_every_finding(report):
    rep, _, _ = report
    text = profile.render_markdown(rep)
    for f in rep["findings"]:
        assert f["id"] in text
        assert f["title"] in text


def test_profiling_an_empty_directory_fails_loudly(tmp_path):
    with pytest.raises(FileNotFoundError):
        profile.profile(raw_dir=tmp_path, out_dir=tmp_path)


# ---------------------------------------------------------------------------
# download.py — the parts that need no network
# ---------------------------------------------------------------------------

def test_where_clause_covers_exactly_one_calendar_year():
    where = download.where_for_year(2023)
    assert "created_date >= '2023-01-01T00:00:00'" in where
    assert "created_date < '2024-01-01T00:00:00'" in where


def test_windows_tile_the_year_without_gaps_or_overlap():
    from datetime import date

    windows = download._windows(date(2023, 1, 1), date(2024, 1, 1), 7)
    assert windows[0][0] == date(2023, 1, 1)
    assert windows[-1][1] == date(2024, 1, 1)
    for (_, end), (start, _) in zip(windows, windows[1:]):
        assert end == start
    assert sum((e - s).days for s, e in windows) == 365


def test_column_subset_covers_every_problem_type():
    needed = {
        "unique_key", "created_date", "closed_date", "agency", "complaint_type",
        "descriptor", "incident_zip", "incident_address", "status",
        "resolution_description", "borough", "latitude", "longitude",
    }
    assert needed <= set(download.COLUMNS)


def test_missing_metadata_fails_loudly(tmp_path):
    with pytest.raises(FileNotFoundError):
        download.load_metadata(tmp_path)
