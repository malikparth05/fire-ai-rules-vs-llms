"""Implementation A: the deterministic tax engine.

No tax figure is written in this file. Every slab, rate, cap and threshold is
read from the financial-year config, so a Budget change is a config edit.

The two regimes are assembled separately - `_compute_old` and `_compute_new`
each decide their own reliefs - and share only primitives (slab arithmetic,
surcharge, rounding) that are genuinely regime-independent. That is deliberate:
the regimes diverge in which reliefs apply, not in how tax is added up, and
fusing them behind flags is how the new regime ends up quietly granting HRA.
"""
from __future__ import annotations

import logging
from typing import Callable

from schema import (BreakdownLine, RegimeResult, Status, TaxInput, TaxOutput,
                    failure, has_errors, validate)

from .config import FYConfig, available_years, load_config

log = logging.getLogger(__name__)

IMPL = "rules"
CHARGING_CLAUSE = "ITA-15"       # salary is chargeable under the head "Salaries"


# ---------------------------------------------------------------------------
# Primitives
# ---------------------------------------------------------------------------
def slab_tax(total_income: int, slabs: list[dict]) -> float:
    """Marginal slab arithmetic. `upto: null` marks the open top band."""
    tax, lower = 0.0, 0
    for band in slabs:
        upper = band["upto"]
        if upper is None:
            tax += max(0, total_income - lower) * band["rate"]
            break
        tax += max(0, min(total_income, upper) - lower) * band["rate"]
        lower = upper
        if total_income <= upper:
            break
    return tax


def surcharge_rate(total_income: int, surcharge_cfg: dict) -> float:
    rate = 0.0
    for band in surcharge_cfg["bands"]:
        if total_income > band["above"]:
            rate = band["rate"]
    cap = surcharge_cfg.get("max_rate")
    return min(rate, cap) if cap is not None else rate


def rebate(total_income: int, tax: float, rebate_cfg: dict) -> float:
    """s.87A. The old-regime limb is a cliff; the new-regime limb has relief."""
    limit = rebate_cfg["total_income_limit"]
    if total_income <= limit:
        return min(tax, rebate_cfg["max_rebate"])
    if not rebate_cfg.get("marginal_relief"):
        return 0.0
    excess = total_income - limit
    return tax - excess if tax > excess else 0.0


def marginal_relief(total_income: int, tax_plus_surcharge: float,
                    surcharge_cfg: dict,
                    at_income: Callable[[int], float]) -> tuple[float, str]:
    """Each surcharge proviso is a ceiling, so compute the ceiling it names.

    At the lowest threshold the proviso compares against "income-tax on a total
    income of fifty lakh rupees" - no surcharge is payable there, so
    `at_income` returns tax alone and the two readings coincide.
    """
    crossed = [t for t in surcharge_cfg["marginal_relief_thresholds"]
               if total_income > t]
    if not crossed:
        return 0.0, ""
    threshold = max(crossed)
    ceiling = at_income(threshold) + (total_income - threshold)
    return max(0.0, tax_plus_surcharge - ceiling), \
        surcharge_cfg["marginal_relief_clause"]


# ---------------------------------------------------------------------------
# Reliefs
# ---------------------------------------------------------------------------
def hra_exemption(inp: TaxInput, cfg: FYConfig) -> tuple[int, str]:
    """Rule 2A: least of the three limbs. Returns (amount, which limb bound)."""
    h = cfg.hra
    salary = inp.hra_salary_base
    limbs = {
        "(a) HRA received": inp.hra_received,
        "(b) rent paid less one-tenth of salary":
            max(0, inp.rent_paid - int(h["rent_minus_salary_fraction"] * salary)),
        "(c) fraction of salary":
            int((h["metro_fraction"] if _is_metro(inp.city, h)
                 else h["non_metro_fraction"]) * salary),
    }
    least = min(limbs.values())
    bound = " = ".join(name for name, value in limbs.items() if value == least)
    return max(0, least), bound


def _is_metro(city: str, hra_cfg: dict) -> bool:
    return city.strip().lower() in {c.lower() for c in hra_cfg["metro_cities"]}


