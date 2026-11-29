"""Build the 30-case worksheet for the official-calculator check.

The assignment requires at least 30 cases checked against the Income Tax
Department's own calculator. This script only prepares the worksheet: it does
not visit the calculator and makes no claim about what the calculator returns.
The check itself was run on 2026-11-29 and its readings are in `results.csv`;
`verify.py` re-derives the comparison from them.

Regenerating `cases.csv` after that check would invalidate the readings, so
this script refuses to overwrite a `results.csv` that already has rows.

Run: python project_a/calculator_check/build_checklist.py
Out: project_a/calculator_check/cases.csv    - what to type in, and what we expect
     project_a/calculator_check/results.csv  - headers only, if not already filled
"""
from __future__ import annotations

import csv
import logging
from pathlib import Path

log = logging.getLogger(__name__)
HERE = Path(__file__).resolve().parent
CASES = HERE.parent / "tests" / "data" / "cases.csv"

# 30 cases, chosen to span what the assignment names: both regimes, a range of
# incomes, every slab threshold family, the rebate, each deduction, HRA, the
# home-loan cap, surcharge and marginal relief.
WANTED: list[tuple[str, str]] = [
    ("OSB-002", "old-regime 2,50,000 threshold, exactly on it"),
    ("OSB-005", "old-regime 5,00,000 threshold, exactly on it"),
    ("OSB-008", "old-regime 10,00,000 threshold, exactly on it"),
    ("OSB-011", "senior citizen 3,00,000 threshold"),
    ("OSB-020", "super senior 5,00,000 threshold"),
    ("NSB-002", "new-regime 3,00,000 threshold"),
    ("NSB-005", "new-regime 7,00,000 threshold"),
    ("NSB-008", "new-regime 10,00,000 threshold"),
    ("NSB-011", "new-regime 12,00,000 threshold"),
    ("NSB-014", "new-regime 15,00,000 threshold"),
    ("RT-003", "old-regime s.87A rebate, exactly at 5,00,000"),
    ("RT-005", "old-regime s.87A, just over - the cliff"),
    ("RT-009", "new-regime s.87A, exactly at 7,00,000"),
    ("RT-015", "new-regime s.87A marginal relief, inside the band"),
    ("RT-019", "new-regime s.87A, just past the relief band"),
    ("DC-003", "s.80C exactly at the 1,50,000 cap"),
    ("DC-008", "s.80CCD(1B) exactly at the 50,000 cap"),
    ("DC-011", "s.80C and s.80CCD(1B) both maxed"),
    ("DC-013", "s.80D: non-senior self with senior-citizen parents (75,000)"),
    ("DC-014", "s.80D at the 1,00,000 maximum, senior self and senior parents"),
    ("HC-002", "HRA where limb (b) binds, metro"),
    ("HC-004", "HRA where limb (c) binds, non-metro at 40%"),
    ("HC-005", "HRA with nil rent - exemption should be nil"),
    ("HLC-006", "home-loan interest exactly at 2,00,000"),
    ("HLC-010", "non-qualifying loan, 30,000 cap"),
    ("ST-002", "surcharge threshold 50,00,000, exactly on it"),
    ("ST-004", "surcharge marginal relief just above 50,00,000"),
    ("ST-007", "surcharge threshold 1,00,00,000"),
    ("ST-017", "surcharge threshold 5,00,00,000 - old 37%, new capped at 25%"),
    ("IS-030", "high income with the full relief stack"),
]

INPUT_COLUMNS = [
    "age", "gross_salary", "basic_salary", "da_forming_part", "hra_received",
    "rent_paid", "city", "deduction_80c", "deduction_80ccd_1b",
    "premium_80d_self", "premium_80d_parents", "medical_80d_self",
    "medical_80d_parents", "preventive_80d", "parents_are_senior",
    "home_loan_interest", "home_loan_qualifying",
]


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    rows = {r["case_id"]: r for r in csv.DictReader(CASES.open(encoding="utf-8"))}

    missing = [cid for cid, _ in WANTED if cid not in rows]
    if missing:
        raise SystemExit(f"case ids not found in cases.csv: {missing}")

    header = (["check_id", "case_id", "why_this_case", "fy"] + INPUT_COLUMNS
              + ["our_expected_tax_old", "our_expected_tax_new",
                 "our_expected_recommended_regime"])
    out = []
    for i, (cid, why) in enumerate(WANTED, start=1):
        src = rows[cid]
        rec = {"check_id": f"CC-{i:02d}", "case_id": cid, "why_this_case": why,
               "fy": src["fy"]}
        rec.update({col: src[col] for col in INPUT_COLUMNS})
        rec["our_expected_tax_old"] = src["expected_tax_old"]
        rec["our_expected_tax_new"] = src["expected_tax_new"]
        rec["our_expected_recommended_regime"] = src["expected_recommended_regime"]
        out.append(rec)

    with (HERE / "cases.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=header)
        w.writeheader()
        w.writerows(out)

    results = HERE / "results.csv"
    if results.exists() and results.read_text(encoding="utf-8").strip().count("\n") > 0:
        log.info("results.csv already has rows - leaving it alone")
    else:
        with results.open("w", newline="", encoding="utf-8") as fh:
            csv.writer(fh).writerow([
                "case_id", "check_id", "calculator_result", "repo_result",
                "agrees", "date_checked", "screenshot_file", "notes",
            ])
        log.info("results.csv written with headers only - the check has not been run")

    log.info("cases.csv: %d checks", len(out))


if __name__ == "__main__":
    main()
