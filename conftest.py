"""Test isolation for the whole repository.

Without this, mocked client tests append to `common/logs/api_calls.jsonl` and
write into `common/cache/`. That matters more than ordinary test hygiene here:
the call log and the cache are EVIDENCE. A log that mixes 65 synthetic
"successful" calls from transport mocks with real API calls cannot be used to
say what was actually spent, and a cache polluted by tests cannot be trusted to
replay real responses.

Both are redirected to a tmp directory for every test, automatically.
"""
from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _isolate_llm_side_effects(tmp_path, monkeypatch):
    import common.llm_client as llm

    monkeypatch.setattr(llm, "LOG_PATH", tmp_path / "logs" / "api_calls.jsonl")
    monkeypatch.setattr(llm, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-never-used-for-a-real-call")
    yield