def deduction_80d(inp: TaxInput, cfg: FYConfig) -> tuple[int, list[BreakdownLine]]:
    """s.80D(2) with the s.80D(4) senior substitution and the second proviso."""
    d = cfg.deductions["section_80d"]
    lines: list[BreakdownLine] = []
    total = 0

    senior_age = d["senior_citizen_age"]
    self_is_senior = inp.age is not None and inp.age >= senior_age
    for who, is_senior, premium, medical, cap_key, cap_senior_key, overall_key in (
        ("self/family", self_is_senior, inp.premium_80d_self, inp.medical_80d_self,
         "self_family_insurance_cap", "self_family_insurance_cap_if_senior",
         "self_family_overall_cap"),
        ("parents", inp.parents_are_senior, inp.premium_80d_parents,
         inp.medical_80d_parents, "parents_insurance_cap",
         "parents_insurance_cap_if_senior", "parents_overall_cap"),
    ):
        cap = d[cap_senior_key] if is_senior else d[cap_key]
        preventive = (min(inp.preventive_80d, d["preventive_health_checkup_cap"])
                      if who == "self/family" else 0)
        insurance_limb = min(premium + preventive, cap)
        # The medical-expenditure limb needs a senior citizen with no insurance.
        expenditure_limb = 0
        if is_senior and premium == 0:
            key = ("self_family_medical_expenditure_cap" if who == "self/family"
                   else "parents_medical_expenditure_cap")
            expenditure_limb = min(medical, d[key])
        allowed = min(insurance_limb + expenditure_limb, d[overall_key])
        if allowed:
            lines.append(BreakdownLine(
                f"Less: s.80D {who}", -allowed, d["clause"],
                f"cap {cap:,} (senior={is_senior}); insurance limb "
                f"{insurance_limb:,}, expenditure limb {expenditure_limb:,}; "
                f"overall cap {d[overall_key]:,}"))
        total += allowed
    return total, lines


def home_loan_interest(inp: TaxInput, cfg: FYConfig) -> tuple[int, str]:
    """s.24(b) provisos, then the s.71(3A) ceiling on set-off against salary."""
    d = cfg.deductions["home_loan_interest_self_occupied"]
    qualifying = inp.home_loan_qualifying
    cap = d["cap_qualifying"] if qualifying else d["cap_non_qualifying"]
    clause = d["clause"] if qualifying else d["fallback_clause"]
    allowed = min(inp.home_loan_interest, cap)
    set_off_cap = cfg.deductions["house_property_loss_set_off_cap"]["cap"]
    return min(allowed, set_off_cap), clause


# ---------------------------------------------------------------------------
# Regime assembly
# ---------------------------------------------------------------------------
def _standard_deduction(salary: int, regime_cfg: dict) -> tuple[int, str]:
    """s.16(ia): the stated amount, or the salary, whichever is less."""
    spec = regime_cfg["standard_deduction"]
    return min(spec["amount"], max(0, salary)), spec["clause"]


