"""The only module in this repository that talks to Gemini.

Design decisions worth knowing before you change anything here:

* **A failure is never papered over.** Every error path raises a specific
  exception. There is no fallback to a rule-based answer, no retry that returns
  a different model's output, no empty dict standing in for a response. Callers
  must decide what to do, and in Project A the decision is to return no tax
  figure at all.
* **Replay is the default and it cannot leak into a live call.** With
  `live=False` a cache miss raises `CacheMiss` rather than quietly reaching the
  network. That is what makes `python run_all.py` reproducible without a key,
  and it is also what stops a cached replay being presented as a fresh
  benchmark.
* **The cache key covers everything that could change the answer** - model id,
  system instruction, prompt, the SHA-256 of every source document fed in,
  temperature, generation config and the output schema. Change any of them and
  you get a miss, not a stale hit.
* **Keys are never logged.** The log records the model, token counts, latency,
  request id and cache status - never the key, and by default not the prompt
  body either (only its hash), so committed logs stay safe to read.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import re
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger(__name__)

HERE = Path(__file__).resolve().parent
CACHE_DIR = HERE / "cache"
LOG_PATH = HERE / "logs" / "api_calls.jsonl"

# Chosen 2026-11-28. Pinned, not an alias chosen at runtime, so the cache stays
# meaningful. See IMPLEMENTATION_PLAN.md 6.2 for why a reasoning model and a
# bulk model, and RESULTS_A.md for why these particular two.
#
# MEASURED 2026-11-28, one trivial structured-output call per model on this
# project's free-tier key:
#   gemini-3.8-flash    504 DEADLINE_EXCEEDED after 44-59 s, three attempts
#   gemini-3.7-flash    504 DEADLINE_EXCEEDED after 44 s
#   gemini-3.6-flash    OK, 2.8 s
#   gemini-3.5-flash    OK, 2.2 s
#   gemini-3.5-flash-lite  OK, 1.8 s
#   gemini-4-hydrogen   OK, 5.7 s
# 3.8 was the original choice and is unusable here, so the reasoning model is
# 3.6-flash: same list price as 3.8, and it answers.
DEFAULT_MODEL_REASONING = "gemini-3.6-flash"
DEFAULT_MODEL_BULK = "gemini-3.5-flash-lite"


def _api_key_from_env() -> str:
    """Read GEMINI_API_KEY, loading .env first if it has not been loaded.

    Kept in one place so no other module ever touches the key, and so a missing
    key produces AuthError rather than a confusing 401 from the SDK.
    """
    key = os.environ.get("GEMINI_API_KEY", "")
    if key:
        return key
    env_file = HERE.parent / ".env"
    if env_file.exists():
        try:
            from dotenv import load_dotenv
        except ImportError:
            return ""
        load_dotenv(env_file)
        return os.environ.get("GEMINI_API_KEY", "")
    return ""


# ---------------------------------------------------------------------------
# Errors - one per failure mode the brief asks to be handled explicitly
# ---------------------------------------------------------------------------
class LLMError(RuntimeError):
    """Base class. Carries the status that should reach the caller's output."""

    status = "llm_failure"

    def __init__(self, *args, retry_after_s: float | None = None):
        super().__init__(*args)
        # When the API tells us how long to wait, guessing is worse than
        # obeying. A 429 from the free tier carries retryDelay: 53s, which no
        # sane exponential backoff would ever reach.
        self.retry_after_s = retry_after_s


class QuotaExhausted(LLMError):
    """HTTP 429 / RESOURCE_EXHAUSTED. Retried with backoff, then given up on."""


class RequestTimeout(LLMError):
    """The call exceeded the timeout. Retried."""


class NetworkFailure(LLMError):
    """Connection reset, DNS failure, interrupted transfer. Retried."""


class AuthError(LLMError):
    """Missing or rejected credentials. NOT retried - retrying cannot help."""


class MalformedResponse(LLMError):
    """Response was empty, not JSON, or not the shape the schema requires."""


class CacheMiss(LLMError):
    """Replay mode asked for something the committed cache does not hold."""


class CorruptedCache(LLMError):
    """A cache file exists but is unreadable or fails its own checksum."""


