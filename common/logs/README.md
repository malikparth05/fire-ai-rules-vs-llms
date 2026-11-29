# common/logs/

`llm_client.py` appends one line per API call attempt here. The log is the
instrument behind two findings in `AI_USAGE.md` — #11, where a quota count
found calls nobody had asked for, and #15, where the latency of every cached
LLM cell was recovered from it by joining on `request_id`.

## What is committed, and what is not

`api_calls.jsonl` is gitignored: it grows on every run and is 1.7 MB of mostly
cache hits. `sample_api_calls.jsonl` is committed instead, and the selection
rule is **every entry that reached the network** — `cache_status` of `live`,
`retry` or `error`. That is 224 of 3,752 entries, 112 KB.

Nothing is redacted, because there is nothing to redact: the log records
metadata only. The prompt appears as `prompt_cache_key`, a SHA-256 hash, never
as text, and no API key is written to it.

Dropping the 3,528 `hit` and `miss_replay_only` entries loses no evidence — a
cache hit makes no request, spends no quota and has no latency of its own. What
the sample preserves in full:

- **the per-model, per-day live-call tally** that #11 rests on
- **all 192 `request_id` + `latency_ms` pairs** that #15's backfill joined on
- **all 25 retries and 7 errors**, including the exhausted-daily-quota
  `retryDelay` of 51,765 seconds behind #9

## Counting it yourself

```bash
python - <<'PY'
import json, collections
rows = [json.loads(l) for l in open("common/logs/sample_api_calls.jsonl")]
live = collections.Counter((r["timestamp"][:10], r["model"])
                           for r in rows if r["cache_status"] == "live")
for (day, model), n in sorted(live.items()):
    print(f"{day}  {model:26} {n:>3}")
PY
```

**Read that output against #11 with its date in mind.** #11 was found on
2026-11-28 by a tally that stood at 14 live calls on `gemini-3.1-flash-lite`
against one deliberate call. Runs after the fix — the benchmarks, the law-change
report and the verification re-run — kept appending, so the committed sample
shows 48 for that model on that day. The 14 was a reading taken at a moment,
not a total this file still reports, and the arithmetic that mattered was the
gap between a deliberate call count and a logged one.
