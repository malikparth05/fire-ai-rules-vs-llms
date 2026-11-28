"""Generate the Project A test suite.

Inputs are built from a boundary grid (and a few hand-chosen scenarios). Expected
values come from `oracle.py`, which is a separate transcription of the statute and
reads none of the engine's config. Nothing here ever imports the engine.

Run:  python project_a/tests/build_cases.py
Out:  project_a/tests/data/cases.csv          (every case, one row each)
      project_a/tests/data/cases_detail.json  (worked arithmetic + clause trail)

Verification status written into every row:
  hand_worked_ai        - inputs and expected values produced here, arithmetic
                          from the statutory transcription in oracle.py
  verified_by_candidate - set ONLY by a human, never by this script
"""
from __future__ import annotations

import csv
import json
import logging
import sys
from dataclasses import asdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # run from any cwd

from oracle import Taxpayer, compute, recommend  # noqa: E402

log = logging.getLogger(__name__)
DATA = Path(__file__).resolve().parent / "data"

# Which year to build. Everything year-specific below keys off this, so adding
# FY 2025-26 was a matter of adding one entry to YEARS - which is the same
# promise the engine's config makes, tested on the test suite itself.
FY = sys.argv[1] if len(sys.argv) > 1 else "2024-25"
STD_OLD, STD_NEW = 50_000, 75_000

YEARS = {
    "2024-25": {
        # Finance Act 2025 First Schedule Part I Paragraph A
        "old_boundaries": {
            "below_60": [250_000, 500_000, 1_000_000],
            "senior": [300_000, 500_000, 1_000_000],
            "super_senior": [500_000, 1_000_000],
        },
        # s.115BAC(1A)(ii), inserted by Finance (No. 2) Act 2024 s.37
        "new_boundaries": [300_000, 700_000, 1_000_000, 1_200_000, 1_500_000],
        "rebate_old": 500_000,
        "rebate_new": 700_000,
        # relief runs until slab tax equals the excess over the limit
        "relief_band": [705_000, 710_000, 715_000, 720_000, 722_220, 722_230,
                        725_000, 730_000],
        "surcharge_boundaries": [5_000_000, 10_000_000, 20_000_000, 50_000_000],
    },
    "2025-26": {
        # Finance Act 2025 First Schedule Part III Paragraph A - unchanged
        "old_boundaries": {
            "below_60": [250_000, 500_000, 1_000_000],
            "senior": [300_000, 500_000, 1_000_000],
            "super_senior": [500_000, 1_000_000],
        },
        # s.115BAC(1A)(iii), inserted by Finance Act 2025 s.25. Note the new
        # 25% band at Rs 20,00,000 that did not exist in FY 2024-25.
        "new_boundaries": [400_000, 800_000, 1_200_000, 1_600_000, 2_000_000,
                           2_400_000],
        "rebate_old": 500_000,
        "rebate_new": 1_200_000,
        # tax = 0.05*(x-400000) ... relief ends where slab tax equals the
        # excess over Rs 12,00,000, around Rs 12,66,667
        "relief_band": [1_210_000, 1_225_000, 1_240_000, 1_255_000, 1_266_660,
                        1_266_670, 1_275_000, 1_300_000],
        "surcharge_boundaries": [5_000_000, 10_000_000, 20_000_000, 50_000_000],
    },
}
if FY not in YEARS:
    raise SystemExit(f"no case definitions for FY {FY}; known: {list(YEARS)}")
YEAR = YEARS[FY]
SUFFIX = "" if FY == "2024-25" else f"_{FY.replace('-', '_')}"

# Cases that also get a full worked calculation in cases_detail.json.
DETAIL_CATEGORIES = {
    "old_slab_boundary", "new_slab_boundary", "rebate_threshold",
    "surcharge_threshold", "deduction_cap", "hra_condition",
    "home_loan_cap", "rounding_edge", "age_band",
}

cases: list[tuple[Taxpayer, str, str, list[str]]] = []
invalid: list[dict] = []
_seq = {}


def add(category: str, note: str, warnings: list[str] | None = None, **kw) -> None:
    """Register a case. `warnings` lists validation codes the engine should
    report while still computing a figure (a statutory cap, not a refusal)."""
    n = _seq.get(category, 0) + 1
    _seq[category] = n
    prefix = "".join(w[0] for w in category.split("_")).upper()
    cases.append((Taxpayer(case_id=f"{prefix}-{n:03d}", fy=FY, **kw), category,
                  note, warnings or []))


