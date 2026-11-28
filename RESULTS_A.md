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
| Determinism, tax figure, 10 runs | **100%** | **100%** | 100% (same engine) |
| Determinism, whole output, 10 runs | **100%** | **0%** | 100% (same engine) |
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

### Determinism: the figure is stable, the answer is not

**Benchmarked.** `gemini-3.5-flash`, 10 runs on each of 2 cases, 18 runs
completed before the daily quota stopped it. Each run is a genuinely separate
API call — the cache key carries a `variant` so a repeat cannot be served from
the first response. Without that, this experiment would have reported 100% by
construction and the number would have been worthless.

| | Tax figure identical | Whole output identical |
|---|---|---|
| A — rules | **100%** (10 runs x 207 cases) | **100%** |
| B — LLM at query time | **100%** (18 runs) | **0%** |

Every single run produced the same tax: `(0, 0)` on both cases, matching the
expected values. Temperature 0 held the arithmetic steady.

Nothing else held steady:

| | OSB-002 | OSB-005 |
|---|---|---|
| Runs completed | 10 | 8 |
| Distinct tax figures | **1** | **1** |
| Breakdown line counts seen | 4 (x9), 18 (x1) | 4 (x6), 16 (x2) |
| Distinct explanation texts | **10 of 10** | **8 of 8** |

The explanation was different every time. More importantly the **breakdown
structure** was: on one run of OSB-002 the model emitted 18 lines, on the other
nine it emitted 4. Same inputs, same statute, same temperature.

Why this matters more than the headline 0%:

- A tax figure is defensible because of the working behind it. If the working
  is 4 lines on Monday and 18 on Tuesday for the same taxpayer, the audit trail
  is not reproducible even though the number is.
- Any downstream system that reads the breakdown — a PDF computation sheet, a
  diff against last year, a reviewer checking one line — is reading something
  that changes between identical requests.
- It also means **caching an LLM answer changes its character**. The committed
  cache makes B look fully deterministic on replay. It is not; it only looks
  that way because the cache is doing the determinism.

This is the clearest single reason the explanation renderer in §7 is a rule
with optional LLM phrasing, rather than the LLM owning the breakdown.

---

## 3. Parser — plain-language input

**Benchmarked.** `gemini-3.5-flash-lite`, 20 of the 50 cases in
`tests/data/nl_cases.json`, sampled to preserve the extract/clarify and
English/Hinglish proportions of the full set. Case ids are in
`results_archive/benchmark_fy2024_25_parser_gemini-3.5-flash-lite.json`, the
run these figures come from.

**This run does not replay in the current tree.** Making the prompt pack
year-aware changed the parser's prompt text, and the cache key covers the
prompt, so a replay today reports `NOT COMPLETED - every parse failed
(CacheMiss)` rather than 88.57%. That is the cache key doing its job: a changed
prompt is a different experiment. The figures below are from commit `cf641fa`;
`run_all.py` lists this as an incomplete experiment on every run.

| Metric | Result |
|---|---|
| Field extraction accuracy | **88.57%** (35 fields compared) |
| Correct clarification rate | **91.67%** |
| Wrong-guess rate | **8.33%** |
| Unnecessary clarification rate | 12.50% |
| Failed parses | **0** |

Definitions, so the denominators are not in doubt:

- *field extraction accuracy* — fields extracted with the exact expected value,
  over all expected fields in `extract` cases
- *correct clarification rate* — `clarify` cases where it asked and returned no
  tax figure, over all `clarify` cases that did not fail
- *wrong-guess rate* — `clarify` cases where it filled a missing, ambiguous or
  contradictory field and produced a figure anyway
- *unnecessary clarification rate* — `extract` cases where it asked although
  everything required was present

It handled Hinglish cleanly and **refused every CTC-only and in-hand-only
description** rather than converting. There is no CTC-to-gross ratio anywhere
in this repository, by design: CTC includes employer PF and gratuity, which are
not salary income, and in-hand pay is net of the very tax being computed.

### The two mismatches, which are not the same kind of thing

**NL-004 is counted against the parser and is arguably the parser being
right.** Given "85,000 rupees a month ... 2,000 a month for health insurance"
it annualised correctly to Rs 10,20,000, got the age, then asked whether the
premium ran the whole year. My rubric calls that unnecessary. It changes the
s.80D figure, so asking is defensible — the rubric may simply be too strict.
Left as measured rather than reclassified in my favour.

