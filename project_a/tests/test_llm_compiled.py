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


def test_an_approval_is_either_absent_or_well_formed():
    """No agent may approve these rules; a human may, but not vaguely.

    This replaces a test that asserted `approved` stays false outright. That
    test did its job — it is why nothing in this repository ever marked the
    compiled rules as reviewed — but it also meant the legitimate act of a
    human approving them turned the suite red, and a suite that goes red on a
    correct action teaches people to edit tests rather than read them.

    What is worth pinning is not "never approved". It is that an approval
    names the human who gave it, the date, the single financial year it
    covers, and what it was actually based on — so that an approval can never
    be mistaken for a more thorough review than it was. Setting the flag by
    hand remains the one thing no tool here does for you.
    """
    allowed_bases = {"summary_and_named_defects", "group_by_group_rederivation"}
    for name, fy in (("approval.json", "2024-25"),
                     ("approval_2025_26.json", "2025-26")):
        path = APPROVAL.parent / name
        if not path.exists():
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("approved") is not True:
            continue                       # unapproved is always acceptable
        assert str(payload.get("approved_by", "")).strip(), (
            f"{name}: an approval has to name the human who gave it")
        assert str(payload.get("approved_on", "")).strip(), (
            f"{name}: an approval has to carry a date")
        assert payload.get("financial_year") == fy, (
            f"{name}: must state financial_year {fy}. An approval of one "
            f"year is not an approval of another, and runner.py enforces it")
        assert payload.get("basis_of_approval") in allowed_bases, (
            f"{name}: an approval has to say what it was based on, so it "
            f"cannot read as more thorough than it was")


def test_an_approval_does_not_bury_the_defects_it_accepts():
    """Accepting a known-wrong rule is allowed. Hiding it is not."""
    path = APPROVAL.parent / "approval.json"
    if not path.exists():
        return
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("approved") is not True:
        return
    for group, body in payload["groups"].items():
        verdict = body.get("verdict", "")
        if verdict == "accepted":
            continue
        assert verdict.startswith("accepted_with_known_"), (
            f"{group}: unexpected verdict {verdict!r}")
        assert body.get("defect"), f"{group}: names no defect"
        assert body.get("ruling"), f"{group}: gives no ruling on its defect"
    # The s.80D error is the whole justification for this gate existing.
    assert payload["groups"]["section_80d"]["verdict"] != "accepted", (
        "section_80d compiled senior_citizen_age as 18 against s.80D(4)'s "
        "'sixty'. If that is ever recorded as a clean acceptance, the "
        "approval has stopped meaning anything")


def test_unapproved_implementation_c_returns_no_tax_figure(tmp_path, monkeypatch):
    """The refusal is tested against a withheld approval, not the repo's mood.

    This used to rely on the real approval.json being false, so the day a
    human approved the rules the test stopped exercising the refusal at all
    and simply went red. The gate is the thing under test, so the test now
    withholds approval itself.
    """
    unapproved = tmp_path / "approval.json"
    unapproved.write_text(json.dumps({"approved": False, "approved_by": ""}))
    monkeypatch.setattr("llm_compiled.runner.APPROVAL", unapproved)

    out = compute(TaxInput(case_id="C-1", gross_salary=1_200_000, age=35))
    assert out.status is Status.CONFIG_ERROR
    assert not out.has_tax_figure
    assert out.old is None and out.new is None
    assert out.issues[0].code in ("not_approved", "compiled_config_invalid")


def test_approved_implementation_c_computes_and_names_its_config():
    """The other half: once approved, C answers from the compiled rules."""
    status = approval_status("2024-25")
    if not status["approved"]:
        return                         # unapproved is a valid repository state
    out = compute(TaxInput(case_id="C-1b", fy="2024-25",
                           gross_salary=1_050_000, age=35))
    assert out.has_tax_figure
    assert out.meta["llm_calls_at_request_time"] == 0
    assert out.meta["compiled_config"] == "fy_2024_25.compiled.yaml"
    assert out.meta["approved_by"] == status["approved_by"]


def test_approval_requires_a_named_human(tmp_path, monkeypatch):
    fake = tmp_path / "approval.json"
    fake.write_text(json.dumps({"approved": True, "approved_by": "   "}))
    monkeypatch.setattr("llm_compiled.runner.APPROVAL", fake)
    status = approval_status()
    assert status["approved"] is False
    assert "approved_by is empty" in status["reason"]


