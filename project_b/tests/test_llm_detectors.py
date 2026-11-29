"""Tests for the LLM family and the hybrid pipeline — offline, with a fake
transport.

These tests never call Gemini. They exist to check the things that would
otherwise only be noticed after spending irreplaceable quota: that a prompt
does not leak the answer, that row numbers are translated back to frame
positions correctly, that a model naming a row outside the sample is counted
against it rather than ignored, and that the pipeline sends the LLM only rows a
cheap check already flagged.

The one thing they cannot test is whether the model is any good. That needs
real calls, and `project_b/results/benchmark_llm.json` is where that evidence
lives.
"""
from __future__ import annotations

import json

import pandas as pd
import pytest

from common import llm_client
from project_b import injector
from project_b.detectors import llm as llm_family
from project_b.detectors import stats_ml as stats_family
from project_b.detectors.base import Context
from project_b.tests import fixtures

BATCH_ID = "test:llm:000"


def fake_transport(payload: dict):
    """A transport that returns `payload` as the model's JSON, with usage."""

    def transport(**request):
        return {
            "text": json.dumps(payload),
            "model_version": "fake-1",
            "request_id": "fake-request",
            "usage": {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120},
        }

    return transport


def detector_with(payload: dict, problem_type: str, tmp_path) -> llm_family.LLMDetector:
    config = llm_client.LLMConfig(
        model="gemini-3.5-flash-lite", min_interval_s=0.0, max_attempts=1
    )
    client = llm_client.GeminiClient(
        config,
        live=True,
        cache=llm_client.ResponseCache(tmp_path / "cache"),
        api_key="test-key-never-used",
        transport=fake_transport(payload),
    )
    return llm_family.LLMDetector(problem_type=problem_type, client=client)


@pytest.fixture
def clean():
    return fixtures.clean_batch()


@pytest.fixture
def ref():
    return fixtures.reference()


@pytest.fixture
def context(clean, ref):
    return Context(
        batch_id=BATCH_ID,
        reference=ref,
        expected_columns=tuple(clean.columns),
        expected_dtypes={c: str(clean[c].dtype) for c in clean.columns},
    )


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

def test_every_problem_type_has_a_review(clean):
    assert sorted(llm_family.REVIEWS) == [c.letter for c in injector.CORRUPTIONS]
    assert set(llm_family.DEEP_TYPES) | set(llm_family.PROBE_TYPES) == set(
        llm_family.REVIEWS
    )
    assert not set(llm_family.DEEP_TYPES) & set(llm_family.PROBE_TYPES)


@pytest.mark.parametrize("letter", sorted(llm_family.REVIEWS))
def test_prompt_never_mentions_the_injector_or_the_answer(clean, ref, context, letter):
    """A prompt may describe the kind of defect, never which rows carry it."""
    result = injector.inject(
        clean, BATCH_ID, injector.BY_LETTER[letter].slug, rate=0.05, seed=3, reference=ref
    )
    positions = list(range(40))
    prompt = llm_family.build_prompt(
        llm_family.REVIEWS[letter], result.frame, context, positions
    )
    lowered = prompt.lower()
    for forbidden in (
        "inject",
        "corrupt",
        "ground truth",
        "label",
        "synthetic",
        "test case",
        "expected",
        "we have planted",
    ):
        assert forbidden not in lowered, forbidden
    # Nor may it say how many defects to look for. Checked as a phrase rather
    # than as a bare number: "20" occurs in house numbers and timestamps, and
    # asserting a digit is absent would be a test of the fixture, not of the
    # prompt.
    for leak in (
        f"{result.n_labels} rows are",
        f"there are {result.n_labels}",
        f"exactly {result.n_labels}",
    ):
        assert leak.lower() not in lowered, leak


def test_row_numbers_in_the_prompt_are_sample_positions(clean, ref, context):
    result = injector.inject(
        clean, BATCH_ID, "latlon_swap", rate=0.05, seed=3, reference=ref
    )
    positions = [100, 150, 200]
    prompt = llm_family.build_prompt(
        llm_family.REVIEWS["d"], result.frame, context, positions
    )
    assert "row 0:" in prompt and "row 2:" in prompt
    # The frame positions must not appear as row numbers.
    assert "row 100:" not in prompt


