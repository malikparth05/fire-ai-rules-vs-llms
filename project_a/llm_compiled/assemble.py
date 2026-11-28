"""Implementation C, step 2: assemble the compiled groups into a usable config.

What the model produced and what this file supplies are kept strictly apart, and
REVIEW.md says so:

* **Compiled by Gemini** - every slab, rate, cap, threshold, fraction and
  boolean in the groups listed in `rule_groups.GROUPS`.
* **Scaffolding supplied here** - the file's shape, the `meta` block, and the
  `clause_registry` (which is provenance, not a rule: it maps a clause id to the
  extract it was read from, and the model is not asked to invent it).

If a group is missing or failed, assembly refuses. A half-compiled config that
silently inherits the hand-written values for the rest would make Implementation
C look far better than it is.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent


def _suffix(fy: str) -> str:
    return "" if fy == "2024-25" else f"_{fy.replace('-', '_')}"


def hand_config(fy: str) -> Path:
    return HERE.parent / "config" / f"fy_{fy.replace('-', '_')}.yaml"


def groups_json(fy: str) -> Path:
    return HERE / "generated" / f"compiled_groups{_suffix(fy)}.json"


def out_yaml(fy: str) -> Path:
    return HERE / "generated" / f"fy_{fy.replace('-', '_')}.compiled.yaml"


HAND_CONFIG = hand_config("2024-25")
GROUPS_JSON = groups_json("2024-25")
OUT_YAML = out_yaml("2024-25")

log = logging.getLogger(__name__)


class AssemblyError(RuntimeError):
    pass


DERIVATION_KEY = "derivation"   # the model's own note; never a config value


def _slabs(raw: list[dict]) -> list[dict]:
    """Normalise a compiled slab table to the engine's shape."""
    out = []
    for band in raw:
        upto = band.get("upto")
        out.append({"upto": None if upto in (None, 0) else int(upto),
                    "rate": float(band["rate"])})
    if out and out[-1]["upto"] is not None:
        # The model was told to omit `upto` on the open top band. If it did not,
        # that is a finding for REVIEW.md, not something to silently repair.
        raise AssemblyError(
            f"compiled slab table has a closed top band (upto="
            f"{out[-1]['upto']}); the statute's top band is open-ended")
    return out


def load_groups(fy: str = "2024-25") -> dict[str, dict]:
    path = groups_json(fy)
    if not path.exists():
        raise AssemblyError(
            f"{path} does not exist. Run compile_rules.py --live first.")
    payload = json.loads(path.read_text(encoding="utf-8"))
    failed = [g["group"] for g in payload["groups"] if g["status"] != "compiled"]
    if failed:
        raise AssemblyError(
            f"these groups have not compiled: {failed}. Implementation C is not "
            f"assembled from a partial compile.")
    return {g["group"]: g["generated"] for g in payload["groups"]}


