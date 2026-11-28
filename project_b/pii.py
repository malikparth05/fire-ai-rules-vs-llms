"""Personal-data patterns for problem type (l), and the redaction used when a
hit has to be shown as evidence.

Two rules this module exists to enforce:

*   **A profile that prints a real phone number out of the raw data has
    created a second copy of the problem it is reporting.** So every example
    that leaves this repository goes through `redact()` first.
*   The patterns are deliberately *tight*. A loose phone pattern matches NYC
    house numbers, precinct numbers, and the 10-digit `unique_key` itself, and
    a rule with a 40% false-alarm rate tells you nothing about whether rules
    or an LLM is the right tool here. Where tightness costs recall, the
    benchmark reports the recall rather than loosening the rule.

No pattern contains a capturing group: `pandas.Series.str.contains` warns on
one, and `group(0)` is the only thing this module ever reads.
"""
from __future__ import annotations

import re
from typing import Final

# user@host.tld — the one pattern with almost no ambiguity in this dataset.
EMAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)

# US phone numbers *with* separators or an explicit country code. A bare
# 10-digit run is excluded on purpose: see the module docstring.
PHONE_RE: Final[re.Pattern[str]] = re.compile(
    r"""(?<![\d-])
        (?:\+?1[ .-]?)?            # optional country code
        (?:\(\d{3}\)|\d{3})        # area code, bracketed or not
        [ .-]\d{3}[ .-]\d{4}       # a separator is required
        (?![\d-])""",
    re.VERBOSE,
)

# "name: John Smith", "contact John Smith", "Tenant Mr. John Smith".
#
# The keyword is matched case-insensitively — real 311 text writes "Caller" and
# "Tenant" at the start of a sentence, and a case-sensitive keyword list missed
# every one of them. The *name* part stays case-sensitive on purpose: two
# capitalised words is the only thing separating a name from ordinary prose, so
# a global re.IGNORECASE here would match "tenant was not home".
NAME_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?i:name|contact|tenant|owner|caller|complainant|resident)\s*:?\s+"
    r"(?:Mr|Mrs|Ms|Dr)?\.?\s*"
    r"(?:[A-Z][a-z]{1,15}\s+[A-Z][a-z]{1,15})\b"
)

PATTERNS: Final[dict[str, re.Pattern[str]]] = {
    "email": EMAIL_RE,
    "phone": PHONE_RE,
    "name": NAME_RE,
}


def find_pii(text: str) -> list[tuple[str, str]]:
    """Every (kind, matched_text) hit in `text`. Empty list means clean."""
    if not text:
        return []
    hits: list[tuple[str, str]] = []
    for kind, pattern in PATTERNS.items():
        for m in pattern.finditer(text):
            hits.append((kind, m.group(0)))
    return hits


def redact(text: str) -> str:
    """`text` with every pattern hit replaced by its kind in angle brackets.

    Applied to every example written to a results file, so the evidence can be
    read without republishing anyone's phone number.
    """
    if not text:
        return text
    out = text
    for kind, pattern in PATTERNS.items():
        out = pattern.sub(f"<{kind} redacted>", out)
    return out


def contains_pii(text: str) -> bool:
    return bool(find_pii(text))