def test_pii_prompt_tells_the_model_what_is_not_personal_data():
    """The whole reason to ask a model here is the hotline/tenant distinction."""
    question = llm_family.REVIEWS["l"].question.lower()
    assert "311" in question
    assert "not personal data" in question


def test_long_values_are_truncated_in_the_prompt(clean, ref, context):
    frame = clean.copy()
    frame.loc[0, "resolution_description"] = "x" * 5000
    prompt = llm_family.build_prompt(llm_family.REVIEWS["k"], frame, context, [0])
    assert len(prompt) < 2000
    assert "…" in prompt


def test_empty_values_are_shown_as_empty_not_nan(clean, ref, context):
    frame = clean.copy()
    frame.loc[0, "closed_date"] = pd.NaT
    prompt = llm_family.build_prompt(llm_family.REVIEWS["h"], frame, context, [0])
    assert "(empty)" in prompt
    assert "NaT" not in prompt


# ---------------------------------------------------------------------------
# Parsing the response
# ---------------------------------------------------------------------------

def test_sample_row_numbers_map_back_to_frame_positions(clean, ref, context, tmp_path):
    detector = detector_with(
        {"flagged": [{"row": 1, "reason": "coordinates look swapped"}]}, "d", tmp_path
    )
    positions = [10, 20, 30]
    alerts = detector.run(clean, context, positions=positions)
    assert len(alerts) == 1
    assert alerts[0].row_index == 20  # sample row 1 is frame position 20
    assert alerts[0].row_key == str(clean["unique_key"].iat[20])
    assert alerts[0].evidence["sample_row"] == 1


def test_a_row_number_outside_the_sample_is_counted_not_ignored(
    clean, ref, context, tmp_path
):
    """A model that invents a row number must not do so for free."""
    detector = detector_with(
        {"flagged": [{"row": 99, "reason": "made up"}]}, "d", tmp_path
    )
    alerts = detector.run(clean, context, positions=[1, 2, 3])
    assert len(alerts) == 1
    assert alerts[0].row_index == -1
    assert alerts[0].evidence["model_error"] == "row out of range"


def test_duplicate_row_numbers_are_collapsed(clean, ref, context, tmp_path):
    detector = detector_with(
        {
            "flagged": [
                {"row": 0, "reason": "first"},
                {"row": 0, "reason": "again"},
            ]
        },
        "d",
        tmp_path,
    )
    assert len(detector.run(clean, context, positions=[5, 6])) == 1


def test_an_empty_finding_list_means_no_alerts(clean, ref, context, tmp_path):
    detector = detector_with({"flagged": []}, "k", tmp_path)
    assert detector.run(clean, context, positions=[0, 1, 2]) == []


def test_batch_scope_review_returns_one_alert(clean, ref, context, tmp_path):
    detector = detector_with(
        {"problem_found": True, "reason": "incident_zip is missing", "column": "incident_zip"},
        "a",
        tmp_path,
    )
    alerts = detector.run(clean, context)
    assert len(alerts) == 1
    assert alerts[0].scope == "column"
    assert alerts[0].column == "incident_zip"


def test_batch_scope_review_stays_silent_when_nothing_is_found(
    clean, ref, context, tmp_path
):
    detector = detector_with({"problem_found": False, "reason": "looks fine"}, "a", tmp_path)
    assert detector.run(clean, context) == []


def test_a_response_that_breaks_the_schema_raises(clean, ref, context, tmp_path):
    detector = detector_with({"flagged": "not a list"}, "d", tmp_path)
    with pytest.raises(llm_client.MalformedResponse):
        detector.run(clean, context, positions=[0])


def test_usage_and_cost_are_recorded(clean, ref, context, tmp_path):
    detector = detector_with({"flagged": []}, "k", tmp_path)
    detector.run(clean, context, positions=[0, 1])
    usage = detector.last_usage
    assert usage["input_tokens"] == 100
    assert usage["output_tokens"] == 20
    assert usage["estimated_paid_cost_usd"] > 0
    assert usage["cache_status"] == "live"


