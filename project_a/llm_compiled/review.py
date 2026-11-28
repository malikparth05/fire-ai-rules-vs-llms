"""Implementation C, step 3: the human review gate.

Writes REVIEW.md - one section per rule group with the clause, the generated
rule, what correct output looks like, the validation result, a value-by-value
diff against Implementation A's hand-written config, and suggested corrections -
and `approval.json`, which starts with `approved: false`.

Nothing in this repository sets `approved` to true. Implementation C refuses to
compute until a human edits that file, and a test asserts the file still says
false. "LLM-compiled rules, reviewed by a human" has to mean a human.
"""
from __future__ import annotations

import json
import logging
import sys
import time
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parents[1]))

from llm_compiled import assemble as assembler                     # noqa: E402
from llm_compiled.rule_groups import groups_for                    # noqa: E402

log = logging.getLogger(__name__)
FY = sys.argv[1] if len(sys.argv) > 1 else "2024-25"
_SFX = "" if FY == "2024-25" else f"_{FY.replace('-', '_')}"
HAND_CONFIG = HERE.parent / "config" / f"fy_{FY.replace('-', '_')}.yaml"
GROUPS_JSON = HERE / "generated" / f"compiled_groups{_SFX}.json"
REVIEW_MD = HERE / f"REVIEW{_SFX}.md"
APPROVAL = HERE / f"approval{_SFX}.json"
REVIEW_LOG = HERE / "review_log.jsonl"

# Where each group's values live in the assembled config, so the diff can be
# restricted to what that group was responsible for.
GROUP_PATHS: dict[str, tuple[str, ...]] = {
    "rounding": ("rounding",),
    "old_regime_slabs": ("regimes", "old", "slabs"),
    "new_regime_slabs": ("regimes", "new", "slabs"),
    "standard_deduction": ("deductions", "standard_deduction_old"),
    "hra": ("hra",),
    "chapter_via_caps": ("deductions", "section_80c"),
    "section_80d": ("deductions", "section_80d"),
    "home_loan": ("deductions", "home_loan_interest_self_occupied"),
    "rebate_87a": ("regimes", "old", "rebate_87a"),
    "surcharge": ("regimes", "old", "surcharge"),
    "cess": ("cess",),
    "new_regime_disallowances": ("regimes", "new", "allows"),
}
# Groups whose values span both regimes need a second path.
EXTRA_PATHS: dict[str, tuple[tuple[str, ...], ...]] = {
    "standard_deduction": (("deductions", "standard_deduction_new"),),
    "chapter_via_caps": (("deductions", "section_80cce_aggregate"),
                         ("deductions", "section_80ccd_1b")),
    "rebate_87a": (("regimes", "new", "rebate_87a"),),
    "surcharge": (("regimes", "new", "surcharge"),),
    "home_loan": (("deductions", "house_property_loss_set_off_cap"),),
}
IGNORE_KEYS = {"clause", "covers", "label", "slabs_clause",
               "disallowance_clause", "loss_set_off_disallowance_clause",
               "salary_definition_clause", "senior_substitution_clause",
               "aggregate_proviso_clause", "marginal_relief_clause",
               "base", "name", "mode", "ref", "outside_80cce"}


