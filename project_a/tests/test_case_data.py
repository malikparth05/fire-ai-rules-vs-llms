"""Integrity checks on the Project A test data itself.

These run with no Gemini key and no engine. They exist because the test suite is
the deliverable here - if the suite is malformed or cites a clause that does not
exist, every later measurement is built on sand.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "project_a" / "tests" / "data"
CONFIG = ROOT / "project_a" / "config" / "fy_2024_25.yaml"
SOURCES = ROOT / "project_a" / "sources"


@pytest.fixture(scope="module")
def rows() -> list[dict]:
    with (DATA / "cases.csv").open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


@pytest.fixture(scope="module")
def detail() -> dict:
    return json.loads((DATA / "cases_detail.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def nl() -> dict:
    return json.loads((DATA / "nl_cases.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def config() -> dict:
    return yaml.safe_load(CONFIG.read_text(encoding="utf-8"))


# --- volume the assignment asks for ---------------------------------------
def test_at_least_200_cases(rows):
    assert len(rows) >= 200, f"PDF Task 1 requires 200+; found {len(rows)}"


def test_at_least_60_worked_cases(detail):
    assert detail["case_count"] >= 60, detail["case_count"]


def test_exactly_50_nl_cases(nl):
    assert nl["case_count"] == 50, nl["case_count"]


# --- shape -----------------------------------------------------------------
def test_case_ids_unique(rows):
    ids = [r["case_id"] for r in rows]
    assert len(ids) == len(set(ids))


def test_every_valid_case_has_both_regimes_and_a_recommendation(rows):
    for r in rows:
        if r["category"] == "invalid_input":
            continue
        assert r["expected_tax_old"] != "", r["case_id"]
        assert r["expected_tax_new"] != "", r["case_id"]
        assert r["expected_recommended_regime"] in ("old", "new"), r["case_id"]


def test_every_invalid_case_has_an_error_code_and_no_tax(rows):
    invalid = [r for r in rows if r["category"] == "invalid_input"]
    assert invalid, "no invalid-input cases"
    for r in invalid:
        assert r["expected_error_code"], r["case_id"]
        assert r["expected_tax_old"] == "", r["case_id"]
        assert r["expected_tax_new"] == "", r["case_id"]


def test_recommendation_matches_the_lower_tax(rows):
    for r in rows:
        if r["category"] == "invalid_input":
            continue
        old, new = int(r["expected_tax_old"]), int(r["expected_tax_new"])
        expected = "old" if old < new else "new"   # tie -> new, ASSUMPTIONS.md 11.4
        assert r["expected_recommended_regime"] == expected, r["case_id"]


def test_tax_is_a_multiple_of_ten(rows):
    """s.288B rounds the amount payable to the nearest Rs 10."""
    for r in rows:
        if r["category"] == "invalid_input":
            continue
        for col in ("expected_tax_old", "expected_tax_new"):
            assert int(r[col]) % 10 == 0, (r["case_id"], col, r[col])


def test_total_income_is_a_multiple_of_ten(rows):
    """s.288A rounds total income to the nearest Rs 10."""
    for r in rows:
        if r["category"] == "invalid_input":
            continue
        for col in ("expected_total_income_old", "expected_total_income_new"):
            assert int(r[col]) % 10 == 0, (r["case_id"], col, r[col])


# --- coverage the assignment names ----------------------------------------
REQUIRED_CATEGORIES = {
    "old_slab_boundary", "new_slab_boundary", "rebate_threshold",
    "surcharge_threshold", "deduction_cap", "hra_condition", "home_loan_cap",
    "age_band", "income_spread", "rounding_edge", "invalid_input",
    "regime_crossover", "contradiction_warning",
}


def test_all_coverage_categories_present(rows):
    found = {r["category"] for r in rows}
    assert REQUIRED_CATEGORIES <= found, REQUIRED_CATEGORIES - found


def test_warning_cases_are_computable_and_name_their_codes(rows):
    warned = [r for r in rows if r["expected_warning_codes"]]
    assert warned, "no cases exercise the warning path"
    for r in warned:
        assert r["category"] != "invalid_input", r["case_id"]
        assert r["expected_tax_old"] != "", r["case_id"]


def test_all_three_age_bands_appear(rows):
    ages = {int(r["age"]) for r in rows if r["age"] not in ("", None)}
    assert any(a < 60 for a in ages)
    assert any(60 <= a < 80 for a in ages)
    assert any(a >= 80 for a in ages)


def test_every_surcharge_threshold_is_tested_both_sides(rows):
    tis = {int(r["expected_total_income_old"]) for r in rows
           if r["category"] != "invalid_input"}
    for threshold in (5_000_000, 10_000_000, 20_000_000, 50_000_000):
        assert any(t < threshold for t in tis), threshold
        assert any(t > threshold for t in tis), threshold
        assert threshold in tis, f"no case exactly on {threshold}"


# --- clause traceability ---------------------------------------------------
def test_every_cited_clause_exists_in_the_config_registry(detail, config):
    registry = set(config["clause_registry"])
    cited = {c for case in detail["cases"] for c in case["clauses_cited"]}
    unknown = cited - registry
    assert not unknown, f"clauses cited but not in clause_registry: {sorted(unknown)}"


def test_every_registry_extract_file_exists(config):
    missing = []
    for cid, meta in config["clause_registry"].items():
        if not (SOURCES / "extracts" / meta["extract"]).exists():
            missing.append((cid, meta["extract"]))
    assert not missing, missing


def test_source_metadata_hashes_match_the_extract_files():
    meta = json.loads((SOURCES / "METADATA.json").read_text(encoding="utf-8"))
    import hashlib
    bad = []
    for ex in meta["extracts"]:
        path = SOURCES / ex["file"].replace("extracts/", "extracts/")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != ex["sha256"]:
            bad.append(ex["file"])
    assert not bad, f"extract files changed since METADATA.json was written: {bad}"


# --- NL cases --------------------------------------------------------------
def test_nl_cases_cover_the_required_styles_and_formats(nl):
    styles = nl["style_counts"]
    assert styles.get("hinglish", 0) >= 10, styles
    assert styles.get("english", 0) >= 10, styles
    formats = nl["format_counts"]
    for required in ("annual_gross", "monthly", "lpa", "ctc", "in_hand"):
        assert formats.get(required, 0) >= 1, (required, formats)


def test_nl_clarify_cases_have_questions_and_no_expected_fields(nl):
    for case in nl["cases"]:
        if case["expected_outcome"] == "clarify":
            assert case["expected_clarifying_questions"], case["case_id"]
            assert case["expected_fields"] == {}, case["case_id"]
        else:
            assert case["expected_fields"], case["case_id"]
            assert case["expected_clarifying_questions"] == [], case["case_id"]


def test_ctc_and_in_hand_descriptions_always_clarify(nl):
    """CTC and in-hand pay are not gross salary, so guessing is never acceptable."""
    for case in nl["cases"]:
        if case["salary_format"] in ("ctc", "in_hand"):
            assert case["expected_outcome"] == "clarify", case["case_id"]


def test_contradictory_cases_are_labelled_and_clarify(nl):
    contradictory = [c for c in nl["cases"] if "contradiction" in c]
    assert len(contradictory) >= 10, len(contradictory)
    for case in contradictory:
        assert case["expected_outcome"] == "clarify", case["case_id"]


# --- nothing is marked verified by a human --------------------------------
def test_no_case_claims_human_verification(rows, detail, nl):
    for r in rows:
        assert r["verification_status"] == "hand_worked_ai", r["case_id"]
    for c in detail["cases"]:
        assert c["verification_status"] == "hand_worked_ai", c["case_id"]
    for c in nl["cases"]:
        assert c["verification_status"] == "hand_worked_ai", c["case_id"]


def test_calculator_check_covers_every_worksheet_case():
    """Every case in cases.csv has a recorded reading, or the check is not done.

    This replaces an earlier test that asserted results.csv stayed empty. The
    check has since been run, so what needs pinning is no longer "nobody has
    claimed to do this" but "nobody can claim to have done more of it than
    they did": a partially filled results.csv must fail rather than read as a
    completed 30-case check.
    """
    import csv

    base = ROOT / "project_a" / "calculator_check"
    results = list(csv.DictReader((base / "results.csv").open(encoding="utf-8")))
    if not results:
        return                     # not completed; run_all.py reports it as such

    wanted = {r["check_id"] for r in
              csv.DictReader((base / "cases.csv").open(encoding="utf-8"))}
    got = {r["check_id"] for r in results}
    assert got == wanted, f"missing readings for {sorted(wanted - got)}"
    for row in results:
        assert "old=" in row["calculator_result"], row["check_id"]
        assert "new=" in row["calculator_result"], row["check_id"]


def test_calculator_check_divergences_are_recomputed_not_replayed():
    """The verifier recomputes our side; it never trusts a stored verdict."""
    import importlib.util

    path = ROOT / "project_a" / "calculator_check" / "verify.py"
    spec = importlib.util.spec_from_file_location("_calc_verify", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    report = module.run()
    if report["status"] == "not_completed":
        return
    assert report["regime_figures_compared"] == report["cases"] * 2
    assert report["agree"] + report["diverge"] == report["regime_figures_compared"]
    # Every divergence recorded must still be a real divergence today.
    for d in report["divergences"]:
        assert d["calculator"] != d["repo"], d["check_id"]