def test_replay_only_client_refuses_to_reach_the_network(clean, ref, context, tmp_path):
    """The default must not be able to spend quota."""
    config = llm_client.LLMConfig(model="gemini-3.5-flash-lite", min_interval_s=0.0)
    client = llm_client.GeminiClient(
        config, live=False, cache=llm_client.ResponseCache(tmp_path / "cache"),
        api_key="",
    )
    detector = llm_family.LLMDetector(problem_type="k", client=client)
    with pytest.raises(llm_client.CacheMiss):
        detector.run(clean, context, positions=[0, 1])


def test_a_daily_quota_wait_fails_fast_rather_than_sleeping(tmp_path):
    """The server asks for the time until midnight Pacific; we must not wait.

    Observed 2026-11-28: a 429 for the exhausted daily quota carried
    retryDelay 51,765 s. Obeying it literally makes a run look like a hang.
    """
    config = llm_client.LLMConfig(
        model="gemini-3.5-flash-lite", min_interval_s=0.0, max_attempts=3
    )

    def transport(**request):
        raise llm_client.QuotaExhausted("daily quota", retry_after_s=51765.0)

    client = llm_client.GeminiClient(
        config, live=True, cache=llm_client.ResponseCache(tmp_path / "cache"),
        api_key="test-key", transport=transport,
    )
    with pytest.raises(llm_client.QuotaExhausted):
        client.generate_json(prompt="x", output_schema=None, case_id="quota-test")


# ---------------------------------------------------------------------------
# The hybrid pipeline
# ---------------------------------------------------------------------------

def test_pipeline_routes_each_type_to_exactly_one_cheap_stage():
    from project_b import pipeline

    assert set(pipeline.RULES_TYPES) | set(pipeline.STATS_TYPES) == {
        c.letter for c in injector.CORRUPTIONS
    }
    assert not set(pipeline.RULES_TYPES) & set(pipeline.STATS_TYPES)
    # (k) used to reach no cheap stage at all: the phrase rule recalls 0.470
    # and the text classifier 0.660, so neither was good enough to ALERT on
    # and a random 25-row sample went to the LLM instead. At a 2% corruption
    # rate that sample held about half a corrupted row and the pipeline
    # caught 0.000 of the type end to end.
    #
    # The classifier is now the stage-2 detector AND the LLM trigger. 0.660
    # recall is poor as a final answer and excellent as a way of choosing
    # which 40 rows deserve a model. End to end (k) went 0.000 -> 0.696.
    assert "k" not in pipeline.RULES_TYPES
    assert "k" in pipeline.STATS_TYPES
    assert "k" in pipeline.LLM_TYPES


def test_type_k_falls_back_to_a_sample_when_the_classifier_is_silent():
    """A silent trigger and a clean batch are not the same finding."""
    import inspect

    from project_b import pipeline

    src = inspect.getsource(pipeline.HybridPipeline.run)
    assert 'letter == "k" and not rows' in src
    assert "LLM_SAMPLE_ROWS_FOR_K" in src


def test_pipeline_sends_the_llm_only_flagged_or_sampled_rows(clean, ref, tmp_path):
    from project_b import pipeline

    models = stats_family.StatsModels.fit(clean)
    contract = {
        "columns": list(clean.columns),
        "dtypes": {c: str(clean[c].dtype) for c in clean.columns},
        "rows_per_batch": len(clean),
    }
    # The COMPARED routing, so the (k) fallback this test asserts on is live.
    hybrid = pipeline.HybridPipeline(
        ref, contract, models, live_llm=False,
        llm_types=pipeline.COMPARED_LLM_TYPES,
    )
    # Replace the LLM stage with a fake that records what it was given.
    seen: dict[str, list[int]] = {}

    class Recorder:
        def __init__(self, letter):
            self.letter = letter
            self.last_usage = {"input_tokens": 1, "output_tokens": 1,
                               "estimated_paid_cost_usd": 0.0}

        def run(self, frame, context, positions=None, case_id=""):
            seen[self.letter] = list(positions or [])
            return []

    hybrid.llm = {letter: Recorder(letter) for letter in hybrid.llm_types}

    injected = injector.inject(
        clean, BATCH_ID, ["complaint_descriptor_mismatch", "personal_data_in_free_text"],
        rate=0.05, seed=3, reference=ref,
    )
    result = hybrid.run(BATCH_ID, injected.frame)

    # Only a small share of rows reaches the model, and never more than the cap.
    for letter, rows in seen.items():
        assert len(rows) <= pipeline.LLM_ROWS_PER_TYPE, letter
        assert len(rows) < len(injected.frame) / 2, letter
    # (k) was sampled even though nothing flagged it.
    assert len(seen["k"]) >= 1
    assert result.stages["1_rules_every_row"].rows == len(injected.frame)


