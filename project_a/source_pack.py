"""The statutory extracts handed to Gemini, trimmed to what each task needs.

The brief is explicit: Implementation B gets "only the relevant source extracts,
not entire Acts". The extracts in `sources/extracts/` are whole PDF pages, so
some carry neighbouring sections - s.80C's pages run to 28 KB and include 80CCA
onwards. This module slices each one down to the passage that actually governs,
using a start marker and a length, and records the SHA-256 of every slice so the
cache key moves if a slice changes.

It is shared by Implementations B and C so both read the same words.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

EXTRACTS = Path(__file__).resolve().parent / "sources" / "extracts"


@dataclass(frozen=True)
class Passage:
    clause_id: str
    file: str
    start: str          # regex marking the first line to keep
    max_chars: int
    label: str


# Passages that are the same whichever year is being computed. Everything
# year-specific lives in YEAR_PASSAGES below, so adding a financial year is an
# entry there rather than an edit here.
PASSAGES: tuple[Passage, ...] = (
    Passage("ITA-15", "ita_s15_salaries_chargeable.txt",
            r"^15\.", 900, "s.15 - what is chargeable as salary"),
    Passage("ITA-16(ia)", "ita_s16_deductions_from_salaries.txt",
            r"^16\. The income chargeable", 1200,
            "s.16(ia) - standard deduction, and its Rs 75,000 proviso"),
    Passage("ITA-10(13A)", "ita_s10_13a_hra.txt",
            r"any special allowance specifically granted", 700,
            "s.10(13A) - HRA exemption, extent 'as may be prescribed'"),
    Passage("ITR-2A", "itr_rule_2a_hra.txt",
            r"^2A\. The amount", 1800, "Rule 2A - the least-of-three HRA formula"),
    Passage("ITA-SCH4-PA-r2(h)", "ita_sch4_part_a_rule2_salary.txt",
            r'^\(h\)\s+"salary" includes', 400,
            "Fourth Schedule Part A rule 2(h) - 'salary' for Rule 2A"),
    Passage("ITA-24(b)-proviso2", "ita_s24_house_property.txt",
            r"^24\. Income chargeable", 2400,
            "s.24(b) - self-occupied interest and its Rs 30,000 / Rs 2,00,000 provisos"),
    Passage("ITA-71(3A)", "ita_s71_set_off.txt",
            r"^\(3A\) Notwithstanding", 700,
            "s.71(3A) - Rs 2,00,000 ceiling on setting a house-property loss "
            "against salary"),
    Passage("ITA-80C(1)", "ita_s80c.txt",
            r"^80C\. \(1\)", 700, "s.80C(1) - Rs 1,50,000 cap"),
    Passage("ITA-80CCD(1B)", "ita_s80ccd.txt",
            r"^\(1B\) An assessee", 900, "s.80CCD(1B) - additional Rs 50,000"),
    Passage("ITA-80CCE", "ita_s80ccd.txt",
            r"^80CCE\. The aggregate", 500,
            "s.80CCE - the Rs 1,50,000 aggregate ceiling"),
    Passage("ITA-80D(2)", "ita_s80d.txt",
            r"^80D\. \(1\)", 4200,
            "s.80D - health insurance, senior-citizen substitution, the second "
            "proviso and the preventive check-up sub-limit"),
    Passage("ITA-87A", "ita_s87a_rebate.txt",
            r"^87A\. An assessee", 2200,
            "s.87A - rebate. CAUTION: this is the consolidated 2026 text"),
    Passage("ITA-115BAC(2)(i)", "ita_s115bac.txt",
            r"^\(2\) For the purposes of sub-section \(1A\)", 2200,
            "s.115BAC(2) - what the new regime disallows"),
    Passage("FA2025-s2(3)-115BAC-proviso", "fa_2025_s2_charging_and_surcharge.txt",
            r"Provided also that in respect of income chargeable to tax under "
            r"sub-section \(1A\)", 2600,
            "Finance Act 2025 s.2(3) - surcharge for s.115BAC(1A) income, capped "
            "at 25%, and its marginal-relief proviso"),
    Passage("FA2025-s2(11)", "fa_2025_s2_11_cess.txt",
            r"^\(11\) The amount of income-tax", 900,
            "Finance Act 2025 s.2(11) - the 4% Health and Education Cess"),
    Passage("ITA-288A", "ita_s288a_288b_rounding.txt",
            r"^288A\. The amount", 800, "s.288A - rounding total income"),
    Passage("ITA-288B", "ita_s288a_288b_rounding.txt",
            r"^288B\. Any amount", 800, "s.288B - rounding the amount payable"),
)

# --- year-specific passages ------------------------------------------------
# The four provisions a Budget actually moves for a salaried taxpayer: the
# new-regime slab table, the rebate, and which Schedule Part states the
# old-regime rates and surcharge.
YEAR_PASSAGES: dict[str, tuple[Passage, ...]] = {
    "2024-25": (
        Passage("ITA-115BAC(1A)(ii)", "fa_no2_2024_s37_new_regime_slabs.txt",
                r"^\(ii\) for any previous year", 900,
                "s.115BAC(1A)(ii) - the new-regime slab table for FY 2024-25"),
        Passage("FA2025-s20-87A", "fa_2025_s20_rebate_87a.txt",
                r"^20\. In section 87A", 1400,
                "Finance Act 2025 s.20 - the amendment that EVIDENCES the "
                "FY 2024-25 figures of Rs 7,00,000 and Rs 25,000, because it "
                "replaced them with effect from 1 April 2026"),
        Passage("FA2025-SCH1-PI-A", "fa_2025_sch1_part1_para_a.txt",
                r"^Paragraph A", 3200,
                "Finance Act 2025 First Schedule Part I Paragraph A - "
                "old-regime slabs for all three age bands, AY 2025-26"),
        Passage("FA2025-SCH1-PI-A-surcharge", "fa_2025_sch1_part1_para_a.txt",
                r"^Surcharge on income-tax", 3800,
                "the same Paragraph A - surcharge rates and marginal relief"),
    ),
    "2025-26": (
        Passage("ITA-115BAC(1A)(iii)", "fa_2025_s25_new_regime_slabs_fy2526.txt",
                r"\(iii\) for any previous year", 1000,
                "s.115BAC(1A)(iii) - the new-regime slab table for FY 2025-26, "
                "including the 25% band that FY 2024-25 did not have"),
        Passage("FA2025-s20-87A", "fa_2025_s20_rebate_87a.txt",
                r"^20\. In section 87A", 1400,
                "Finance Act 2025 s.20 - for FY 2025-26 this states the "
                "figures now IN FORCE: Rs 12,00,000 and Rs 60,000"),
        Passage("FA2025-SCH1-PI-A", "fa_2025_sch1_part3_para_a.txt",
                r"^Paragraph A", 3200,
                "Finance Act 2025 First Schedule Part III Paragraph A - "
                "old-regime slabs for FY 2025-26, unchanged from the prior year"),
        Passage("FA2025-SCH1-PI-A-surcharge", "fa_2025_sch1_part3_para_a.txt",
                r"^Surcharge on income-tax", 3800,
                "the same Part III Paragraph A - surcharge and marginal relief"),
    ),
}


def passages_for_year(fy: str) -> tuple[Passage, ...]:
    if fy not in YEAR_PASSAGES:
        raise KeyError(
            f"no statutory passages defined for FY {fy}; known: "
            f"{sorted(YEAR_PASSAGES)}. Refusing to send the wrong year's law.")
    return PASSAGES + YEAR_PASSAGES[fy]


def _slice(passage: Passage) -> str:
    path = EXTRACTS / passage.file
    if not path.exists():
        raise FileNotFoundError(
            f"{path} is missing; run project_a/sources/extract_sources.py")
    text = path.read_text(encoding="utf-8")
    match = re.search(passage.start, text, re.M)
    if not match:
        raise ValueError(
            f"start marker {passage.start!r} not found in {passage.file}; the "
            f"extract changed, so the slice must be re-checked rather than "
            f"silently sending the wrong words")
    return text[match.start():match.start() + passage.max_chars].rstrip()


@lru_cache(maxsize=4)
def build(fy: str = "2024-25") -> tuple[str, dict[str, str]]:
    """Return (prompt text of all passages, {clause_id: sha256 of the slice}).

    The hashes go into the LLM cache key, so editing a slice invalidates every
    cached answer that depended on it.
    """
    chunks, hashes = [], {}
    for passage in passages_for_year(fy):
        body = _slice(passage)
        hashes[passage.clause_id] = hashlib.sha256(
            body.encode("utf-8")).hexdigest()
        chunks.append(
            f"### clause_id: {passage.clause_id}\n"
            f"({passage.label})\n"
            f"Source: {passage.file}\n"
            f"---\n{body}\n")
    return "\n".join(chunks), hashes


def passages_for(clause_ids: tuple[str, ...], fy: str = "2024-25"
                 ) -> tuple[str, dict[str, str]]:
    """Only the named passages, for a task that needs a subset.

    Raises if a clause id is unknown rather than silently sending less than the
    caller asked for.
    """
    by_id = {p.clause_id: p for p in passages_for_year(fy)}
    unknown = [c for c in clause_ids if c not in by_id]
    if unknown:
        raise KeyError(f"no passage defined for {unknown}")
    chunks, hashes = [], {}
    for clause_id in clause_ids:
        passage = by_id[clause_id]
        body = _slice(passage)
        hashes[clause_id] = hashlib.sha256(body.encode("utf-8")).hexdigest()
        chunks.append(f"### clause_id: {clause_id}\n({passage.label})\n"
                      f"Source: {passage.file}\n---\n{body}\n")
    return "\n".join(chunks), hashes


def stats(fy: str = "2024-25") -> dict:
    text, hashes = build(fy)
    return {"fy": fy, "passages": len(passages_for_year(fy)),
            "chars": len(text),
            "approx_tokens": len(text) // 4, "hashed_slices": len(hashes)}


if __name__ == "__main__":
    import json
    for year in sorted(YEAR_PASSAGES):
        print(json.dumps(stats(year), indent=2))
    text, _ = build()
    print(text[:1500])
