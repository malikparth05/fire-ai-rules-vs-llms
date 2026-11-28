"""The benchmark's own honesty properties, checked without any API key."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "project_a"))

import benchmark                                           # noqa: E402
from rules_engine import compute as rules_compute, load_config   # noqa: E402
from schema import Status, TaxInput, TaxOutput, failure, ValidationIssue  # noqa: E402


def test_an_implementation_that_cannot_run_is_not_scored_zero():
    """'Could not be measured' and 'measured and wrong' are different findings."""
    cfg = load_config("2024-25")
    cases = benchmark.load_cases()[:5]
    report = benchmark.score(
        "always_fails",
        lambda i: failure(i.case_id, i.fy, "x", Status.LLM_FAILURE,
                          [ValidationIssue("QuotaExhausted", "429")]),
        cases, cfg.clause_registry, determinism_cases=cases, cost_model=None)
    assert report["measured"] is False
    assert report["status"] == "not_completed"
    assert "rupee_exact_accuracy_pct" not in report
    assert report["failure_codes"] == {"QuotaExhausted": 5}


def test_accuracy_states_its_denominator():
    cfg = load_config("2024-25")
    cases = benchmark.load_cases()[:20]
    report = benchmark.score("A_rules", lambda i: rules_compute(i, cfg), cases,
                             cfg.clause_registry, determinism_cases=cases[:3],
                             cost_model=None)
    assert report["accuracy_denominator"] == "cases that produced a tax figure"
    assert report["answer_rate_pct"] == 100.0
    assert report["rupee_exact_accuracy_pct"] == 100.0


def test_a_single_wrong_answer_is_caught_and_listed():
    """Guard against the benchmark flattering an implementation."""
    cfg = load_config("2024-25")
    cases = benchmark.load_cases()[:10]

    def nudged(inp: TaxInput) -> TaxOutput:
        out = rules_compute(inp, cfg)
        if inp.case_id == cases[0]["case_id"]:
            out.old.tax_payable += 10        # one rupee-level error
        return out

    report = benchmark.score("nudged", nudged, cases, cfg.clause_registry,
                             determinism_cases=cases[:2], cost_model=None)
    assert report["wrong_case_count"] == 1
    assert report["rupee_exact_accuracy_pct"] < 100.0
    assert report["wrong_cases"][0]["case_id"] == cases[0]["case_id"]


def test_cost_for_a_pathway_with_no_llm_is_zero_and_labelled():
    cfg = load_config("2024-25")
    cases = benchmark.load_cases()[:3]
    report = benchmark.score("A_rules", lambda i: rules_compute(i, cfg), cases,
                             cfg.clause_registry, determinism_cases=cases,
                             cost_model=None)
    assert report["cost"]["actual_spend_usd"] == 0.0
    assert report["cost"]["llm_calls"] == 0
    assert "equivalent_paid_cost_per_1000_requests_usd" not in report["cost"]


def test_determinism_subset_is_seeded_and_reproducible():
    cases = benchmark.load_cases()
    first = [c["case_id"] for c in benchmark.determinism_subset(cases)]
    second = [c["case_id"] for c in benchmark.determinism_subset(cases)]
    assert first == second
    assert len(first) == benchmark.DETERMINISM_SUBSET_SIZE
