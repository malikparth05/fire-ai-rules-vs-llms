"""Recover the measured latency of already-cached LLM calls.

Why this exists
---------------
`llm_client` now records the wall-clock latency of a live call inside its cache
entry, so a replay can report real LLM throughput instead of zero. Entries
written before that change do not carry the field - but the number was never
lost: `common/logs/api_calls.jsonl` has recorded `latency_ms` against a
`request_id` since the first call, and every cached response carries the same
`request_id` returned by the API.

So this is a join, not an estimate. One pass over the log builds
`request_id -> latency_ms`; one pass over the cache fills the gap where the
join succeeds and leaves the entry untouched where it does not.

What it will not do
-------------------
* It never touches `response`, so no checksum can change and no replayed
  answer can differ by a byte.
* It never overwrites a latency that is already recorded.
* It never invents a figure. An entry whose `request_id` is absent from the log
  keeps no `measured` block, and every consumer treats that as "no measurement
  exists" rather than as zero.

Idempotent: running it twice changes nothing the second time.

    python -m common.backfill_cache_latency [--dry-run]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from common.llm_client import CACHE_DIR, LOG_PATH, _checksum


def latency_by_request_id(log_path: Path = LOG_PATH) -> dict[str, float]:
    """Map request id -> latency in ms, from successful live calls only.

    A cache-hit log line carries latency 0.0 by construction, and a failed
    attempt's latency measures the failure, so both are skipped. Where a
    request id appears more than once the first successful reading wins:
    re-reading the same answer cannot have been measured twice.
    """
    out: dict[str, float] = {}
    if not log_path.exists():
        return out
    with log_path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if record.get("cache_status") != "live" or not record.get("success"):
                continue
            rid = record.get("request_id") or ""
            latency = record.get("latency_ms")
            if rid and isinstance(latency, (int, float)) and latency > 0:
                out.setdefault(rid, float(latency))
    return out


def backfill(cache_dir: Path = CACHE_DIR, log_path: Path = LOG_PATH,
             dry_run: bool = False) -> dict:
    latencies = latency_by_request_id(log_path)
    filled = already = unjoinable = 0
    missing: list[str] = []

    for path in sorted(cache_dir.glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        response = record.get("response") or {}
        if (record.get("measured") or {}).get("latency_ms") is not None:
            already += 1
            continue
        rid = response.get("request_id") or ""
        latency = latencies.get(rid)
        if latency is None:
            unjoinable += 1
            missing.append(path.name)
            continue
        record["measured"] = {
            "latency_ms": round(latency, 2),
            "source": "common/logs/api_calls.jsonl, joined on request_id",
        }
        # Belt and braces: the response must be bit-identical afterwards.
        assert _checksum(record["response"]) == record["checksum"], path.name
        if not dry_run:
            path.write_text(
                json.dumps(record, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8")
        filled += 1

    return {
        "cache_entries": filled + already + unjoinable,
        "latency_filled_from_log": filled,
        "latency_already_present": already,
        "no_log_line_to_join": unjoinable,
        "unjoinable_files": missing,
        "log_request_ids_with_latency": len(latencies),
        "dry_run": dry_run,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dry-run", action="store_true",
                    help="report what would change, write nothing")
    a = ap.parse_args(argv)
    summary = backfill(dry_run=a.dry_run)
    print(json.dumps({k: v for k, v in summary.items()
                      if k != "unjoinable_files"}, indent=2))
    if summary["unjoinable_files"]:
        print(f"\n{len(summary['unjoinable_files'])} entry/entries have no "
              f"matching log line and keep no latency measurement:")
        for name in summary["unjoinable_files"]:
            print(f"  {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