def _dig(tree: dict, path: tuple[str, ...]) -> Any:
    node: Any = tree
    for part in path:
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def _flatten(node: Any, prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    if isinstance(node, dict):
        for key, value in node.items():
            if key in IGNORE_KEYS:
                continue
            out |= _flatten(value, f"{prefix}.{key}" if prefix else key)
    elif isinstance(node, list):
        for i, value in enumerate(node):
            out |= _flatten(value, f"{prefix}[{i}]")
    else:
        out[prefix] = node
    return out


def diff_group(group_name: str, compiled: dict, hand: dict) -> list[tuple[str, Any, Any]]:
    """Value-by-value differences for the paths this group owns."""
    paths = (GROUP_PATHS.get(group_name, ()),) + EXTRA_PATHS.get(group_name, ())
    rows: list[tuple[str, Any, Any]] = []
    for path in paths:
        if not path:
            continue
        label = ".".join(path)
        left = _flatten(_dig(compiled, path), label)
        right = _flatten(_dig(hand, path), label)
        for key in sorted(set(left) | set(right)):
            a, b = left.get(key, "<absent>"), right.get(key, "<absent>")
            if a != b:
                rows.append((key, a, b))
    return rows


def _run_test_suite(cfg) -> dict:
    """Run the full case suite against the compiled config.

    A structurally valid config can still be wrong, and a wrong figure with no
    error is the failure mode that matters. This is where it shows.
    """
    if cfg is None:
        return {"summary": "not run - the config did not load",
                "detail": ""}
    import csv as _csv
    from rules_engine import engine as _engine
    from schema import TaxInput as _TaxInput

    data = HERE.parents[0] / "tests" / "data" / f"cases{_SFX}.csv"
    int_fields = {
        "age", "gross_salary", "basic_salary", "da_forming_part",
        "hra_received", "rent_paid", "deduction_80c", "deduction_80ccd_1b",
        "premium_80d_self", "premium_80d_parents", "medical_80d_self",
        "medical_80d_parents", "preventive_80d", "home_loan_interest"}
    bool_fields = {"parents_are_senior", "home_loan_qualifying"}

    passed, failures = 0, []
    with data.open(encoding="utf-8") as fh:
        rows = [r for r in _csv.DictReader(fh)
                if r["category"] != "invalid_input"]
    for row in rows:
        kw: dict = {"case_id": row["case_id"], "fy": row["fy"]}
        for key, raw in row.items():
            if key in int_fields:
                kw[key] = int(raw) if raw not in ("", None) else (
                    None if key in ("gross_salary", "age") else 0)
            elif key in bool_fields:
                kw[key] = raw == "True"
            elif key == "city":
                kw[key] = raw
        out = _engine.compute(_TaxInput(**kw), cfg)
        if not out.has_tax_figure:
            failures.append((row["case_id"], row["note"], "refused", ""))
            continue
        want_old, want_new = int(row["expected_tax_old"]), int(row["expected_tax_new"])
        if out.old.tax_payable == want_old and out.new.tax_payable == want_new:
            passed += 1
        else:
            failures.append((row["case_id"], row["note"],
                             f"old {out.old.tax_payable:,} (expected {want_old:,})",
                             f"new {out.new.tax_payable:,} (expected {want_new:,})"))

    pct = round(100 * passed / len(rows), 2) if rows else 0.0
    summary = f"{passed}/{len(rows)} rupee-exact ({pct}%)"
    if not failures:
        detail = ("Every case matched. Note what that does and does not show: "
                  "the expected values come from `oracle.py`, so this is the "
                  "compiled config agreeing with a transcription of the same "
                  "statute - not proof that either is right.")
    else:
        rows_md = "\n".join(
            f"| `{cid}` | {note} | {a} | {b} |" for cid, note, a, b in failures[:25])
        detail = (
            f"**{len(failures)} case(s) produce the wrong figure with no error "
            f"raised.** This is the silent-failure mode: the config is "
            f"structurally valid, the engine runs, and the answer is wrong.\n\n"
            f"| case | what it tests | old regime | new regime |\n|---|---|---|---|\n"
            f"{rows_md}\n"
            + ("\n_(first 25 shown)_\n" if len(failures) > 25 else ""))
    return {"summary": summary, "detail": detail, "failures": len(failures),
            "passed": passed, "total": len(rows)}


def _blocked_review(reason: str) -> int:
    """No compile has run. Say so plainly instead of writing an empty review."""
    REVIEW_MD.write_text(f"""# Implementation C - LLM-compiled rules: REVIEW

**Status: Not completed.**

{reason}

## What this document will contain once a compile has run

One section per rule group in `rule_groups.GROUPS` ({len(groups_for(FY))} groups), each with:

- the statutory clause ids the group was given, and nothing else;
- the rule Gemini generated, verbatim, with its own `derivation` note;
- the expected behaviour, written independently in `rule_groups.py` before any
  compile ran;
- the validation result - JSON-schema check, then the same structural config
  validation that Implementation A's config must pass;
- a value-by-value diff against Implementation A's hand-written config;
- suggested corrections for each difference.

## How to produce it

```
python project_a/llm_compiled/compile_rules.py --live   # needs GEMINI_API_KEY
python project_a/llm_compiled/assemble.py
python project_a/llm_compiled/review.py
```

## Then, and only then

A human reads every section and edits `approval.json`. Nothing in this
repository sets `approved` to true, and `project_a/tests/test_llm_compiled.py`
asserts that it is still false. Until it is approved, Implementation C returns
`config_error` and no tax figure.
""", encoding="utf-8")
    log.error("no compiled groups: %s", reason)
    log.info("wrote %s (status: Not completed)", REVIEW_MD)
    return 1


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    if not GROUPS_JSON.exists():
        return _blocked_review(
            "No compile has been run, so there is nothing to review. "
            "`project_a/llm_compiled/generated/compiled_groups.json` does not "
            "exist.")
    payload = json.loads(GROUPS_JSON.read_text(encoding="utf-8"))
    failed = [g for g in payload["groups"] if g["status"] != "compiled"]
    if failed:
        return _blocked_review(
            f"{len(failed)} of {payload['groups_total']} rule groups have not "
            f"compiled: {', '.join(g['group'] for g in failed)}. "
            f"The first error was `{failed[0].get('error_type')}: "
            f"{failed[0].get('error', '')[:200]}`. A partial compile is never "
            f"assembled, so no review can be produced.")

    try:
        compiled = assembler.assemble(FY)
    except assembler.AssemblyError as exc:
        return _blocked_review(f"Assembly failed: {exc}")

    hand = yaml.safe_load(HAND_CONFIG.read_text(encoding="utf-8"))
    # Resolve the hand config's refs so the two sides compare like with like.
    from rules_engine.config import _resolve_refs
    hand = _resolve_refs(hand, hand)

    # Does the compiled config even load under the engine's own validation?
    structural = "passed"
    compiled_cfg = None
    try:
        from rules_engine.config import load_config_from_path
        compiled_cfg = load_config_from_path(assembler.out_yaml(FY), FY)
    except Exception as exc:                                   # noqa: BLE001
        structural = f"FAILED: {exc}"

    suite = _run_test_suite(compiled_cfg)

    by_name = {g["group"]: g for g in payload["groups"]}
    sections, total_diffs = [], 0
    for group in groups_for(FY):
        record = by_name[group.name]
        rows = diff_group(group.name, compiled, hand)
        total_diffs += len(rows)
        if rows:
            table = ("| field | LLM-compiled | Implementation A | \n"
                     "|---|---|---|\n" + "\n".join(
                         f"| `{k}` | `{a}` | `{b}` |" for k, a, b in rows))
            verdict = (f"**{len(rows)} difference(s).** Each one is either a "
                       f"compile error or a bug in Implementation A. Decide "
                       f"which by re-reading the clause text, not by preferring "
                       f"either side.")
        else:
            table = "_No differences._"
            verdict = ("Matches Implementation A value for value. That is "
                       "agreement between two readings, not proof either is "
                       "right - the clause text is still the authority.")
        sections.append(f"""### {group.name}

| | |
|---|---|
| Clauses supplied | {', '.join(f'`{c}`' for c in group.clause_ids)} |
| Config path | `{group.config_path}` |
| Model | `{record.get('model', '?')}` version `{record.get('model_version') or 'not reported'}` |
| Cache status | {record.get('cache_status', '?')} |
| Compile time | {record.get('compile_seconds', '?')} s |
| Tokens in / out | {record.get('input_tokens', '?')} / {record.get('output_tokens', '?')} |
| JSON-schema validation | {record.get('schema_validation', '?')} |

**Expected behaviour** (written in `rule_groups.py` before any compile ran)

> {group.expected_behaviour}

**Generated**

```json
{json.dumps(record.get('generated', {}), indent=2)}
```

**Diff against Implementation A**

{table}

**Reviewer verdict:** _(to be filled in by a human)_

{verdict}

**Suggested correction:** _(to be filled in by a human)_
""")

    REVIEW_MD.write_text(f"""# Implementation C - LLM-compiled rules: REVIEW

Generated by `project_a/llm_compiled/review.py` on {time.strftime('%Y-%m-%d %H:%M:%S%z')}.

**Status: awaiting human review.** `approval.json` says
`approved: false`, so Implementation C currently returns `config_error` and no
tax figure.

## Summary

| | |
|---|---|
| Rule groups | {payload['groups_total']} |
| Compiled | {payload['groups_compiled']} |
| Failed | {payload['groups_failed']} |
| Mode | {payload['mode']} |
| Model | `{payload['model']}`, temperature {payload['temperature']} |
| Total compile time | {payload['total_compile_seconds']} s |
| Structural validation of the assembled config | {structural} |
| Test suite against the compiled config | {suite['summary']} |
| Total value differences vs Implementation A | {total_diffs} |

{suite['detail']}

## What the model produced, and what it did not

Compiled by Gemini: every slab, rate, cap, threshold, fraction and boolean in the
{payload['groups_total']} groups below.

Supplied by `assemble.py`, **not** compiled: the file's shape, the `meta` block,
and the `clause_registry` - which is provenance (clause id to extract file), not
a rule. Treat any claim that "the LLM generated the config" as covering the
first list only.

## How to review

For each group: read the clause text in `project_a/sources/extracts/`, check the
generated figures against those words, and compare with the expected behaviour
that was written down before the compile. Where the diff shows a difference,
decide from the statute which side is wrong - do not default to Implementation A
being right.

Then edit `approval.json`: set `approved: true` only when every group is
`accepted`, record your name and the date, and list the corrections you made.

## Groups

{chr(10).join(sections)}
""", encoding="utf-8")

    if not APPROVAL.exists():
        APPROVAL.write_text(json.dumps({
            "approved": False,
            "approved_by": "",
            "approved_on": "",
            "note": "Set approved to true only after reading every section of "
                    "REVIEW.md. Nothing in this repository may set it. "
                    "Implementation C returns config_error while this is false.",
            "groups": {g.name: {"verdict": "unreviewed",
                                "corrections": []} for g in groups_for(FY)},
        }, indent=2) + "\n", encoding="utf-8")
        log.info("wrote %s (approved: false)", APPROVAL.name)

    with REVIEW_LOG.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({
            "event": "review_generated",
            "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "groups_compiled": payload["groups_compiled"],
            "groups_failed": payload["groups_failed"],
            "total_diffs": total_diffs,
            "structural_validation": structural,
            "found_by": "automated diff in review.py",
            "approved_by": "nobody yet",
        }) + "\n")

    log.info("wrote %s: %d groups, %d value differences",
             REVIEW_MD.name, payload["groups_total"], total_diffs)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
