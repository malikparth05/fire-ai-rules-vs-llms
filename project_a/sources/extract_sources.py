"""Extract the statutory passages Project A relies on, from the official PDFs.

Why this exists: the engine, the LLM prompts and the test cases must all cite the
same words. Committing a scripted extraction (rather than hand-copied quotes)
means a grader can re-run it and get byte-identical files, and the SHA-256 of
each source PDF is recorded alongside.

Run:  python project_a/sources/extract_sources.py
Out:  project_a/sources/extracts/*.txt  and  project_a/sources/METADATA.json
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import pypdf

log = logging.getLogger(__name__)

HERE = Path(__file__).resolve().parent
ACTS = HERE / "acts"
EXTRACTS = HERE / "extracts"
RETRIEVED = "2026-11-28"


@dataclass(frozen=True)
class Extract:
    """One passage to pull out of one source PDF."""

    slug: str              # output filename stem
    pdf: str               # filename under sources/acts/
    pages: tuple[int, ...] # 1-indexed PDF page numbers
    citation: str          # how the engine and tests must cite this passage
    note: str = ""         # why this passage, and which FY it governs


@dataclass(frozen=True)
class Source:
    """One official document."""

    pdf: str
    name: str
    url: str
    committed: bool        # False => gitignored (too large), hash still recorded
    relevant: list[str] = field(default_factory=list)


SOURCES = [
    Source(
        pdf="finance_act_2024.pdf",
        name="The Finance Act, 2024 (No. 8 of 2024), assented 15 Feb 2024",
        url="https://egazette.gov.in/ (CG-DL-E-16022024-252143)",
        committed=True,
        relevant=["Interim Act continuing existing rates for FY 2024-25"],
    ),
    Source(
        pdf="finance_no2_act_2024.pdf",
        name="The Finance (No. 2) Act, 2024 (No. 15 of 2024), assented 16 Aug 2024",
        url="https://egazette.gov.in/ (CG-DL-E-16082024-256436)",
        committed=True,
        relevant=[
            "s.10: amends s.16(ia) - Rs 75,000 standard deduction under 115BAC(1A)(ii)",
            "s.37: substitutes s.115BAC(1A) - new-regime slabs for AY 2025-26 onwards",
            "First Schedule Part III: FY 2024-25 rates for advance tax / TDS",
        ],
    ),
    Source(
        pdf="finance_act_2025.pdf",
        name="The Finance Act, 2025 (No. 7 of 2025), assented 29 Mar 2025",
        url="https://egazette.gov.in/ (CG-DL-E-29032025-262125)",
        committed=True,
        relevant=[
            "s.2(1)-(3) + First Schedule Part I: CHARGING provision for AY 2025-26 (= FY 2024-25)",
            "s.2(11): 4% Health and Education Cess",
            "s.20: amends s.87A w.e.f. 1 Apr 2026 (reveals the FY 2024-25 text)",
            "s.25: inserts s.115BAC(1A)(iii) - new-regime slabs for AY 2026-27",
            "First Schedule Part III: FY 2025-26 rates",
        ],
    ),
    Source(
        pdf="income_tax_act_1961_consolidated.pdf",
        name="Income-tax Act, 1961 (consolidated text as published 2026)",
        url="https://www.incometaxindia.gov.in/income-tax-act",
        committed=False,  # 179 MB; gitignored, extracts committed instead
        relevant=[
            "ss.10(13A), 16, 24, 80C, 80CCD, 80D, 87A, 115BAC, 288A, 288B",
            "Fourth Schedule Part A rule 2(h): definition of 'salary'",
        ],
    ),
]

EXTRACTS_WANTED = [
    # ---- Finance (No. 2) Act, 2024 -------------------------------------------
    Extract(
        "fa_no2_2024_s10_standard_deduction",
        "finance_no2_act_2024.pdf", (21,),
        "Finance (No. 2) Act 2024, s.10 [amending Income-tax Act s.16(ia)]",
        "Raises the standard deduction to Rs 75,000, but ONLY where tax is computed "
        "under s.115BAC(1A)(ii). Old regime therefore stays at Rs 50,000.",
    ),
    Extract(
        "fa_no2_2024_s37_new_regime_slabs",
        "finance_no2_act_2024.pdf", (29, 30),
        "Finance (No. 2) Act 2024, s.37 [substituting Income-tax Act s.115BAC(1A)]",
        "Clause (ii) gives the new-regime slabs for AY 2025-26 onwards = FY 2024-25.",
    ),
    Extract(
        "fa_no2_2024_sch1_part3_para_a",
        "finance_no2_act_2024.pdf", (86, 87, 88),
        "Finance (No. 2) Act 2024, First Schedule, Part III, Paragraph A",
        "FY 2024-25 old-regime slabs and surcharge for advance tax / TDS. Corroborates "
        "the charging rates in Finance Act 2025 Part I.",
    ),
    # ---- Finance Act, 2025 ---------------------------------------------------
    Extract(
        "fa_2025_s2_charging_and_surcharge",
        "finance_act_2025.pdf", (2, 3, 4, 5, 6, 7),
        "Finance Act 2025, s.2(1)-(3)",
        "CHARGING provision for AY 2025-26 (= FY 2024-25). The proviso on p.6-7 gives "
        "the 115BAC(1A) surcharge rates (10/15/25, capped at 25) and the marginal-relief "
        "provisos at Rs 50L / 1cr / 2cr.",
    ),
    Extract(
        "fa_2025_s2_11_cess",
        "finance_act_2025.pdf", (15, 16),
        "Finance Act 2025, s.2(11)",
        "4% Health and Education Cess on (income-tax + surcharge).",
    ),
    Extract(
        "fa_2025_s20_rebate_87a",
        "finance_act_2025.pdf", (23,),
        "Finance Act 2025, s.20 [amending Income-tax Act s.87A] w.e.f. 1 Apr 2026",
        "Substitutes Rs 7,00,000 -> Rs 12,00,000 and Rs 25,000 -> Rs 60,000. Because it is "
        "a substitution, it also EVIDENCES the FY 2024-25 text (Rs 7,00,000 / Rs 25,000).",
    ),
    Extract(
        "fa_2025_s25_new_regime_slabs_fy2526",
        "finance_act_2025.pdf", (24, 25),
        "Finance Act 2025, s.25 [inserting Income-tax Act s.115BAC(1A)(iii)]",
        "New-regime slabs for AY 2026-27 = FY 2025-26.",
    ),
    Extract(
        "fa_2025_sch1_part1_para_a",
        "finance_act_2025.pdf", (52, 53),
        "Finance Act 2025, First Schedule, Part I, Paragraph A",
        "FY 2024-25 old-regime slabs for all three age bands, surcharge rates, and the "
        "surcharge marginal-relief provisos.",
    ),
    Extract(
        "fa_2025_sch1_part3_para_a",
        "finance_act_2025.pdf", (62, 63, 64),
        "Finance Act 2025, First Schedule, Part III, Paragraph A",
        "FY 2025-26 old-regime slabs and surcharge.",
    ),
    # ---- Income-tax Act, 1961 ------------------------------------------------
    Extract("ita_s10_13a_hra", "income_tax_act_1961_consolidated.pdf", (38,),
            "Income-tax Act 1961, s.10(13A)",
            "HRA exemption, 'to such extent as may be prescribed' -> Rule 2A."),
    Extract("ita_s15_salaries_chargeable", "income_tax_act_1961_consolidated.pdf", (85,),
            "Income-tax Act 1961, s.15",
            "Charging section for the head 'Salaries'. Cited on the gross-salary "
            "line so that line is traceable like every other."),
    Extract("ita_s16_deductions_from_salaries", "income_tax_act_1961_consolidated.pdf", (86, 87),
            "Income-tax Act 1961, s.16", "Standard deduction under s.16(ia)."),
    Extract("ita_s24_house_property", "income_tax_act_1961_consolidated.pdf", (92, 93),
            "Income-tax Act 1961, s.24", "Home-loan interest; the self-occupied cap sits in s.24(b) provisos."),
    Extract("ita_s80c", "income_tax_act_1961_consolidated.pdf", (283, 284, 285, 286, 287, 288, 289),
            "Income-tax Act 1961, s.80C", "Rs 1,50,000 cap in s.80C(1)."),
    Extract("ita_s80ccd", "income_tax_act_1961_consolidated.pdf", (290, 291, 292),
            "Income-tax Act 1961, s.80CCD", "s.80CCD(1B): additional Rs 50,000."),
    Extract("ita_s80d", "income_tax_act_1961_consolidated.pdf", (296, 297, 298),
            "Income-tax Act 1961, s.80D", "Health insurance; senior-citizen limits."),
    Extract("ita_s87a_rebate", "income_tax_act_1961_consolidated.pdf", (380, 381),
            "Income-tax Act 1961, s.87A",
            "CAUTION: this consolidated text is the 2026 version, i.e. POST Finance Act 2025. "
            "For FY 2024-25 read it together with fa_2025_s20_rebate_87a."),
    Extract("ita_s115bac", "income_tax_act_1961_consolidated.pdf", (445, 446, 447, 448),
            "Income-tax Act 1961, s.115BAC",
            "s.115BAC(2) lists the deductions NOT available under the new regime."),
    Extract("ita_s71_set_off", "income_tax_act_1961_consolidated.pdf", (259,),
            "Income-tax Act 1961, s.71(3A)",
            "Caps set-off of a house-property loss against other heads at Rs 2,00,000. "
            "Binds the self-occupied interest deduction in the OLD regime."),
    Extract("ita_s288a_288b_rounding", "income_tax_act_1961_consolidated.pdf", (1062, 1063),
            "Income-tax Act 1961, ss.288A and 288B", "Statutory rounding."),
    Extract("ita_sch4_part_a_rule2_salary", "income_tax_act_1961_consolidated.pdf", (1100,),
            "Income-tax Act 1961, Fourth Schedule, Part A, rule 2(h)",
            "Definition of 'salary' imported by Rule 2A Explanation (i) for HRA."),
]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_extract(spec: Extract) -> dict:
    pdf_path = ACTS / spec.pdf
    if not pdf_path.exists():
        raise FileNotFoundError(
            f"{pdf_path} is missing. Project A cannot be built from memory; "
            f"obtain the official document first."
        )
    reader = pypdf.PdfReader(str(pdf_path))
    body = []
    for page_no in spec.pages:
        if not 1 <= page_no <= len(reader.pages):
            raise IndexError(f"{spec.pdf} has {len(reader.pages)} pages; asked for {page_no}")
        body.append(f"\n[--- {spec.pdf} page {page_no} ---]\n")
        body.append(reader.pages[page_no - 1].extract_text() or "")

    header = (
        f"CITE AS : {spec.citation}\n"
        f"SOURCE  : {spec.pdf} pages {','.join(map(str, spec.pages))}\n"
        f"RETRIEVED: {RETRIEVED}\n"
        f"NOTE    : {spec.note}\n"
        f"{'=' * 78}\n"
        "Text below is extracted verbatim by pypdf. Line breaks and spacing are the\n"
        "PDF's own; no wording has been edited.\n"
        f"{'=' * 78}\n"
    )
    out = EXTRACTS / f"{spec.slug}.txt"
    out.write_text(header + "".join(body), encoding="utf-8")
    log.info("wrote %s (%d chars)", out.name, out.stat().st_size)
    return {
        "slug": spec.slug,
        "file": f"extracts/{spec.slug}.txt",
        "cite_as": spec.citation,
        "source_pdf": spec.pdf,
        "pages": list(spec.pages),
        "note": spec.note,
        "sha256": sha256(out),
    }


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    EXTRACTS.mkdir(parents=True, exist_ok=True)

    sources_meta = []
    for src in SOURCES:
        path = ACTS / src.pdf
        if not path.exists():
            raise FileNotFoundError(f"missing official source: {path}")
        sources_meta.append({
            "file": f"acts/{src.pdf}",
            "name": src.name,
            "official_url": src.url,
            "retrieved": RETRIEVED,
            "bytes": path.stat().st_size,
            "sha256": sha256(path),
            "committed_to_repo": src.committed,
            "relevant_parts": src.relevant,
        })

    extracts_meta = [write_extract(spec) for spec in EXTRACTS_WANTED]

    manual = HERE / "extracts" / "itr_rule_2a_hra.txt"
    manual_meta = []
    if manual.exists():
        manual_meta.append({
            "slug": "itr_rule_2a_hra",
            "file": "extracts/itr_rule_2a_hra.txt",
            "cite_as": "Income-tax Rules 1962, Rule 2A",
            "source_pdf": None,
            "pages": [],
            "note": "Captured from the Income Tax Department's own rule viewer "
                    "(incometaxindia.gov.in/income-tax-rules, Rule 2A) because the bulk "
                    "Rules PDF endpoint returns HTTP 403 to non-browser clients.",
            "sha256": sha256(manual),
        })

    meta = {
        "generated_by": "project_a/sources/extract_sources.py",
        "generated_on": str(date.today()),
        "scope": "Salaried individuals, FY 2024-25 (AY 2025-26) and FY 2025-26 (AY 2026-27)",
        "sources": sources_meta,
        "extracts": extracts_meta + manual_meta,
    }
    (HERE / "METADATA.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    log.info("wrote METADATA.json: %d sources, %d extracts",
             len(sources_meta), len(extracts_meta) + len(manual_meta))


if __name__ == "__main__":
    main()