RETRYABLE = (QuotaExhausted, RequestTimeout, NetworkFailure)


# ---------------------------------------------------------------------------
# Config and response
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class LLMConfig:
    model: str = DEFAULT_MODEL_REASONING
    temperature: float = 0.0
    max_output_tokens: int = 8192
    timeout_s: float = 120.0
    max_attempts: int = 5
    backoff_base_s: float = 1.5
    # MEASURED 2026-11-28: the free tier allows 5 requests per minute per
    # model (quotaId GenerateRequestsPerMinutePerProjectPerModel-FreeTier), so
    # 12.5 s between calls keeps us just inside it. The docs no longer publish
    # this; the figure came from the 429 body.
    min_interval_s: float = 12.5
    # The server's retryDelay for an exhausted DAILY quota is the time until
    # midnight Pacific - 51,765 s was observed on 2026-11-28. Obeying that
    # literally means a run that appears to hang for fourteen hours. Past this
    # ceiling the wait is not a retry, it is tomorrow, so the call fails now
    # and the caller decides (switch model, or come back).
    max_retry_wait_s: float = 180.0
    thinking_budget: int | None = None

    def generation_config(self) -> dict:
        cfg: dict[str, Any] = {
            "temperature": self.temperature,
            "max_output_tokens": self.max_output_tokens,
        }
        if self.thinking_budget is not None:
            cfg["thinking_budget"] = self.thinking_budget
        return cfg


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0


@dataclass
class LLMResponse:
    text: str
    parsed: dict | list
    usage: Usage
    latency_ms: float
    request_id: str
    cache_status: str              # "hit" | "live" | "invalid_cache"
    model: str
    model_version: str = ""
    # Where latency_ms comes from, so a replayed figure is never mistaken for
    # a fresh one:
    #   "live"          - the wall clock around this process's own HTTP call
    #   "replayed_live" - the wall clock measured when this cache entry was
    #                     written live; the API was not called again
    #   "none"          - no measurement exists (pre-migration cache entry)
    latency_source: str = "none"

    def as_dict(self) -> dict:
        d = asdict(self)
        d["usage"] = asdict(self.usage)
        return d