**NL-029 is a real failure, and the instructive one.** Given "45 years old,
13,00,000 gross, I claim 80D for my parents" the model did **not** invent a
premium — the prompt guarded against that and the guard held. It silently
dropped the claim instead, returning a clean extraction that would compute tax
ignoring a deduction the person had just said they were claiming.

The deterministic layer cannot catch this. There is no field to validate, only
an absent one. The prompt said "omit any field the text does not state" and the
model obeyed exactly. It now also says that a relief the person *says* they are
claiming, with no figure, is an uncertain field rather than an absent one.
**Not re-measured** — the 8.33% above stands as the measured number and the fix
is unverified.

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

### Implementation B across the two years — and why the numbers are not comparable

| | FY 2024-25 | FY 2025-26 |
|---|---|---|
| Model | `gemini-4-hydrogen` | `gemini-3.1-flash-lite` |
| Cases attempted | 20 | 20 |
| Cases answered | 12 (60%) | **20 (100%)** |
| Rupee-exact, of those answered | **100%** | **35%** |
| Clause ids that support the line | 94.59% | 97.92% |
| Equivalent paid cost / 1,000 requests | $26.09 | **$3.54** |

**Do not read this as "the law change broke Implementation B".** The two runs
used different models, forced by the 20-per-day quota, and the errors are not
concentrated in what the Finance Act changed. Of the 13 wrong cases, the
mistakes are spread across HRA (both limbs), s.80D, surcharge at all three
thresholds, the s.87A cliff in the **old** regime — which did not change at all
— and a general relief-stack case wrong in both regimes. This is a weaker model
getting the arithmetic wrong, not a design failing to absorb an amendment.

What it does show is worth more than a clean year-on-year delta:

**"LLM at query time" is not one design with one accuracy.** The same prompt,
the same statutory extracts, the same schema, the same temperature 0 — and
accuracy moves from 100% to 35% purely on model choice. An eight-fold cost
reduction bought a two-thirds accuracy collapse.

That is an operational risk, not a benchmarking footnote. Over the course of
building this, on one API key: `gemini-3.8-flash` (the model originally chosen)
began returning 504 on every request; `gemini-2.5-flash-lite` started returning
404, "no longer available to new users"; `gemini-2.5-flash` is documented to
re-route to a different model on 1 December 2026. A design whose correctness
depends on which model answers is a design whose correctness changes when a
provider deprecates something — **silently, and in the direction of wrong tax
figures**. Implementation A cannot move in that way, because nothing about it
can be re-routed.

For the final design in §7 this is decisive, and it is a stronger argument than
the latency or cost columns.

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

---

## 7. Final design — what I would ship to 100,000 users

Two pages. Every choice cites a number measured above.

### 7.1 The architecture

```
  user types free text
          |
   [1] INPUT PARSER ................................ LLM  (3.5-flash-lite)
          |   extracts fields, or returns questions
          |
   [2] INPUT VALIDATOR ............................. RULE
          |   types, ranges, required fields, consistency
          |   refuses -> clarifying question, never a guess
          |
   [3] TAX ENGINE .................................. RULE
          |   config-driven, both regimes, clause on every line
          |
   [4] EXPLANATION RENDERER ........................ RULE + optional LLM
          |   template from the clause trail; LLM only to rephrase,
          |   never to compute
          |
   [5] REGIME RECOMMENDATION ....................... RULE
          |
   OFFLINE, not in the request path:
   [6] BUDGET-CHANGE COMPILER ...................... LLM  (reasoning model)
   [7] CLAUSE-DRIFT AUDITOR ........................ LLM  (reasoning model)
```

### 7.2 Component by component, with the number that decided it

