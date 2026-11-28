"""Independent test oracle for Project A. NOT the engine under test.

Why this file exists
--------------------
The expected tax in every generated test case has to come from the law, not from
the code being tested. So this module is a deliberately *separate* transcription
of the statute:

* It reads **no** YAML config. Every figure is written out inline, next to the
  provision it comes from.
* It transcribes the old-regime Schedule in the **cumulative** form the Schedule
  actually uses ("Rs. 12,500 plus 20 per cent of the amount by which..."),
  whereas `project_a/rules_engine/` works from marginal slab rates in config.
  The two therefore fail differently, which is the point.
* It was written before any engine code existed.

If the engine and this oracle ever agree, that is two independent readings of the
same words agreeing. If they disagree, at least one is wrong and the test suite
says which case.

Status: Hand-worked (AI-generated). NOT independently verified.

Clause IDs match `clause_registry` in project_a/config/fy_*.yaml.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

Regime = Literal["old", "new"]

METRO_CITIES = {
    # Rule 2A(c)(i) names exactly these four. Current names accepted as aliases.
    "bombay", "mumbai", "calcutta", "kolkata", "delhi", "madras", "chennai",
}


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------
@dataclass
class Taxpayer:
    """One test subject. All money in whole rupees."""

    case_id: str
    fy: str = "2024-25"
    age: int = 35

    gross_salary: int = 0          # includes HRA received
    basic_salary: int = 0          # for the Rule 2A salary base
    da_forming_part: int = 0       # DA only where terms of employment so provide
    hra_received: int = 0
    rent_paid: int = 0
    city: str = "Pune"             # metro test is on the city, per Rule 2A

    deduction_80c: int = 0
    deduction_80ccd_1b: int = 0

    premium_80d_self: int = 0
    premium_80d_parents: int = 0
    medical_80d_self: int = 0      # allowed only if senior AND uninsured
    medical_80d_parents: int = 0
    preventive_80d: int = 0        # counted inside the self/family bucket
    parents_are_senior: bool = False

    home_loan_interest: int = 0
    home_loan_qualifying: bool = True   # borrowed on/after 1-4-1999, done in 5 yrs

    @property
    def is_senior(self) -> bool:
        return self.age >= 60

    @property
    def age_band(self) -> str:
        if self.age >= 80:
            return "super_senior"
        if self.age >= 60:
            return "senior"
        return "below_60"

    @property
    def is_metro(self) -> bool:
        return self.city.strip().lower() in METRO_CITIES


@dataclass
class Line:
    """One traceable line of the computation."""

    label: str
    amount: int | float
    clause: str
    detail: str = ""


@dataclass
class Result:
    regime: Regime
    total_income: int
    tax_before_rebate: float
    rebate: float
    surcharge: float
    marginal_relief: float
    cess: float
    tax_payable: int
    lines: list[Line] = field(default_factory=list)

    def as_dict(self) -> dict:
        d = asdict(self)
        d["lines"] = [asdict(line) for line in self.lines]
        return d


# ---------------------------------------------------------------------------
# Statutory rounding, ss.288A / 288B
# ---------------------------------------------------------------------------
def round_to_ten(amount: float) -> int:
    """Nearest multiple of ten, 'five or more' rounding up. Paise ignored first."""
    rupees = Decimal(int(amount))             # "any part of a rupee ... ignored"
    return int((rupees / 10).quantize(Decimal("1"), rounding=ROUND_HALF_UP) * 10)


# ---------------------------------------------------------------------------
# Slab tax - literal transcription
# ---------------------------------------------------------------------------
def old_regime_slab_tax(total_income: int, age_band: str, fy: str) -> float:
    """Finance Act 2025, First Schedule Part I Paragraph A (FY 2024-25).

    Written in the Schedule's own cumulative form on purpose.
    """
    # FY 2025-26 is identical: Finance Act 2025, First Schedule Part III,
    # Paragraph A states the same three tables. Verified against the extract,
    # not assumed from the absence of a news story about it.
    if fy not in ("2024-25", "2025-26"):
        raise ValueError(f"oracle has no old-regime table for FY {fy}")
    ti = total_income
    if age_band == "below_60":                      # item (I)
        if ti <= 250_000:
            return 0.0
        if ti <= 500_000:
            return 0.05 * (ti - 250_000)
        if ti <= 1_000_000:
            return 12_500 + 0.20 * (ti - 500_000)
        return 1_12_500 + 0.30 * (ti - 1_000_000)
    if age_band == "senior":                        # item (II), 60 to 79
        if ti <= 300_000:
            return 0.0
        if ti <= 500_000:
            return 0.05 * (ti - 300_000)
        if ti <= 1_000_000:
            return 10_000 + 0.20 * (ti - 500_000)
        return 1_10_000 + 0.30 * (ti - 1_000_000)
    if age_band == "super_senior":                  # item (III), 80+
        if ti <= 500_000:
            return 0.0
        if ti <= 1_000_000:
            return 0.20 * (ti - 500_000)
        return 1_00_000 + 0.30 * (ti - 1_000_000)
    raise ValueError(age_band)


def new_regime_slab_tax(total_income: int, fy: str) -> float:
    """Income-tax Act s.115BAC(1A). One table for every age.

    FY 2024-25 = clause (ii), inserted by Finance (No. 2) Act 2024 s.37.
    """
    if fy == "2024-25":
        # clause (ii), inserted by Finance (No. 2) Act 2024 s.37
        table = [(300_000, 0.00), (700_000, 0.05), (1_000_000, 0.10),
                 (1_200_000, 0.15), (1_500_000, 0.20), (None, 0.30)]
    elif fy == "2025-26":
        # clause (iii), inserted by Finance Act 2025 s.25. Note the new 25%
        # band between Rs 20,00,000 and Rs 24,00,000 - the old table went
        # straight from 20% to 30%.
        table = [(400_000, 0.00), (800_000, 0.05), (1_200_000, 0.10),
                 (1_600_000, 0.15), (2_000_000, 0.20), (2_400_000, 0.25),
                 (None, 0.30)]
    else:
        raise ValueError(f"oracle has no new-regime table for FY {fy}")
    tax, lower = 0.0, 0
    for upper, rate in table:
        if upper is None:
            tax += max(0, total_income - lower) * rate
            break
        tax += max(0, min(total_income, upper) - lower) * rate
        lower = upper
        if total_income <= upper:
            break
    return tax


# ---------------------------------------------------------------------------
# Reliefs
# ---------------------------------------------------------------------------
def hra_exemption(tp: Taxpayer) -> tuple[int, str]:
    """Rule 2A: least of three. Returns (exempt amount, which limb bound)."""
    salary = tp.basic_salary + tp.da_forming_part        # Sch.IV Pt A r.2(h)
    limb_a = tp.hra_received
    limb_b = max(0, tp.rent_paid - int(0.10 * salary))
    fraction = 0.50 if tp.is_metro else 0.40
    limb_c = int(fraction * salary)
    least = min(limb_a, limb_b, limb_c)
    names = ["(a) HRA received", "(b) rent - 10% of salary", "(c) 50%/40% of salary"]
    # Name every limb that binds, so a tie is reported as a tie rather than
    # silently attributed to one of them.
    which = " = ".join(n for n, v in zip(names, (limb_a, limb_b, limb_c)) if v == least)
    return max(0, least), which


def deduction_80d(tp: Taxpayer) -> tuple[int, list[Line]]:
    """s.80D(2) with the s.80D(4) senior substitution and the second proviso."""
    lines: list[Line] = []

    # --- self / family bucket: clauses (a) and (c) ---------------------------
    self_cap = 50_000 if tp.is_senior else 25_000          # s.80D(4)
    preventive = min(tp.preventive_80d, 5_000)             # s.80D(2A)
    clause_a = min(tp.premium_80d_self + preventive, self_cap)
    # (c) only for a senior citizen who has NO health insurance (first proviso)
    clause_c = 0
    if tp.is_senior and tp.premium_80d_self == 0:
        clause_c = min(tp.medical_80d_self, 50_000)
    self_total = min(clause_a + clause_c, 50_000)          # second proviso
    if self_total:
        lines.append(Line("80D self/family", self_total, "ITA-80D(2)",
                          f"cap {self_cap}, (a)={clause_a} (c)={clause_c}, "
                          f"overall cap 50000"))

    # --- parents bucket: clauses (b) and (d) --------------------------------
    parent_cap = 50_000 if tp.parents_are_senior else 25_000
    clause_b = min(tp.premium_80d_parents, parent_cap)
    clause_d = 0
    if tp.parents_are_senior and tp.premium_80d_parents == 0:
        clause_d = min(tp.medical_80d_parents, 50_000)
    parent_total = min(clause_b + clause_d, 50_000)
    if parent_total:
        lines.append(Line("80D parents", parent_total, "ITA-80D(2)",
                          f"cap {parent_cap}, (b)={clause_b} (d)={clause_d}, "
                          f"overall cap 50000"))
    return self_total + parent_total, lines


def home_loan_deduction(tp: Taxpayer) -> tuple[int, str]:
    """s.24(b) provisos for a self-occupied house, then the s.71(3A) ceiling."""
    cap = 200_000 if tp.home_loan_qualifying else 30_000
    clause = "ITA-24(b)-proviso2" if tp.home_loan_qualifying else "ITA-24(b)-proviso1"
    allowed = min(tp.home_loan_interest, cap)
    allowed = min(allowed, 200_000)                        # s.71(3A)
    return allowed, clause


# ---------------------------------------------------------------------------
# Surcharge and marginal relief
# ---------------------------------------------------------------------------
def surcharge_rate(total_income: int, regime: Regime, fy: str) -> float:
    # Unchanged for FY 2025-26: Finance Act 2025 First Schedule Part III
    # Paragraph A states the same rates and the same provisos.
    if fy not in ("2024-25", "2025-26"):
        raise ValueError(fy)
    if total_income <= 5_000_000:
        return 0.0
    if total_income <= 10_000_000:
        return 0.10
    if total_income <= 20_000_000:
        return 0.15
    if regime == "new":
        return 0.25                                        # capped, no 37% band
    if total_income <= 50_000_000:
        return 0.25
    return 0.37


def _tax_plus_surcharge(total_income: int, tp: Taxpayer, regime: Regime) -> float:
    """Tax after rebate plus surcharge, before cess. Used by marginal relief."""
    base = (new_regime_slab_tax(total_income, tp.fy) if regime == "new"
            else old_regime_slab_tax(total_income, tp.age_band, tp.fy))
    base -= rebate_87a(total_income, base, regime, tp.fy)
    return base + base * surcharge_rate(total_income, regime, tp.fy)


def marginal_relief_on_surcharge(total_income: int, tax_plus_sc: float,
                                 tp: Taxpayer, regime: Regime) -> tuple[float, str]:
    """Each proviso is a ceiling, so compute the ceiling the statute names.

    At Rs 50,00,000 the proviso compares against 'income-tax on a total income of
    fifty lakh rupees' - income-tax ONLY. At the higher thresholds it compares
    against 'income-tax and surcharge', which is the same thing at those points
    because surcharge is payable there.
    """
    thresholds = [5_000_000, 10_000_000, 20_000_000]
    if regime == "old":
        thresholds.append(50_000_000)
    crossed = [t for t in thresholds if total_income > t]
    if not crossed:
        return 0.0, ""
    threshold = max(crossed)
    at_threshold = _tax_plus_surcharge(threshold, tp, regime)
    ceiling = at_threshold + (total_income - threshold)
    relief = max(0.0, tax_plus_sc - ceiling)
    clause = ("FA2025-s2(3)-115BAC-marginal-relief" if regime == "new"
              else "FA2025-SCH1-PI-A-marginal-relief")
    return relief, clause


def rebate_87a(total_income: int, tax: float, regime: Regime, fy: str) -> float:
    """s.87A. Old regime: a cliff at Rs 5,00,000. New regime: relief above the limit."""
    if fy not in ("2024-25", "2025-26"):
        raise ValueError(fy)
    if regime == "old":
        # The main limb of s.87A is not year-specific and was not amended by
        # Finance Act 2025, which touched only the proviso.
        if total_income <= 500_000:
            return min(tax, 12_500)
        return 0.0
    # New regime, s.87A first proviso. Finance Act 2025 s.20 substituted
    # "seven hundred thousand" with "twelve hundred thousand" and
    # "twenty-five thousand" with "sixty thousand", w.e.f. 1 April 2026.
    limit, cap = ((700_000, 25_000) if fy == "2024-25"
                  else (1_200_000, 60_000))
    if total_income <= limit:
        return min(tax, cap)
    excess = total_income - limit
    if tax > excess:                                       # clause (b)
        return tax - excess
    return 0.0


# ---------------------------------------------------------------------------
# Full computation
# ---------------------------------------------------------------------------
def compute(tp: Taxpayer, regime: Regime) -> Result:
    lines: list[Line] = []
    lines.append(Line("Gross salary", tp.gross_salary, "ITA-15"))

    salary = tp.gross_salary
    if regime == "old" and tp.hra_received:
        exempt, which = hra_exemption(tp)
        if exempt:
            lines.append(Line("Less: HRA exemption", -exempt, "ITR-2A",
                              f"least of three limbs, bound by {which}"))
        salary -= exempt
    elif regime == "new" and tp.hra_received:
        lines.append(Line("HRA exemption denied", 0, "ITA-115BAC(2)(i)",
                          "s.10(13A) excluded under the new regime"))

    std = min(75_000 if regime == "new" else 50_000, max(0, salary))
    lines.append(Line("Less: standard deduction s.16(ia)", -std,
                      "ITA-16(ia)-proviso" if regime == "new" else "ITA-16(ia)",
                      "capped at the amount of the salary"))
    income_from_salary = salary - std

    gti = income_from_salary
    if tp.home_loan_interest:
        if regime == "old":
            allowed, clause = home_loan_deduction(tp)
            lines.append(Line("Less: self-occupied interest s.24(b)", -allowed, clause))
            gti -= allowed
        else:
            lines.append(Line("Self-occupied interest denied", 0, "ITA-115BAC(2)(i)",
                              "s.24(b) excluded for a s.23(2) property"))

    chapter_via = 0
    if regime == "old":
        c80c = min(tp.deduction_80c, 150_000)              # s.80C(1) / s.80CCE
        if c80c:
            lines.append(Line("Less: s.80C", -c80c, "ITA-80C(1)", "cap 150000"))
        c80ccd = min(tp.deduction_80ccd_1b, 50_000)
        if c80ccd:
            lines.append(Line("Less: s.80CCD(1B)", -c80ccd, "ITA-80CCD(1B)",
                              "cap 50000, outside the s.80CCE ceiling"))
        c80d, d_lines = deduction_80d(tp)
        for line in d_lines:
            line.amount = -line.amount
            line.label = "Less: " + line.label
            lines.append(line)
        chapter_via = c80c + c80ccd + c80d
        chapter_via = min(chapter_via, max(0, gti))         # s.80A(2)
    elif any((tp.deduction_80c, tp.deduction_80ccd_1b,
              tp.premium_80d_self, tp.premium_80d_parents)):
        lines.append(Line("Chapter VI-A deductions denied", 0, "ITA-115BAC(2)(i)",
                          "only ss.80CCD(2), 80CCH(2), 80JJAA survive"))

    total_income = round_to_ten(max(0, gti - chapter_via))
    lines.append(Line("Total income (rounded)", total_income, "ITA-288A"))

    tax = (new_regime_slab_tax(total_income, tp.fy) if regime == "new"
           else old_regime_slab_tax(total_income, tp.age_band, tp.fy))
    lines.append(Line("Income-tax at slab rates", tax,
                      "ITA-115BAC(1A)(ii)" if regime == "new" else "FA2025-SCH1-PI-A"))

    rebate = rebate_87a(total_income, tax, regime, tp.fy)
    if rebate:
        lines.append(Line("Less: s.87A rebate", -rebate,
                          "ITA-87A-proviso(a)" if regime == "new" else "ITA-87A"))
    after_rebate = tax - rebate

    sc_rate = surcharge_rate(total_income, regime, tp.fy)
    surcharge = after_rebate * sc_rate
    if surcharge:
        lines.append(Line("Add: surcharge", surcharge,
                          "FA2025-s2(3)-115BAC-proviso" if regime == "new"
                          else "FA2025-SCH1-PI-A-surcharge",
                          f"{sc_rate:.0%} of post-rebate income-tax"))

    relief, relief_clause = marginal_relief_on_surcharge(
        total_income, after_rebate + surcharge, tp, regime)
    if relief:
        lines.append(Line("Less: marginal relief", -relief, relief_clause))

    taxable = after_rebate + surcharge - relief
    cess = 0.04 * taxable
    if cess:
        lines.append(Line("Add: Health and Education Cess @ 4%", cess, "FA2025-s2(11)"))

    payable = round_to_ten(taxable + cess)
    lines.append(Line("Tax payable (rounded)", payable, "ITA-288B"))

    return Result(regime=regime, total_income=total_income, tax_before_rebate=tax,
                  rebate=rebate, surcharge=surcharge, marginal_relief=relief,
                  cess=cess, tax_payable=payable, lines=lines)


def recommend(old: Result, new: Result) -> str:
    """Lower tax wins. Tie -> new regime (see ASSUMPTIONS.md 11.4)."""
    if old.tax_payable < new.tax_payable:
        return "old"
    return "new"