def gross_for_total_income(ti: int, regime: str = "old") -> int:
    """Gross salary that lands exactly on a target total income, no other reliefs."""
    return ti + (STD_NEW if regime == "new" else STD_OLD)


# ---------------------------------------------------------------------------
# 1. Old-regime slab boundaries, every age band, just below / on / just above
# ---------------------------------------------------------------------------
OLD_BOUNDARIES = YEAR["old_boundaries"]
AGE_FOR_BAND = {"below_60": 35, "senior": 65, "super_senior": 85}

for band, bounds in OLD_BOUNDARIES.items():
    for b in bounds:
        for delta in (-10, 0, +10):
            add("old_slab_boundary",
                f"{band} old-regime boundary Rs {b:,} {delta:+d}",
                age=AGE_FOR_BAND[band],
                gross_salary=gross_for_total_income(b + delta))

# ---------------------------------------------------------------------------
# 2. New-regime slab boundaries (one table for all ages)
# ---------------------------------------------------------------------------
for b in YEAR["new_boundaries"]:
    for delta in (-10, 0, +10):
        add("new_slab_boundary", f"new-regime boundary Rs {b:,} {delta:+d}",
            gross_salary=gross_for_total_income(b + delta, "new"))

# ---------------------------------------------------------------------------
# 3. Rebate thresholds. Rs 1 steps are included deliberately to prove that
#    s.288A rounding, not the rebate, is what decides those cases.
# ---------------------------------------------------------------------------
for delta in (-10, -1, 0, +1, +10, +100):
    add("rebate_threshold",
        f"old-regime s.87A limit Rs {YEAR['rebate_old']:,} {delta:+d}",
        gross_salary=gross_for_total_income(YEAR["rebate_old"] + delta))
for delta in (-10, -1, 0, +1, +10, +100, +1_000):
    add("rebate_threshold",
        f"new-regime s.87A limit Rs {YEAR['rebate_new']:,} {delta:+d}",
        gross_salary=gross_for_total_income(YEAR["rebate_new"] + delta, "new"))
# Inside and just past the new-regime marginal-relief band. Relief runs until
# slab tax equals the excess over Rs 7,00,000, i.e. total income ~Rs 7,22,222.
for ti in YEAR["relief_band"]:
    add("rebate_threshold", f"new-regime s.87A marginal relief, TI Rs {ti:,}",
        gross_salary=gross_for_total_income(ti, "new"))

# ---------------------------------------------------------------------------
# 4. Surcharge thresholds, both regimes. The new regime has no 5cr band.
# ---------------------------------------------------------------------------
for b in YEAR["surcharge_boundaries"]:
    for delta in (-10, 0, +10, +100_000, +1_000_000):
        add("surcharge_threshold", f"surcharge boundary Rs {b:,} {delta:+d}",
            gross_salary=gross_for_total_income(b + delta))

# ---------------------------------------------------------------------------
# 5. Deduction caps: at, just under, just over, and far over
# ---------------------------------------------------------------------------
for amt in (0, 149_990, 150_000, 150_010, 250_000):
    add("deduction_cap", f"s.80C claimed Rs {amt:,} (cap 1,50,000)",
        gross_salary=1_200_000, deduction_80c=amt)
for amt in (0, 49_990, 50_000, 50_010, 100_000):
    add("deduction_cap", f"s.80CCD(1B) claimed Rs {amt:,} (cap 50,000)",
        gross_salary=1_200_000, deduction_80ccd_1b=amt)
add("deduction_cap", "s.80C and s.80CCD(1B) both maxed: Rs 2,00,000 total",
    gross_salary=1_200_000, deduction_80c=150_000, deduction_80ccd_1b=50_000)
# s.80D matrix
add("deduction_cap", "80D: non-senior self 25k, non-senior parents 25k",
    gross_salary=1_200_000, premium_80d_self=25_000, premium_80d_parents=25_000)
add("deduction_cap", "80D: non-senior self 25k, SENIOR parents 50k (=75k)",
    gross_salary=1_200_000, premium_80d_self=25_000,
    premium_80d_parents=50_000, parents_are_senior=True)
add("deduction_cap", "80D: senior self 50k + senior parents 50k (=1,00,000 max)",
    age=65, gross_salary=1_200_000, premium_80d_self=50_000,
    premium_80d_parents=50_000, parents_are_senior=True)
