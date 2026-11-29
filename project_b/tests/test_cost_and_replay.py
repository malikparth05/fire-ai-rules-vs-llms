"""Tests for the three things Task 4 and the submission rules turn out to need:

1.  **A replayed measurement reports real latency.** Without this every cached
    LLM cell has `seconds = 0`, so no LLM throughput can be reported at all -
    and Task 4 asks for throughput per detector.
2.  **Cost per million rows is a real figure for all three families.** The
    brief's cost-discipline criterion is "LLM calls only where they clearly
    beat cheaper checks, with cost per million rows to prove it", which needs
    a number in the same unit for each family.
3.  **The command the write-up gives reproduces the committed numbers.** The
    cache key covers the model id, so a replay on a different model is a total
    miss that still prints a result - which is how a two-stage pipeline came
    to be reported as the three-stage one.
"""
from __future__ import annotations

import json

import pytest

from common import backfill_cache_latency, llm_client
from project_b import benchmark, benchmark_llm, pipeline


# ---------------------------------------------------------------------------
# 1. Latency survives into a replay, and is never invented
# ---------------------------------------------------------------------------
def _entry(tmp_path, *, measured: dict | None):
    cache = llm_client.ResponseCache(tmp_path)
    response = {"text": '{"ok": true}', "request_id": "req-1",
                "model_version": "m", "usage": {"input_tokens": 10,
                                                "output_tokens": 2,
                                                "total_tokens": 12}}
    cache.put("k1", request={"model": "m"}, response=response, measured=measured)
    return cache


def test_a_replay_reports_the_latency_measured_when_the_entry_was_written(tmp_path):
    cache = _entry(tmp_path, measured={"latency_ms": 1234.5})
    record = cache.get("k1")
    assert record["measured"]["latency_ms"] == 1234.5


def test_an_entry_with_no_measurement_reports_none_not_zero(tmp_path):
    """A missing measurement must be distinguishable from a fast call.

    Reporting 0.0 ms would make an unmeasured call look infinitely fast and
    would silently inflate any throughput computed from it.
    """
    cache = _entry(tmp_path, measured=None)
    record = cache.get("k1")
    assert "measured" not in record


def test_the_measurement_is_outside_the_checksum(tmp_path):
    """Adding a timing field must not invalidate an entry's response.

    The checksum exists so a corrupted answer is detected. If it covered the
    timing too, every entry written before `measured` existed would start
    failing its own checksum, and a replay would refuse to run.
    """
    cache = _entry(tmp_path, measured={"latency_ms": 99.0})
    record = json.loads((tmp_path / "k1.json").read_text())
    assert llm_client._checksum(record["response"]) == record["checksum"]
    # And the same response without the timing checksums identically.
    other = llm_client.ResponseCache(tmp_path / "other")
    other.put("k1", request={"model": "m"}, response=record["response"])
    assert json.loads((tmp_path / "other" / "k1.json").read_text())[
        "checksum"] == record["checksum"]


def test_backfill_is_idempotent_and_never_touches_the_response(tmp_path):
    cache_dir = tmp_path / "cache"
    cache = llm_client.ResponseCache(cache_dir)
    response = {"text": '{"ok": true}', "request_id": "req-xyz",
                "model_version": "m", "usage": {}}
    cache.put("k1", request={"model": "m"}, response=response)
    before = json.loads((cache_dir / "k1.json").read_text())

    log = tmp_path / "api_calls.jsonl"
    log.write_text(json.dumps({
        "request_id": "req-xyz", "latency_ms": 777.0,
        "cache_status": "live", "success": True}) + "\n")

    first = backfill_cache_latency.backfill(cache_dir, log)
    assert first["latency_filled_from_log"] == 1
    after = json.loads((cache_dir / "k1.json").read_text())
    assert after["measured"]["latency_ms"] == 777.0
    assert after["response"] == before["response"]
    assert after["checksum"] == before["checksum"]

    second = backfill_cache_latency.backfill(cache_dir, log)
    assert second["latency_filled_from_log"] == 0
    assert second["latency_already_present"] == 1


