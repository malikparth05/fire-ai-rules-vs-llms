"""Implementation B: Gemini reads the relevant statutory extracts per request.

Deliberate constraints, because breaking any of them would make the comparison
with Implementation A dishonest:

* **No hidden fallback.** If the call fails for any reason the result is
  `Status.LLM_FAILURE` with no tax figure. The rules engine is never consulted.
* **No post-processing that fixes a wrong answer.** The mapping below copies
  what the model returned. It does not re-round, clamp to a cap, recompute cess
  or substitute a recommendation. The only thing it rejects is output that is
  structurally unusable, and that becomes a failure, not a correction.
* **The statute, not the config.** The prompt carries the trimmed extracts from
  `source_pack`, never `fy_2024_25.yaml`. Handing the model the already-digested
  slab table would be testing a different thing.
"""
from __future__ import annotations

import logging

from common.llm_client import (GeminiClient, LLMError, MalformedResponse,
                               LLMConfig, DEFAULT_MODEL_REASONING)
from schema import (BreakdownLine, RegimeResult, Status, TAX_OUTPUT_SCHEMA,
                    TaxInput, TaxOutput, ValidationIssue, failure, has_errors,
                    validate)
import source_pack

log = logging.getLogger(__name__)
IMPL = "llm_query"


AY_FOR_FY = {"2024-25": "2025-26", "2025-26": "2026-27"}


def system_instruction(fy: str = "2024-25") -> str:
    ay = AY_FOR_FY.get(fy)
    if ay is None:
        raise KeyError(f"no assessment year mapped for FY {fy}")
    return (
        f"You are computing Indian income-tax for a salaried individual for "
        f"financial year {fy} (assessment year {ay}).\n"
        "\n"
        "Compute the tax under BOTH the old regime (normal provisions) and the "
        "new regime (section 115BAC(1A)), then say which is cheaper.\n"
        "\n"
        "Rules you must follow:\n"
        "1. Use ONLY the statutory passages supplied in this prompt. Do not use "
        "any figure you remember from elsewhere. If a passage does not cover "
        "something, say so in the explanation rather than inventing a number.\n"
        "2. Every line of the breakdown must carry the clause_id of the passage "
        "that authorises it, exactly as given in the '### clause_id:' heading. "
        "Do not invent clause ids.\n"
        "3. Order of computation: gross salary; less exemptions; less the "
        "standard deduction; less other deductions; round total income under "
        "s.288A; apply slab rates; subtract the s.87A rebate; add surcharge on "
        "the post-rebate tax; subtract surcharge marginal relief; add cess on "
        "the result; round the amount payable under s.288B.\n"
        "4. Round only twice - total income and the final amount payable. Carry "
        "every intermediate figure exactly.\n"
        "5. Amounts are whole rupees. Deductions appear as negative numbers in "
        "the breakdown; additions as positive.\n"
        "6. Scope is salary income only. Ignore capital gains, business income "
        "and other heads.\n"
        "7. Reply with JSON matching the supplied schema and nothing else."
    )


def user_prompt(inp: TaxInput) -> str:
    passages, _ = source_pack.build(inp.fy)
    facts = "\n".join(
        f"- {key}: {value}" for key, value in sorted(inp.as_dict().items())
        if key not in ("case_id",) and value not in (0, "", False, None)
    ) or "- (no reliefs claimed)"
    return (
        "## Statutory passages\n\n"
        f"{passages}\n\n"
        "## Taxpayer\n\n"
        f"{facts}\n\n"
        "Fields not listed are zero or absent. `city` decides the Rule 2A "
        "fraction. `home_loan_qualifying` true means the loan was taken on or "
        "after 1 April 1999 and construction completed within five years.\n\n"
        "## Task\n\n"
        "Compute both regimes and return the JSON."
    )


def _to_regime_result(regime: str, payload: dict) -> RegimeResult:
    """Structural mapping only. No arithmetic is corrected here."""
    lines = [
        BreakdownLine(label=str(l.get("label", "")),
                      amount=l.get("amount", 0),
                      clause_id=str(l.get("clause_id", "")),
                      detail=str(l.get("detail", "")))
        for l in payload.get("lines", [])
    ]
    return RegimeResult(
        regime=regime,
        total_income=payload["total_income"],
        tax_before_rebate=payload["tax_before_rebate"],
        rebate=payload["rebate"],
        surcharge=payload["surcharge"],
        marginal_relief=payload["marginal_relief"],
        cess=payload["cess"],
        tax_payable=payload["tax_payable"],
        deductions_total=payload.get("deductions_total"),
        lines=lines,
    )


def compute(inp: TaxInput, client: GeminiClient | None = None,
            supported_years: tuple[str, ...] = ("2024-25", "2025-26"),
            variant: int = 0) -> TaxOutput:
    """Validate deterministically, then ask the model. Failure yields no figure."""
    issues = validate(inp, supported_years=supported_years)
    if has_errors(issues):
        # Validation is deterministic on purpose: there is no reason to spend a
        # token deciding that a negative salary is invalid.
        return failure(inp.case_id, inp.fy, IMPL, Status.VALIDATION_ERROR, issues)

    client = client if client is not None else GeminiClient(
        LLMConfig(model=DEFAULT_MODEL_REASONING))
    _, source_hashes = source_pack.build(inp.fy)

    try:
        response = client.generate_json(
            prompt=user_prompt(inp),
            system_instruction=system_instruction(inp.fy),
            output_schema=TAX_OUTPUT_SCHEMA,
            source_hashes=source_hashes,
            case_id=inp.case_id,
            variant=variant,
        )
    except LLMError as exc:
        log.warning("case %s: %s: %s", inp.case_id, type(exc).__name__, exc)
        return failure(
            inp.case_id, inp.fy, IMPL, Status.LLM_FAILURE,
            issues + [ValidationIssue(code=type(exc).__name__, message=str(exc))],
            meta={"error_type": type(exc).__name__},
        )

    body = response.parsed
    if not isinstance(body, dict):
        return failure(
            inp.case_id, inp.fy, IMPL, Status.LLM_FAILURE,
            issues + [ValidationIssue("MalformedResponse",
                                      f"expected a JSON object, got "
                                      f"{type(body).__name__}")],
            meta={"error_type": "MalformedResponse"})

    try:
        old = _to_regime_result("old", body["old"])
        new = _to_regime_result("new", body["new"])
    except (KeyError, TypeError) as exc:
        # The schema check passed but a field is unusable. Still a failure -
        # filling in a default here is exactly the kind of quiet repair that
        # would flatter this implementation.
        return failure(
            inp.case_id, inp.fy, IMPL, Status.LLM_FAILURE,
            issues + [ValidationIssue("MalformedResponse",
                                      f"unusable regime payload: {exc}")],
            meta={"error_type": "MalformedResponse"})

    return TaxOutput(
        case_id=inp.case_id, fy=inp.fy, implementation=IMPL, status=Status.OK,
        old=old, new=new,
        recommended_regime=body.get("recommended_regime"),
        explanation=body.get("explanation", ""),
        issues=issues,
        meta={
            "model": response.model,
            "model_version": response.model_version,
            "cache_status": response.cache_status,
            "latency_ms": response.latency_ms,
            "input_tokens": response.usage.input_tokens,
            "output_tokens": response.usage.output_tokens,
            "total_tokens": response.usage.total_tokens,
            "request_id": response.request_id,
        },
    )