add("deduction_cap", "80D: over-claim 60k each, capped at 25k/25k",
    gross_salary=1_200_000, premium_80d_self=60_000, premium_80d_parents=60_000)
add("deduction_cap", "80D: senior self, NO insurance, 60k medical expenditure -> 50k",
    age=70, gross_salary=1_200_000, medical_80d_self=60_000)
add("deduction_cap", "80D: senior self WITH insurance -> medical expenditure denied",
    age=70, gross_salary=1_200_000, premium_80d_self=20_000, medical_80d_self=60_000)
add("deduction_cap", "80D: senior parents, no insurance, 80k medical -> 50k",
    gross_salary=1_200_000, medical_80d_parents=80_000, parents_are_senior=True)
add("deduction_cap", "80D: preventive check-up 8k capped at 5k inside the 25k limb",
    gross_salary=1_200_000, premium_80d_self=20_000, preventive_80d=8_000)
add("deduction_cap", "80D: insurance 25k + preventive 5k, second proviso caps at 25k",
    gross_salary=1_200_000, premium_80d_self=25_000, preventive_80d=5_000)
add("deduction_cap", "Chapter VI-A exceeds gross total income (s.80A(2))",
    gross_salary=250_000, deduction_80c=150_000, deduction_80ccd_1b=50_000,
    premium_80d_self=25_000)

# ---------------------------------------------------------------------------
# 6. HRA conditions - make each of the three Rule 2A limbs bind in turn
# ---------------------------------------------------------------------------
add("hra_condition", "metro, limb (a) binds: HRA received is smallest",
    gross_salary=1_200_000, basic_salary=600_000, hra_received=60_000,
    rent_paid=400_000, city="Mumbai")
add("hra_condition", "metro, limb (b) binds: rent minus 10% of salary is smallest",
    gross_salary=1_200_000, basic_salary=600_000, hra_received=300_000,
    rent_paid=200_000, city="Delhi")
add("hra_condition", "metro, limb (c) binds: 50% of salary is smallest",
    gross_salary=1_500_000, basic_salary=400_000, hra_received=300_000,
    rent_paid=500_000, city="Chennai")
add("hra_condition", "non-metro, limb (c) at 40% of salary",
    gross_salary=1_500_000, basic_salary=400_000, hra_received=300_000,
    rent_paid=500_000, city="Pune")
add("hra_condition", "rent paid is nil -> exemption nil",
    gross_salary=1_200_000, basic_salary=600_000, hra_received=240_000,
    rent_paid=0, city="Mumbai")
add("hra_condition", "rent below 10% of salary -> limb (b) negative, floored at nil",
    gross_salary=1_200_000, basic_salary=600_000, hra_received=240_000,
    rent_paid=50_000, city="Mumbai")
add("hra_condition", "rent exactly 10% of salary -> exemption nil",
    gross_salary=1_200_000, basic_salary=600_000, hra_received=240_000,
    rent_paid=60_000, city="Mumbai")
add("hra_condition", "DA forming part of salary raises every limb",
    gross_salary=1_200_000, basic_salary=500_000, da_forming_part=100_000,
    hra_received=300_000, rent_paid=250_000, city="Kolkata")
add("hra_condition", "same case with DA NOT forming part of salary",
    gross_salary=1_200_000, basic_salary=500_000, da_forming_part=0,
    hra_received=300_000, rent_paid=250_000, city="Kolkata")
add("hra_condition", "Bangalore is non-metro under Rule 2A (40%, not 50%)",
    gross_salary=1_500_000, basic_salary=600_000, hra_received=300_000,
    rent_paid=400_000, city="Bangalore")
add("hra_condition", "Bombay and Mumbai are the same city under Rule 2A",
    gross_salary=1_500_000, basic_salary=600_000, hra_received=300_000,
    rent_paid=400_000, city="Bombay")

# ---------------------------------------------------------------------------
# 7. Home-loan interest cap
# ---------------------------------------------------------------------------
for amt in (0, 29_990, 30_000, 30_010, 199_990, 200_000, 200_010, 350_000):
    add("home_loan_cap", f"qualifying loan, interest Rs {amt:,} (cap 2,00,000)",
        gross_salary=1_500_000, home_loan_interest=amt, home_loan_qualifying=True)
