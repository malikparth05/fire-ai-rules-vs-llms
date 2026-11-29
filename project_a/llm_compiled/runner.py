"""Implementation C, step 4: serve requests from the approved compiled config.

There is no LLM call on this path - by construction, not by convention. This
module imports `rules_engine.engine` and hands it a different config file. That
is the whole difference between Implementations A and C, which is exactly what
makes the comparison meaningful: same arithmetic, different provenance for the
numbers.

If the approval file for the requested year does not say `approved: true`, this
refuses and returns no tax figure. Unreviewed machine-generated tax rules must
not be able to answer.

**Everything here is per financial year.** Each year has its own compiled
config and its own approval file, and neither ever stands in for the other.
Before this was true the module hardcoded FY 2024-25's config and approval, so
the FY 2025-26 benchmark would have computed 2025-26 facts with 2024-25
compiled rules and raised nothing - the same silent, stale-year failure that
`law_change_report.py` measures at 165 wrong answers out of 210. The failure
was invisible only because approval was false and the refusal came first. An
approval of one year is now exactly an approval of one year.
"""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

from rules_engine import engine
from rules_engine.config import ConfigError, FYConfig, load_config_from_path
from schema import Status, TaxInput, TaxOutput, ValidationIssue, failure

log = logging.getLogger(__name__)

HERE = Path(__file__).resolve().parent
GENERATED = HERE / "generated"
IMPL = "llm_compiled"
DEFAULT_FY = "2024-25"


def _suffix(fy: str) -> str:
    """FY 2024-25 was compiled first and owns the unsuffixed filenames."""
    return "" if fy == DEFAULT_FY else f"_{fy.replace('-', '_')}"


def compiled_config_path(fy: str = DEFAULT_FY) -> Path:
    return GENERATED / f"fy_{fy.replace('-', '_')}.compiled.yaml"


def approval_path(fy: str = DEFAULT_FY) -> Path:
    return HERE / f"approval{_suffix(fy)}.json"


# Kept so existing callers and tests that patch a single path still work; it is
# the FY 2024-25 approval file, not "the" approval file.
APPROVAL = approval_path(DEFAULT_FY)
COMPILED_CONFIG = compiled_config_path(DEFAULT_FY)

_UNAPPROVED = (
    "Implementation C has not been approved for FY {fy}. A human must read "
    "project_a/llm_compiled/REVIEW{sfx}.md and set approved: true in "
    "project_a/llm_compiled/approval{sfx}.json. Until then this implementation "
    "returns no tax figure, because unreviewed machine-generated tax rules "
    "must not be able to answer."
)


def approval_status(fy: str = DEFAULT_FY) -> dict:
    """What that year's approval file says. Never written to by any code here."""
    path = approval_path(fy)
    # A test may patch APPROVAL to point somewhere else; honour that for the
    # default year so the gate stays testable without touching the real file.
    if fy == DEFAULT_FY and APPROVAL != approval_path(DEFAULT_FY):
        path = APPROVAL
    if not path.exists():
        return {"approved": False, "fy": fy,
                "reason": f"{path.name} does not exist; FY {fy} has no "
                          f"reviewed compile"}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return {"approved": False, "fy": fy,
                "reason": f"{path.name} is unreadable: {exc}"}
    if payload.get("approved") is not True:
        return {"approved": False, "fy": fy,
                "reason": f"{path.name} says approved is not true",
                "groups": payload.get("groups", {})}
    if not str(payload.get("approved_by", "")).strip():
        return {"approved": False, "fy": fy,
                "reason": "approved is true but approved_by is empty; an "
                          "approval has to name the human who gave it"}
    approved_fy = payload.get("financial_year")
    if approved_fy is not None and approved_fy != fy:
        return {"approved": False, "fy": fy,
                "reason": f"{path.name} approves FY {approved_fy}, not FY {fy}"}

    # The approval has to name the FILE it approves, not just the year.
    # Without this the gate checked who signed and for which year, but
    # nothing tied the signature to the rules being run: editing one value in
    # the compiled yaml changed the tax a taxpayer is told and Implementation
    # C still answered, still stamped with the approver's name. The assignment
    # asks that an LLM compile the rules, that they be reviewed, and that they
    # then run - so the approval is the evidence of that review, and evidence
    # that does not identify its subject is not evidence.
    config_path = compiled_config_path(fy)
    recorded = str(payload.get("compiled_config_sha256", "")).strip()
    if not recorded:
        return {"approved": False, "fy": fy,
                "reason": f"{path.name} records no compiled_config_sha256, so "
                          f"nothing ties it to the rules it approves. Add the "
                          f"digest of the file that was reviewed: "
                          f"{compiled_config_digest(fy) or '<config missing>'}"}
    actual = compiled_config_digest(fy)
    if actual is None:
        return {"approved": False, "fy": fy,
                "reason": f"{path.name} approves a compiled config that is not "
                          f"here: {config_path.name} is missing"}
    if actual != recorded:
        return {"approved": False, "fy": fy,
                "reason": f"{config_path.name} has changed since it was "
                          f"approved. {path.name} records "
                          f"{recorded[:12]}..., the file on disk is "
                          f"{actual[:12]}.... Re-review it and record the new "
                          f"digest, or restore the approved file; this gate "
                          f"will not run rules nobody reviewed."}
    return {"approved": True, "fy": fy,
            "approved_by": payload["approved_by"],
            "approved_on": payload.get("approved_on", ""),
            "compiled_config_sha256": actual}


def compiled_config_digest(fy: str = DEFAULT_FY) -> str | None:
    """SHA-256 of the compiled config for `fy`, or None if it is not there.

    Over the file's exact bytes, so reformatting it counts as a change: the
    question this answers is "is this the file that was reviewed", and a
    reviewer read bytes, not a parsed structure.
    """
    path = compiled_config_path(fy)
    if not path.exists():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_compiled_config(fy: str = DEFAULT_FY) -> FYConfig:
    path = compiled_config_path(fy)
    if not path.exists():
        raise ConfigError(
            f"no compiled config for FY {fy} at {path.name}. Implementation C "
            f"never falls back to another year's compiled rules: run "
            f"compile_rules.py {fy} first.")
    return load_config_from_path(path, fy)


def compute(inp: TaxInput, cfg: FYConfig | None = None) -> TaxOutput:
    fy = inp.fy or DEFAULT_FY
    status = approval_status(fy)
    if not status["approved"]:
        # Say WHY, rather than the generic "nobody has approved this yet".
        # A digest mismatch and a missing approval are different situations
        # and want different actions from the reader, and a refusal that
        # misdescribes its own cause sends people to the wrong file.
        reason = str(status.get("reason", "")).strip()
        return failure(inp.case_id, fy, IMPL, Status.CONFIG_ERROR,
                       [ValidationIssue(
                           "not_approved",
                           reason or _UNAPPROVED.format(fy=fy, sfx=_suffix(fy)))],
                       meta=status)
    try:
        cfg = cfg if cfg is not None else load_compiled_config(fy)
    except ConfigError as exc:
        return failure(inp.case_id, fy, IMPL, Status.CONFIG_ERROR,
                       [ValidationIssue("compiled_config_invalid", str(exc))])

    out = engine.compute(inp, cfg)
    out.implementation = IMPL
    out.meta = {**out.meta, "approved_by": status.get("approved_by", ""),
                "compiled_config": compiled_config_path(fy).name,
                "llm_calls_at_request_time": 0}
    return out
