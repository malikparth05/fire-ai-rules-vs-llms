"""Implementation C, step 1: have Gemini compile the statute into config, once.

This runs at build time, not per request. Once the output is reviewed and
approved by a human, Implementation C serves requests with no LLM call at all -
it is the same deterministic engine as Implementation A, reading a config that
came from the model instead of from me.

Every compile writes to `compile_log.jsonl`: when it ran, which group, how long,
what came back, and any error. That log, plus REVIEW.md, is the audit trail the
brief asks for.

Run:  python project_a/llm_compiled/compile_rules.py --live    (needs a key)
      python project_a/llm_compiled/compile_rules.py           (replay only)
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))             # project_a
sys.path.insert(0, str(HERE.parents[1]))         # repo root, for `common`

from common.llm_client import (DEFAULT_MODEL_REASONING, GeminiClient,  # noqa: E402
                               LLMConfig, LLMError, log_call)
import source_pack                                                     # noqa: E402
from llm_compiled.rule_groups import GROUPS, RuleGroup                  # noqa: E402

log = logging.getLogger(__name__)
GENERATED = HERE / "generated"
GROUPS_JSON = GENERATED / "compiled_groups.json"
COMPILE_LOG = HERE / "compile_log.jsonl"

SYSTEM = (
    "You convert Indian income-tax statutory text into machine-readable "
    "parameters.\n"
    "\n"
    "You are given the verbatim text of specific provisions and a JSON schema. "
    "Return ONLY JSON matching that schema.\n"
    "\n"
    "Rules:\n"
    "1. Every figure must come from the supplied text. If the text does not "
    "state a figure you were asked for, return it as null rather than supplying "
    "a number from memory.\n"
    "2. Rates are fractions: write 0.3 for thirty per cent, not 30.\n"
    "3. Slab tables use MARGINAL rates per band. `upto` is the inclusive upper "
    "bound of the band; omit `upto` for the open top band. Where the statute "
    "states cumulative amounts ('Rs. 12,500 plus 20 per cent of the amount by "
    "which the total income exceeds Rs. 5,00,000'), convert to marginal rates "
    "and make sure the stated cumulative figures reproduce exactly.\n"
    "4. The financial year is 2024-25 (assessment year 2025-26). Where a passage "
    "carries amendments effective from a later date, use the text in force for "
    "AY 2025-26 and say which you used in `derivation`.\n"
    "5. Add a `derivation` field: one sentence per figure saying which words in "
    "the supplied text it came from. This is read by a human reviewer."
)


def prompt_for(group: RuleGroup) -> tuple[str, dict[str, str]]:
    passages, hashes = source_pack.passages_for(group.clause_ids)
    return (
        "## Provisions\n\n"
        f"{passages}\n\n"
        "## Required output schema\n\n"
        f"{json.dumps(group.schema, indent=2)}\n\n"
        "## Task\n\n"
        f"Compile the parameters for `{group.name}` from the provisions above. "
        f"Return JSON matching the schema, plus a `derivation` object mapping "
        f"each field to the words it came from."
    ), hashes


def compile_group(group: RuleGroup, client: GeminiClient) -> dict:
    """One group. Returns a record whether it succeeded or not."""
    prompt, hashes = prompt_for(group)
    # `derivation` is additive, so allow it alongside the group's own schema.
    schema = dict(group.schema)
    schema["properties"] = dict(schema.get("properties", {}))
    schema["properties"]["derivation"] = {"type": "object"}

    started = time.perf_counter()
    record: dict = {
        "group": group.name,
        "config_path": group.config_path,
        "clause_ids": list(group.clause_ids),
        "expected_behaviour": group.expected_behaviour,
        "source_hashes": hashes,
        "compiled_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    try:
        response = client.generate_json(
            prompt=prompt, system_instruction=SYSTEM, output_schema=schema,
            source_hashes=hashes, case_id=f"compile:{group.name}")
    except LLMError as exc:
        record.update({
            "status": "failed",
            "error_type": type(exc).__name__,
            "error": str(exc),
            "compile_seconds": round(time.perf_counter() - started, 3),
        })
        log.warning("group %s failed: %s: %s", group.name,
                    type(exc).__name__, exc)
    else:
        record.update({
            "status": "compiled",
            "schema_validation": "passed",   # generate_json raises otherwise
            "generated": response.parsed,
            "model": response.model,
            "model_version": response.model_version,
            "cache_status": response.cache_status,
            "input_tokens": response.usage.input_tokens,
            "output_tokens": response.usage.output_tokens,
            "compile_seconds": round(time.perf_counter() - started, 3),
        })
    log_call({"event": "compile_group", **{k: v for k, v in record.items()
                                           if k != "generated"}},
             path=COMPILE_LOG)
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true",
                        help="make real Gemini calls and update the cache")
    parser.add_argument("--group", action="append",
                        help="compile only these groups (repeatable)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    groups = GROUPS
    if args.group:
        wanted = set(args.group)
        groups = tuple(g for g in GROUPS if g.name in wanted)
        if not groups:
            parser.error(f"no such group; known: {[g.name for g in GROUPS]}")

    client = GeminiClient(LLMConfig(model=DEFAULT_MODEL_REASONING),
                          live=args.live)
    GENERATED.mkdir(parents=True, exist_ok=True)

    existing: dict[str, dict] = {}
    if GROUPS_JSON.exists():
        existing = {r["group"]: r
                    for r in json.loads(GROUPS_JSON.read_text())["groups"]}

    started = time.perf_counter()
    for group in groups:
        record = compile_group(group, client)
        existing[group.name] = record
        log.info("%-26s %s%s", group.name, record["status"],
                 "" if record["status"] == "compiled"
                 else f" ({record['error_type']})")

    ordered = [existing[g.name] for g in GROUPS if g.name in existing]
    GROUPS_JSON.write_text(json.dumps({
        "compiled_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "mode": "live" if args.live else "replay",
        "model": client.config.model,
        "temperature": client.config.temperature,
        "total_compile_seconds": round(time.perf_counter() - started, 3),
        "groups_total": len(GROUPS),
        "groups_compiled": sum(1 for r in ordered if r["status"] == "compiled"),
        "groups_failed": sum(1 for r in ordered if r["status"] == "failed"),
        "groups": ordered,
    }, indent=2) + "\n", encoding="utf-8")

    failed = [r["group"] for r in ordered if r["status"] == "failed"]
    log.info("wrote %s", GROUPS_JSON.relative_to(HERE.parents[1]))
    if failed:
        log.error("FAILED groups: %s", ", ".join(failed))
        log.error("Implementation C cannot be assembled until every group "
                  "compiles. No partial config is written.")
        return 1
    log.info("next: python project_a/llm_compiled/review.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