def test_a_named_approval_is_accepted(tmp_path, monkeypatch):
    from llm_compiled import runner
    fake = tmp_path / "approval.json"
    # the digest is part of a well-formed approval now: it names the file the
    # human reviewed, so the gate can refuse rules that changed afterwards
    fake.write_text(json.dumps({
        "approved": True, "approved_by": "A Human", "approved_on": "2026-11-28",
        "compiled_config_sha256": runner.compiled_config_digest(),
    }))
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
    from llm_compiled import runner
    fake = tmp_path / "approval.json"
    fake.write_text(json.dumps({
        "approved": True, "approved_by": "A Human",
        "financial_year": "2024-25",
        "compiled_config_sha256": runner.compiled_config_digest("2024-25"),
    }))
    monkeypatch.setattr("llm_compiled.runner.APPROVAL", fake)
    assert approval_status("2024-25")["approved"] is True

    # The same file, read as a 2025-26 approval, must be refused by name.
    monkeypatch.setattr("llm_compiled.runner.approval_path",
                        lambda fy: fake)
    status = approval_status("2025-26")
    assert status["approved"] is False
    assert "2024-25" in status["reason"] and "2025-26" in status["reason"]


def test_an_unconfigured_year_is_refused_rather_than_served_by_another_year():
    from llm_compiled.runner import load_compiled_config
    from rules_engine.config import ConfigError

    try:
        load_compiled_config("2099-00")
    except ConfigError as exc:
        assert "never falls back" in str(exc)
    else:
        raise AssertionError("an unconfigured year must raise, not fall back")


def test_compute_refuses_a_year_that_has_no_approval_file():
    """A year nobody has reviewed is refused, and the refusal names it."""
    out = compute(TaxInput(case_id="C-2", fy="2031-32",
                           gross_salary=1_200_000, age=35))
    assert out.status is Status.CONFIG_ERROR
    assert not out.has_tax_figure
    assert "2031-32" in out.issues[0].message

def test_an_approval_must_name_the_file_it_approves(tmp_path, monkeypatch):
    """An approval that identifies no file is not evidence of a review.

    Before this, the gate checked who signed and which year. Nothing tied the
    signature to the rules being run, so editing one value in the compiled
    yaml changed the tax a taxpayer is told and Implementation C still
    answered, stamped with the approver's name. An external audit demonstrated
    exactly that: standard_deduction_new 75,000 -> 0 moved the new-regime tax
    on a Rs 15L salary from 130,000 to 145,600, approved.
    """
    from llm_compiled import runner
    approval = tmp_path / "approval.json"
    approval.write_text(json.dumps({
        "approved": True, "approved_by": "Someone", "approved_on": "2026-01-01",
        "financial_year": "2024-25",
    }))
    monkeypatch.setattr(runner, "APPROVAL", approval)
    status = runner.approval_status("2024-25")
    assert status["approved"] is False
    assert "compiled_config_sha256" in status["reason"]
    # the refusal tells the human the digest to record, rather than making
    # them go and compute it
    assert runner.compiled_config_digest("2024-25") in status["reason"]


def test_editing_the_compiled_config_after_approval_refuses_to_answer(monkeypatch):
    """The audit's attack, pinned. A tampered config yields no tax figure."""
    from llm_compiled import runner
    config = runner.compiled_config_path("2024-25")
    original = config.read_bytes()
    try:
        config.write_text(original.decode().replace("75000", "0", 1))
        status = runner.approval_status("2024-25")
        assert status["approved"] is False
        assert "has changed since it was approved" in status["reason"]

        out = runner.compute(TaxInput(fy="2024-25", age=35, gross_salary=1500000))
        assert out.status is Status.CONFIG_ERROR
        assert out.has_tax_figure is False, (
            "a tampered compiled config must never produce a tax figure")
        # and the refusal names its real cause, not a generic "not approved yet"
        assert "has changed since it was approved" in out.issues[0].message
    finally:
        config.write_bytes(original)
    assert runner.approval_status("2024-25")["approved"] is True, (
        "the fixture must leave the real approval intact")


def test_the_recorded_digest_matches_the_committed_compiled_config():
    """The approvals in the repo name the files actually committed here."""
    from llm_compiled import runner
    for fy, name in (("2024-25", "approval.json"),
                     ("2025-26", "approval_2025_26.json")):
        payload = json.loads((runner.APPROVAL.parent / name).read_text())
        if payload.get("approved") is not True:
            continue
        assert payload.get("compiled_config_sha256") == runner.compiled_config_digest(fy), (
            f"{name} records a digest that is not the committed config for FY {fy}")