def test_pipeline_records_a_cache_miss_rather_than_failing(clean, ref):
    """With live_llm=False the LLM stage must degrade visibly, not crash."""
    from project_b import pipeline

    models = stats_family.StatsModels.fit(clean)
    contract = {
        "columns": list(clean.columns),
        "dtypes": {c: str(clean[c].dtype) for c in clean.columns},
        "rows_per_batch": len(clean),
    }
    hybrid = pipeline.HybridPipeline(ref, contract, models, live_llm=False)
    # (l) is in the shipped stage-3 routing, so injecting it guarantees the
    # LLM stage is reached rather than skipped for want of a flagged row.
    # Injecting (d) as well keeps the original assertion about the cheap
    # stages still doing their job while stage 3 degrades.
    injected = injector.inject(
        clean, BATCH_ID, ["latlon_swap", "personal_data_in_free_text"],
        rate=0.05, seed=3, reference=ref,
    )
    result = hybrid.run(BATCH_ID, injected.frame)
    assert any("not completed" in note for note in result.notes), result.notes
    # The cheap stages still produced their alerts.
    assert any(a.problem_type == "d" for a in result.alerts)
    assert any(a.problem_type == "l" for a in result.alerts)


def test_pipeline_never_downgrades_an_unreviewed_row_to_clean(clean, ref):
    """A flagged row the model never saw must keep its alert.

    The first version of stage 3 let the LLM's verdict replace the rules'
    alerts wholesale, so every flagged row beyond the per-batch review cap was
    silently dropped — turning a review budget into a recall ceiling. The
    measured effect was type (j)'s catch rate falling from the rule's 1.000 to
    0.085.
    """
    from project_b import pipeline

    models = stats_family.StatsModels.fit(clean)
    contract = {
        "columns": list(clean.columns),
        "dtypes": {c: str(clean[c].dtype) for c in clean.columns},
        "rows_per_batch": len(clean),
    }
    hybrid = pipeline.HybridPipeline(ref, contract, models, live_llm=False)

    class SilentModel:
        """A model that reviews what it is given and confirms nothing."""

        last_usage = {"input_tokens": 1, "output_tokens": 1,
                      "estimated_paid_cost_usd": 0.0}

        def run(self, frame, context, positions=None, case_id=""):
            return []

    hybrid.llm = {letter: SilentModel() for letter in pipeline.LLM_TYPES}
    hybrid.llm_rows_per_type = 2  # force most flagged rows to go unreviewed

    injected = injector.inject(
        clean, BATCH_ID, "complaint_descriptor_mismatch", rate=0.05, seed=3, reference=ref
    )
    result = hybrid.run(BATCH_ID, injected.frame)

    injected_rows = {int(i) for i in injected.labels["row_index"]}
    flagged = {
        a.row_index for a in result.alerts if a.problem_type == "j" and a.row_index is not None
    }
    reviewed = set(result.llm_inputs.get("j", []))
    # Everything the model rejected is gone ...
    assert not (flagged & reviewed)
    # ... and everything it never saw survives, marked.
    assert flagged == injected_rows - reviewed
    unreviewed = [
        a for a in result.alerts if a.problem_type == "j" and a.row_index in flagged
    ]
    assert unreviewed
    for alert in unreviewed:
        assert "not yet LLM-reviewed" in alert.message
        assert alert.evidence["llm_reviewed"] is False
