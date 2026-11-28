"""What Gemini is asked to compile, one group per call.

Splitting the config into groups rather than asking for the whole file at once
is not a token optimisation. It is so that the review in REVIEW.md can be done
group by group, and so that one bad group can be rejected without discarding
the rest. Each group names the clause_ids whose text it is allowed to use, so a
group that reaches for a passage it was not given is visible in the diff.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RuleGroup:
    name: str
    config_path: str                 # dotted path this group fills in the config
    clause_ids: tuple[str, ...]      # passages the model may use
    expected_behaviour: str          # what a correct group must do, for REVIEW.md
    schema: dict
    year_specific: bool = False      # does a Budget move this group?


_SLAB_ARRAY = {
    "type": "array",
    "items": {
        "type": "object",
        "properties": {"upto": {"type": "integer"}, "rate": {"type": "number"}},
        "required": ["rate"],
    },
}

GROUPS: tuple[RuleGroup, ...] = (
    RuleGroup(
        "rounding", "rounding", ("ITA-288A", "ITA-288B"),
        "Total income rounds to the nearest multiple of 10 with 'five or more' "
        "rounding up; the amount payable rounds the same way. Nothing else rounds.",
        {"type": "object",
         "properties": {
             "total_income_multiple": {"type": "integer"},
             "tax_payable_multiple": {"type": "integer"},
             "mode": {"type": "string", "enum": ["half_up", "half_down",
                                                 "truncate"]}},
         "required": ["total_income_multiple", "tax_payable_multiple", "mode"]},
    ),
    RuleGroup(
        "old_regime_slabs", "regimes.old.slabs", ("FA2025-SCH1-PI-A",),
        "Three separate tables. Below 60: nil to 2,50,000; 5% to 5,00,000; 20% to "
        "10,00,000; 30% above. 60-79: nil to 3,00,000 then the same. 80+: nil to "
        "5,00,000; 20% to 10,00,000; 30% above - note there is NO 5% band for 80+. "
        "The Schedule states cumulative amounts; these must be converted to "
        "marginal rates per band.",
        {"type": "object",
         "properties": {"below_60": _SLAB_ARRAY, "senior": _SLAB_ARRAY,
                        "super_senior": _SLAB_ARRAY},
         "required": ["below_60", "senior", "super_senior"]},
    ),
    RuleGroup(
        "new_regime_slabs", "regimes.new.slabs", ("ITA-115BAC(1A)",),
        "One table for every age, read from the clause supplied. No age "
        "variants. Convert to marginal rates and leave the top band open.",
        {"type": "object", "properties": {"all_ages": _SLAB_ARRAY},
         "required": ["all_ages"]},
        year_specific=True,
    ),
    RuleGroup(
        "standard_deduction", "deductions.standard_deduction",
        ("ITA-16(ia)",),
        "Rs 50,000 under the old regime and Rs 75,000 under the new, in both "
        "cases limited to the amount of the salary.",
        {"type": "object",
         "properties": {"old_amount": {"type": "integer"},
                        "new_amount": {"type": "integer"},
                        "capped_at_salary": {"type": "boolean"}},
         "required": ["old_amount", "new_amount", "capped_at_salary"]},
    ),
    RuleGroup(
        "hra", "hra", ("ITA-10(13A)", "ITR-2A", "ITA-SCH4-PA-r2(h)"),
        "Least of: HRA received; rent paid less one-tenth of salary; one-half of "
        "salary for Bombay, Calcutta, Delhi or Madras, else two-fifths. 'Salary' "
        "is basic plus dearness allowance where the terms of employment so "
        "provide, and excludes all other allowances. Only those four cities are "
        "metro.",
        {"type": "object",
         "properties": {
             "rent_minus_salary_fraction": {"type": "number"},
             "metro_fraction": {"type": "number"},
             "non_metro_fraction": {"type": "number"},
             "metro_cities": {"type": "array", "items": {"type": "string"}},
             "salary_components": {"type": "array", "items": {"type": "string"}}},
         "required": ["rent_minus_salary_fraction", "metro_fraction",
                      "non_metro_fraction", "metro_cities"]},
    ),
    RuleGroup(
        "chapter_via_caps", "deductions.chapter_via",
        ("ITA-80C(1)", "ITA-80CCE", "ITA-80CCD(1B)"),
        "s.80C is capped at Rs 1,50,000; s.80CCE caps 80C + 80CCC + 80CCD(1) "
        "together at Rs 1,50,000; s.80CCD(1B) adds Rs 50,000 and sits OUTSIDE the "
        "80CCE ceiling.",
        {"type": "object",
         "properties": {"section_80c_cap": {"type": "integer"},
                        "section_80cce_cap": {"type": "integer"},
                        "section_80ccd_1b_cap": {"type": "integer"},
                        "section_80ccd_1b_outside_80cce": {"type": "boolean"}},
         "required": ["section_80c_cap", "section_80cce_cap",
                      "section_80ccd_1b_cap", "section_80ccd_1b_outside_80cce"]},
    ),
    RuleGroup(
        "section_80d", "deductions.section_80d", ("ITA-80D(2)",),
        "Self/family insurance Rs 25,000, or Rs 50,000 where the insured is a "
        "senior citizen; same for parents. Medical expenditure Rs 50,000 for a "
        "senior citizen only, and only where no insurance is in force. The second "
        "proviso caps (a)+(c) at Rs 50,000 and (b)+(d) at Rs 50,000. Preventive "
        "check-ups are limited to Rs 5,000 WITHIN those caps. Senior citizen "
        "means 60 or more.",
        {"type": "object",
         "properties": {
             "self_family_insurance_cap": {"type": "integer"},
             "self_family_insurance_cap_if_senior": {"type": "integer"},
             "parents_insurance_cap": {"type": "integer"},
             "parents_insurance_cap_if_senior": {"type": "integer"},
             "self_family_medical_expenditure_cap": {"type": "integer"},
             "parents_medical_expenditure_cap": {"type": "integer"},
             "self_family_overall_cap": {"type": "integer"},
             "parents_overall_cap": {"type": "integer"},
             "preventive_health_checkup_cap": {"type": "integer"},
             "senior_citizen_age": {"type": "integer"}},
         "required": ["self_family_insurance_cap",
                      "self_family_insurance_cap_if_senior",
                      "parents_insurance_cap",
                      "parents_insurance_cap_if_senior",
                      "self_family_overall_cap", "parents_overall_cap",
                      "preventive_health_checkup_cap", "senior_citizen_age"]},
    ),
    RuleGroup(
        "home_loan", "deductions.home_loan_interest_self_occupied",
        ("ITA-24(b)-proviso2", "ITA-71(3A)"),
        "Rs 30,000 for a self-occupied property under the first proviso, raised to "
        "Rs 2,00,000 where the capital was borrowed on or after 1 April 1999 and "
        "construction completed within five years. The resulting loss can be set "
        "against other income only up to Rs 2,00,000 under s.71(3A).",
        {"type": "object",
         "properties": {"cap_qualifying": {"type": "integer"},
                        "cap_non_qualifying": {"type": "integer"},
                        "qualifying_borrowed_on_or_after": {"type": "string"},
                        "qualifying_completion_years": {"type": "integer"},
                        "set_off_cap": {"type": "integer"}},
         "required": ["cap_qualifying", "cap_non_qualifying", "set_off_cap"]},
    ),
    RuleGroup(
        "rebate_87a", "regimes.*.rebate_87a",
        ("ITA-87A", "FA2025-s20-87A"),
        "Old regime: total income up to Rs 5,00,000 gets the lesser of the tax "
        "and Rs 12,500, with NO marginal relief - unchanged in both years. New "
        "regime: the first proviso clause (a) gives the limit and the cap, and "
        "clause (b) gives marginal relief above the limit. Finance Act 2025 "
        "s.20 substituted Rs 7,00,000 -> Rs 12,00,000 and Rs 25,000 -> "
        "Rs 60,000 with effect from 1 April 2026, so FY 2024-25 uses the "
        "PRE-amendment figures and FY 2025-26 the post-amendment ones. Read the "
        "effective date carefully; this is the single easiest figure to get "
        "wrong in this whole exercise.",
        {"type": "object",
         "properties": {
             "old": {"type": "object",
                     "properties": {"total_income_limit": {"type": "integer"},
                                    "max_rebate": {"type": "integer"},
                                    "marginal_relief": {"type": "boolean"}},
                     "required": ["total_income_limit", "max_rebate",
                                  "marginal_relief"]},
             "new": {"type": "object",
                     "properties": {"total_income_limit": {"type": "integer"},
                                    "max_rebate": {"type": "integer"},
                                    "marginal_relief": {"type": "boolean"}},
                     "required": ["total_income_limit", "max_rebate",
                                  "marginal_relief"]}},
         "required": ["old", "new"]},
        year_specific=True,
    ),
    RuleGroup(
        "surcharge", "regimes.*.surcharge",
        ("FA2025-SCH1-PI-A-surcharge", "FA2025-s2(3)-115BAC-proviso"),
        "Old regime: 10% above Rs 50 lakh, 15% above Rs 1 crore, 25% above Rs 2 "
        "crore, 37% above Rs 5 crore, with marginal relief at each of those four "
        "thresholds. New regime: the same up to 25% above Rs 2 crore and NO 37% "
        "band, so three marginal-relief thresholds.",
        {"type": "object",
         "properties": {
             "old": {"type": "object",
                     "properties": {
                         "bands": {"type": "array", "items": {
                             "type": "object",
                             "properties": {"above": {"type": "integer"},
                                            "rate": {"type": "number"}},
                             "required": ["above", "rate"]}},
                         "marginal_relief_thresholds": {
                             "type": "array", "items": {"type": "integer"}}},
                     "required": ["bands", "marginal_relief_thresholds"]},
             "new": {"type": "object",
                     "properties": {
                         "bands": {"type": "array", "items": {
                             "type": "object",
                             "properties": {"above": {"type": "integer"},
                                            "rate": {"type": "number"}},
                             "required": ["above", "rate"]}},
                         "max_rate": {"type": "number"},
                         "marginal_relief_thresholds": {
                             "type": "array", "items": {"type": "integer"}}},
                     "required": ["bands", "marginal_relief_thresholds"]}},
         "required": ["old", "new"]},
    ),
    RuleGroup(
        "cess", "cess", ("FA2025-s2(11)",),
        "4% of income-tax plus surcharge, applied after marginal relief.",
        {"type": "object",
         "properties": {"rate": {"type": "number"}, "name": {"type": "string"},
                        "base": {"type": "string"}},
         "required": ["rate", "name"]},
    ),
    RuleGroup(
        "new_regime_disallowances", "regimes.new.allows",
        ("ITA-115BAC(2)(i)",),
        "Under s.115BAC the new regime denies the s.10(13A) HRA exemption, "
        "s.24(b) interest on a self-occupied property, and all of Chapter VI-A "
        "except ss.80CCD(2), 80CCH(2) and 80JJAA - so 80C, 80CCD(1B) and 80D are "
        "all unavailable. The s.16(ia) standard deduction IS still available.",
        {"type": "object",
         "properties": {"hra_exemption": {"type": "boolean"},
                        "section_80c": {"type": "boolean"},
                        "section_80ccd_1b": {"type": "boolean"},
                        "section_80d": {"type": "boolean"},
                        "home_loan_interest_self_occupied": {"type": "boolean"},
                        "standard_deduction": {"type": "boolean"}},
         "required": ["hra_exemption", "section_80c", "section_80ccd_1b",
                      "section_80d", "home_loan_interest_self_occupied"]},
    ),
)


def groups_for(fy: str) -> tuple[RuleGroup, ...]:
    """Every group, with the year-specific ones pointed at that year's clause.

    The clause ids differ by year - s.115BAC(1A)(ii) for FY 2024-25 and (iii)
    for FY 2025-26 - and source_pack resolves them per year, so the group only
    has to say WHICH provision it wants, not which year's wording.
    """
    slab_clause = {"2024-25": "ITA-115BAC(1A)(ii)",
                   "2025-26": "ITA-115BAC(1A)(iii)"}
    if fy not in slab_clause:
        raise KeyError(f"no rule groups defined for FY {fy}")
    out = []
    for group in GROUPS:
        if group.name == "new_regime_slabs":
            out.append(RuleGroup(group.name, group.config_path,
                                 (slab_clause[fy],), group.expected_behaviour,
                                 group.schema, group.year_specific))
        else:
            out.append(group)
    return tuple(out)


def changed_groups(fy: str) -> tuple[RuleGroup, ...]:
    """Only the groups a Budget actually moves.

    Recompiling all twelve for a new year would spend quota re-deriving rules
    that did not change. For FY 2025-26 the Finance Act touched the new-regime
    slab table and s.87A, and nothing else in this scope - verified against
    First Schedule Part III rather than assumed.
    """
    return tuple(g for g in groups_for(fy) if g.year_specific)