# ---------------------------------------------------------------------------
# Minimal schema validation. A dependency-free subset of JSON Schema covering
# exactly what project_a/schema.py and project_b use: object/array/number/
# integer/string/boolean, `required`, `enum`, nested `properties` and `items`.
# ---------------------------------------------------------------------------
def validate_against_schema(value: Any, schema: dict, path: str = "$") -> list[str]:
    errors: list[str] = []
    expected = schema.get("type")

    if expected == "object":
        if not isinstance(value, dict):
            return [f"{path}: expected object, got {type(value).__name__}"]
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}.{key}: required but missing")
        for key, sub in schema.get("properties", {}).items():
            if key in value:
                errors += validate_against_schema(value[key], sub, f"{path}.{key}")
    elif expected == "array":
        if not isinstance(value, list):
            return [f"{path}: expected array, got {type(value).__name__}"]
        item_schema = schema.get("items")
        if item_schema:
            for i, item in enumerate(value):
                errors += validate_against_schema(item, item_schema, f"{path}[{i}]")
    elif expected == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            errors.append(f"{path}: expected integer, got {value!r}")
    elif expected == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            errors.append(f"{path}: expected number, got {value!r}")
    elif expected == "string":
        if not isinstance(value, str):
            errors.append(f"{path}: expected string, got {value!r}")
    elif expected == "boolean":
        if not isinstance(value, bool):
            errors.append(f"{path}: expected boolean, got {value!r}")

    choices = schema.get("enum")
    if choices and value not in choices:
        errors.append(f"{path}: {value!r} not one of {choices}")
    return errors


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------
def cache_key(*, model: str, system_instruction: str, prompt: str,
              source_hashes: dict[str, str], temperature: float,
              generation_config: dict, output_schema: dict | None,
              variant: int = 0) -> str:
    """Deterministic key over everything that could change the answer.

    `variant` is the one component that is NOT part of the request: it exists
    so a determinism experiment can make N genuinely separate calls with
    identical inputs. Without it the cache would serve run 2 from run 1 and the
    measurement would report 100% determinism by construction, which would be
    a lie. Variant 0 is the ordinary path.
    """
    payload = json.dumps({
        "model": model,
        "system_instruction": system_instruction,
        "prompt": prompt,
        "source_hashes": dict(sorted(source_hashes.items())),
        "temperature": temperature,
        "generation_config": dict(sorted(generation_config.items())),
        "output_schema": output_schema,
        "variant": variant,
    }, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class ResponseCache:
    """One JSON file per key, with a checksum so corruption is detected."""

    def __init__(self, directory: Path = CACHE_DIR):
        self.dir = directory
        self.dir.mkdir(parents=True, exist_ok=True)

    def path_for(self, key: str) -> Path:
        return self.dir / f"{key}.json"

    def get(self, key: str) -> dict:
        path = self.path_for(key)
        if not path.exists():
            raise CacheMiss(f"no cache entry for {key[:12]}...")
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise CorruptedCache(f"{path.name} is not readable JSON: {exc}") from exc
        if not isinstance(record, dict) or "response" not in record:
            raise CorruptedCache(f"{path.name} has no 'response' field")
        expected = record.get("checksum")
        actual = _checksum(record["response"])
        if expected != actual:
            raise CorruptedCache(
                f"{path.name} checksum mismatch: stored {expected}, computed {actual}")
        return record

    def put(self, key: str, *, request: dict, response: dict,
            measured: dict | None = None) -> None:
        """Write one entry.

        `measured` holds facts about the call rather than about the answer -
        today just the wall-clock latency. It is deliberately a SIBLING of
        `response` and not a field inside it, for two reasons: the checksum
        covers `response` only, so adding a timing field cannot invalidate
        entries written before this existed, and a replay must reproduce the
        model's answer byte for byte while being honest that the clock reading
        is a recording rather than a fresh measurement.
        """
        record = {
            "key": key,
            "written_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "request": request,
            "response": response,
            "checksum": _checksum(response),
        }
        if measured:
            record["measured"] = measured
        self.path_for(key).write_text(
            json.dumps(record, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8")

    def __len__(self) -> int:
        return sum(1 for _ in self.dir.glob("*.json"))


def _checksum(response: dict) -> str:
    return hashlib.sha256(
        json.dumps(response, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


# ---------------------------------------------------------------------------
# Logging - one JSON object per call, never a key, never a full prompt
# ---------------------------------------------------------------------------
def log_call(record: dict, path: Path | None = None) -> None:
    # Resolved at call time, not bound as a default, so the destination can be
    # redirected (tests do this) without rewriting every caller.
    path = path if path is not None else LOG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------
class GeminiClient:
    """Wraps google-genai. `live=False` replays the committed cache only."""

    def __init__(self, config: LLMConfig | None = None, *, live: bool = False,
                 cache: ResponseCache | None = None,
                 api_key: str | None = None,
                 transport: Callable[..., dict] | None = None):
        self.config = config if config is not None else LLMConfig()
        self.live = live
        # `cache or ResponseCache()` would be a bug: ResponseCache defines
        # __len__, so an EMPTY injected cache is falsy and would be silently
        # replaced by the repo-wide default. Test isolation depends on this.
        self.cache = cache if cache is not None else ResponseCache()
        # An explicit "" means "no key" (tests rely on that); only None means
        # "look in the environment". `api_key or ...` would conflate the two.
        self._api_key = _api_key_from_env() if api_key is None else api_key
        self._transport = transport        # injected in tests; None = real SDK
        self._last_call_at = 0.0
        self.calls_made = 0
        self.cache_hits = 0

    # -- public ------------------------------------------------------------
    def generate_json(self, *, prompt: str, system_instruction: str = "",
                      output_schema: dict | None = None,
                      source_hashes: dict[str, str] | None = None,
                      case_id: str = "", variant: int = 0) -> LLMResponse:
        """Return validated JSON, or raise. Never returns a partial answer."""
        source_hashes = source_hashes or {}
        gen_cfg = self.config.generation_config()
        key = cache_key(model=self.config.model,
                        system_instruction=system_instruction, prompt=prompt,
                        source_hashes=source_hashes,
                        temperature=self.config.temperature,
                        generation_config=gen_cfg, output_schema=output_schema,
                        variant=variant)

        # --- replay -------------------------------------------------------
        try:
            record = self.cache.get(key)
        except CorruptedCache as exc:
            self._log(case_id, key, "invalid_cache", None, 0.0, error=str(exc))
            raise
        except CacheMiss:
            if not self.live:
                self._log(case_id, key, "miss_replay_only", None, 0.0,
                          error="cache miss in replay mode")
                raise CacheMiss(
                    f"no cached response for case {case_id or '?'} "
                    f"(key {key[:12]}...). Run with --live and a GEMINI_API_KEY "
                    f"to create it; replay mode never calls the API.")
        else:
            self.cache_hits += 1
            # A replay reports the latency measured when the entry was written
            # live. Without this every cached cell has seconds=0 and no LLM
            # throughput can be reported at all - the brief asks for throughput
            # per detector, and inventing one would be worse than either.
            recorded = (record.get("measured") or {}).get("latency_ms")
            response = self._shape(
                record["response"], output_schema, key,
                cache_status="hit", case_id=case_id,
                latency_ms=float(recorded) if recorded is not None else 0.0,
                latency_source="replayed_live" if recorded is not None else "none",
            )
            self._log(case_id, key, "hit", response, 0.0)
            return response

        # --- live ---------------------------------------------------------
        if not self._api_key:
            raise AuthError(
                "GEMINI_API_KEY is not set, so no live call can be made. "
                "Copy .env.example to .env and fill it in.")

        request = {"model": self.config.model,
                   "system_instruction": system_instruction,
                   "prompt": prompt, "generation_config": gen_cfg,
                   "output_schema": output_schema,
                   "source_hashes": source_hashes}
        raw, latency_ms = self._call_with_retries(request, case_id=case_id, key=key)
        self.cache.put(key, request=request, response=raw,
                       measured={"latency_ms": round(latency_ms, 2)})
        self.calls_made += 1
        response = self._shape(raw, output_schema, key, cache_status="live",
                               case_id=case_id, latency_ms=latency_ms,
                               latency_source="live")
        self._log(case_id, key, "live", response, latency_ms)
        return response

    # -- internals ---------------------------------------------------------
    def _call_with_retries(self, request: dict, *, case_id: str, key: str
                           ) -> tuple[dict, float]:
        last: LLMError | None = None
        for attempt in range(1, self.config.max_attempts + 1):
            self._rate_limit()
            started = time.perf_counter()
            try:
                raw = (self._transport or self._sdk_call)(**request)
                return raw, (time.perf_counter() - started) * 1000
            except RETRYABLE as exc:
                last = exc
                if attempt == self.config.max_attempts:
                    break
                server_wait = getattr(exc, "retry_after_s", None)
                if server_wait:
                    # Obey the API. Our own curve would retry inside the same
                    # blocked minute and burn every attempt for nothing.
                    sleep_s = server_wait + 1.0
                    if sleep_s > self.config.max_retry_wait_s:
                        log.warning(
                            "case %s: server asked for %.0fs, past the %.0fs "
                            "ceiling - failing now rather than waiting",
                            case_id or "?", sleep_s,
                            self.config.max_retry_wait_s)
                        self._log(case_id, key, "error", None, 0.0,
                                  error=f"{type(exc).__name__}: wait {sleep_s:.0f}s "
                                        f"exceeds max_retry_wait_s",
                                  attempt=attempt)
                        raise
                else:
                    backoff = self.config.backoff_base_s ** attempt
                    sleep_s = backoff * random.uniform(1.0, 1.25)   # jitter
                log.warning("case %s attempt %d/%d failed (%s); retrying in %.1fs",
                            case_id or "?", attempt, self.config.max_attempts,
                            type(exc).__name__, sleep_s)
                self._log(case_id, key, "retry", None, 0.0,
                          error=f"{type(exc).__name__}: {exc}", attempt=attempt)
                time.sleep(sleep_s)
            except AuthError:
                raise                       # retrying cannot fix credentials
        assert last is not None
        raise type(last)(
            f"gave up after {self.config.max_attempts} attempts: {last}") from last

    def _rate_limit(self) -> None:
        wait = self.config.min_interval_s - (time.monotonic() - self._last_call_at)
        if wait > 0:
            time.sleep(wait)
        self._last_call_at = time.monotonic()

    def _sdk_call(self, **request) -> dict:
        """The real Gemini call. Imported lazily so tests need no SDK."""
        try:
            from google import genai                      # type: ignore
            from google.genai import errors as genai_errors   # type: ignore
        except ImportError as exc:                          # pragma: no cover
            raise LLMError(
                "google-genai is not installed; pip install -r requirements.txt"
            ) from exc

        # LLMConfig.timeout_s has to be handed to the SDK or it is decoration:
        # without it a stalled call hangs forever and the retry logic never
        # runs, which is exactly what happened on the first live smoke test.
        client = genai.Client(
            api_key=self._api_key,
            http_options={"timeout": int(self.config.timeout_s * 1000)})
        cfg: dict[str, Any] = dict(request["generation_config"])
        if request.get("system_instruction"):
            cfg["system_instruction"] = request["system_instruction"]
        if request.get("output_schema"):
            cfg["response_mime_type"] = "application/json"
            cfg["response_schema"] = request["output_schema"]
        try:
            raw = client.models.generate_content(
                model=request["model"], contents=request["prompt"], config=cfg)
        except genai_errors.ClientError as exc:             # pragma: no cover
            code = getattr(exc, "code", None)
            if code == 429:
                raise QuotaExhausted(
                    str(exc), retry_after_s=_retry_delay_from(exc)) from exc
            if code in (401, 403):
                raise AuthError(str(exc)) from exc
            raise LLMError(f"client error {code}: {exc}") from exc
        except genai_errors.ServerError as exc:             # pragma: no cover
            raise NetworkFailure(str(exc)) from exc
        except TimeoutError as exc:                         # pragma: no cover
            raise RequestTimeout(str(exc)) from exc
        except Exception as exc:                            # pragma: no cover
            # httpx/httpcore raise their own timeout and transport errors that
            # are not OSError. Classify by name rather than importing httpx.
            name = type(exc).__name__
            if "Timeout" in name:
                raise RequestTimeout(f"{name}: {exc}") from exc
            if "Connect" in name or "Network" in name or "Protocol" in name:
                raise NetworkFailure(f"{name}: {exc}") from exc
            raise
        except OSError as exc:                              # pragma: no cover
            raise NetworkFailure(str(exc)) from exc

        usage = getattr(raw, "usage_metadata", None)
        return {
            "text": getattr(raw, "text", "") or "",
            "model_version": getattr(raw, "model_version", "") or "",
            "request_id": getattr(raw, "response_id", "") or "",
            "usage": {
                "input_tokens": getattr(usage, "prompt_token_count", 0) or 0,
                "output_tokens": getattr(usage, "candidates_token_count", 0) or 0,
                "total_tokens": getattr(usage, "total_token_count", 0) or 0,
            },
        }

    def _shape(self, raw: dict, output_schema: dict | None, key: str, *,
               cache_status: str, case_id: str, latency_ms: float = 0.0,
               latency_source: str = "none") -> LLMResponse:
        text = (raw.get("text") or "").strip()
        if not text:
            raise MalformedResponse(
                f"case {case_id or '?'}: the model returned an empty response")
        try:
            parsed = json.loads(_strip_code_fence(text))
        except json.JSONDecodeError as exc:
            raise MalformedResponse(
                f"case {case_id or '?'}: response is not valid JSON ({exc}); "
                f"first 200 chars: {text[:200]!r}") from exc
        if output_schema:
            problems = validate_against_schema(parsed, output_schema)
            if problems:
                raise MalformedResponse(
                    f"case {case_id or '?'}: response does not match the schema: "
                    + "; ".join(problems[:6]))
        usage = raw.get("usage") or {}
        return LLMResponse(
            text=text, parsed=parsed,
            usage=Usage(input_tokens=usage.get("input_tokens", 0),
                        output_tokens=usage.get("output_tokens", 0),
                        total_tokens=usage.get("total_tokens", 0)),
            latency_ms=latency_ms, request_id=raw.get("request_id", ""),
            cache_status=cache_status, model=self.config.model,
            model_version=raw.get("model_version", ""),
            latency_source=latency_source)

    def _log(self, case_id: str, key: str, cache_status: str,
             response: LLMResponse | None, latency_ms: float, *,
             error: str = "", attempt: int = 0) -> None:
        log_call({
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "case_id": case_id,
            "model": self.config.model,
            "model_version": response.model_version if response else "",
            "temperature": self.config.temperature,
            "prompt_cache_key": key,          # the key, never the prompt text
            "cache_status": cache_status,
            "request_id": response.request_id if response else "",
            "input_tokens": response.usage.input_tokens if response else 0,
            "output_tokens": response.usage.output_tokens if response else 0,
            "total_tokens": response.usage.total_tokens if response else 0,
            "latency_ms": round(latency_ms, 2),
            "attempt": attempt,
            "success": error == "",
            "error": error,
        })


def _retry_delay_from(exc: Exception) -> float | None:
    """Pull `retryDelay: '53s'` out of a 429 body, if it is there."""
    match = re.search(r"'retryDelay':\s*'(\d+(?:\.\d+)?)s'", str(exc))
    if match:
        return float(match.group(1))
    match = re.search(r"[Pp]lease retry in (\d+(?:\.\d+)?)s", str(exc))
    return float(match.group(1)) if match else None


def _strip_code_fence(text: str) -> str:
    """Models sometimes wrap JSON in ```json fences even when asked not to."""
    if not text.startswith("```"):
        return text
    body = text.split("\n", 1)[1] if "\n" in text else ""
    return body.rsplit("```", 1)[0].strip()


# ---------------------------------------------------------------------------
# Equivalent paid-tier cost. ESTIMATED, never presented as spend.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Pricing:
    """Official paid-tier list prices, USD per 1,000,000 tokens.

    Retrieved 2026-11-28 from https://aistudio.google.com/docs/pricing (the
    ai.google.dev pricing URL now redirects there). Both models are free of
    charge on the free tier, so ACTUAL SPEND IS $0; these rates exist only to
    answer "what would this have cost on the paid tier?".

    Note the scheduled change: Gemini 3.8 Flash list prices double on
    1 January 2027 (input 0.75 -> 1.50, output 3.75 -> 7.50). Figures below are
    the rates in force on the retrieval date.
    """

    model: str
    input_per_million_usd: float
    output_per_million_usd: float
    retrieved: str = "2026-11-28"
    source_url: str = "https://aistudio.google.com/docs/pricing"
    note: str = ""


_FLASH_NOTE = ("rate in force to 2026-12-31; rises to 1.50 / 7.50 on "
               "2027-01-01")

PRICING = {
    "gemini-3.8-flash": Pricing("gemini-3.8-flash", 0.75, 3.75,
                                note=_FLASH_NOTE),
    "gemini-3.6-flash": Pricing("gemini-3.6-flash", 0.75, 3.75,
                                note=_FLASH_NOTE),
    "gemini-3.5-flash-lite": Pricing("gemini-3.5-flash-lite", 0.30, 2.50),
    "gemini-4-hydrogen": Pricing("gemini-4-hydrogen", 1.50, 7.50),
    "gemini-3.1-flash-lite": Pricing("gemini-3.1-flash-lite", 0.25, 1.50),
    "gemini-2.5-flash": Pricing("gemini-2.5-flash", 0.30, 2.50),
    "gemini-2.5-flash-lite": Pricing("gemini-2.5-flash-lite", 0.10, 0.40),
    "gemini-3.5-flash": Pricing("gemini-3.5-flash", 0.75, 3.75, note=_FLASH_NOTE),
}


def estimated_paid_cost_usd(model: str, input_tokens: int, output_tokens: int
                            ) -> float:
    """ESTIMATED equivalent paid-tier cost. Actual spend on the free tier is $0."""
    price = PRICING.get(model)
    if price is None:
        raise KeyError(
            f"no recorded pricing for {model!r}; add it to PRICING with its "
            f"source URL and retrieval date rather than guessing")
    return (input_tokens / 1_000_000 * price.input_per_million_usd
            + output_tokens / 1_000_000 * price.output_per_million_usd)