for amt in (29_990, 30_000, 30_010, 200_000):
    add("home_loan_cap", f"NON-qualifying loan, interest Rs {amt:,} (cap 30,000)",
        gross_salary=1_500_000, home_loan_interest=amt, home_loan_qualifying=False)

# ---------------------------------------------------------------------------
# 8. Age bands either side of 60 and 80
# ---------------------------------------------------------------------------
for age in (18, 59, 60, 61, 79, 80, 81, 100):
    add("age_band", f"age {age} at total income Rs 6,00,000",
        age=age, gross_salary=gross_for_total_income(600_000))

# ---------------------------------------------------------------------------
# 9. Spread of income levels, with a realistic relief mix
# ---------------------------------------------------------------------------
SPREAD = [100_000, 300_000, 450_000, 600_000, 750_000, 900_000, 1_100_000,
          1_300_000, 1_600_000, 2_000_000, 2_500_000, 3_500_000, 4_900_000,
          7_500_000, 15_000_000, 30_000_000, 60_000_000, 120_000_000]
for g in SPREAD:
    add("income_spread", f"gross Rs {g:,}, no reliefs", gross_salary=g)
for g in SPREAD[2:]:
    add("income_spread", f"gross Rs {g:,} with a typical relief mix",
        gross_salary=g, basic_salary=int(g * 0.4), hra_received=int(g * 0.16),
        rent_paid=int(g * 0.18), city="Mumbai", deduction_80c=150_000,
        deduction_80ccd_1b=50_000, premium_80d_self=25_000,
        premium_80d_parents=50_000, parents_are_senior=True,
        home_loan_interest=200_000)

# ---------------------------------------------------------------------------
# 10. Rounding edges - s.288A on income, s.288B on tax
# ---------------------------------------------------------------------------
for last in range(1, 10):
    add("rounding_edge", f"total income ending in {last} (s.288A half-up)",
        gross_salary=gross_for_total_income(800_000 + last))
add("rounding_edge", "total income ending in 5 rounds UP (s.288A)",
    gross_salary=gross_for_total_income(800_005))
add("rounding_edge", "total income ending in 4 rounds DOWN (s.288A)",
    gross_salary=gross_for_total_income(800_004))
for g in (1_234_567, 987_654, 2_345_679):
    add("rounding_edge", f"awkward gross Rs {g:,} exercises both roundings",
        gross_salary=g, deduction_80c=123_456, premium_80d_self=7_777)

# ---------------------------------------------------------------------------
# 10b. Inputs that look contradictory but which the statute resolves by capping
#      or by allowing nothing. These must COMPUTE and warn, not refuse - the
#      clarifying question for the same situation belongs in the parser, where
#      free text is genuinely ambiguous. See schema.ValidationIssue.
# ---------------------------------------------------------------------------
add("contradiction_warning",
    "age 45 with a Rs 50,000 self premium: capped at 25,000, warn",
    warnings=["contradiction_senior_premium"],
    age=45, gross_salary=800_000, premium_80d_self=50_000)
add("contradiction_warning",
    "age 50 claiming medical expenditure: limb unavailable, warn",
    warnings=["contradiction_non_senior_medical"],
    age=50, gross_salary=800_000, medical_80d_self=40_000)
add("contradiction_warning",
    "non-senior parents claiming medical expenditure: limb unavailable, warn",
    warnings=["contradiction_non_senior_parent_medical"],
    gross_salary=800_000, medical_80d_parents=40_000, parents_are_senior=False)

# ---------------------------------------------------------------------------
# 11. Regime crossover. The recommended regime is a graded output, so test the
#     region where it actually flips rather than only lopsided cases.
# ---------------------------------------------------------------------------
for gross in (700_000, 900_000, 1_100_000, 1_300_000, 1_575_000, 1_800_000):
    for c80 in (0, 50_000, 150_000):
        add("regime_crossover",
            f"gross Rs {gross:,}, s.80C Rs {c80:,} - which regime wins?",
            gross_salary=gross, deduction_80c=c80)
add("regime_crossover",
    "old regime wins only once HRA, 80C, 80D and interest are all claimed",
    gross_salary=1_400_000, basic_salary=700_000, hra_received=280_000,
    rent_paid=360_000, city="Mumbai", deduction_80c=150_000,
    deduction_80ccd_1b=50_000, premium_80d_self=25_000,
    premium_80d_parents=50_000, parents_are_senior=True,
    home_loan_interest=200_000)
add("regime_crossover",
    "both regimes compute nil tax - the tie-break in ASSUMPTIONS.md 11.4 decides",
    gross_salary=300_000)

