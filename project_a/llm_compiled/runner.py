"""Implementation C, step 4: serve requests from the approved compiled config.

There is no LLM call on this path - by construction, not by convention. This
module imports `rules_engine.engine` and hands it a different config file. That
is the whole difference between Implementations A and C, which is exactly what
makes the comparison meaningful: same arithmetic, different provenance for the
numbers.

If `approval.json` does not say `approved: true`, this refuses and returns no
tax figure. Unreviewed machine-generated tax rules must not be able to answer.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from rules_engine import engine
from rules_engine.config import ConfigError, FYConfig, load_config_from_path
from schema import Status, TaxInput, TaxOutput, ValidationIssue, failure

log = logging.getLogger(__name__)

HERE = Path(__file__).resolve().parent
COMPILED_CONFIG = HERE / "generated" / "fy_2024_25.compiled.yaml"
APPROVAL = HERE / "approval.json"
IMPL = "llm_compiled"

_UNAPPROVED = (
    "Implementation C has not been approved. A human must read "
    "project_a/llm_compiled/REVIEW.md and set approved: true in "
    "project_a/llm_compiled/approval.json. Until then this implementation "
    "returns no tax figure, because unreviewed machine-generated tax rules "
    "must not be able to answer."
)


def approval_status() -> dict:
    """What the approval file says. Never written to by any code here."""
    if not APPROVAL.exists():
        return {"approved": False, "reason": "approval.json does not exist; "
                                             "no compile has been reviewed"}
    try:
        payload = json.loads(APPROVAL.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return {"approved": False, "reason": f"approval.json is unreadable: {exc}"}
    if payload.get("approved") is not True:
        return {"approved": False,
                "reason": "approval.json says approved is not true",
                "groups": payload.get("groups", {})}
    if not str(payload.get("approved_by", "")).strip():
        return {"approved": False,
                "reason": "approved is true but approved_by is empty; an "
                          "approval has to name the human who gave it"}
    return {"approved": True, "approved_by": payload["approved_by"],
            "approved_on": payload.get("approved_on", "")}


def load_compiled_config(fy: str = "2024-25") -> FYConfig:
    return load_config_from_path(COMPILED_CONFIG, fy)


def compute(inp: TaxInput, cfg: FYConfig | None = None) -> TaxOutput:
    status = approval_status()
    if not status["approved"]:
        return failure(inp.case_id, inp.fy, IMPL, Status.CONFIG_ERROR,
                       [ValidationIssue("not_approved", _UNAPPROVED)],
                       meta=status)
    try:
        cfg = cfg if cfg is not None else load_compiled_config(inp.fy)
    except ConfigError as exc:
        return failure(inp.case_id, inp.fy, IMPL, Status.CONFIG_ERROR,
                       [ValidationIssue("compiled_config_invalid", str(exc))])

    out = engine.compute(inp, cfg)
    out.implementation = IMPL
    out.meta = {**out.meta, "approved_by": status.get("approved_by", ""),
                "llm_calls_at_request_time": 0}
    return out
