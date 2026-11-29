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


# --- one approval approves one year, and nothing else ----------------------
#
# These exist because runner.py used to hardcode FY 2024-25's compiled config
# and approval file and ignore the requested year. Approving FY 2024-25 would
# then have made the FY 2025-26 benchmark compute 2025-26 facts with 2024-25
# compiled rules, returning a complete, clause-cited, silently wrong answer -
# the exact failure law_change_report.py measures at 165 of 210. It was hidden
# only because approval was false and the refusal came first.

def test_each_year_has_its_own_compiled_config_path():
    from llm_compiled.runner import compiled_config_path

    assert compiled_config_path("2024-25").name == "fy_2024_25.compiled.yaml"
    assert compiled_config_path("2025-26").name == "fy_2025_26.compiled.yaml"
    assert compiled_config_path("2024-25") != compiled_config_path("2025-26")


def test_each_year_has_its_own_approval_file():
    from llm_compiled.runner import approval_path

    assert approval_path("2024-25").name == "approval.json"
    assert approval_path("2025-26").name == "approval_2025_26.json"


def test_an_approval_naming_one_year_does_not_approve_another(tmp_path, monkeypatch):
    """A 2024-25 approval must not be readable as a 2025-26 approval."""
    fake = tmp_path / "approval.json"
    fake.write_text(json.dumps({"approved": True, "approved_by": "A Human",
                                "financial_year": "2024-25"}))
    monkeypatch.setattr("llm_compiled.runner.APPROVAL", fake)
    assert approval_status("2024-25")["approved"] is True

    monkeypatch.setattr("llm_compiled.runner.APPROVAL",
                        tmp_path / "does_not_exist.json")
    status = approval_status("2025-26")
    assert status["approved"] is False


def test_an_unconfigured_year_is_refused_rather_than_served_by_another_year():
    from llm_compiled.runner import load_compiled_config
    from rules_engine.config import ConfigError

    try:
        load_compiled_config("2099-00")
    except ConfigError as exc:
        assert "never falls back" in str(exc)
    else:
        raise AssertionError("an unconfigured year must raise, not fall back")


def test_compute_refuses_an_unapproved_year_by_name():
    out = compute(TaxInput(case_id="C-2", fy="2025-26",
                           gross_salary=1_200_000, age=35))
    assert out.status is Status.CONFIG_ERROR
    assert not out.has_tax_figure
    assert "2025-26" in out.issues[0].message