def test_backfill_ignores_cache_hits_and_failures_in_the_log(tmp_path):
    """A hit's logged latency is 0 and a failure's measures the failure."""
    log = tmp_path / "api_calls.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in [
        {"request_id": "a", "latency_ms": 0.0, "cache_status": "hit",
         "success": True},
        {"request_id": "b", "latency_ms": 40000.0, "cache_status": "live",
         "success": False},
        {"request_id": "c", "latency_ms": 12.0, "cache_status": "live",
         "success": True},
    ]) + "\n")
    found = backfill_cache_latency.latency_by_request_id(log)
    assert found == {"c": 12.0}


def test_an_unjoinable_entry_keeps_no_latency(tmp_path):
    cache_dir = tmp_path / "cache"
    llm_client.ResponseCache(cache_dir).put(
        "k1", request={"model": "m"},
        response={"text": "{}", "request_id": "nowhere", "usage": {}})
    log = tmp_path / "log.jsonl"
    log.write_text("")
    summary = backfill_cache_latency.backfill(cache_dir, log)
    assert summary["no_log_line_to_join"] == 1
    assert "measured" not in json.loads((cache_dir / "k1.json").read_text())


# ---------------------------------------------------------------------------
# 2. Cost per million rows
# ---------------------------------------------------------------------------
def test_a_family_that_makes_no_api_call_costs_no_api_dollars():
    cell = benchmark.TypeFamilyResult(
        problem_type="d", family="rules", detector="x", scope="row",
        rows_processed=5_000, seconds=0.5,
    )
    assert cell.api_cost_per_million_rows_usd == 0.0
    # ... but its compute is still priced, so the three families compare.
    assert cell.compute_cost_per_million_rows_usd > 0
    assert cell.cost_per_million_rows_usd == pytest.approx(
        cell.compute_cost_per_million_rows_usd)


def test_api_cost_is_extrapolated_from_the_rows_the_detector_saw():
    cell = benchmark.TypeFamilyResult(
        problem_type="k", family="llm", detector="x", scope="row",
        rows_processed=250, seconds=10.0, api_cost_usd=0.00725,
    )
    # 250 rows cost $0.00725, so a million rows cost 4,000x that.
    assert cell.api_cost_per_million_rows_usd == pytest.approx(29.0)
    assert cell.cost_per_million_rows_usd > cell.api_cost_per_million_rows_usd


def test_compute_cost_is_linear_in_the_declared_price():
    at_default = benchmark.compute_cost_per_million_rows_usd(3600.0)
    assert at_default == pytest.approx(benchmark.COMPUTE_PRICE_USD_PER_CORE_HOUR)
    doubled = benchmark.compute_cost_per_million_rows_usd(
        3600.0, price_per_core_hour=2 * benchmark.COMPUTE_PRICE_USD_PER_CORE_HOUR)
    assert doubled == pytest.approx(2 * at_default)


def test_an_unmeasured_cell_has_no_cost_rather_than_a_zero_one():
    cell = benchmark.TypeFamilyResult(
        problem_type="a", family="rules", detector="x", scope="column")
    assert cell.compute_cost_per_million_rows_usd is None
    assert cell.cost_per_million_rows_usd is None


def test_the_declared_price_travels_with_the_numbers():
    """A reader must be able to substitute their own rate without guessing."""
    cell = benchmark.TypeFamilyResult(
        problem_type="d", family="rules", detector="x", scope="row",
        rows_processed=10, seconds=1.0).to_dict()
    basis = cell["cost_basis"]
    assert basis["compute_price_usd_per_core_hour"] == (
        benchmark.COMPUTE_PRICE_USD_PER_CORE_HOUR)
    assert "declared parameter" in basis["compute_price_note"]
    assert basis["actual_spend_usd"] == 0.0