# ---------------------------------------------------------------------------
# 12. Surcharge combined with reliefs: reliefs can drop total income back below
#     a surcharge threshold, which changes the rate as well as the base.
# ---------------------------------------------------------------------------
add("surcharge_threshold", "reliefs pull total income from above 50L to below it",
    gross_salary=5_300_000, basic_salary=2_000_000, hra_received=800_000,
    rent_paid=900_000, city="Delhi", deduction_80c=150_000,
    deduction_80ccd_1b=50_000, home_loan_interest=200_000)
add("surcharge_threshold", "senior citizen above the 1cr surcharge threshold",
    age=68, gross_salary=12_000_000, premium_80d_self=50_000,
    premium_80d_parents=50_000, parents_are_senior=True)
add("surcharge_threshold", "super senior just over 2cr - old 25% vs new 25%",
    age=82, gross_salary=20_100_000)
add("surcharge_threshold", "just over 5cr - old regime 37%, new regime still 25%",
    gross_salary=50_100_000)

# ---------------------------------------------------------------------------
# 11. Invalid, missing and contradictory inputs
#     These expect a specific refusal, never a tax figure.
# ---------------------------------------------------------------------------
INVALID = [
    ("INV-001", {"gross_salary": -500_000}, "gross_salary_negative",
     "Gross salary cannot be negative."),
    ("INV-002", {"age": -5, "gross_salary": 800_000}, "age_out_of_range",
     "Age must be between 0 and 120."),
    ("INV-003", {"age": 240, "gross_salary": 800_000}, "age_out_of_range",
     "Age must be between 0 and 120."),
    ("INV-004", {"gross_salary": None}, "gross_salary_missing",
     "Gross salary is required and was not supplied."),
    ("INV-005", {"gross_salary": 800_000, "basic_salary": 900_000},
     "basic_exceeds_gross", "Basic salary cannot exceed gross salary."),
    ("INV-006", {"gross_salary": 800_000, "hra_received": 900_000},
     "hra_exceeds_gross", "HRA received cannot exceed gross salary."),
    ("INV-007", {"gross_salary": 800_000, "hra_received": 200_000,
                 "rent_paid": 100_000, "basic_salary": 0},
     "basic_missing_for_hra",
     "HRA was claimed but basic salary is zero, so Rule 2A cannot be applied."),
    ("INV-008", {"gross_salary": 800_000, "rent_paid": 240_000,
                 "hra_received": 0},
     "rent_without_hra",
     "Rent was paid but no HRA was received; s.10(13A) needs an HRA component."),
    ("INV-009", {"gross_salary": 800_000, "deduction_80c": -10_000},
     "deduction_negative", "s.80C amount cannot be negative."),
    ("INV-010", {"gross_salary": 800_000, "home_loan_interest": -1},
     "interest_negative", "Home-loan interest cannot be negative."),
    ("INV-011", {"gross_salary": 800_000, "age": 35, "basic_salary": 500_000,
                 "hra_received": 400_000},
     "components_exceed_gross",
     "Basic plus HRA exceeds gross salary."),
    ("INV-012", {"gross_salary": 800_000},
     "age_missing",
     "Age is required and was not supplied."),
    ("INV-013", {"gross_salary": 800_000, "age": 35, "basic_salary": 400_000,
                 "hra_received": 200_000, "rent_paid": 240_000, "city": ""},
     "city_missing_for_hra",
     "City is required to decide the Rule 2A metro fraction."),
    ("INV-014", {"gross_salary": 800_000, "fy": "2019-20"},
     "unsupported_financial_year",
     "Only configured financial years are accepted."),
    ("INV-015", {"gross_salary": 800_000, "da_forming_part": 900_000},
     "da_exceeds_gross", "Dearness allowance cannot exceed gross salary."),
    ("INV-016", {"gross_salary": 0},
     "gross_salary_zero",
     "Gross salary is zero; nothing to compute. Confirm the figure."),
]
for cid, inputs, code, message in INVALID:
    invalid.append({"case_id": cid, "fy": inputs.get("fy", FY), "inputs": inputs,
                    "expected_error_code": code,
                    "expected_message_contains": message,
                    "category": "invalid_input",
                    "verification_status": "hand_worked_ai"})


# ---------------------------------------------------------------------------
# Emit
# ---------------------------------------------------------------------------
INPUT_FIELDS = [f for f in asdict(Taxpayer("x")) if f not in ("case_id", "fy")]


