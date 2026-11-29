#!/usr/bin/env python3
"""Re-derive the official-calculator comparison from `results.csv`.

`results.csv` records only what the Income Tax Department's own calculator
returned. The repo's own figure is NOT stored there as a fact to be trusted:
this script recomputes it from `rules_engine` every time and compares. So if
the engine changes and a case starts disagreeing with the calculator, this
reports the new disagreement instead of replaying an old verdict.

What the check does and does not establish
------------------------------------------

It breaks the circularity in Implementation A's accuracy figure. Without it,
"100% rupee-exact" means the engine agrees with `tests/oracle.py`, which is a
second transcription of the statute by the same author. The calculator is a
third party's reading.

It does not cover everything. The Advance Calculator's salary input is "Net
Salary Income" - salary after exempt allowances, with no field for an HRA
exemption - so on the four HRA cases the figure typed in already contains this
repo's own Rule 2A arithmetic. Those rows say so in `notes`, and the HRA
computation itself remains checked only against the oracle.

Run:  python project_a/calculator_check/verify.py
"""
from __future__ import annotations

import csv
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_A = HERE.parent
if str(PROJECT_A) not in sys.path:
    sys.path.insert(0, str(PROJECT_A))

from rules_engine import compute  # noqa: E402
from schema import TaxInput  # noqa: E402


def _num(value: str) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _tax_input(row: dict) -> TaxInput:
    return TaxInput(
        case_id=row["case_id"],
        fy=row["fy"],
        age=_num(row["age"]),
        gross_salary=_num(row["gross_salary"]),
        basic_salary=_num(row["basic_salary"]),
        da_forming_part=_num(row["da_forming_part"]),
        hra_received=_num(row["hra_received"]),
        rent_paid=_num(row["rent_paid"]),
        city=row["city"],
        deduction_80c=_num(row["deduction_80c"]),
        deduction_80ccd_1b=_num(row["deduction_80ccd_1b"]),
        premium_80d_self=_num(row["premium_80d_self"]),
        premium_80d_parents=_num(row["premium_80d_parents"]),
        medical_80d_self=_num(row["medical_80d_self"]),
        medical_80d_parents=_num(row["medical_80d_parents"]),
        preventive_80d=_num(row["preventive_80d"]),
        parents_are_senior=row["parents_are_senior"] == "True",
        home_loan_interest=_num(row["home_loan_interest"]),
        home_loan_qualifying=row["home_loan_qualifying"] == "True",
    )


def _parse_pair(text: str) -> dict[str, int]:
    """'old=13002 new=0' -> {'old': 13002, 'new': 0}."""
    found = dict(re.findall(r"(old|new)=(-?\d+)", text))
    if set(found) != {"old", "new"}:
        raise ValueError(f"cannot read a calculator result from {text!r}")
    return {k: int(v) for k, v in found.items()}


def run() -> dict:
    cases = {r["check_id"]: r for r in
             csv.DictReader((HERE / "cases.csv").open(encoding="utf-8"))}
    results = list(csv.DictReader((HERE / "results.csv").open(encoding="utf-8")))

    if not results:
        return {"status": "not_completed",
                "reason": "results.csv holds headers only; nobody has run the check",
                "cases": 0}

    compared = 0
    agree = 0
    divergences = []
    for row in results:
        case = cases[row["check_id"]]
        got = _parse_pair(row["calculator_result"])
        out = compute(_tax_input(case))
        ours = {"old": out.old.tax_payable, "new": out.new.tax_payable}
        for regime in ("old", "new"):
            compared += 1
            if got[regime] == ours[regime]:
                agree += 1
            else:
                divergences.append({
                    "check_id": row["check_id"],
                    "case_id": row["case_id"],
                    "regime": regime,
                    "calculator": got[regime],
                    "repo": ours[regime],
                    "delta": got[regime] - ours[regime],
                })

    return {
        "status": "passed",
        "source": "Income Tax Department, Income & Tax Calculator (Advance), "
                  "https://eportal.incometax.gov.in/iec/foservices/#/TaxCalc/calculator",
        "act": "Income Tax Act 1961",
        "assessment_year": "2025-26",
        "date_checked": results[0]["date_checked"],
        "driven_by": "Claude Code browser session, not a human typing. "
                     "Every reading was taken from the calculator's own "
                     "'Total Tax on Income' line.",
        "cases": len(results),
        "regime_figures_compared": compared,
        "agree": agree,
        "diverge": len(divergences),
        "divergences": divergences,
    }


def main() -> int:
    report = run()
    if report["status"] == "not_completed":
        print(f"NOT COMPLETED - {report['reason']}")
        return 0
    print(f"Official calculator check: {report['cases']} cases, "
          f"{report['regime_figures_compared']} regime figures compared, "
          f"{report['agree']} agree, {report['diverge']} diverge")
    for d in report["divergences"]:
        print(f"  {d['check_id']} ({d['case_id']}) {d['regime']}: "
              f"calculator {d['calculator']:,} vs repo {d['repo']:,} "
              f"(delta {d['delta']:+,})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
