# RESULTS_A.md — Income-tax engine: rules, LLM, or both?

Every number here was produced by code in this repository and can be
regenerated with `python run_all.py`. Nothing is estimated unless the row says
ESTIMATED, and nothing is claimed as verified unless a human verified it.

**Label key** — Implemented / Tested / Benchmarked / Verified by me (manually) /
Estimated / Not completed.

---

## 0. The constraint that shaped every experiment

The Gemini free tier allows **5 requests per minute and 20 requests per day,
per model, per project**. Neither figure is published any more — both were read
out of the API's own 429 bodies (`quotaId
GenerateRequestsPerMinutePerProjectPerModel-FreeTier`, `quotaValue: 5`;
`GenerateRequestsPerDayPerProjectPerModel-FreeTier`, `quotaValue: 20`).

Model families share a pool: a call to `gemini-3.5-flash` was refused with
`limit: 20, model: gemini-3.6-flash`. flash-lite, gemini-4 and 3.1-flash-lite
are separate pools.

Consequences, stated here rather than buried:

- **Implementation A is measured on every case** (207 for FY 2024-25, 210 for
  FY 2025-26). It makes no API calls, so there is no sampling.
- **Implementation B is measured on a hand-picked sample of 20 cases**, listed
  in `benchmark_results.json` under `llm_sample_case_ids` with a reason for
  each. They are the sharpest cases in the suite — thresholds exactly on the
  boundary, the rebate cliff, marginal relief, the new-regime surcharge cap.
  A sampled figure is never reported as a full-suite figure.
- **Different experiments ran on different models**, because a single pool
  could not carry them. Each table says which. B's FY 2024-25 and FY 2025-26
  runs used different models, so the year-on-year comparison for B answers
  "did the update work", not "did accuracy change by X".

---

## 1. The three implementations compared

FY 2024-25, identical inputs to all three. **Benchmarked** unless marked.

| | A — hand-coded rules | B — LLM at query time | C — LLM-compiled rules |
|---|---|---|---|
| Cases attempted | 207 (all) | 20 (sample) | 207 (all) |
| Cases answered | **207** (100%) | **12** (60%) | 207 (100%) |
| Rupee-exact, of those answered | **100%** | **100%** | **97.58%** |
| Determinism, 10 runs | **100%** | see §3 | 100% (same engine) |
| Latency, mean | **0.046 ms** | 23,438 ms | 0.046 ms |
| Latency, P95 | 0.061 ms | 39,687 ms | 0.061 ms |
| Actual spend | **$0** | $0 (free tier) | $0 at request time |
| Equivalent paid cost / 1,000 requests | **$0** | **$26.09** (ESTIMATED) | $0 (ESTIMATED; one-off compile only) |
| LLM calls per request | **0** | 1 | **0** |
| Clause ids that exist | 100% | 100% | 100% |
| Clause ids that *support* the line | **100%** | 94.59% | 100% |
| Survives an API outage | **yes** | **no** | **yes** |

Models: B on `gemini-4-hydrogen`; C compiled by `gemini-3.6-flash`. A touches no
model. The latency ratio between A and B is roughly 500,000 to 1.

### What the accuracy column does and does not say

B got **every case it answered right to the rupee** — on the hardest twenty in
the suite: slab boundaries exactly on the threshold, the s.87A cliff, surcharge
marginal relief, the new-regime 25% cap. The case against putting an LLM on
this path is not that it cannot do the arithmetic.

The case against it is the rest of the row: 40% of requests never got an
answer, 23 seconds when they did, $26 per thousand against nothing, and 5.4% of
its citations do not support the line they are attached to.

A's 100% is agreement with `oracle.py`, a separate transcription of the statute
that reads none of the engine's config and was written first. That is two
independent readings agreeing — **not** proof that either is right. The
official-calculator check (§5) is what would break that circularity, and it is
**Not completed**.

### Where B's 8 failures went

| Cause | Count |
|---|---|
| Quota exhausted (20 requests per model per day) | 7 |
| `MalformedResponse` — JSON truncated mid-string past the output token limit | 1 |

The truncation is a real structured-output risk: the breakdown grew long enough
to run past `max_output_tokens`. It failed loudly rather than returning half a
tax figure.

### The auditability gap, read rather than summarised

Ten of B's 185 breakdown lines cite a clause that does not support them. One
`label` field contains an entire paragraph of reasoning about residency and
home-loan fields — the model using the breakdown as a scratchpad. A generated
breakdown cannot do that, which is a concrete reason an LLM's audit trail is
harder to trust than a rules engine's even when the arithmetic is identical.

---

## 2. Implementation C: what an LLM got right and wrong compiling the statute

12 rule groups, compiled once by `gemini-3.6-flash` in 8.5 s, then run with no
LLM involvement at all. Full detail in `project_a/llm_compiled/REVIEW.md`.
**Status: awaiting human approval** — `approval.json` says `approved: false`,
and nothing in this repository may change that.

**Got right**, including the parts I expected to fail:

- All three old-regime tables converted from the Schedule's cumulative wording
  ("Rs. 12,500 plus 20 per cent of the amount by which...") into marginal rates.
- The new-regime table, and the 25% surcharge cap that gives the new regime
  three marginal-relief thresholds against the old regime's four.
- The FY 2024-25 rebate figures of Rs 7,00,000 / Rs 25,000 — **not** the
  Rs 12,00,000 / Rs 60,000 printed in the consolidated Act, which are the
  post-2026 substituted values. It read the effective date correctly.

**Got wrong**:

| Error | Effect |
|---|---|
| `senior_citizen_age: 18` (s.80D says sixty) | 4 silently wrong cases |
| `metro_cities` limited to Rule 2A's four named cities | 1 failing case |

The second is arguably **my** error, not the model's. Rule 2A names Bombay,
Calcutta, Delhi and Madras. I added Mumbai, Kolkata and Chennai as aliases; the
model did not. On a case using "Chennai" we disagree and the model is the more
faithful reading. Flagged in REVIEW.md for a human rather than decided.

### The finding that justifies the whole C track

Diffing C against A **found a bug in A**. The config declared
`senior_citizen_age: 60`, but `TaxInput` owned the threshold as a hardcoded
constant and the engine never read the config key. The compiled config set it
to **18 and not one test failed**, because nothing looked at it. Both age
thresholds now come from config, and the moment they did, four more cases went
wrong — correctly.

The argument for LLM-compiled rules is therefore not accuracy. It is that a
second independent reading of the same statute catches what a single author
misses.

---

## 4. Task 5 — the law changes

FY 2025-26 brings new-regime slabs of 4/8/12/16/20/24 lakh with a 25% band that
did not exist before, and s.87A moving from Rs 7,00,000 / Rs 25,000 to
Rs 12,00,000 / Rs 60,000. The old regime, surcharge, cess, every deduction cap
and both rounding rules are unchanged — **verified against Finance Act 2025
First Schedule Part III, not assumed from the absence of news about them**.

Protocol followed: FY 2025-26 test cases were written from the statute **before**
any implementation was touched. `git tag fy2024-25` marks the baseline.

### Update cost per implementation — MEASURED

| | A — rules | B — LLM at query time | C — LLM-compiled |
|---|---|---|---|
| Lines of calculation code changed | **0** | 0 | 0 |
| Lines of plumbing changed | 0 | ~40 (year-aware prompt pack) | ~45 (year-aware rule groups) |
| New files | 1 config | 0 | 1 compiled config |
| Agent wall clock to make the change | **17 s** | 130 s | 125 s |
| LLM calls to re-derive the rules | **0** | n/a (reads law per request) | **2** |
| Re-measurement calls needed | **0** | 20 | 0 |
| FY 2025-26 accuracy | **210/210** | see below | 205/210 (97.62%) |
| FY 2024-25 regression | clean | clean | clean |

These are **agent** times, not human engineering effort. A human would take
longer on all three; the ratio between them is the informative part.

C needed only **2 of 12 groups recompiled** — the new-regime slab table and
s.87A. The other ten were reused unchanged and marked as such, because the
Finance Act did not touch those provisions. Both recompiled groups came back
exactly right, including the rebate figures in the correct direction for each
year.

But reusing unchanged groups **also reuses their bugs**: C's five FY 2025-26
failures are the same five as FY 2024-25. A Budget update does not re-examine
rules the Finance Act did not move, which is precisely how a wrong rule
survives for years.

### What happens when nobody updates — the silent-failure experiment

`project_a/law_change_report.py` runs FY 2025-26 facts through the un-updated
FY 2024-25 engine.

| | |
|---|---|
| Cases | 210 |
| Errors raised | **0** |
| **Silently wrong** | **165 (78.57%)** |
| Coincidentally still correct | 45 |
| Mean absolute error | **Rs 73,217** |
| Worst case | Rs +143,000 overcharged (ST-015, the 2 crore surcharge threshold) |

Nothing errored. The engine ran, the breakdown looked complete, **every line
cited a real clause**, and 165 taxpayers got the wrong number. A salaried
person on Rs 10,00,000 would be told they owe Rs 49,400 when they owe nothing.

The contrast that matters: asking for an **unconfigured** year is refused 20
times out of 20. The dangerous case is not the unknown year, it is the
known-but-stale one — which is why the financial year is a required input with
no default, and why `run_all.py` fails loudly rather than defaulting.

---

## 5. Official calculator check — NOT COMPLETED

The assignment asks for at least 30 cases checked against the Income Tax
Department's own calculator. **This has not been done.** No automated process
in this repository visits the calculator and nothing here claims it has.

`project_a/calculator_check/` holds the worksheet: 30 cases spanning both
regimes, all three age bands, every slab threshold family, the rebate, each
deduction cap, HRA, the home-loan cap, surcharge and marginal relief — with the
inputs to type and the figures this repo expects. `results.csv` has headers
only. A test asserts it is still empty, so the status cannot drift.

This matters more than a missing tick-box. Implementation A's 100% is agreement
between two readings of the statute **by the same author**. The calculator
check is the only thing in this plan that would make it independent evidence.

Two divergences to expect when it is done, both already documented:

1. **Commission in the HRA base.** This repo excludes it, following Fourth
   Schedule Part A rule 2(h). Published calculators usually include it on the
   authority of case law. No case in the worksheet uses commission, so it
   should not bite — see `ASSUMPTIONS.md` 11.2.
2. **Rounding points.** s.288A on total income and s.288B on the final figure,
   nothing in between. If the calculator rounds elsewhere, the `+0` / `+10`
   threshold rows are where it will show.

---

## 6. Honest limitations

1. **Implementation B is sampled, not exhaustive.** 20 of 207 cases, chosen for
   difficulty rather than at random. Its accuracy figure carries a far wider
   error bar than A's, and a 60% answer rate means even that is over 12 cases.
2. **A's accuracy is self-consistent, not independently verified.** See §5.
3. **Different experiments used different models**, forced by the 20-per-day
   quota. Each table says which. B's two yearly runs are not a controlled
   comparison.
4. **FY 2025-26 rates come from Finance Act 2025 Part III**, not from the
   Finance Act 2026, which charges tax for AY 2026-27 and was not available.
   Part III and the following year's Part I have historically agreed; that is a
   pattern, not a guarantee. Recorded in the config header.
5. **A retrospective amendment I could not read.** The consolidated Act
   footnotes s.87A's first proviso clause (b) as amended by Act No. 4 of 2026
   "w.r.e.f. 1-4-2025" — retrospective into the year this engine computes. That
   Act is not among the permitted sources. `ASSUMPTIONS.md` 11.3.
6. **The clause-support metric is a proxy.** "Does this clause support this
   line" is a judgement; `auditability.py` implements an inspectable
   approximation and lists every failure. It is not a measurement of the thing
   it is named after.
7. **The parser prompt fix is unverified.** The NL-029 failure mode was fixed
   after measurement; the 8.33% wrong-guess rate is the measured number and the
   fix has not been re-measured.
8. **Update times are agent wall clock**, not human engineering effort.
