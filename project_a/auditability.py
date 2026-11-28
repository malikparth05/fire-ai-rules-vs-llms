"""Does a breakdown line's cited clause actually support it?

PDF Task 4 asks whether "every rupee in the answer traces back to a specific
clause". Two things are being measured and they are very different:

* **clause_exists** - the cited id is in the config's `clause_registry`, which
  maps it to an extract file. Fully mechanical. For Implementation A this is
  near-tautological, because its lines are emitted from config entries that
  carry registered ids; the number is only interesting for Implementation B,
  which can invent an id.
* **clause_supports** - the cited extract actually contains the figure or the
  rule the line applied. This cannot be fully mechanised: "supports" is a
  judgement. What is implemented here is an explicit, inspectable PROXY, and
  every failure is listed so a human can look.

The proxy searches the cited extract for evidence of the line: the amount in
digits, the amount in the statute's own words (Indian statutes spell figures
out - "fifty thousand rupees", not "50,000"), the rate in words, or a
distinctive token from the label. A line counts as supported if any evidence is
found.

Known limitation, stated rather than hidden: a derived line such as "Total
income (rounded)" carries an amount that will not appear in s.288A's text, so it
is matched on the operation word ("rounded off") instead. That is weaker
evidence than a figure match, and the report separates the two.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

EXTRACTS = Path(__file__).resolve().parent / "sources" / "extracts"

# Statutory word forms for the figures this domain uses. Written out rather than
# generated, because Indian statutory drafting is not consistent enough to
# generate reliably ("twelve thousand and five hundred", but "twenty-five
# thousand").
WORD_FORMS: dict[int, tuple[str, ...]] = {
    5_000: ("five thousand",),
    12_500: ("twelve thousand and five hundred", "twelve thousand five hundred"),
    25_000: ("twenty-five thousand", "twenty five thousand"),
    30_000: ("thirty thousand",),
    50_000: ("fifty thousand",),
    75_000: ("seventy-five thousand", "seventy five thousand"),
    150_000: ("one hundred and fifty thousand", "one lakh fifty thousand"),
    200_000: ("two lakh", "two hundred thousand"),
    250_000: ("two lakh fifty thousand", "two hundred and fifty thousand"),
    300_000: ("three lakh", "three hundred thousand"),
    500_000: ("five lakh", "five hundred thousand"),
    700_000: ("seven hundred thousand", "seven lakh"),
    1_200_000: ("twelve hundred thousand", "twelve lakh"),
    5_000_000: ("fifty lakh",),
    10_000_000: ("one crore",),
    20_000_000: ("two crore",),
    50_000_000: ("five crore",),
}

# Distinctive tokens that show the cited text is about the line's subject.
LABEL_TOKENS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("hra", ("special allowance", "rent", "one-tenth", "two-fifth")),
    ("standard deduction", ("the amount of the salary", "fifty thousand")),
    ("80c", ("80C",)),
    ("80ccd", ("80CCD",)),
    ("80d", ("80D", "health", "preventive")),
    ("interest", ("borrowed capital", "interest payable")),
    ("total income", ("rounded off", "nearest multiple of ten")),
    ("tax payable", ("rounded off", "amount payable")),
    ("slab", ("rate of tax", "per cent. of the amount")),
    ("rebate", ("deduction, from the amount of income-tax", "rebate")),
    ("surcharge", ("surcharge",)),
    ("marginal relief", ("shall not exceed the total amount payable",)),
    ("cess", ("Health and Education Cess", "four per cent")),
    ("gross salary", ("chargeable to income-tax under the head",)),
    ("not available", ("without any exemption or deduction",)),
    ("denied", ("without any exemption or deduction",)),
)

RATE_WORDS = {
    0.04: ("four per cent",), 0.05: ("5 per cent", "five per cent"),
    0.10: ("10 per cent", "ten per cent"), 0.15: ("15 per cent", "fifteen per cent"),
    0.20: ("20 per cent", "twenty per cent"), 0.25: ("twenty-five per cent",),
    0.30: ("30 per cent", "thirty per cent"), 0.37: ("thirty-seven per cent",),
}


@dataclass
class LineVerdict:
    clause_id: str
    label: str
    amount: float
    exists: bool
    supported: bool
    evidence: str          # what matched, or why nothing did
    strength: str          # "figure" | "operation" | "none"


@lru_cache(maxsize=64)
def _extract_text(filename: str) -> str:
    path = EXTRACTS / filename
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _digits_only(text: str) -> str:
    return re.sub(r"[,\s]", "", text)


def check_line(clause_id: str, label: str, amount: float, registry: dict
               ) -> LineVerdict:
    meta = registry.get(clause_id)
    if meta is None:
        return LineVerdict(clause_id, label, amount, False, False,
                           "clause id is not in clause_registry", "none")
    text = _extract_text(meta["extract"])
    if not text:
        return LineVerdict(clause_id, label, amount, True, False,
                           f"extract {meta['extract']} is missing", "none")

    lowered = text.lower()
    compact = _digits_only(text)
    whole = abs(int(amount))

    if whole and str(whole) in compact:
        return LineVerdict(clause_id, label, amount, True, True,
                           f"figure {whole} appears in the cited text", "figure")
    for form in WORD_FORMS.get(whole, ()):
        if form in lowered:
            return LineVerdict(clause_id, label, amount, True, True,
                               f'statutory wording "{form}" found', "figure")
    for needle, evidences in LABEL_TOKENS:
        if needle in label.lower():
            for evidence in evidences:
                if evidence.lower() in lowered:
                    return LineVerdict(
                        clause_id, label, amount, True, True,
                        f'operation wording "{evidence}" found', "operation")
    for rate, forms in RATE_WORDS.items():
        if any(form in lowered for form in forms) and "surcharge" in label.lower():
            return LineVerdict(clause_id, label, amount, True, True,
                               "a surcharge rate is stated in the cited text",
                               "operation")
    return LineVerdict(clause_id, label, amount, True, False,
                       "cited text contains neither the figure nor wording for "
                       "this operation", "none")


def audit(outputs, registry: dict) -> dict:
    """Score every breakdown line of every successful output."""
    verdicts: list[LineVerdict] = []
    for out in outputs:
        if not out.has_tax_figure:
            continue
        for result in (out.old, out.new):
            for line in result.lines:
                verdicts.append(check_line(line.clause_id, line.label,
                                           line.amount, registry))
    total = len(verdicts)
    if not total:
        return {"lines": 0, "note": "no successful outputs to audit"}
    exists = sum(v.exists for v in verdicts)
    supported = sum(v.supported for v in verdicts)
    by_figure = sum(v.strength == "figure" for v in verdicts)
    unsupported = [v for v in verdicts if not v.supported]
    worst: dict[str, int] = {}
    for v in unsupported:
        key = f"{v.clause_id} | {v.label}"
        worst[key] = worst.get(key, 0) + 1
    return {
        "lines": total,
        "clause_exists_pct": round(100 * exists / total, 2),
        "clause_supports_pct": round(100 * supported / total, 2),
        "supported_by_figure_pct": round(100 * by_figure / total, 2),
        "supported_by_operation_pct": round(100 * (supported - by_figure) / total, 2),
        "unsupported_lines": len(unsupported),
        "worst_offenders": sorted(worst.items(), key=lambda kv: -kv[1])[:10],
        "method": "automated proxy; see project_a/auditability.py docstring. "
                  "'supports' is a judgement and this is a stated approximation "
                  "of it, not a measurement of it.",
    }
