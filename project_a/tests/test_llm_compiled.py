"""Implementation C's gate. These pass with no API key and no compile."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "project_a"))

from llm_compiled import approval_status, compute                 # noqa: E402
from llm_compiled.runner import APPROVAL                          # noqa: E402
from schema import Status, TaxInput                               # noqa: E402


def test_nothing_in_the_repo_has_approved_the_compiled_rules():
    """The brief is explicit: I must not mark rules as human-reviewed."""
    if not APPROVAL.exists():
        return                     # no compile yet; nothing to approve
    payload = json.loads(APPROVAL.read_text(encoding="utf-8"))
    assert payload.get("approved") is not True, (
        "approval.json says approved: true. If a human really approved it, "
        "update RESULTS_A.md and relax this test deliberately.")


def test_unapproved_implementation_c_returns_no_tax_figure():
    out = compute(TaxInput(case_id="C-1", gross_salary=1_200_000, age=35))
    assert out.status is Status.CONFIG_ERROR
    assert not out.has_tax_figure
    assert out.old is None and out.new is None
    assert out.issues[0].code in ("not_approved", "compiled_config_invalid")


def test_approval_requires_a_named_human(tmp_path, monkeypatch):
    fake = tmp_path / "approval.json"
    fake.write_text(json.dumps({"approved": True, "approved_by": "   "}))
    monkeypatch.setattr("llm_compiled.runner.APPROVAL", fake)
    status = approval_status()
    assert status["approved"] is False
    assert "approved_by is empty" in status["reason"]


def test_a_named_approval_is_accepted(tmp_path, monkeypatch):
    fake = tmp_path / "approval.json"
    fake.write_text(json.dumps({"approved": True, "approved_by": "A Human",
                                "approved_on": "2026-11-28"}))
    monkeypatch.setattr("llm_compiled.runner.APPROVAL", fake)
    assert approval_status()["approved"] is True