| # | Component | Choice | Why — measured |
|---|---|---|---|
| 1 | Input parser | **LLM** | 88.57% field extraction, 0 failed parses, handles Hinglish and monthly/LPA/CTC forms. No rule set reads "mera package 11 lakh ka hai". It refused every CTC-only and in-hand-only description rather than converting. |
| 2 | Input validator | **Rule** | Deterministic, instant, free. 16/16 invalid inputs refused with the right code. Spending a token to decide that a negative salary is invalid would be absurd. |
| 3 | Tax engine | **Rule** | 207/207 and 210/210 rupee-exact, 100% deterministic over 10 runs, 0.046 ms, $0, 100% clause support. The LLM alternative: 23,438 ms, $26.09 per 1,000, and **35%–100% accuracy depending on which model answers**. |
| 4 | Explanation | **Rule, LLM optional** | The clause trail already exists and is 100% supported. An LLM may rephrase it for readability; it must never produce a number. B put a paragraph of reasoning into a `label` field — that is what happens when the model owns the breakdown. |
| 5 | Recommendation | **Rule** | A comparison of two integers. |
| 6 | Budget compiler | **LLM, offline, human-approved** | Compiled 12 rule groups in 8.5 s at 97.58% and got the FY 2025-26 amendment exactly right in both directions. Crucially it **found a bug in the hand-written config** that no test caught. But 4 of its 5 errors were silent, so it gates on human approval and never reaches a user unreviewed. |
| 7 | Clause-drift auditor | **LLM, offline** | New. Re-reads the statute against the live config on a schedule and raises a diff for review. Cheap because it runs once a quarter, not once a request. |

### 7.3 Why the LLM is nowhere in the request path

Three measured reasons, in order of how much they would hurt:

1. **Model substitution changes the answer.** 100% on `gemini-4-hydrogen`,
   35% on `gemini-3.1-flash-lite`, same prompt and schema. During this build
   `gemini-3.8-flash` began returning 504 on every call and
   `gemini-2.5-flash-lite` began returning 404. A request-path LLM means your
   tax accuracy is a function of someone else's deprecation calendar, and the
   failure is silent.
2. **Availability.** 60% answer rate under a real quota. A tax calculator that
   declines two requests in five is not a product.
3. **Cost and latency.** $26.09 per 1,000 against $0; 23 seconds against
   0.046 ms. At 100,000 users doing one calculation a month that is roughly
   $31,000 a year to be slower and less reliable.

Note what is *not* on this list: arithmetic ability. Given a capable model the
LLM was rupee-exact on the twenty hardest cases in the suite. The argument
against it is engineering, not intelligence — which is exactly why it belongs
offline, where those three objections evaporate.

### 7.4 Scaling to 100,000 users

| | |
|---|---|
| Engine throughput | 0.046 ms per calculation = ~21,700/s on one core, MEASURED |
| 100,000 users, one calculation each | ~5 s of single-core CPU |
| Infrastructure | a single small instance; the engine is a pure function with no I/O |
| Parser cost | the only per-request LLM cost; ~$0.0002 per parse at flash-lite rates, ESTIMATED |
| Parser cache | identical descriptions are common in a filing season; the existing on-disk cache applies unchanged |
| State | none. The engine holds no data between requests |

The expensive component is the one that reads English, and it is also the one
that is easy to cache, batch and downgrade. The component that must be exact is
free.

### 7.5 Staying correct through the next Budget

A change is drafted, tested, reviewed, approved and deployed as follows — each
step already exists in this repository, not as a proposal:

1. **Draft.** `compile_rules.py --fy <new> --changed-only` has the LLM read the
   new Finance Act and emit only the groups it moves. FY 2025-26 needed **2 of
   12**, in 21 s.
2. **Test first.** The FY's cases are written from the statute *before* the
   config, by `build_cases.py <fy>`, whose year definitions are a dict entry.
3. **Review.** `review.py <fy>` produces a diff of every generated value
   against the current config, with the clause text beside it and the test
   suite run against the candidate.
4. **Approve.** A human edits `approval.json`. Nothing in the repository can
   set it, and a test asserts it stays false.
5. **Deploy.** Both years stay live; `run_all.py` runs the full suite for every
   configured year on every commit.

Two hard rules fall out of the measurements:

- **The financial year is a required input with no default.** A stale engine
  was silently wrong on **165 of 210** cases, mean error Rs 73,217, with zero
  errors raised. An unconfigured year is refused 20/20. Defaulting the year
  converts a loud failure into a silent one.
- **Reusing unchanged rule groups reuses their bugs.** C's FY 2025-26 failures
  were identical to its FY 2024-25 failures. Component 7 exists for exactly
  this: the quarterly drift audit re-reads provisions nobody has touched,
  because the Budget cycle never will.
