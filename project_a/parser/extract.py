"""Turn a free-text description into structured inputs, or ask a question.

The division of labour is the point of this module:

* **Gemini does the reading** - pulling "9.5 LPA", "95 hazaar per month" or
  "basic is half my salary" out of prose, in English or Hinglish. That is a
  genuine language task and rules are bad at it.
* **Deterministic code does the deciding** - types, ranges, required fields,
  internal consistency, and whether the salary figure is even usable. That is
  not a language task and an LLM has no business being the final word on it.

Three refusals are hard-coded because they are where a guess does real damage:

1. A salary basis that is not gross (CTC, in-hand, or unstated) is never
   converted. There is no ratio anywhere in this repository. CTC includes
   employer PF and gratuity, which are not salary income; in-hand is net of the
   very tax being computed.
2. Any field the model marks as uncertain becomes a question, even if it also
   supplied a value.
3. Anything `schema.validate` rejects becomes a question phrased from the
   validation message, not a silently corrected value.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from common.llm_client import (DEFAULT_MODEL_REASONING, GeminiClient, LLMConfig,
                               LLMError)
from schema import TaxInput, ValidationIssue, has_errors, validate

log = logging.getLogger(__name__)

EXTRACT = "extract"
CLARIFY = "clarify"
FAILED = "failed"

NUMERIC_FIELDS = (
    "age", "gross_salary", "basic_salary", "da_forming_part", "hra_received",
    "rent_paid", "deduction_80c", "deduction_80ccd_1b", "premium_80d_self",
    "premium_80d_parents", "medical_80d_self", "medical_80d_parents",
    "preventive_80d", "home_loan_interest",
)

PARSER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "salary_basis": {
            "type": "string",
            "enum": ["gross_annual", "gross_monthly", "ctc", "in_hand",
                     "taxable", "unclear"],
        },
        "fields": {
            "type": "object",
            "properties": {
                **{f: {"type": "integer"} for f in NUMERIC_FIELDS},
                "city": {"type": "string"},
                "parents_are_senior": {"type": "boolean"},
                "home_loan_qualifying": {"type": "boolean"},
            },
        },
        "uncertain_fields": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "field": {"type": "string"},
                    "why": {"type": "string"},
                    "question": {"type": "string"},
                },
                "required": ["field", "why", "question"],
            },
        },
        "contradictions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "what": {"type": "string"},
                    "question": {"type": "string"},
                },
                "required": ["what", "question"],
            },
        },
        "out_of_scope": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["salary_basis", "fields", "uncertain_fields", "contradictions"],
}


def system_instruction() -> str:
    return (
        "You extract structured facts from a person's description of their "
        "salary, for an Indian income-tax calculation for FY 2024-25.\n"
        "\n"
        "You EXTRACT. You do not compute tax, and you do not fill gaps.\n"
        "\n"
        "Rules:\n"
        "1. Report amounts as whole annual rupees. Convert a monthly figure by "
        "multiplying by 12, and 'LPA'/'lakh' by 100000 - that is arithmetic on a "
        "figure the person gave you, which is fine.\n"
        "2. NEVER convert CTC or in-hand pay into gross salary. There is no "
        "reliable ratio. Set salary_basis to 'ctc' or 'in_hand', leave "
        "gross_salary out of `fields`, and put a question in uncertain_fields.\n"
        "3. If the description does not say whether a figure is gross or net, "
        "set salary_basis to 'unclear' and ask.\n"
        "4. Omit any field the text does not state. Do not infer a city from a "
        "name, a rent from a salary, or an age from a job title. Omitting is "
        "always better than guessing.\n"
        "4a. BUT if the text says a relief IS being claimed and gives no "
        "figure - 'I claim 80D for my parents', 'I have a home loan', 'I "
        "invested in tax-saving things' - that is an uncertain field, not an "
        "absent one. Put it in uncertain_fields with a question asking for the "
        "amount. Silently dropping a relief the person told you about is as "
        "wrong as inventing one.\n"
        "5. If two statements disagree - an annual figure that does not match a "
        "monthly one, a basic salary above the gross, an age that contradicts a "
        "claimed senior-citizen relief - list it in `contradictions` with a "
        "question. Do not pick one.\n"
        "6. Hinglish is common: 'lakh', 'hazaar' (thousand), 'saal' (year), "
        "'mahina' (month), 'umar' (age), 'mediclaim' (health insurance).\n"
        "7. Mention anything outside salary income - capital gains, business "
        "income, let-out property - in `out_of_scope`.\n"
        "8. Reply with JSON matching the schema and nothing else."
    )


@dataclass
class ParseResult:
    status: str                              # extract | clarify | failed
    tax_input: TaxInput | None = None
    questions: list[str] = field(default_factory=list)
    extracted_fields: dict[str, Any] = field(default_factory=dict)
    salary_basis: str = ""
    out_of_scope: list[str] = field(default_factory=list)
    issues: list[ValidationIssue] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "status": self.status,
            "tax_input": self.tax_input.as_dict() if self.tax_input else None,
            "questions": self.questions,
            "extracted_fields": self.extracted_fields,
            "salary_basis": self.salary_basis,
            "out_of_scope": self.out_of_scope,
            "issues": [i.as_dict() for i in self.issues],
            "meta": self.meta,
        }


BASIS_QUESTIONS = {
    "ctc": ("CTC usually includes employer PF, gratuity and other costs that "
            "are not salary income, so it cannot be used directly. What is the "
            "gross annual salary shown on the payslip or Form 16?"),
    "in_hand": ("In-hand pay is already net of tax and PF, so using it would be "
                "circular. What is the gross annual salary?"),
    "taxable": ("Taxable salary is already net of exemptions and the standard "
                "deduction. What is the gross annual salary?"),
    "unclear": ("Is that figure the gross salary or take-home pay after "
                "deductions?"),
}


def parse(text: str, client: GeminiClient | None = None, *,
          case_id: str = "", fy: str = "2024-25",
          variant: int = 0) -> ParseResult:
    client = client if client is not None else GeminiClient(
        LLMConfig(model=DEFAULT_MODEL_REASONING))

    try:
        response = client.generate_json(
            prompt=f"## Description\n\n{text}\n\n## Task\n\nExtract the fields.",
            system_instruction=system_instruction(),
            output_schema=PARSER_SCHEMA,
            source_hashes={},
            case_id=case_id, variant=variant)
    except LLMError as exc:
        log.warning("case %s parse failed: %s: %s", case_id,
                    type(exc).__name__, exc)
        return ParseResult(
            status=FAILED,
            issues=[ValidationIssue(type(exc).__name__, str(exc))],
            meta={"error_type": type(exc).__name__})

    body = response.parsed
    if not isinstance(body, dict):
        return ParseResult(status=FAILED,
                           issues=[ValidationIssue("MalformedResponse",
                                                   "expected a JSON object")])

    meta = {"model": response.model, "cache_status": response.cache_status,
            "latency_ms": response.latency_ms,
            "input_tokens": response.usage.input_tokens,
            "output_tokens": response.usage.output_tokens,
            "request_id": response.request_id}

    fields = dict(body.get("fields") or {})
    basis = body.get("salary_basis", "unclear")
    questions: list[str] = []

    # 1. the model's own uncertainties and contradictions always become questions
    for item in body.get("uncertain_fields") or []:
        questions.append(str(item.get("question", "")).strip())
        fields.pop(item.get("field"), None)        # never keep a shaky value
    for item in body.get("contradictions") or []:
        questions.append(str(item.get("question", "")).strip())

    # 2. a salary basis that is not gross is never converted
    if basis in BASIS_QUESTIONS:
        questions.append(BASIS_QUESTIONS[basis])
        fields.pop("gross_salary", None)
    elif basis == "gross_monthly":
        # The model was told to annualise; if it reported a monthly basis and a
        # figure that looks monthly, ask rather than multiplying here.
        gross = fields.get("gross_salary")
        if isinstance(gross, int) and gross < 1_000_000:
            questions.append(
                f"Is Rs {gross:,} the monthly gross or the annual gross? If "
                f"monthly, the annual figure would be Rs {gross * 12:,}.")
            fields.pop("gross_salary", None)

    # 3. anything out of scope is raised, not quietly dropped
    out_of_scope = [str(x) for x in (body.get("out_of_scope") or [])]
    for item in out_of_scope:
        questions.append(
            f"This calculator covers salary income only, so {item} is outside "
            f"its scope. Shall I compute the salary tax alone and flag that as "
            f"not included?")

    # 4. deterministic type and range checking on what survived
    clean: dict[str, Any] = {}
    for key, value in fields.items():
        if key in NUMERIC_FIELDS:
            if isinstance(value, bool) or not isinstance(value, int):
                questions.append(
                    f"The value given for {key.replace('_', ' ')} "
                    f"({value!r}) is not a whole number of rupees. What is the "
                    f"correct figure?")
                continue
            clean[key] = value
        elif key in ("city",) and isinstance(value, str):
            clean[key] = value
        elif key in ("parents_are_senior", "home_loan_qualifying") \
                and isinstance(value, bool):
            clean[key] = value

    candidate = TaxInput(case_id=case_id, fy=fy, **clean)
    issues = validate(candidate, supported_years=(fy,))
    if has_errors(issues):
        questions.extend(i.message for i in issues if i.severity == "error")

    questions = [q for q in dict.fromkeys(questions) if q]
    if questions:
        return ParseResult(status=CLARIFY, questions=questions,
                           extracted_fields=clean, salary_basis=basis,
                           out_of_scope=out_of_scope, issues=issues, meta=meta)

    return ParseResult(status=EXTRACT, tax_input=candidate,
                       extracted_fields=clean, salary_basis=basis,
                       out_of_scope=out_of_scope, issues=issues, meta=meta)