def assemble(fy: str = "2024-25") -> dict[str, Any]:
    g = load_groups(fy)
    hand = yaml.safe_load(hand_config(fy).read_text(encoding="utf-8"))

    rounding = g["rounding"]
    std = g["standard_deduction"]
    via = g["chapter_via_caps"]
    d80 = g["section_80d"]
    loan = g["home_loan"]
    reb = g["rebate_87a"]
    sur = g["surcharge"]
    hra = g["hra"]
    allows_new = g["new_regime_disallowances"]

    config: dict[str, Any] = {
        # --- scaffolding, not compiled ------------------------------------
        "meta": {
            **hand["meta"],
            "provenance": "LLM-compiled by project_a/llm_compiled/compile_rules.py",
            "human_reviewed": False,
        },
        "age_bands": hand["age_bands"],
        "age_band_clause": hand["age_band_clause"],
        "clause_registry": hand["clause_registry"],

        # --- compiled ------------------------------------------------------
        "rounding": {
            "total_income": {"multiple": int(rounding["total_income_multiple"]),
                             "mode": rounding["mode"], "clause": "ITA-288A"},
            "tax_payable": {"multiple": int(rounding["tax_payable_multiple"]),
                            "mode": rounding["mode"], "clause": "ITA-288B"},
        },
        "cess": {"name": g["cess"].get("name", "Health and Education Cess"),
                 "rate": float(g["cess"]["rate"]),
                 "base": "tax_plus_surcharge", "clause": "FA2025-s2(11)"},
        "hra": {
            "rent_minus_salary_fraction":
                float(hra["rent_minus_salary_fraction"]),
            "metro_fraction": float(hra["metro_fraction"]),
            "non_metro_fraction": float(hra["non_metro_fraction"]),
            "metro_cities": list(hra["metro_cities"]),
            "salary_components": list(hra.get("salary_components") or []),
            "clause": "ITR-2A",
            "salary_definition_clause": "ITA-SCH4-PA-r2(h)",
        },
        "deductions": {
            "standard_deduction_old": {"amount": int(std["old_amount"]),
                                       "clause": "ITA-16(ia)"},
            "standard_deduction_new": {"amount": int(std["new_amount"]),
                                       "clause": "ITA-16(ia)-proviso"},
            "section_80c": {"cap": int(via["section_80c_cap"]),
                            "clause": "ITA-80C(1)"},
            "section_80cce_aggregate": {
                "cap": int(via["section_80cce_cap"]),
                "covers": ["section_80c", "section_80ccc", "section_80ccd_1"],
                "clause": "ITA-80CCE"},
            "section_80ccd_1b": {
                "cap": int(via["section_80ccd_1b_cap"]),
                "outside_80cce": bool(via["section_80ccd_1b_outside_80cce"]),
                "clause": "ITA-80CCD(1B)"},
            "section_80d": {
                "self_family_insurance_cap":
                    int(d80["self_family_insurance_cap"]),
                "self_family_insurance_cap_if_senior":
                    int(d80["self_family_insurance_cap_if_senior"]),
                "parents_insurance_cap": int(d80["parents_insurance_cap"]),
                "parents_insurance_cap_if_senior":
                    int(d80["parents_insurance_cap_if_senior"]),
                "self_family_medical_expenditure_cap":
                    int(d80.get("self_family_medical_expenditure_cap") or 0),
                "parents_medical_expenditure_cap":
                    int(d80.get("parents_medical_expenditure_cap") or 0),
                "self_family_overall_cap": int(d80["self_family_overall_cap"]),
                "parents_overall_cap": int(d80["parents_overall_cap"]),
                "preventive_health_checkup_cap":
                    int(d80["preventive_health_checkup_cap"]),
                "senior_citizen_age": int(d80["senior_citizen_age"]),
                "clause": "ITA-80D(2)",
                "senior_substitution_clause": "ITA-80D(4)",
                "aggregate_proviso_clause": "ITA-80D(2)-proviso2"},
            "home_loan_interest_self_occupied": {
                "cap_qualifying": int(loan["cap_qualifying"]),
                "cap_non_qualifying": int(loan["cap_non_qualifying"]),
                "qualifying_borrowed_on_or_after":
                    loan.get("qualifying_borrowed_on_or_after", "1999-04-01"),
                "qualifying_completion_years":
                    int(loan.get("qualifying_completion_years") or 5),
                "clause": "ITA-24(b)-proviso2",
                "fallback_clause": "ITA-24(b)-proviso1"},
            "house_property_loss_set_off_cap": {
                "cap": int(loan["set_off_cap"]), "clause": "ITA-71(3A)"},
        },
        "regimes": {
            "old": {
                "label": "Old regime (normal provisions)",
                "slabs_clause": "FA2025-SCH1-PI-A",
                "slabs": {band: _slabs(table)
                          for band, table in g["old_regime_slabs"].items()
                          if band != "derivation"},
                "standard_deduction": {"ref": "deductions.standard_deduction_old"},
                "allows": {"hra_exemption": True, "section_80c": True,
                           "section_80ccd_1b": True, "section_80d": True,
                           "home_loan_interest_self_occupied": True},
                "rebate_87a": {
                    "total_income_limit": int(reb["old"]["total_income_limit"]),
                    "max_rebate": int(reb["old"]["max_rebate"]),
                    "marginal_relief": bool(reb["old"]["marginal_relief"]),
                    "clause": "ITA-87A"},
                "surcharge": {
                    "clause": "FA2025-SCH1-PI-A-surcharge",
                    "bands": [{"above": int(b["above"]), "rate": float(b["rate"])}
                              for b in sur["old"]["bands"]],
                    "marginal_relief_thresholds":
                        [int(t) for t in sur["old"]["marginal_relief_thresholds"]],
                    "marginal_relief_clause":
                        "FA2025-SCH1-PI-A-marginal-relief"},
            },
            "new": {
                "label": "New regime u/s 115BAC(1A)",
                "slabs_clause": hand["regimes"]["new"]["slabs_clause"],
                "slabs": {"all_ages": _slabs(g["new_regime_slabs"]["all_ages"])},
                "standard_deduction": {"ref": "deductions.standard_deduction_new"},
                "allows": {
                    "hra_exemption": bool(allows_new["hra_exemption"]),
                    "section_80c": bool(allows_new["section_80c"]),
                    "section_80ccd_1b": bool(allows_new["section_80ccd_1b"]),
                    "section_80d": bool(allows_new["section_80d"]),
                    "home_loan_interest_self_occupied":
                        bool(allows_new["home_loan_interest_self_occupied"])},
                "disallowance_clause": "ITA-115BAC(2)(i)",
                "loss_set_off_disallowance_clause": "ITA-115BAC(2)(ii)(b)",
                "rebate_87a": {
                    "total_income_limit": int(reb["new"]["total_income_limit"]),
                    "max_rebate": int(reb["new"]["max_rebate"]),
                    "marginal_relief": bool(reb["new"]["marginal_relief"]),
                    "clause": "ITA-87A-proviso(a)",
                    "marginal_relief_clause": "ITA-87A-proviso(b)"},
                "surcharge": {
                    "clause": "FA2025-s2(3)-115BAC-proviso",
                    "bands": [{"above": int(b["above"]), "rate": float(b["rate"])}
                              for b in sur["new"]["bands"]],
                    "marginal_relief_thresholds":
                        [int(t) for t in sur["new"]["marginal_relief_thresholds"]],
                    "marginal_relief_clause":
                        "FA2025-s2(3)-115BAC-marginal-relief"},
            },
        },
    }
    if sur["new"].get("max_rate") is not None:
        config["regimes"]["new"]["surcharge"]["max_rate"] = \
            float(sur["new"]["max_rate"])
    return config


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fy", default="2024-25")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    config = assemble(args.fy)
    target = out_yaml(args.fy)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        "# GENERATED by project_a/llm_compiled/assemble.py from Gemini output.\n"
        "# NOT human-reviewed. Implementation C refuses to run until a human\n"
        "# sets approved: true in project_a/llm_compiled/approval.json.\n"
        + yaml.safe_dump(config, sort_keys=False, allow_unicode=True),
        encoding="utf-8")
    log.info("wrote %s", target)
    log.info("next: python project_a/llm_compiled/review.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