# ---------------------------------------------------------------------------
# 3. The documented command reproduces the committed numbers
# ---------------------------------------------------------------------------
def test_the_llm_benchmark_replay_reads_its_models_from_the_artifact(tmp_path):
    (tmp_path / "benchmark_llm.json").write_text(json.dumps({
        "calls_made": 28,
        "plan": {"deep_model": "model-deep", "probe_model": "model-probe"},
    }))
    assert benchmark_llm.models_from_committed_run(tmp_path) == (
        "model-deep", "model-probe")


def test_a_failed_replay_is_not_inherited_as_a_record_of_what_worked(tmp_path):
    """Otherwise one bad run poisons every later replay.

    A run that made no calls is a cache miss, not evidence that its models are
    the ones the committed numbers came from.
    """
    (tmp_path / "benchmark_llm.json").write_text(json.dumps({
        "calls_made": 0,
        "plan": {"deep_model": "wrong", "probe_model": "wrong"},
    }))
    assert benchmark_llm.models_from_committed_run(tmp_path) == (None, None)
    (tmp_path / "pipeline.json").write_text(json.dumps({
        "totals": {"llm_calls": 0},
        "configuration": {"llm_model": "wrong"},
    }))
    assert pipeline.model_from_committed_run(tmp_path) is None


def test_the_pipeline_replay_reads_its_model_from_the_artifact(tmp_path):
    (tmp_path / "pipeline.json").write_text(json.dumps({
        "totals": {"llm_calls": 9},
        "configuration": {"llm_model": "model-x"},
    }))
    assert pipeline.model_from_committed_run(tmp_path) == "model-x"


def test_a_missing_or_unreadable_artifact_falls_back_to_the_default(tmp_path):
    assert benchmark_llm.models_from_committed_run(tmp_path) == (None, None)
    assert pipeline.model_from_committed_run(tmp_path) is None
    (tmp_path / "pipeline.json").write_text("{not json")
    assert pipeline.model_from_committed_run(tmp_path) is None


def test_the_committed_artifacts_name_the_model_they_were_measured_on():
    """The guard that keeps the replay reproducible as the code changes."""
    results = pipeline.RESULTS_DIR
    llm = json.loads((results / "benchmark_llm.json").read_text())
    assert llm["plan"]["deep_model"]
    assert llm["plan"]["probe_model"]
    assert llm["calls_made"] > 0
    hybrid = json.loads((results / "pipeline.json").read_text())
    assert hybrid["configuration"]["llm_model"]
    assert hybrid["totals"]["llm_calls"] > 0


# ---------------------------------------------------------------------------
# 4. The routing the project ships, and the one it was chosen over
# ---------------------------------------------------------------------------
def test_the_shipped_routing_does_not_send_type_k_to_the_model():
    assert "k" not in pipeline.SHIPPED_LLM_TYPES
    assert "k" in pipeline.COMPARED_LLM_TYPES
    # Both arms still need a detector built for every type they may route.
    assert set(pipeline.COMPARED_LLM_TYPES) <= set(pipeline.LLM_TYPES)


def test_a_second_opinion_type_cannot_raise_the_catch_rate():
    """The structural fact that decides (k), asserted rather than assumed.

    Stage 3 is only ever handed rows a cheap stage flagged. A type whose model
    verdict is additive therefore cannot reach a row the cheap stage missed,
    so `rows_new_to_the_model` is 0 and the catch rate cannot move. If a later
    change starts sampling unflagged rows, this test should fail and the
    routing argument in RESULTS_B.md should be re-made.
    """
    report = json.loads((pipeline.RESULTS_DIR / "pipeline.json").read_text())
    comparison = report["routing_comparison"]
    shipped, compared = comparison["shipped"], comparison["compared"]

    assert "k" not in shipped["stage_3_types"]
    assert "k" in compared["stage_3_types"]
    k_contribution = compared["llm_contribution"]["k"]
    assert k_contribution["role"] == "second_opinion"
    assert k_contribution["rows_new_to_the_model"] == 0
    # Same catches, same false positives, strictly more money.
    assert (shipped["catch_rate_per_type"]["k"]
            == compared["catch_rate_per_type"]["k"])
    assert (shipped["false_positives_per_type"]["k"]
            == compared["false_positives_per_type"]["k"])
    assert (compared["estimated_paid_llm_cost_per_million_rows_usd"]
            > shipped["estimated_paid_llm_cost_per_million_rows_usd"])


