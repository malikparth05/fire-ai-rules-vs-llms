# Implementation C - LLM-compiled rules: REVIEW

**Status: Not completed.**

12 of 12 rule groups have not compiled: rounding, old_regime_slabs, new_regime_slabs, standard_deduction, hra, chapter_via_caps, section_80d, home_loan, rebate_87a, surcharge, cess, new_regime_disallowances. The first error was `CacheMiss: no cached response for case compile:rounding (key 2fc7817c3707...). Run with --live and a GEMINI_API_KEY to create it; replay mode never calls the API.`. A partial compile is never assembled, so no review can be produced.

## What this document will contain once a compile has run

One section per rule group in `rule_groups.GROUPS` (12 groups), each with:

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
