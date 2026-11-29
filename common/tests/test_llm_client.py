"""Failure-mode tests for the Gemini client. No API key, no network, all mocked.

The brief names eight failure modes that must each produce a clear, explicit
status. There is one test per mode, plus tests for the two properties that make
the committed cache trustworthy: a replay never reaches the network, and the key
covers everything that could change the answer.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from common.llm_client import (AuthError, CacheMiss, CorruptedCache,  # noqa: E402
                               GeminiClient, LLMConfig, MalformedResponse,
                               NetworkFailure, QuotaExhausted, RequestTimeout,
                               ResponseCache, cache_key,
                               estimated_paid_cost_usd, validate_against_schema)

SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "integer"}, "why": {"type": "string"}},
    "required": ["answer", "why"],
}
GOOD_BODY = {"answer": 42, "why": "because"}


def fast_config(**kw) -> LLMConfig:
    """Same client, but without the real sleeps."""
    defaults = dict(model="gemini-3.8-flash", temperature=0.0,
                    min_interval_s=0.0, backoff_base_s=0.001, max_attempts=3)
    defaults.update(kw)
    return LLMConfig(**defaults)


def client(tmp_path: Path, transport, *, live=True, api_key="test-key-not-real"):
    return GeminiClient(fast_config(), live=live,
                        cache=ResponseCache(tmp_path / "cache"),
                        api_key=api_key, transport=transport)


def ok_transport(body=None, usage=None):
    def _t(**_request):
        return {"text": json.dumps(body if body is not None else GOOD_BODY),
                "model_version": "gemini-3.8-flash-002",
                "request_id": "req-123",
                "usage": usage or {"input_tokens": 100, "output_tokens": 20,
                                   "total_tokens": 120}}
    return _t


def raising_transport(exc, *, succeed_after: int | None = None):
    state = {"n": 0}

    def _t(**_request):
        state["n"] += 1
        if succeed_after is not None and state["n"] > succeed_after:
            return ok_transport()()
        raise exc
    _t.calls = state
    return _t


# --- the eight named failure modes ----------------------------------------
def test_429_quota_exhausted_is_explicit(tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _s: None)
    transport = raising_transport(QuotaExhausted("429 RESOURCE_EXHAUSTED"))
    with pytest.raises(QuotaExhausted) as exc:
        client(tmp_path, transport).generate_json(prompt="p", output_schema=SCHEMA)
    assert "gave up after 3 attempts" in str(exc.value)
    assert transport.calls["n"] == 3, "429 must be retried, not failed once"


def test_timeout_is_explicit_and_retried(tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _s: None)
    transport = raising_transport(RequestTimeout("deadline exceeded"))
    with pytest.raises(RequestTimeout):
        client(tmp_path, transport).generate_json(prompt="p", output_schema=SCHEMA)
    assert transport.calls["n"] == 3


def test_invalid_json_is_rejected(tmp_path):
    def transport(**_r):
        return {"text": "Sure! The tax is Rs 44,200.", "usage": {}}
    with pytest.raises(MalformedResponse) as exc:
        client(tmp_path, transport).generate_json(prompt="p", output_schema=SCHEMA)
    assert "not valid JSON" in str(exc.value)


def test_empty_response_is_rejected(tmp_path):
    def transport(**_r):
        return {"text": "   ", "usage": {}}
    with pytest.raises(MalformedResponse) as exc:
        client(tmp_path, transport).generate_json(prompt="p", output_schema=SCHEMA)
    assert "empty response" in str(exc.value)


def test_wrong_structure_is_rejected(tmp_path):
    """Valid JSON, wrong shape. This is the dangerous one - it looks like success."""
    transport = ok_transport({"answer": "forty two"})     # string, and `why` missing
    with pytest.raises(MalformedResponse) as exc:
        client(tmp_path, transport).generate_json(prompt="p", output_schema=SCHEMA)
    message = str(exc.value)
    assert "does not match the schema" in message
    assert "$.why" in message and "$.answer" in message


def test_invalid_credentials_are_not_retried(tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _s: None)
    transport = raising_transport(AuthError("401 unauthenticated"))
    with pytest.raises(AuthError):
        client(tmp_path, transport).generate_json(prompt="p", output_schema=SCHEMA)
    assert transport.calls["n"] == 1, "retrying bad credentials cannot help"


def test_missing_api_key_fails_before_any_call(tmp_path):
    transport = raising_transport(AssertionError("must not be called"))
    with pytest.raises(AuthError) as exc:
        client(tmp_path, transport, api_key="").generate_json(
            prompt="p", output_schema=SCHEMA)
    assert "GEMINI_API_KEY is not set" in str(exc.value)
    assert transport.calls["n"] == 0


def test_network_interruption_is_retried_then_succeeds(tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _s: None)
    transport = raising_transport(NetworkFailure("connection reset"),
                                  succeed_after=2)
    response = client(tmp_path, transport).generate_json(
        prompt="p", output_schema=SCHEMA)
    assert response.parsed == GOOD_BODY
    assert transport.calls["n"] == 3
    assert response.cache_status == "live"


def test_corrupted_cache_entry_is_detected(tmp_path):
    cache = ResponseCache(tmp_path / "cache")
    key = "deadbeef" * 8
    cache.put(key, request={"prompt": "p"},
              response={"text": json.dumps(GOOD_BODY), "usage": {}})
    # Tamper with the stored response, leaving the checksum behind.
    path = cache.path_for(key)
    record = json.loads(path.read_text())
    record["response"]["text"] = json.dumps({"answer": 9999, "why": "tampered"})
    path.write_text(json.dumps(record))
    with pytest.raises(CorruptedCache) as exc:
        cache.get(key)
    assert "checksum mismatch" in str(exc.value)


def test_unreadable_cache_file_is_detected(tmp_path):
    cache = ResponseCache(tmp_path / "cache")
    key = "f" * 64
    cache.path_for(key).write_text("{not json at all")
    with pytest.raises(CorruptedCache):
        cache.get(key)


# --- replay guarantees -----------------------------------------------------
def test_replay_mode_never_touches_the_network(tmp_path):
    transport = raising_transport(AssertionError("replay must not call out"))
    with pytest.raises(CacheMiss) as exc:
        client(tmp_path, transport, live=False).generate_json(
            prompt="p", output_schema=SCHEMA, case_id="C-1")
    assert "replay mode never calls the API" in str(exc.value)
    assert transport.calls["n"] == 0


def test_second_identical_call_is_served_from_cache(tmp_path):
    transport = ok_transport()
    c = client(tmp_path, transport)
    first = c.generate_json(prompt="p", output_schema=SCHEMA, case_id="C-1")
    second = c.generate_json(prompt="p", output_schema=SCHEMA, case_id="C-1")
    assert first.cache_status == "live"
    assert second.cache_status == "hit"
    assert second.parsed == first.parsed
    assert c.calls_made == 1 and c.cache_hits == 1


def test_a_cached_hit_reports_itself_as_a_hit_not_a_benchmark(tmp_path):
    """A replay reports the latency recorded when the entry was written live,
    and labels it, so it can be read as a replay and never as a fresh timing.

    This test used to assert the latency was 0.0, which was the behaviour
    before AI_USAGE.md item #15: every cached cell measured zero, so the LLM
    family had no throughput figure at all - one of the five Task 4 asks. The
    stale assertion survived because it was also FLAKY. The fake transport
    returns in well under a hundredth of a millisecond, so the recorded value
    rounds to 0.00 on a fast run and 0.01 on a slow one, and the suite passed
    or failed on timing noise rather than on behaviour. Pinning it against the
    live call's own figure is both correct and deterministic.
    """
    c = client(tmp_path, ok_transport())
    live = c.generate_json(prompt="p", output_schema=SCHEMA)
    hit = c.generate_json(prompt="p", output_schema=SCHEMA)
    assert hit.cache_status == "hit"
    assert hit.latency_ms == round(live.latency_ms, 2)
    assert hit.latency_source == "replayed_live"
    assert live.latency_source != "replayed_live"


def test_a_hit_with_no_recorded_latency_reports_none_not_zero(tmp_path):
    """An entry written before latency was recorded carries no figure.

    It reports 0.0 with latency_source "none", which is the honest shape: the
    two entries the backfill could not join on request_id carry no latency
    rather than a zero that would read as a measurement.
    """
    c = client(tmp_path, ok_transport())
    c.generate_json(prompt="p", output_schema=SCHEMA)

    entries = list((tmp_path / "cache").glob("*.json"))
    assert len(entries) == 1, entries
    record = json.loads(entries[0].read_text())
    checksum_before = record["checksum"]
    record.pop("measured")
    entries[0].write_text(json.dumps(record))

    hit = c.generate_json(prompt="p", output_schema=SCHEMA)
    assert hit.cache_status == "hit", "dropping latency must not invalidate the entry"
    assert hit.latency_ms == 0.0
    assert hit.latency_source == "none"
    # latency lives BESIDE the response, so removing it moves no checksum
    assert json.loads(entries[0].read_text())["checksum"] == checksum_before


# --- cache key coverage ----------------------------------------------------
BASE_KEY_ARGS = dict(model="gemini-3.8-flash", system_instruction="sys",
                     prompt="prompt", source_hashes={"act.txt": "abc"},
                     temperature=0.0, generation_config={"temperature": 0.0},
                     output_schema=SCHEMA)


@pytest.mark.parametrize("field,changed", [
    ("model", "gemini-3.5-flash-lite"),
    ("system_instruction", "different"),
    ("prompt", "different"),
    ("source_hashes", {"act.txt": "CHANGED"}),
    ("temperature", 0.7),
    ("generation_config", {"temperature": 0.0, "max_output_tokens": 10}),
    ("output_schema", {"type": "object"}),
])
def test_cache_key_changes_when_anything_material_changes(field, changed):
    base = cache_key(**BASE_KEY_ARGS)
    args = dict(BASE_KEY_ARGS)
    args[field] = changed
    assert cache_key(**args) != base, f"key ignores {field}"


def test_cache_key_is_stable_for_identical_inputs():
    assert cache_key(**BASE_KEY_ARGS) == cache_key(**BASE_KEY_ARGS)


def test_cache_key_ignores_source_hash_ordering():
    a = cache_key(**{**BASE_KEY_ARGS, "source_hashes": {"x": "1", "y": "2"}})
    b = cache_key(**{**BASE_KEY_ARGS, "source_hashes": {"y": "2", "x": "1"}})
    assert a == b


# --- logging ---------------------------------------------------------------
def test_log_records_tokens_and_never_the_key_or_prompt(tmp_path, monkeypatch):
    log_path = tmp_path / "logs" / "api_calls.jsonl"
    monkeypatch.setattr("common.llm_client.LOG_PATH", log_path)
    secret = "AIzaSy-this-is-not-a-real-key"
    c = GeminiClient(fast_config(), live=True,
                     cache=ResponseCache(tmp_path / "cache"), api_key=secret,
                     transport=ok_transport())
    c.generate_json(prompt="a prompt containing salary 1200000",
                    output_schema=SCHEMA, case_id="C-9")
    body = log_path.read_text(encoding="utf-8")
    assert secret not in body
    assert "salary 1200000" not in body, "prompt bodies must not be logged"
    record = json.loads(body.strip().splitlines()[-1])
    for required in ("timestamp", "model", "input_tokens", "output_tokens",
                     "total_tokens", "latency_ms", "request_id", "cache_status",
                     "success", "error"):
        assert required in record, required
    assert record["input_tokens"] == 100
    assert record["request_id"] == "req-123"
    assert record["cache_status"] == "live"
    assert record["success"] is True


def test_failures_are_logged_with_the_error(tmp_path, monkeypatch):
    log_path = tmp_path / "logs" / "api_calls.jsonl"
    monkeypatch.setattr("common.llm_client.LOG_PATH", log_path)
    monkeypatch.setattr("time.sleep", lambda _s: None)
    with pytest.raises(QuotaExhausted):
        client(tmp_path, raising_transport(QuotaExhausted("429"))).generate_json(
            prompt="p", output_schema=SCHEMA, case_id="C-X")
    records = [json.loads(l) for l in log_path.read_text().strip().splitlines()]
    assert records, "a failed call must still be logged"
    assert all(r["success"] is False for r in records)
    assert any("QuotaExhausted" in r["error"] for r in records)


# --- fenced JSON, which models emit even when told not to ------------------
def test_code_fenced_json_is_accepted(tmp_path):
    def transport(**_r):
        return {"text": "```json\n" + json.dumps(GOOD_BODY) + "\n```",
                "usage": {}}
    response = client(tmp_path, transport).generate_json(
        prompt="p", output_schema=SCHEMA)
    assert response.parsed == GOOD_BODY


# --- schema validator ------------------------------------------------------
def test_schema_validator_catches_each_kind_of_mismatch():
    schema = {"type": "object", "required": ["n", "s", "b", "items", "choice"],
              "properties": {"n": {"type": "integer"}, "s": {"type": "string"},
                             "b": {"type": "boolean"},
                             "items": {"type": "array",
                                       "items": {"type": "number"}},
                             "choice": {"type": "string",
                                        "enum": ["old", "new"]}}}
    errors = validate_against_schema(
        {"n": 1.5, "s": 3, "b": "yes", "items": ["x"], "choice": "maybe"}, schema)
    joined = " ".join(errors)
    for path in ("$.n", "$.s", "$.b", "$.items[0]", "$.choice"):
        assert path in joined, (path, errors)


def test_booleans_are_not_integers():
    assert validate_against_schema(True, {"type": "integer"})


# --- cost estimation -------------------------------------------------------
def test_cost_estimate_uses_recorded_rates():
    # 1M input + 1M output on Gemini 3.8 Flash at 0.75 / 3.75 per 1M
    assert estimated_paid_cost_usd("gemini-3.8-flash", 1_000_000, 1_000_000) \
        == pytest.approx(4.50)


def test_unknown_model_refuses_to_guess_a_price():
    with pytest.raises(KeyError) as exc:
        estimated_paid_cost_usd("gemini-made-up", 1000, 1000)
    assert "rather than guessing" in str(exc.value)


# --- the server's own retry delay beats our guess --------------------------
def test_retry_delay_is_parsed_from_a_429_body():
    from common.llm_client import _retry_delay_from
    body = ("429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': "
            "'Quota exceeded ... Please retry in 53.066370585s.', 'details': "
            "[{'@type': 'type.googleapis.com/google.rpc.RetryInfo', "
            "'retryDelay': '53s'}]}}")
    assert _retry_delay_from(Exception(body)) == 53.0


def test_no_retry_delay_in_the_body_returns_none():
    from common.llm_client import _retry_delay_from
    assert _retry_delay_from(Exception("plain failure")) is None


def test_backoff_obeys_the_server_delay_rather_than_the_curve(tmp_path,
                                                              monkeypatch):
    """A free-tier 429 says 'retry in 53s'; our curve would wait ~0.001s.

    Retrying inside the blocked minute burns every attempt for nothing, which
    is how three rule groups failed on the first live compile.
    """
    slept: list[float] = []
    monkeypatch.setattr("time.sleep", lambda s: slept.append(s))
    transport = raising_transport(
        QuotaExhausted("429", retry_after_s=53.0), succeed_after=1)
    response = client(tmp_path, transport).generate_json(
        prompt="p", output_schema=SCHEMA)
    assert response.parsed == GOOD_BODY
    assert slept and slept[0] >= 53.0, slept


def test_backoff_falls_back_to_the_curve_without_a_server_delay(tmp_path,
                                                                monkeypatch):
    slept: list[float] = []
    monkeypatch.setattr("time.sleep", lambda s: slept.append(s))
    transport = raising_transport(NetworkFailure("reset"), succeed_after=1)
    client(tmp_path, transport).generate_json(prompt="p", output_schema=SCHEMA)
    assert slept and slept[0] < 1.0, slept


def test_default_pacing_stays_inside_the_measured_free_tier_limit():
    """Measured 2026-11-28: 5 requests per minute per model on the free tier."""
    from common.llm_client import LLMConfig
    assert 60.0 / LLMConfig().min_interval_s <= 5.0


# --- determinism repeats must be real calls, not cache hits ---------------
def test_variant_changes_the_cache_key():
    base = cache_key(**BASE_KEY_ARGS)
    assert cache_key(**BASE_KEY_ARGS, variant=1) != base
    assert cache_key(**BASE_KEY_ARGS, variant=0) == base


def test_ten_variants_make_ten_calls_not_one(tmp_path):
    """Without this, a determinism experiment reports 100% by construction."""
    calls = {"n": 0}

    def transport(**_r):
        calls["n"] += 1
        return {"text": json.dumps(GOOD_BODY), "usage": {}}

    c = client(tmp_path, transport)
    for run in range(10):
        c.generate_json(prompt="p", output_schema=SCHEMA, variant=run)
    assert calls["n"] == 10, calls
    assert c.cache_hits == 0
