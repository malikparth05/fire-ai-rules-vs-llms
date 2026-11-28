"""The one input schema and one output schema shared by all three implementations.

Implementations A (hand-coded rules), B (LLM at query time) and C (LLM-compiled
rules) all take `TaxInput` and all return `TaxOutput`. The benchmark can
therefore feed identical objects to each and compare field by field.

Two rules this module enforces, because they are the difference between an
honest comparison and a flattering one:

1. `TaxOutput.status` must be `OK` before any caller reads a tax figure. An LLM
   failure produces `LLM_FAILURE` and leaves every amount None - never a
   silently substituted rule-based answer.
2. Every `BreakdownLine` carries a `clause_id` that must exist in the
   `clause_registry` of the financial-year config. The auditability metric is
   computed off these.
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field, asdict
from typing import Any

MAX_AGE = 120

ERROR = "error"
WARNING = "warning"


class Status(str, enum.Enum):
    OK = "ok"
    VALIDATION_ERROR = "validation_error"      # input refused, questions returned
    LLM_FAILURE = "llm_failure"                # the LLM call failed; NO tax figure
    CONFIG_ERROR = "config_error"


class Regime(str, enum.Enum):
    OLD = "old"
    NEW = "new"


@dataclass
class ValidationIssue:
    """A problem with the input.

    `severity` matters. An ERROR means the input cannot be computed and the
    system must ask instead of guessing. A WARNING means the statute itself
    resolves the oddity - typically by capping an over-claim - so the figure is
    computable, but the user is told what was ignored and why. Capping an
    over-claim is what s.80D(2) actually says ("as does not exceed in the
    aggregate twenty-five thousand rupees"), so refusing it would be the engine
    inventing a rule. The clarifying question for the same situation belongs in
    the plain-language parser, where the input really is ambiguous.
    """

    code: str
    message: str
    field: str = ""
    severity: str = ERROR

    def as_dict(self) -> dict:
        return asdict(self)


def has_errors(issues: list["ValidationIssue"]) -> bool:
    return any(i.severity == ERROR for i in issues)


# ---------------------------------------------------------------------------
# Input
# ---------------------------------------------------------------------------
@dataclass
class TaxInput:
    """One taxpayer, one financial year. All money in whole rupees."""

    case_id: str = ""
    fy: str = "2024-25"
    age: int | None = None

    gross_salary: int | None = None
    basic_salary: int = 0
    da_forming_part: int = 0
    hra_received: int = 0
    rent_paid: int = 0
    city: str = ""

    deduction_80c: int = 0
    deduction_80ccd_1b: int = 0

    premium_80d_self: int = 0
    premium_80d_parents: int = 0
    medical_80d_self: int = 0
    medical_80d_parents: int = 0
    preventive_80d: int = 0
    parents_are_senior: bool = False

    home_loan_interest: int = 0
    home_loan_qualifying: bool = True

    def as_dict(self) -> dict:
        return asdict(self)

    # NOTE: there is deliberately no `age_band` or `is_senior` here. Both are
    # statutory thresholds, so they belong in the financial-year config, not in
    # the input object. An earlier version had them here and the engine used
    # them, which quietly made s.80D's `senior_citizen_age` config key dead -
    # the LLM-compiled config set it to 18 and no test failed, because nothing
    # read it. See RESULTS_A.md.

    # -- derived ------------------------------------------------------------
    @property
    def hra_salary_base(self) -> int:
        """Rule 2A Explanation (i) -> Fourth Schedule Part A rule 2(h)."""
        return self.basic_salary + self.da_forming_part


MONEY_FIELDS = (
    "gross_salary", "basic_salary", "da_forming_part", "hra_received",
    "rent_paid", "deduction_80c", "deduction_80ccd_1b", "premium_80d_self",
    "premium_80d_parents", "medical_80d_self", "medical_80d_parents",
    "preventive_80d", "home_loan_interest",
)


def validate(inp: TaxInput, supported_years: tuple[str, ...] = ("2024-25",),
             senior_citizen_age: int = 60) -> list[ValidationIssue]:
    """Deterministic validation. Never guesses, never fills a field in.

    Error codes match `expected_error_code` in project_a/tests/data/cases.csv.

    `senior_citizen_age` is passed in by the caller from the financial-year
    config; the default is only for callers that have no config to hand.
    """
    issues: list[ValidationIssue] = []

    def bad(code: str, message: str, fld: str = "",
            severity: str = ERROR) -> None:
        issues.append(ValidationIssue(code, message, fld, severity))

    # --- financial year ----------------------------------------------------
    if inp.fy not in supported_years:
        bad("unsupported_financial_year",
            f"Only {' and '.join(f'FY {y}' for y in supported_years)} "
            f"{'is' if len(supported_years) == 1 else 'are'} configured; got "
            f"FY {inp.fy}.", "fy")

    # --- required ----------------------------------------------------------
    if inp.gross_salary is None:
        bad("gross_salary_missing",
            "Gross salary is required and was not supplied.", "gross_salary")
    if inp.age is None:
        bad("age_missing", "Age is required and was not supplied.", "age")

    # --- ranges ------------------------------------------------------------
    if inp.age is not None and not 0 <= inp.age <= MAX_AGE:
        bad("age_out_of_range", f"Age must be between 0 and {MAX_AGE}.", "age")

    for fld in MONEY_FIELDS:
        value = getattr(inp, fld)
        if value is None:
            continue
        if not isinstance(value, int) or isinstance(value, bool):
            bad("non_integer_amount",
                f"{fld} must be a whole number of rupees; got {value!r}.", fld)
        elif value < 0:
            code = {"gross_salary": "gross_salary_negative",
                    "home_loan_interest": "interest_negative"}.get(
                        fld, "deduction_negative")
            bad(code, f"{fld.replace('_', ' ')} cannot be negative.", fld)

    # Once the salary figure itself is unusable, the consistency checks below
    # would only produce noise (0 > -5 is "basic exceeds gross"), so stop here.
    BLOCKING = {"gross_salary_missing", "gross_salary_negative",
                "non_integer_amount", "unsupported_financial_year"}
    if any(i.code in BLOCKING for i in issues):
        return issues

    gross = inp.gross_salary or 0
    if gross == 0:
        bad("gross_salary_zero",
            "Gross salary is zero; there is nothing to compute. Please confirm "
            "the figure.", "gross_salary")

    # --- internal consistency ---------------------------------------------
    if inp.basic_salary > gross:
        bad("basic_exceeds_gross",
            f"Basic salary ({inp.basic_salary:,}) cannot exceed gross salary "
            f"({gross:,}). Which figure should be used?", "basic_salary")
    if inp.hra_received > gross:
        bad("hra_exceeds_gross",
            f"HRA received ({inp.hra_received:,}) cannot exceed gross salary "
            f"({gross:,}).", "hra_received")
    if inp.da_forming_part > gross:
        bad("da_exceeds_gross",
            f"Dearness allowance ({inp.da_forming_part:,}) cannot exceed gross "
            f"salary ({gross:,}).", "da_forming_part")
    if inp.basic_salary + inp.hra_received > gross:
        bad("components_exceed_gross",
            f"Basic ({inp.basic_salary:,}) plus HRA ({inp.hra_received:,}) "
            f"exceeds gross salary ({gross:,}).", "basic_salary")

    # --- HRA needs all of Rule 2A's inputs --------------------------------
    if inp.hra_received > 0 and inp.rent_paid > 0:
        if inp.hra_salary_base == 0:
            bad("basic_missing_for_hra",
                "HRA was claimed but basic salary is zero, so Rule 2A cannot be "
                "applied. What is the basic salary (and any DA forming part of "
                "salary)?", "basic_salary")
        if not inp.city.strip():
            bad("city_missing_for_hra",
                "City is required to decide whether the Rule 2A fraction is "
                "one-half (metro) or two-fifths.", "city")
    if inp.rent_paid > 0 and inp.hra_received == 0:
        bad("rent_without_hra",
            "Rent was paid but no house rent allowance was received. s.10(13A) "
            "exempts part of an HRA that is actually received, so there is "
            "nothing to exempt. Does the payslip show an HRA component?",
            "hra_received")

    # --- s.80D consistency against age ------------------------------------
    is_senior = inp.age is not None and inp.age >= senior_citizen_age
    if inp.age is not None and not is_senior:
        if inp.premium_80d_self > 25_000:
            bad("contradiction_senior_premium",
                f"A self premium of {inp.premium_80d_self:,} implies a senior "
                f"citizen, but the age given is {inp.age}. The non-senior limb "
                f"is capped at {25_000:,}, and that cap has been applied.",
                "premium_80d_self", WARNING)
        if inp.medical_80d_self > 0:
            bad("contradiction_non_senior_medical",
                f"Medical expenditure under s.80D(2)(c) is available only to a "
                f"senior citizen; the age given is {inp.age}, so nothing has "
                f"been allowed under that limb.", "medical_80d_self", WARNING)
    if not inp.parents_are_senior and inp.medical_80d_parents > 0:
        bad("contradiction_non_senior_parent_medical",
            "Medical expenditure under s.80D(2)(d) is available only where the "
            "parent is a senior citizen, so nothing has been allowed under "
            "that limb.", "medical_80d_parents", WARNING)

    return issues


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
@dataclass
class BreakdownLine:
    label: str
    amount: float
    clause_id: str
    detail: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class RegimeResult:
    regime: str
    total_income: int | None = None
    tax_before_rebate: float | None = None
    rebate: float | None = None
    surcharge: float | None = None
    marginal_relief: float | None = None
    cess: float | None = None
    tax_payable: int | None = None
    deductions_total: int | None = None
    lines: list[BreakdownLine] = field(default_factory=list)

    def as_dict(self) -> dict:
        d = asdict(self)
        d["lines"] = [l.as_dict() for l in self.lines]
        return d


@dataclass
class TaxOutput:
    """What every implementation returns. Nothing else is a valid answer."""

    case_id: str
    fy: str
    implementation: str                      # "rules" | "llm_query" | "llm_compiled"
    status: Status = Status.OK
    old: RegimeResult | None = None
    new: RegimeResult | None = None
    recommended_regime: str | None = None
    explanation: str = ""
    issues: list[ValidationIssue] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)   # tokens, latency, cache

    @property
    def has_tax_figure(self) -> bool:
        return (self.status is Status.OK and self.old is not None
                and self.new is not None
                and self.old.tax_payable is not None
                and self.new.tax_payable is not None)

    def as_dict(self) -> dict:
        return {
            "case_id": self.case_id,
            "fy": self.fy,
            "implementation": self.implementation,
            "status": self.status.value,
            "old": self.old.as_dict() if self.old else None,
            "new": self.new.as_dict() if self.new else None,
            "recommended_regime": self.recommended_regime,
            "explanation": self.explanation,
            "issues": [i.as_dict() for i in self.issues],
            "meta": self.meta,
        }


def failure(case_id: str, fy: str, implementation: str, status: Status,
            issues: list[ValidationIssue], meta: dict | None = None) -> TaxOutput:
    """Build a refusal. Deliberately the only way to return no tax figure."""
    return TaxOutput(case_id=case_id, fy=fy, implementation=implementation,
                     status=status, issues=issues, meta=meta or {})


# ---------------------------------------------------------------------------
# JSON schema handed to Gemini for structured output (Implementations B and C)
# ---------------------------------------------------------------------------
BREAKDOWN_LINE_SCHEMA = {
    "type": "object",
    "properties": {
        "label": {"type": "string"},
        "amount": {"type": "number"},
        "clause_id": {"type": "string"},
        "detail": {"type": "string"},
    },
    "required": ["label", "amount", "clause_id"],
}

REGIME_RESULT_SCHEMA = {
    "type": "object",
    "properties": {
        "total_income": {"type": "integer"},
        "tax_before_rebate": {"type": "number"},
        "rebate": {"type": "number"},
        "surcharge": {"type": "number"},
        "marginal_relief": {"type": "number"},
        "cess": {"type": "number"},
        "tax_payable": {"type": "integer"},
        "deductions_total": {"type": "integer"},
        "lines": {"type": "array", "items": BREAKDOWN_LINE_SCHEMA},
    },
    "required": ["total_income", "tax_before_rebate", "rebate", "surcharge",
                 "marginal_relief", "cess", "tax_payable", "lines"],
}

TAX_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "old": REGIME_RESULT_SCHEMA,
        "new": REGIME_RESULT_SCHEMA,
        "recommended_regime": {"type": "string", "enum": ["old", "new"]},
        "explanation": {"type": "string"},
    },
    "required": ["old", "new", "recommended_regime", "explanation"],
}
