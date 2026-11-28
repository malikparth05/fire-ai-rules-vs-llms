"""What a detector is, what it may see, and how its explanation is scored.

Three design decisions here shape every number in Task 4.

**1. A detector receives a frame and a contract, never a label.** `Context`
carries the expected schema and the learned reference tables. There is no path
from ground truth into a detector: `inject()` returns labels in a separate
object, and the benchmark joins them only after the detector has returned.

**2. Alerts are structured, not strings.** An alert names its problem type, its
scope, the row or column it concerns, and the evidence it is based on. Scoring
needs the structure (did it flag the right rows?) and the report needs the
evidence (can a human act on this?).

**3. Explanation clarity is scored by an independent function, not claimed by
the detector.** `score_explanation` reads the alert and checks whether the
message actually names the column, the offending value and the rule broken. A
detector cannot award itself a 2 — which matters, because "how clearly does
each alert explain itself" is one of the four things Task 4 asks for, and
self-reported clarity would be worthless.

The scoring rubric, fixed before any detector was written:

| Score | Meaning |
|---|---|
| 0 | no reason given — the message does not name the field at issue |
| 1 | names at least one of the fields at issue |
| 2 | names every field at issue, the offending value(s), and the rule broken |
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Protocol

import pandas as pd

from project_b.reference import Reference

FAMILIES = ("rules", "stats_ml", "llm")
SCOPES = ("column", "segment", "group", "row")

# Phrases that count as naming a rule rather than merely stating an
# observation. Checked case-insensitively in `score_explanation`.
RULE_PHRASES = (
    "must",
    "cannot",
    "should",
    "expected",
    "not allowed",
    "outside",
    "before",
    "duplicate",
    "unknown",
    "missing",
    "mismatch",
    "contradict",
    "inconsistent",
    "exceeds",
    "belongs to",
    "not in",
    "changed from",
    "baseline",
    "below",
    "above",
    "threshold",
    "disagree",
)


@dataclass(frozen=True)
class Alert:
    """One thing a detector claims is wrong.

    `row_index` is the position in the frame the detector was given, which is
    what the injector's row-scope labels also use — `unique_key` cannot
    identify a row once problem type (e) has duplicated it.
    """

    problem_type: str           # the assignment's letter, a–l
    scope: str                  # one of SCOPES
    message: str                # the human-facing explanation
    column: str | None = None
    row_index: int | None = None
    row_key: str | None = None
    value: object = None        # the offending value, when there is one
    evidence: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.scope not in SCOPES:
            raise ValueError(f"scope must be one of {SCOPES}, got {self.scope!r}")
        if self.scope == "row" and self.row_index is None:
            raise ValueError("a row-scope alert must carry row_index")

    def to_dict(self) -> dict:
        return {
            "problem_type": self.problem_type,
            "scope": self.scope,
            "message": self.message,
            "column": self.column,
            "row_index": self.row_index,
            "row_key": self.row_key,
            "value": None if self.value is None else str(self.value)[:200],
            "evidence": self.evidence,
            "explanation_score": score_explanation(self),
        }


def _value_appears(value: str, message: str) -> bool:
    """Is `value` stated in `message`, allowing for printed precision?

    A float rendered as 40.73469467315645 in the data and as 40.7347 in the
    message is the same value stated, so a few shortened forms count.
    """
    candidates = {value, value.strip()}
    try:
        number = float(value)
        candidates |= {f"{number:.6g}", f"{number:.4f}", f"{number:.2f}", f"{number:.1f}"}
    except (TypeError, ValueError):
        pass
    return any(c and c.lower() in message for c in candidates)


def score_explanation(alert: Alert) -> int:
    """0, 1 or 2 by the rubric in the module docstring.

    Deliberately strict about the value: an alert that says "latitude is out of
    range" scores 1, while one that says "latitude -73.95 is outside
    [40.45, 40.95]" scores 2, because only the second lets someone act without
    going back to the data.
    """
    message = (alert.message or "").lower()
    if not message:
        return 0

    columns = [c.strip() for c in (alert.column or "").split(",") if c.strip()]
    # One named field earns the first point; a 2 needs *every* field the alert
    # is about. An alert about a swap that mentions only the latitude leaves
    # the reader to work out that the longitude is the other half of it.
    names_any_field = any(c.lower() in message for c in columns)
    names_all_fields = bool(columns) and all(c.lower() in message for c in columns)
    if not names_any_field:
        return 0

    names_value = False
    if alert.value is not None:
        # An alert about two fields at once (latitude,longitude) carries both
        # values; it earns the point only if the message states all of them.
        parts = [p.strip() for p in str(alert.value).split(",") if p.strip()]
        names_value = bool(parts) and all(
            _value_appears(part, message) for part in parts
        )

    names_rule = any(phrase in message for phrase in RULE_PHRASES)
    return 2 if (names_all_fields and names_value and names_rule) else 1


@dataclass
class Context:
    """Everything a detector is allowed to know, and nothing else.

    `expected_columns` and `expected_dtypes` are the *contract* — what a
    delivery is supposed to look like. A real pipeline has one; without it,
    problem types (a) and (b) are undetectable by any family, because there is
    nothing to compare the arriving batch against.
    """

    batch_id: str
    reference: Reference
    expected_columns: tuple[str, ...]
    expected_dtypes: dict[str, str]
    # Batch size the contract was written for; used only to report context in
    # alerts, never to decide anything.
    expected_rows: int | None = None

    @classmethod
    def from_contract(
        cls, batch_id: str, reference: Reference, contract: dict
    ) -> "Context":
        return cls(
            batch_id=batch_id,
            reference=reference,
            expected_columns=tuple(contract["columns"]),
            expected_dtypes=dict(contract["dtypes"]),
            expected_rows=contract.get("rows_per_batch"),
        )


class Detector(Protocol):
    """A detector for one problem type, in one family.

    `run` gets the frame and the contract. It never gets labels, and it must
    not consult anything outside `frame` and `context` — the benchmark's
    cost and throughput numbers assume that.
    """

    family: str
    problem_type: str
    name: str

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        ...


# ---------------------------------------------------------------------------
# The schema contract
# ---------------------------------------------------------------------------

CONTRACT_PATH = Path(__file__).resolve().parent.parent / "reference" / "schema_contract.json"


def write_contract(frame: pd.DataFrame, rows_per_batch: int, path: Path = CONTRACT_PATH) -> dict:
    """Record what a clean batch looks like, so (a) and (b) have a baseline.

    Written from the clean baseline, which is the only place in this project
    where the types are real. Committed, because a grader has to be able to
    see the contract the detectors are judging against.
    """
    contract = {
        "columns": list(frame.columns),
        "dtypes": {c: str(frame[c].dtype) for c in frame.columns},
        "rows_per_batch": rows_per_batch,
        "note": (
            "Derived from the clean baseline (project_b/clean.py). This is the "
            "contract problem types (a) and (b) are judged against: a column "
            "that is missing, renamed or arrives with a different dtype is a "
            "breach of it. Without a contract those two problems are "
            "undetectable by any detector family, which is itself a finding."
        ),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(contract, indent=2) + "\n")
    return contract


def load_contract(path: Path = CONTRACT_PATH) -> dict:
    if not path.exists():
        raise FileNotFoundError(
            f"{path} not found — run `python -m project_b.clean` (it writes the contract)"
        )
    return json.loads(path.read_text())


def alerts_frame(alerts: Iterable[Alert]) -> pd.DataFrame:
    """Alerts as a table, for scoring and for the report."""
    rows = [a.to_dict() for a in alerts]
    columns = [
        "problem_type",
        "scope",
        "message",
        "column",
        "row_index",
        "row_key",
        "value",
        "explanation_score",
        "evidence",
    ]
    frame = pd.DataFrame(rows, columns=columns)
    return frame.astype({"row_index": "Int64"}) if len(frame) else frame