def _compute_old(inp: TaxInput, cfg: FYConfig) -> RegimeResult:
    r = cfg.regime("old")
    lines = [BreakdownLine("Gross salary", inp.gross_salary, CHARGING_CLAUSE)]

    salary = inp.gross_salary
    if r["allows"]["hra_exemption"] and inp.hra_received:
        exempt, bound = hra_exemption(inp, cfg)
        if exempt:
            lines.append(BreakdownLine("Less: HRA exemption", -exempt,
                                       cfg.hra["clause"],
                                       f"least of three limbs, bound by {bound}"))
        salary -= exempt

    std, std_clause = _standard_deduction(salary, r)
    lines.append(BreakdownLine("Less: standard deduction s.16(ia)", -std, std_clause,
                               "capped at the amount of the salary"))
    gti = salary - std

    if inp.home_loan_interest and r["allows"]["home_loan_interest_self_occupied"]:
        allowed, clause = home_loan_interest(inp, cfg)
        lines.append(BreakdownLine("Less: self-occupied interest s.24(b)",
                                   -allowed, clause))
        gti -= allowed

    chapter_via = 0
    if r["allows"]["section_80c"]:
        spec = cfg.deductions["section_80cce_aggregate"]
        allowed = min(inp.deduction_80c, cfg.deductions["section_80c"]["cap"],
                      spec["cap"])
        if allowed:
            lines.append(BreakdownLine("Less: s.80C", -allowed,
                                       cfg.deductions["section_80c"]["clause"],
                                       f"s.80CCE aggregate cap {spec['cap']:,}"))
        chapter_via += allowed
    if r["allows"]["section_80ccd_1b"]:
        spec = cfg.deductions["section_80ccd_1b"]
        allowed = min(inp.deduction_80ccd_1b, spec["cap"])
        if allowed:
            lines.append(BreakdownLine("Less: s.80CCD(1B)", -allowed, spec["clause"],
                                       "outside the s.80CCE ceiling"))
        chapter_via += allowed
    if r["allows"]["section_80d"]:
        amount, d_lines = deduction_80d(inp, cfg)
        lines.extend(d_lines)
        chapter_via += amount

    chapter_via = min(chapter_via, max(0, gti))        # s.80A(2)
    total_income = cfg.round_income(max(0, gti - chapter_via))
    deductions_total = (inp.gross_salary or 0) - total_income
    lines.append(BreakdownLine("Total income (rounded)", total_income, "ITA-288A"))
    return _charge(inp, cfg, "old", total_income, deductions_total, lines)


def _compute_new(inp: TaxInput, cfg: FYConfig) -> RegimeResult:
    r = cfg.regime("new")
    lines = [BreakdownLine("Gross salary", inp.gross_salary, CHARGING_CLAUSE)]

    denied = r["disallowance_clause"]
    if inp.hra_received and not r["allows"]["hra_exemption"]:
        lines.append(BreakdownLine("HRA exemption not available", 0, denied,
                                   "s.10(13A) excluded under s.115BAC(1A)"))
    if inp.home_loan_interest and not r["allows"]["home_loan_interest_self_occupied"]:
        lines.append(BreakdownLine("Self-occupied interest not available", 0, denied,
                                   "s.24(b) excluded for a s.23(2) property"))
    if any((inp.deduction_80c, inp.deduction_80ccd_1b, inp.premium_80d_self,
            inp.premium_80d_parents, inp.medical_80d_self,
            inp.medical_80d_parents)):
        lines.append(BreakdownLine("Chapter VI-A deductions not available", 0, denied,
                                   "only ss.80CCD(2), 80CCH(2) and 80JJAA survive"))

    std, std_clause = _standard_deduction(inp.gross_salary, r)
    lines.append(BreakdownLine("Less: standard deduction s.16(ia)", -std, std_clause,
                               "capped at the amount of the salary"))
    total_income = cfg.round_income(max(0, inp.gross_salary - std))
    deductions_total = (inp.gross_salary or 0) - total_income
    lines.append(BreakdownLine("Total income (rounded)", total_income, "ITA-288A"))
    return _charge(inp, cfg, "new", total_income, deductions_total, lines)