def worked_calculation(res) -> list[str]:
    """Plain-text arithmetic trail, one line per statutory step."""
    out = []
    for line in res.lines:
        amt = line.amount
        shown = f"{amt:,.2f}" if isinstance(amt, float) and amt % 1 else f"{int(amt):,}"
        bit = f"{line.label}: {shown}  [{line.clause}]"
        if line.detail:
            bit += f"  -- {line.detail}"
        out.append(bit)
    return out


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    DATA.mkdir(parents=True, exist_ok=True)

    rows, details = [], []
    for tp, category, note, warnings in cases:
        old = compute(tp, "old")
        new = compute(tp, "new")
        rec = recommend(old, new)
        row = {"case_id": tp.case_id, "fy": tp.fy, "category": category,
               "note": note}
        row.update({f: getattr(tp, f) for f in INPUT_FIELDS})
        row.update({
            "expected_total_income_old": old.total_income,
            "expected_total_income_new": new.total_income,
            "expected_tax_old": old.tax_payable,
            "expected_tax_new": new.tax_payable,
            "expected_recommended_regime": rec,
            "expected_error_code": "",
            "expected_warning_codes": ";".join(warnings),
            "verification_status": "hand_worked_ai",
        })
        rows.append(row)

        if category in DETAIL_CATEGORIES:
            details.append({
                "case_id": tp.case_id, "fy": tp.fy, "category": category,
                "note": note,
                "inputs": {f: getattr(tp, f) for f in INPUT_FIELDS},
                "expected": {
                    "tax_old": old.tax_payable, "tax_new": new.tax_payable,
                    "recommended_regime": rec,
                },
                "worked_calculation": {
                    "old_regime": worked_calculation(old),
                    "new_regime": worked_calculation(new),
                },
                "expected_breakdown": {
                    "old_regime": old.as_dict(), "new_regime": new.as_dict(),
                },
                "clauses_cited": sorted({l.clause for l in old.lines}
                                        | {l.clause for l in new.lines}),
                "verification_status": "hand_worked_ai",
            })

    for inv in invalid:
        row = {"case_id": inv["case_id"], "fy": inv["fy"],
               "category": "invalid_input", "note": inv["expected_message_contains"]}
        row.update({f: inv["inputs"].get(f, "") for f in INPUT_FIELDS})
        row.update({"expected_total_income_old": "", "expected_total_income_new": "",
                    "expected_tax_old": "", "expected_tax_new": "",
                    "expected_recommended_regime": "",
                    "expected_error_code": inv["expected_error_code"],
                    "expected_warning_codes": "",
                    "verification_status": "hand_worked_ai"})
        rows.append(row)

    header = (["case_id", "fy", "category", "note"] + INPUT_FIELDS
              + ["expected_total_income_old", "expected_total_income_new",
                 "expected_tax_old", "expected_tax_new",
                 "expected_recommended_regime", "expected_error_code",
                 "expected_warning_codes", "verification_status"])
    with (DATA / f"cases{SUFFIX}.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=header)
        w.writeheader()
        w.writerows(rows)

    (DATA / f"cases_detail{SUFFIX}.json").write_text(
        json.dumps({
            "generated_by": "project_a/tests/build_cases.py",
            "financial_year": FY,
            "expected_values_from": "project_a/tests/oracle.py "
                                    "(independent statutory transcription, reads no engine config)",
            "verification_status_legend": {
                "hand_worked_ai": "inputs and arithmetic produced by the oracle; "
                                  "no human has checked them",
                "verified_by_candidate": "checked by a human - set by hand only",
            },
            "case_count": len(details),
            "cases": details,
        }, indent=2) + "\n", encoding="utf-8")

    (DATA / f"cases_invalid{SUFFIX}.json").write_text(
        json.dumps({"case_count": len(invalid), "cases": invalid}, indent=2) + "\n",
        encoding="utf-8")

    by_cat: dict[str, int] = {}
    for r in rows:
        by_cat[r["category"]] = by_cat.get(r["category"], 0) + 1
    log.info("cases%s.csv: %d rows", SUFFIX, len(rows))
    for cat, n in sorted(by_cat.items()):
        log.info("  %-22s %d", cat, n)
    log.info("cases_detail%s.json: %d worked cases", SUFFIX, len(details))


if __name__ == "__main__":
    main()
