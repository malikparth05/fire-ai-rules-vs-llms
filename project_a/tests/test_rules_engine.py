"""Implementation A against the whole case suite.

The expected values come from `oracle.py`, written from the statute before this
engine existed and reading none of its config. Agreement here is two
independent readings of the same provisions landing on the same rupee.
"""
from __future__ import annotations

import csv
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "project_a"))

from rules_engine import compute, load_config          # noqa: E402
from schema import Status, TaxInput                    # noqa: E402

DATA = ROOT / "project_a" / "tests" / "data"
INT_FIELDS = {
    "age", "gross_salary", "basic_salary", "da_forming_part", "hra_received",
    "rent_paid", "deduction_80c", "deduction_80ccd_1b", "premium_80d_self",
    "premium_80d_parents", "medical_80d_self", "medical_80d_parents",
    "preventive_80d", "home_loan_interest",
}
BOOL_FIELDS = {"parents_are_senior", "home_loan_qualifying"}


def row_to_input(row: dict) -> TaxInput:
    kw: dict = {"case_id": row["case_id"], "fy": row["fy"]}
    for key, raw in row.items():
        if key in INT_FIELDS:
            kw[key] = int(raw) if raw not in ("", None) else (
                None if key == "gross_salary" else 0)
            if key == "age" and raw in ("", None):
                kw[key] = None
        elif key in BOOL_FIELDS:
            kw[key] = raw == "True"
        elif key == "city":
            kw[key] = raw
    return TaxInput(**kw)


def load_rows() -> list[dict]:
    with (DATA / "cases.csv").open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


ROWS = load_rows()
VALID = [r for r in ROWS if r["category"] != "invalid_input"]
INVALID = [r for r in ROWS if r["category"] == "invalid_input"]
WARNING_ROWS = [r for r in ROWS if r.get("expected_warning_codes")]


@pytest.fixture(scope="module")
def cfg():
    return load_config("2024-25")


@pytest.mark.parametrize("row", VALID, ids=[r["case_id"] for r in VALID])
def test_rupee_exact_against_the_oracle(row, cfg):
    out = compute(row_to_input(row), cfg)
    assert out.status is Status.OK, (row["case_id"],
                                     [i.code for i in out.issues])
    assert out.old.tax_payable == int(row["expected_tax_old"]), (
        f"{row['case_id']} old regime: {row['note']}")
    assert out.new.tax_payable == int(row["expected_tax_new"]), (
        f"{row['case_id']} new regime: {row['note']}")
    assert out.old.total_income == int(row["expected_total_income_old"])
    assert out.new.total_income == int(row["expected_total_income_new"])
    assert out.recommended_regime == row["expected_recommended_regime"]


@pytest.mark.parametrize("row", INVALID, ids=[r["case_id"] for r in INVALID])
def test_invalid_input_is_refused_with_the_right_code(row, cfg):
    out = compute(row_to_input(row), cfg)
    assert out.status is Status.VALIDATION_ERROR, row["case_id"]
    assert not out.has_tax_figure, "a refused case must carry no tax figure"
    codes = {i.code for i in out.issues}
    assert row["expected_error_code"] in codes, (
        f"{row['case_id']}: expected {row['expected_error_code']}, got {sorted(codes)}")


@pytest.mark.parametrize("row", WARNING_ROWS,
                         ids=[r["case_id"] for r in WARNING_ROWS])
def test_statutory_caps_warn_but_still_compute(row, cfg):
    """An over-claim the statute simply caps must not be refused.

    s.80D(2) allows the premium "as does not exceed in the aggregate twenty-five
    thousand rupees", so capping is the law, not a guess. The engine computes,
    warns, and says in the breakdown what it ignored.
    """
    out = compute(row_to_input(row), cfg)
    assert out.status is Status.OK, [i.code for i in out.issues]
    assert out.has_tax_figure
    codes = {i.code for i in out.issues}
    for expected in row["expected_warning_codes"].split(";"):
        assert expected in codes, (row["case_id"], sorted(codes))
    assert all(i.severity == "warning" for i in out.issues), \
        [(i.code, i.severity) for i in out.issues]


def test_every_breakdown_line_cites_a_registered_clause(cfg):
    unknown: set[str] = set()
    for row in VALID:
        out = compute(row_to_input(row), cfg)
        for result in (out.old, out.new):
            for line in result.lines:
                if not cfg.clause_exists(line.clause_id):
                    unknown.add(line.clause_id)
    assert not unknown, f"unregistered clause ids emitted: {sorted(unknown)}"


def test_engine_is_deterministic_over_ten_runs(cfg):
    """PDF Task 4 asks whether the result repeats. For rules it must, exactly."""
    import json
    for row in VALID[::20]:
        inp = row_to_input(row)
        shots = {json.dumps(compute(inp, cfg).as_dict(), sort_keys=True)
                 for _ in range(10)}
        assert len(shots) == 1, f"{row['case_id']} not deterministic"


def test_no_tax_figure_survives_a_validation_failure(cfg):
    out = compute(TaxInput(case_id="guard", gross_salary=None, age=30), cfg)
    assert out.old is None and out.new is None
    assert out.recommended_regime is None