def _charge(inp: TaxInput, cfg: FYConfig, regime: str, total_income: int,
            deductions_total: int, lines: list[BreakdownLine]) -> RegimeResult:
    """Slab tax -> rebate -> surcharge -> marginal relief -> cess -> rounding."""
    r = cfg.regime(regime)
    slabs = cfg.slabs(regime, cfg.age_band_for(inp.age))

    tax = slab_tax(total_income, slabs)
    lines.append(BreakdownLine("Income-tax at slab rates", tax, r["slabs_clause"]))

    rebate_cfg = r["rebate_87a"]
    reb = rebate(total_income, tax, rebate_cfg)
    if reb:
        limit = rebate_cfg["total_income_limit"]
        detail = (f"limit Rs {limit:,}, maximum Rs {rebate_cfg['max_rebate']:,}"
                  + (f"; marginal relief applies above the limit "
                     f"(per {rebate_cfg['marginal_relief_clause']})"
                     if rebate_cfg.get("marginal_relief") else "")
                  + ("; FY 2024-25 figures evidenced by FA2025-s20-87A"
                     if regime == "new" else ""))
        lines.append(BreakdownLine("Less: s.87A rebate", -reb,
                                   rebate_cfg["clause"], detail))
    after_rebate = tax - reb

    sc_cfg = r["surcharge"]
    rate = surcharge_rate(total_income, sc_cfg)
    sur = after_rebate * rate
    if sur:
        lines.append(BreakdownLine("Add: surcharge", sur, sc_cfg["clause"],
                                   f"{rate:.0%} of post-rebate income-tax"))

    def at_income(income: int) -> float:
        """Tax plus surcharge at a hypothetical total income, for the ceiling."""
        base = slab_tax(income, slabs)
        base -= rebate(income, base, r["rebate_87a"])
        return base * (1 + surcharge_rate(income, sc_cfg))

    relief, relief_clause = marginal_relief(total_income, after_rebate + sur,
                                            sc_cfg, at_income)
    if relief:
        lines.append(BreakdownLine("Less: marginal relief on surcharge", -relief,
                                   relief_clause))

    chargeable = after_rebate + sur - relief
    cess_cfg = cfg.cess
    cess = chargeable * cess_cfg["rate"]
    if cess:
        lines.append(BreakdownLine(
            f"Add: {cess_cfg['name']} @ {cess_cfg['rate']:.0%}", cess,
            cess_cfg["clause"]))

    payable = cfg.round_tax(chargeable + cess)
    lines.append(BreakdownLine("Tax payable (rounded)", payable, "ITA-288B"))

    return RegimeResult(regime=regime, total_income=total_income,
                        tax_before_rebate=tax, rebate=reb, surcharge=sur,
                        marginal_relief=relief, cess=cess, tax_payable=payable,
                        deductions_total=deductions_total, lines=lines)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def compute(inp: TaxInput, cfg: FYConfig | None = None) -> TaxOutput:
    """Compute both regimes and recommend one. Never raises on bad input."""
    try:
        senior_age = (cfg or load_config(inp.fy)).senior_citizen_age
    except Exception:                                   # noqa: BLE001
        senior_age = 60
    issues = validate(inp, supported_years=tuple(available_years()),
                      senior_citizen_age=senior_age)
    if has_errors(issues):
        log.info("case %s refused: %s", inp.case_id,
                 ", ".join(i.code for i in issues if i.severity == "error"))
        return failure(inp.case_id, inp.fy, IMPL, Status.VALIDATION_ERROR, issues)
    if issues:
        log.info("case %s computed with warnings: %s", inp.case_id,
                 ", ".join(i.code for i in issues))

    cfg = cfg or load_config(inp.fy)
    old = _compute_old(inp, cfg)
    new = _compute_new(inp, cfg)
    # Tie goes to the new regime - see ASSUMPTIONS.md 11.4.
    recommended = "old" if old.tax_payable < new.tax_payable else "new"
    saving = abs(old.tax_payable - new.tax_payable)

    if saving:
        explanation = (
            f"The {recommended} regime costs Rs {min(old.tax_payable, new.tax_payable):,} "
            f"against Rs {max(old.tax_payable, new.tax_payable):,} under the other, "
            f"a saving of Rs {saving:,}. "
            f"Deductions and exemptions claimed: Rs {old.deductions_total:,} under "
            f"the old regime, Rs {new.deductions_total:,} under the new one."
        )
    else:
        explanation = (
            f"Both regimes produce Rs {old.tax_payable:,}. The new regime is "
            f"recommended on the tie because it needs no proof of investment or "
            f"rent (ASSUMPTIONS.md 11.4)."
        )

    return TaxOutput(case_id=inp.case_id, fy=inp.fy, implementation=IMPL,
                     status=Status.OK, old=old, new=new,
                     recommended_regime=recommended, explanation=explanation,
                     issues=issues, meta={"config": cfg.path.name})
