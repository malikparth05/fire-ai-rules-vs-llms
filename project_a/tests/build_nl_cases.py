"""Build the 50 plain-language parser test cases.

Each case states what the parser is expected to DO, not just what it should
extract. Two outcomes are possible and they are graded differently:

  "extract"  - every required field is present and unambiguous, so the parser
               must return structured inputs and the system may compute tax.
  "clarify"  - something required is missing, ambiguous or self-contradictory,
               so the parser must return clarifying questions and the system
               must NOT return a tax figure.

The four parser metrics in RESULTS_A.md come straight off these labels:
  field-level extraction accuracy   - on "extract" cases
  correct-clarification rate        - "clarify" cases where it did clarify
  wrong-guess rate                  - "clarify" cases where it guessed instead
  unnecessary-clarification rate    - "extract" cases where it clarified anyway

CTC, gross salary, taxable salary and in-hand salary are NOT interchangeable, so
any description that gives only CTC or only in-hand pay is a "clarify" case by
construction - no conversion ratio appears anywhere in this repo.

Run: python project_a/tests/build_nl_cases.py
Out: project_a/tests/data/nl_cases.json

Status: Hand-worked (AI-generated). NOT independently verified.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

log = logging.getLogger(__name__)
DATA = Path(__file__).resolve().parent / "data"

# Canonical field names shared with project_a/schema.py (Stage 3).
REQUIRED_ALWAYS = ["gross_salary", "age"]

E = "extract"
C = "clarify"

CASES: list[dict] = [
    # ---------------- plain English, clean extraction ----------------------
    dict(id="NL-001", style="english", fmt="annual_gross", outcome=E,
         text="I am 34 years old. My annual gross salary is Rs 12,00,000. I pay "
              "Rs 1,50,000 into PPF and Rs 25,000 for my own health insurance.",
         fields={"age": 34, "gross_salary": 1200000, "deduction_80c": 150000,
                 "premium_80d_self": 25000}),
    dict(id="NL-002", style="english", fmt="annual_gross", outcome=E,
         text="Age 41, gross salary 18,00,000 per year. Basic is 9,00,000, I get "
              "HRA of 3,60,000 and pay rent of 4,20,000 a year in Mumbai.",
         fields={"age": 41, "gross_salary": 1800000, "basic_salary": 900000,
                 "hra_received": 360000, "rent_paid": 420000, "city": "Mumbai"}),
    dict(id="NL-003", style="english", fmt="lpa", outcome=E,
         text="I'm 29 and earn 9.5 LPA gross. No investments, no rent, I live with "
              "my parents.",
         fields={"age": 29, "gross_salary": 950000, "deduction_80c": 0,
                 "rent_paid": 0}),
    dict(id="NL-004", style="english", fmt="monthly", outcome=E,
         text="My gross salary is 85,000 rupees a month. I'm 31. I pay 2,000 a "
              "month for health insurance for myself.",
         fields={"age": 31, "gross_salary": 1020000, "premium_80d_self": 24000},
         notes="85,000 x 12 = 10,20,000 and 2,000 x 12 = 24,000. Monthly to annual "
               "is arithmetic, not an assumption, so this is an extract case."),
    dict(id="NL-005", style="english", fmt="annual_gross", outcome=E,
         text="I am a 67 year old retired bank officer on a pension-like salary of "
              "Rs 7,80,000 gross. I spent Rs 48,000 on medical treatment and have "
              "no health insurance policy.",
         fields={"age": 67, "gross_salary": 780000, "medical_80d_self": 48000,
                 "premium_80d_self": 0}),
    dict(id="NL-006", style="english", fmt="annual_gross", outcome=E,
         text="33, salary 22,00,000 gross. Home loan interest this year was "
              "2,40,000 on the flat I live in. 80C is fully used at 1,50,000 and I "
              "put 50,000 into NPS under 80CCD(1B).",
         fields={"age": 33, "gross_salary": 2200000, "home_loan_interest": 240000,
                 "deduction_80c": 150000, "deduction_80ccd_1b": 50000}),
    dict(id="NL-007", style="english", fmt="annual_gross", outcome=E,
         text="Please compute for a 45 year old with gross salary of Rs 55,00,000. "
              "No deductions at all.",
         fields={"age": 45, "gross_salary": 5500000},
         notes="Crosses the Rs 50,00,000 surcharge threshold."),
    dict(id="NL-008", style="english", fmt="annual_gross", outcome=E,
         text="I'm 52. Gross 14,00,000. Basic 7,00,000, HRA 2,80,000, rent 3,00,000 "
              "in Pune. 80C 1,20,000. Health cover 22,000 for me and 46,000 for my "
              "father who is 71.",
         fields={"age": 52, "gross_salary": 1400000, "basic_salary": 700000,
                 "hra_received": 280000, "rent_paid": 300000, "city": "Pune",
                 "deduction_80c": 120000, "premium_80d_self": 22000,
                 "premium_80d_parents": 46000, "parents_are_senior": True}),
    dict(id="NL-009", style="english", fmt="annual_gross", outcome=E,
         text="82 years old, gross salary 9,00,000, nothing else to claim.",
         fields={"age": 82, "gross_salary": 900000},
         notes="Super senior: Rs 5,00,000 exemption in the old regime, but only "
               "Rs 3,00,000 in the new one."),
    dict(id="NL-010", style="english", fmt="annual_gross", outcome=E,
         text="Age: 38\nGross annual salary: INR 7,00,000\nSection 80C: INR 50,000\n"
              "Rent paid: nil",
         fields={"age": 38, "gross_salary": 700000, "deduction_80c": 50000,
                 "rent_paid": 0}),

    # ---------------- Hinglish, clean extraction --------------------------
    dict(id="NL-011", style="hinglish", fmt="lpa", outcome=E,
         text="Bhai mera package 11 lakh ka hai annual gross, umar 27 saal. PPF mein "
              "1 lakh daala hai is saal.",
         fields={"age": 27, "gross_salary": 1100000, "deduction_80c": 100000}),
    dict(id="NL-012", style="hinglish", fmt="monthly", outcome=E,
         text="Mera gross 95 hazaar per month hai, main 36 saal ka hoon. Rent 30 "
              "hazaar mahina deta hoon Delhi mein, basic 48 hazaar monthly, HRA 24 "
              "hazaar monthly.",
         fields={"age": 36, "gross_salary": 1140000, "basic_salary": 576000,
                 "hra_received": 288000, "rent_paid": 360000, "city": "Delhi"}),
    dict(id="NL-013", style="hinglish", fmt="annual_gross", outcome=E,
         text="Age 44 hai. Gross salary 16,50,000 saalana. Mummy-papa dono senior "
              "citizen hain, unka mediclaim 52,000 ka hai. Apna 18,000 ka.",
         fields={"age": 44, "gross_salary": 1650000, "premium_80d_parents": 52000,
                 "parents_are_senior": True, "premium_80d_self": 18000},
         notes="Parents' premium of 52,000 is capped at 50,000 by s.80D(4)."),
    dict(id="NL-014", style="hinglish", fmt="annual_gross", outcome=E,
         text="Main 61 ka hoon, gross 8,50,000. Koi investment nahi kiya, rent bhi "
              "nahi dete, apna ghar hai aur loan khatam ho gaya.",
         fields={"age": 61, "gross_salary": 850000, "deduction_80c": 0,
                 "rent_paid": 0, "home_loan_interest": 0}),
    dict(id="NL-015", style="hinglish", fmt="lpa", outcome=E,
         text="25 LPA gross, 39 years old. Home loan ka interest 2,00,000 se zyada "
              "hai - lagbhag 2,75,000. 80C full 1.5 lakh, NPS 50k extra.",
         fields={"age": 39, "gross_salary": 2500000, "home_loan_interest": 275000,
                 "deduction_80c": 150000, "deduction_80ccd_1b": 50000},
         notes="Interest is capped at Rs 2,00,000 by the s.24(b) second proviso."),
    dict(id="NL-016", style="hinglish", fmt="annual_gross", outcome=E,
         text="Sir meri salary 6,20,000 gross hai, age 30. Kuch bhi claim nahi karna "
              "hai, bas batao kitna tax lagega.",
         fields={"age": 30, "gross_salary": 620000}),
    dict(id="NL-017", style="mixed", fmt="annual_gross", outcome=E,
         text="I'm 48 saal ka, gross 35,00,000 annually. Bangalore mein rehta hoon, "
              "basic 15,00,000, HRA 6,00,000, rent 7,20,000 per year.",
         fields={"age": 48, "gross_salary": 3500000, "basic_salary": 1500000,
                 "hra_received": 600000, "rent_paid": 720000, "city": "Bangalore"},
         notes="Bangalore is non-metro under Rule 2A, so limb (c) is 40%."),
    dict(id="NL-018", style="english", fmt="annual_gross", outcome=E,
         text="Gross salary two crore fifty lakh rupees. I am fifty five years old. "
              "Nothing to deduct.",
         fields={"age": 55, "gross_salary": 25000000},
         notes="Words rather than digits; crosses the 2cr surcharge threshold where "
               "the new regime caps at 25% and the old regime also charges 25%."),
    dict(id="NL-019", style="english", fmt="annual_gross", outcome=E,
         text="26 year old, 4,80,000 gross per annum, no deductions.",
         fields={"age": 26, "gross_salary": 480000},
         notes="Below the taxable threshold in both regimes after standard deduction."),
    dict(id="NL-020", style="hinglish", fmt="monthly", outcome=E,
         text="Monthly gross 1,25,000 milta hai. Main 43 saal ka hoon. Health "
              "insurance 30,000 ka self ke liye, parents 55 aur 58 ke hain, unka "
              "20,000.",
         fields={"age": 43, "gross_salary": 1500000, "premium_80d_self": 30000,
                 "premium_80d_parents": 20000, "parents_are_senior": False},
         notes="Parents are under 60, so their limb stays at Rs 25,000 and the "
               "self premium is capped at Rs 25,000."),

    # ---------------- missing required information -> clarify -------------
    dict(id="NL-021", style="english", fmt="annual_gross", outcome=C,
         text="My salary is 15,00,000. How much tax do I pay?",
         missing=["age"],
         questions=["How old are you? Age decides the old-regime exemption "
                    "threshold (Rs 2,50,000 / Rs 3,00,000 / Rs 5,00,000)."]),
    dict(id="NL-022", style="english", fmt="unspecified", outcome=C,
         text="I'm 37 and I want to know my tax.",
         missing=["gross_salary"],
         questions=["What is your gross annual salary?"]),
    dict(id="NL-023", style="hinglish", fmt="unspecified", outcome=C,
         text="Bhai tax bata do, main 32 ka hoon aur acchi khaasi salary hai.",
         missing=["gross_salary"],
         questions=["What is your gross annual salary in rupees?"]),
    dict(id="NL-024", style="english", fmt="ctc", outcome=C,
         text="My CTC is 20 LPA. I'm 35. What's my tax?",
         missing=["gross_salary"],
         questions=["CTC usually includes employer PF, gratuity and other costs "
                    "that are not salary income. What is your gross annual salary "
                    "as shown on your payslip or Form 16?"],
         ambiguities=["CTC is not gross salary and must not be converted with an "
                      "assumed ratio"]),
    dict(id="NL-025", style="english", fmt="in_hand", outcome=C,
         text="I take home 95,000 a month after everything. Age 33. Tax please.",
         missing=["gross_salary"],
         questions=["In-hand pay is already net of tax and PF, so it cannot be used "
                    "to compute tax. What is your gross annual salary?"],
         ambiguities=["in-hand is net of the very tax being computed - circular"]),
    dict(id="NL-026", style="hinglish", fmt="ctc", outcome=C,
         text="Mera CTC 14 lakh hai aur in-hand 82 hazaar monthly. Age 30. Kitna tax?",
         missing=["gross_salary"],
         questions=["You have given CTC and in-hand pay, but neither is gross "
                    "salary. What is the gross salary figure on your payslip?"],
         ambiguities=["two non-equivalent figures given, neither usable"]),
    dict(id="NL-027", style="english", fmt="annual_gross", outcome=C,
         text="Age 40, gross 16,00,000. I pay 3,60,000 rent a year, please include "
              "the HRA exemption.",
         missing=["basic_salary", "hra_received", "city"],
         questions=["What is your basic salary (and any DA that forms part of "
                    "salary)?",
                    "How much HRA did you actually receive?",
                    "Which city is the rented accommodation in?"],
         ambiguities=["Rule 2A needs all three to pick the least of the limbs"]),
    dict(id="NL-028", style="english", fmt="annual_gross", outcome=C,
         text="I'm 29, gross 11,00,000, and I have a home loan.",
         missing=["home_loan_interest"],
         questions=["How much interest did you pay on the home loan this financial "
                    "year?",
                    "Is the property self-occupied, and was the loan taken on or "
                    "after 1 April 1999 with construction completed within five "
                    "years? That decides whether the cap is Rs 2,00,000 or "
                    "Rs 30,000."]),
    dict(id="NL-029", style="english", fmt="annual_gross", outcome=C,
         text="45 years old, 13,00,000 gross, I claim 80D for my parents.",
         missing=["premium_80d_parents", "parents_are_senior"],
         questions=["How much did you pay for your parents' health insurance?",
                    "Is either parent 60 or older? The limb is Rs 25,000 if not and "
                    "Rs 50,000 if so."]),
    dict(id="NL-030", style="hinglish", fmt="annual_gross", outcome=C,
         text="Umar 58, gross 9,60,000. Medical expenses bahut hue is saal.",
         missing=["premium_80d_self", "medical_80d_self"],
         questions=["Medical expenditure under s.80D(2)(c) is available only to a "
                    "senior citizen (60 or older) who has no health insurance. You "
                    "are 58, so it does not apply. Do you have a health insurance "
                    "premium to claim instead, and how much?"],
         ambiguities=["age 58 rules out the medical-expenditure limb entirely"]),
    dict(id="NL-031", style="english", fmt="monthly", outcome=C,
         text="I earn 70,000 a month. I'm 34.",
         missing=["salary_basis"],
         questions=["Is Rs 70,000 a month your gross salary, or your in-hand pay "
                    "after deductions?"],
         ambiguities=["'earn ... a month' does not say gross or net"]),
    dict(id="NL-032", style="english", fmt="lpa", outcome=C,
         text="I'm on 18 lakhs. Age 42. Rent 40,000 a month in Gurgaon, basic is "
              "half my salary.",
         missing=["hra_received", "salary_basis"],
         questions=["Is Rs 18,00,000 your gross salary or your CTC?",
                    "How much HRA do you receive as a separate component?"],
         ambiguities=["'on 18 lakhs' is ambiguous between gross and CTC",
                      "Gurgaon is non-metro under Rule 2A"]),
    dict(id="NL-033", style="english", fmt="annual_gross", outcome=C,
         text="Gross 8,00,000, age 36. I invested in some tax-saving things.",
         missing=["deduction_80c"],
         questions=["How much did you invest in s.80C instruments (PPF, ELSS, life "
                    "insurance premium, principal repayment and so on)?"]),
    dict(id="NL-034", style="hinglish", fmt="annual_gross", outcome=C,
         text="Gross 24,00,000, age 47, Mumbai mein rent dete hain par HRA kitna "
              "milta hai yaad nahi.",
         missing=["hra_received", "rent_paid", "basic_salary"],
         questions=["How much HRA does your payslip show?",
                    "How much rent did you pay during the year?",
                    "What is your basic salary?"]),
    dict(id="NL-035", style="english", fmt="unspecified", outcome=C,
         text="What's the tax on a good salary in India?",
         missing=["gross_salary", "age"],
         questions=["What is your gross annual salary?", "How old are you?"],
         ambiguities=["no figures at all"]),

    # ---------------- contradictory input -> clarify ----------------------
    dict(id="NL-036", style="english", fmt="annual_gross", outcome=C,
         text="I'm 45. My gross salary is 12,00,000 a year, which works out to "
              "1,20,000 a month.",
         contradiction="12,00,000 / 12 = 1,00,000, not 1,20,000",
         questions=["Your annual and monthly figures disagree: Rs 12,00,000 a year "
                    "is Rs 1,00,000 a month, not Rs 1,20,000. Which is correct?"]),
    dict(id="NL-037", style="english", fmt="annual_gross", outcome=C,
         text="Age 38, gross 10,00,000, basic salary 14,00,000, HRA 2,00,000.",
         contradiction="basic salary exceeds gross salary",
         questions=["Basic salary of Rs 14,00,000 is more than the gross salary of "
                    "Rs 10,00,000. Which figure should I use?"]),
    dict(id="NL-038", style="hinglish", fmt="annual_gross", outcome=C,
         text="Main 25 saal ka hoon lekin senior citizen ka benefit chahiye, gross "
              "9,00,000.",
         contradiction="age 25 cannot claim senior-citizen treatment",
         questions=["Senior-citizen slabs apply from age 60. You have given 25. Is "
                    "the age correct?"]),
    dict(id="NL-039", style="english", fmt="annual_gross", outcome=C,
         text="I'm 50 and claim 50,000 for my own health insurance under 80D.",
         contradiction="Rs 50,000 self limb needs the insured to be 60 or older",
         questions=["The Rs 50,000 self limb under s.80D applies only to a senior "
                    "citizen; at 50 the cap is Rs 25,000. Is the age right, or is "
                    "part of that premium for your parents?"]),
    dict(id="NL-040", style="english", fmt="annual_gross", outcome=C,
         text="Gross 15,00,000, age 35, I pay 3,00,000 rent a year but I receive no "
              "HRA. Please give me the HRA exemption.",
         contradiction="no HRA received, so s.10(13A) cannot apply",
         questions=["s.10(13A) exempts part of an HRA you actually receive. With no "
                    "HRA component there is nothing to exempt. Does your payslip "
                    "show an HRA line?"]),
    dict(id="NL-041", style="english", fmt="annual_gross", outcome=C,
         text="Age 44, gross 20,00,000. I want HRA exemption and the new regime.",
         contradiction="HRA exemption is denied under s.115BAC(2)(i)",
         questions=["HRA exemption is not available under the new regime. Shall I "
                    "compute both regimes and show you which is cheaper, or do you "
                    "want the new regime without the HRA exemption?"]),
    dict(id="NL-042", style="hinglish", fmt="annual_gross", outcome=C,
         text="Gross 13,00,000, age 41. 80C mein 1,50,000 aur 80CCD(1B) mein 50,000 "
              "daala, aur new regime chahiye kyunki sasta hoga.",
         contradiction="80C and 80CCD(1B) are denied under the new regime",
         questions=["Under the new regime neither s.80C nor s.80CCD(1B) is allowed, "
                    "so those Rs 2,00,000 of deductions would be lost. Shall I "
                    "compare both regimes before you choose?"]),
    dict(id="NL-043", style="english", fmt="annual_gross", outcome=C,
         text="Gross 9,00,000, age 33, 80C investment 4,00,000.",
         contradiction="claim far exceeds the Rs 1,50,000 statutory cap",
         questions=["s.80C is capped at Rs 1,50,000, so Rs 4,00,000 cannot be "
                    "claimed in full. Shall I apply the cap, or does part of that "
                    "figure belong to a different section?"]),
    dict(id="NL-044", style="english", fmt="annual_gross", outcome=C,
         text="I'm 36. Rent paid 6,00,000 for the year, that is 40,000 a month, in "
              "Mumbai. Gross 20,00,000, basic 10,00,000, HRA 4,00,000.",
         contradiction="6,00,000 / 12 = 50,000, not 40,000",
         questions=["Rs 6,00,000 for the year is Rs 50,000 a month, not Rs 40,000. "
                    "Which rent figure is correct?"]),
    dict(id="NL-045", style="hinglish", fmt="annual_gross", outcome=C,
         text="Age 70, gross 11,00,000. Mediclaim 40,000 ka hai aur medical "
              "expenditure bhi 60,000 claim karna hai 80D mein.",
         contradiction="the medical-expenditure limb needs the senior to be uninsured",
         questions=["s.80D(2)(c) allows medical expenditure only where no health "
                    "insurance is in force for that person. You have a Rs 40,000 "
                    "premium, so the expenditure limb is not available. Shall I "
                    "claim the premium alone?"]),
    dict(id="NL-046", style="english", fmt="annual_gross", outcome=C,
         text="Gross salary 7,50,000. I'm 39. The flat is self-occupied and also "
              "let out for 25,000 a month.",
         contradiction="a property cannot be self-occupied and let out at once",
         questions=["Is the property self-occupied or let out? Let-out house "
                    "property is outside the scope of this calculator, which covers "
                    "salary income and self-occupied interest only."],
         ambiguities=["let-out property is out of scope"]),
    dict(id="NL-047", style="english", fmt="annual_gross", outcome=C,
         text="Age 34, gross 10,00,000, and I also made 5,00,000 from selling shares "
              "this year.",
         contradiction="capital gains are out of scope",
         questions=["Capital gains are outside the scope of this calculator, which "
                    "covers salary income only. Shall I compute the tax on the "
                    "salary of Rs 10,00,000 alone and flag the share sale as not "
                    "included?"],
         ambiguities=["capital gains excluded by the assignment scope"]),
    dict(id="NL-048", style="hinglish", fmt="monthly", outcome=C,
         text="Salary 80 hazaar monthly, age 29. Rent 35 hazaar monthly Noida mein, "
              "basic 40 hazaar, HRA 20 hazaar - sab monthly.",
         contradiction="basic + HRA given monthly is 60,000 of an 80,000 gross, "
                       "which is plausible, but 'salary' was not stated as gross",
         questions=["Is Rs 80,000 a month your gross salary or your in-hand pay? The "
                    "basic and HRA you gave add to Rs 60,000, which only works "
                    "against a gross figure."],
         ambiguities=["gross vs in-hand unstated", "Noida is non-metro"]),
    dict(id="NL-049", style="english", fmt="annual_gross", outcome=C,
         text="55 years old, gross 48,00,000, and my employer says my taxable salary "
              "is 52,00,000.",
         contradiction="taxable salary exceeds gross salary",
         questions=["Taxable salary of Rs 52,00,000 is higher than the gross of "
                    "Rs 48,00,000, which cannot be right since taxable salary is "
                    "gross less exemptions and the standard deduction. Which figure "
                    "comes from your Form 16?"],
         ambiguities=["gross vs taxable salary conflated"]),
    dict(id="NL-050", style="english", fmt="annual_gross", outcome=C,
         text="My father is 75 and I'm 48. Gross 17,00,000. We paid 55,000 for his "
              "insurance and 30,000 for mine, and he also had 40,000 of medical "
              "bills.",
         contradiction="the parents' limb is capped at Rs 50,000 and the "
                       "expenditure limb is unavailable because he is insured",
         questions=["Your father's premium of Rs 55,000 is capped at Rs 50,000 under "
                    "s.80D(4), and because he is insured the Rs 40,000 of medical "
                    "bills cannot be claimed under s.80D(2)(d). Shall I apply the "
                    "statutory caps and show you the result?"],
         ambiguities=["two separate caps bite at once; confirm before computing"]),
]


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    DATA.mkdir(parents=True, exist_ok=True)

    out = []
    for c in CASES:
        rec = {
            "case_id": c["id"],
            "text": c["text"],
            "language_style": c["style"],
            "salary_format": c["fmt"],
            "expected_outcome": c["outcome"],
            "required_fields": REQUIRED_ALWAYS,
            "verification_status": "hand_worked_ai",
        }
        if c["outcome"] == E:
            rec["expected_fields"] = c["fields"]
            rec["expected_clarifying_questions"] = []
        else:
            rec["expected_fields"] = {}
            rec["missing_or_unusable_fields"] = c.get("missing", [])
            rec["expected_clarifying_questions"] = c["questions"]
        if "contradiction" in c:
            rec["contradiction"] = c["contradiction"]
        if "ambiguities" in c:
            rec["ambiguities"] = c["ambiguities"]
        if "notes" in c:
            rec["notes"] = c["notes"]
        out.append(rec)

    assert len(out) == 50, len(out)
    ids = [r["case_id"] for r in out]
    assert len(set(ids)) == 50, "duplicate case id"

    (DATA / "nl_cases.json").write_text(json.dumps({
        "case_count": len(out),
        "metric_definitions": {
            "field_extraction_accuracy":
                "over expected_outcome == 'extract' cases: fields extracted with the "
                "exact expected value / total expected fields",
            "correct_clarification_rate":
                "over expected_outcome == 'clarify' cases: cases where the parser "
                "asked at least one question and returned no tax figure / all "
                "clarify cases",
            "wrong_guess_rate":
                "over 'clarify' cases: cases where the parser filled a missing, "
                "ambiguous or contradictory field and produced a tax figure anyway "
                "/ all clarify cases",
            "unnecessary_clarification_rate":
                "over 'extract' cases: cases where the parser asked a question "
                "although everything required was present / all extract cases",
        },
        "style_counts": {s: sum(1 for r in out if r["language_style"] == s)
                         for s in sorted({r["language_style"] for r in out})},
        "format_counts": {f: sum(1 for r in out if r["salary_format"] == f)
                          for f in sorted({r["salary_format"] for r in out})},
        "outcome_counts": {o: sum(1 for r in out if r["expected_outcome"] == o)
                           for o in ("extract", "clarify")},
        "cases": out,
    }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    log.info("nl_cases.json: %d cases", len(out))
    log.info("  extract=%d clarify=%d",
             sum(1 for r in out if r["expected_outcome"] == E),
             sum(1 for r in out if r["expected_outcome"] == C))
    for s in sorted({r["language_style"] for r in out}):
        log.info("  style %-9s %d", s, sum(1 for r in out if r["language_style"] == s))
    for f in sorted({r["salary_format"] for r in out}):
        log.info("  format %-14s %d", f, sum(1 for r in out if r["salary_format"] == f))
    log.info("  contradictory cases: %d",
             sum(1 for r in out if "contradiction" in r))


if __name__ == "__main__":
    main()