def test_sampling_unflagged_rows_cannot_rescue_type_k_affordably():
    """The arithmetic that closes off the obvious repair."""
    maths = pipeline.k_sampling_arithmetic()
    assert maths["injected_share_of_unflagged_rows"] < 0.01
    assert maths["share_of_batch_the_model_would_review"] > 0.5


def test_an_adjudicated_type_may_clear_an_alert_and_a_second_opinion_may_not():
    report = json.loads((pipeline.RESULTS_DIR / "pipeline.json").read_text())
    per_type = report["routing_comparison"]["compared"]["llm_contribution"]
    for letter in pipeline.ADJUDICATED_TYPES:
        assert per_type[letter]["role"] == "adjudicator"
        assert "alerts_removed_by_rejection" in per_type[letter]
    assert "alerts_removed_by_rejection" not in per_type["k"]


# ---------------------------------------------------------------------------
# 5. The three-arm routing comparison, and the finding it produced
# ---------------------------------------------------------------------------
def test_stage_three_is_measured_against_having_no_llm_at_all():
    """The floor the LLM has to clear must actually be measured.

    Without a `no_llm` arm, "the LLM adjudicates what the cheap check flagged"
    is an assertion. With it, it turned out to be false on this benchmark.
    """
    report = json.loads((pipeline.RESULTS_DIR / "pipeline.json").read_text())
    comparison = report["routing_comparison"]
    for arm in ("no_llm", "shipped", "wider"):
        assert arm in comparison, arm
    assert comparison["no_llm"]["stage_3_types"] == []
    assert comparison["no_llm"]["llm_calls_per_million_rows"] == 0
    assert comparison["no_llm"]["estimated_paid_llm_cost_per_million_rows_usd"] == 0


def test_every_rejected_row_is_accounted_for_against_the_labels():
    """A cleared alert must be classified, not just counted.

    67 cleared (j) alerts cost only 12 catches, which reads as a contradiction
    until each rejected row is checked against the labels. The three buckets
    below are what resolve it, and they must sum to the rejection count.
    """
    report = json.loads((pipeline.RESULTS_DIR / "pipeline.json").read_text())
    contributions = report["routing_comparison"]["shipped"]["llm_contribution"]
    for letter in pipeline.ADJUDICATED_TYPES:
        contribution = contributions[letter]
        buckets = contribution["rejections_by_what_the_row_was"]
        assert sum(buckets.values()) == contribution["llm_rejected"], letter
        assert set(buckets) == {
            "injected_for_this_type",
            "injected_for_another_type",
            "nothing_injected",
        }


def test_the_write_up_cannot_quietly_start_claiming_stage_three_helps():
    """A guard on the document's most uncomfortable claim.

    RESULTS_B.md section 10 states that stage 3 lowers (j)'s and (l)'s catch
    rates on this benchmark and clears zero genuine false alarms. If a future
    change makes that untrue — a better model, or a baseline that keeps the
    hard cases — this test fails, which is the signal to rewrite that section
    rather than leave a stale claim in place.
    """
    report = json.loads((pipeline.RESULTS_DIR / "pipeline.json").read_text())
    comparison = report["routing_comparison"]
    no_llm, shipped = comparison["no_llm"], comparison["shipped"]
    for letter in pipeline.ADJUDICATED_TYPES:
        assert (no_llm["catch_rate_per_type"][letter]
                >= shipped["catch_rate_per_type"][letter]), letter
        assert (no_llm["false_positives_per_type"][letter]
                == shipped["false_positives_per_type"][letter]), letter
        buckets = shipped["llm_contribution"][letter][
            "rejections_by_what_the_row_was"]
        assert buckets["nothing_injected"] == 0, letter
