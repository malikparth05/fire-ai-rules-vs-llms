"""The demo surface: `python -m project_a.ask`.

There is no web frontend in this repository and the assignment does not ask
for one. What it does ask for is a service that says what someone owes under
both regimes, which to choose, and exactly why — and what a defence interview
needs is to answer a question in seconds and then change the answer live.
These tests pin the behaviour that makes that possible, including the
refusals, because a demo that quietly guesses is worse than no demo.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
for path in (str(ROOT), str(ROOT / "project_a")):
    if path not in sys.path:
        sys.path.insert(0, path)

from project_a.ask import main                                   # noqa: E402


def run(capsys, *argv):
    code = main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_a_plain_question_is_answered_under_both_regimes(capsys):
    code, out, _ = run(capsys, "--age", "45", "--salary", "1800000",
                       "--80c", "150000")
    assert code == 0
    assert "OLD REGIME" in out and "NEW REGIME" in out
    # Hand-checked: 18,00,000 - 50,000 SD - 1,50,000 80C = 16,00,000;
    # 12,500 + 1,00,000 + 1,80,000 = 2,92,500; +4% cess = 3,04,200.
    assert "304,200" in out
    # New: 18,00,000 - 75,000 = 17,25,000 -> 2,07,500 + 4% = 2,15,800.
    assert "215,800" in out
    assert "RECOMMENDED: new regime" in out


def test_why_prints_a_clause_for_every_line(capsys):
    code, out, _ = run(capsys, "--age", "45", "--salary", "1800000", "--why")
    assert code == 0
    for citation in ("s.15", "s.16(ia)", "s.288A", "s.288B", "Cess"):
        assert citation in out, f"no mention of {citation} in the trail"


def test_the_law_change_moves_the_number(capsys):
    """The live-requirement-change demo: same facts, different year."""
    _, old_year, _ = run(capsys, "--age", "45", "--salary", "1800000", "--80c",
                         "150000", "--fy", "2024-25")
    _, new_year, _ = run(capsys, "--age", "45", "--salary", "1800000", "--80c",
                         "150000", "--fy", "2025-26")
    assert "215,800" in old_year       # FY 2024-25 new regime
    assert "150,800" in new_year       # FY 2025-26 new regime, wider slabs
    assert old_year != new_year


def test_an_unconfigured_year_is_refused_not_defaulted(capsys):
    code, _, err = run(capsys, "--age", "45", "--salary", "1800000",
                       "--fy", "2030-31")
    assert code == 2
    assert "refused rather than defaulted" in err


def test_invalid_input_is_refused_with_a_code(capsys):
    code, _, err = run(capsys, "--age", "45", "--salary", "-5000")
    assert code == 1
    assert "gross_salary_negative" in err


def test_missing_facts_are_asked_for_rather_than_assumed(capsys):
    code, _, err = run(capsys, "--salary", "1800000")      # no age
    assert code == 1
    assert "Nothing is assumed" in err


def test_the_implementations_can_be_compared_on_one_input(capsys):
    """The 20-second demo of why the approval gate exists.

    A 50-year-old with a Rs 50,000 self premium: s.80D caps that at Rs 25,000
    below sixty. The hand-written rules do. The LLM-compiled config has
    senior_citizen_age: 18, so it allows the whole premium and lands Rs 7,800
    light — with no error raised, which is the entire point.
    """
    from llm_compiled import approval_status

    _, rules, _ = run(capsys, "--age", "50", "--salary", "1200000",
                      "--80d-self", "50000", "--impl", "rules")
    assert "156,000" in rules

    if not approval_status("2024-25")["approved"]:
        pytest.skip("Implementation C is unapproved; nothing to compare")
    _, compiled, _ = run(capsys, "--age", "50", "--salary", "1200000",
                         "--80d-self", "50000", "--impl", "compiled")
    assert "148,200" in compiled
    assert rules != compiled
