# IMPLEMENTATION_PLAN.md — Rules vs LLMs Take-Home (Fire AI)

**Stage 1 deliverable. No code written at this stage.**
Author: AI agent (Claude Opus 5) working for the candidate.
Date written: 2026-11-28.
Source of truth: `Rules vs LLMs Take-Home Assignment for AI Eng (1).pdf` (5 pages, Fire AI, dated Oct 21 2026, @Kaustubh Keshav). Where this plan and the PDF disagree, the PDF wins.

Every claim in this file is labelled with one of:
**Implemented / Tested / Benchmarked / Verified by me (manually) / Estimated / Not completed.**
At Stage 1 almost everything is necessarily **Not completed** — this document is a plan, not a result.

---

## 1. What the PDF actually asks for (restated, so scope creep is visible)

The graded skill is *deciding* where a deterministic rule belongs, where statistics/ML belong, where an LLM earns its cost, and proving it with measurements. "There is no prize for using the most AI." Two systems, three ways each, measured, plus a 2-page design per project. A 60-minute defence interview carries equal weight and includes live code modification.

Consequences for how we build (these are design rules, not preferences):

- Smallest readable code that meets the spec. Plain functions, dataclasses, YAML/JSON config. No frameworks, no deep class hierarchies, no frontend.
- Flat layout first; a folder appears only when a module passes ~300 lines.
- **Every** year-specific tax parameter lives in a financial-year config file. "The rebate limit is now Rs 13 lakh" must be a one-line config edit. Nothing year-specific in calculation code.
- Business logic separate from any API/CLI code. Type hints, logging, input validation, explicit errors.
- Build nothing the PDF does not ask for.

---

## 2. Requirement checklist mapped to PDF sections

Status key as above. "PDF ref" is the page and task number in the assignment PDF.

### 2.1 Project A — income-tax engine

| # | Requirement | PDF ref | Where it will live | Status |
|---|---|---|---|---|
| A1 | Official sources only: Income Tax Dept material, Finance Act 2024, Finance Act 2025 | p2 "Source material" | `project_a/sources/` + `sources/METADATA.json` (name, URL, retrieval date, sections, SHA-256) | Not completed |
| A2 | Scope: salary only — std deduction, HRA, 80C, 80CCD(1B), 80D (incl. senior parents), home-loan interest (self-occupied), 87A rebate, surcharge + marginal relief, 4% cess. Exclude capital gains / business / other heads | p2 "Scope" | `project_a/config/fy_2024_25.yaml`, `rules_engine/` | Not completed |
| A3 | **Test suite first**: >=200 cases with expected tax under both regimes, edge cases around every threshold | p2 Task 1 | `project_a/tests/data/cases.csv` + `cases_detail.json` | Not completed |
| A4 | >=30 cases checked against the official IT Dept calculator | p2 Task 1 | `project_a/calculator_check/cases.csv`, `results.csv` (left empty for the candidate) | Not completed — **manual, candidate only** |
| A5 | 50 plain-language descriptions: varied styles incl. Hinglish, incomplete, contradictory | p2 Task 1 | `project_a/tests/data/nl_cases.json` | Not completed |
| A6 | Implementation A: hand-coded rules / config | p2 Task 2a | `project_a/rules_engine/` | Not completed |
| A7 | Implementation B: LLM at query time, reads relevant rule text per request | p2 Task 2b | `project_a/llm_query/` | Not completed |
| A8 | Implementation C: LLM-compiled rules, reviewed once, then run with no LLM | p2 Task 2c | `project_a/llm_compiled/` + `REVIEW.md` | Not completed |
| A9 | One shared input schema and one shared output schema across all three | prompt S A.6 | `project_a/schema.py` | Not completed |
| A10 | Plain-language input -> structured input; clarifying question instead of guessing | p2 Task 3 | `project_a/parser/` | Not completed |
| A11 | Measure: rupee-exact accuracy, determinism over 10 identical runs, latency, cost per 1,000 requests, clause traceability of every rupee | p2 Task 4 | `project_a/benchmark.py` -> `RESULTS_A.md` | Not completed |
| A12 | Law change: apply FY 2025-26 to all three; record time taken, what broke, which failures were silent | p2 Task 5 | `project_a/config/fy_2025_26.yaml`, git tags + commits, `RESULTS_A.md` change log | Not completed |
| A13 | Final design <=2 pages, each component labelled rule/LLM/hybrid, justified with our own numbers; how it stays correct through the next Budget | p2 Task 6 | `RESULTS_A.md` | Not completed |

### 2.2 Project B — data-quality layer

| # | Requirement | PDF ref | Where it will live | Status |
|---|---|---|---|---|
| B1 | NYC 311 Service Requests, created in calendar year 2023 | p3 "Dataset" | `project_b/data/download.py` (raw data gitignored) | Not completed |
| B2 | Profile the raw data: real quality problems with counts and examples | p3 Task 1 | `project_b/profile.py` -> `RESULTS_B.md` | Not completed |
| B3 | Clean baseline: reproducible definition of "clean", row counts before/after | prompt S B.3 | `project_b/clean.py` | Not completed |
| B4 | Corruption injector, all 12 types, controlled rate, fixed seed, never mutates input, ground-truth labels to a separate file | p3 Task 2 (a–l) | `project_b/injector.py` | Not completed |
| B5 | Three detector families x 12 types = 36 implemented **and measured** | p3 Task 3 | `project_b/detectors/{rules,stats_ml,llm}.py` | Not completed |
| B6 | Measure per type per detector: detection rate, false-alarm rate on clean batches, cost per million rows, laptop throughput, explanation clarity | p3 Task 4 | `project_b/benchmark.py` -> `RESULTS_B.md` | Not completed |
| B7 | Hybrid pipeline: rules every row, stats per batch, LLM only on flagged/sampled rows; end-to-end catch and cost | p4 Task 5 | `project_b/pipeline.py` | Not completed |
| B8 | Scale design <=2 pages: 50M rows/day, 120 customers, different schemas; which choices change and why | p4 Task 6 | `RESULTS_B.md` | Not completed |

### 2.3 Cross-cutting

| # | Requirement | PDF ref | Where | Status |
|---|---|---|---|---|
| X1 | Private GitHub repo, work alone | p1, p4 | candidate action | Not completed |
| X2 | **A single command reproduces every reported number** | p4 "Deliverables" | `run_all.py` (+ `--live`) | Not completed |
| X3 | `RESULTS_A.md`, `RESULTS_B.md`, `DECISION_MATRIX.md`, `AI_USAGE.md` | p4 table | repo root | Not completed |
| X4 | AI_USAGE: tools, what for, **one place the AI was wrong and how the candidate caught it** | p4 table | `AI_USAGE.md` — that example section is left blank for the candidate to write | Not completed |
| X5 | Python 3.10+, Gemini free tier | p1 table | `requirements.txt`, `common/llm_client.py` | Not completed |
| X6 | Extras required by the working prompt but not the PDF: `ASSUMPTIONS.md`, `INTERVIEW_PREP.md`, `EXPERIMENT_MANIFEST.json`, `README.md` | prompt S6 | repo root | Not completed |

---

## 3. Repo layout

Flat where possible. Folders only where the prompt names them or a module will clearly exceed ~300 lines.

```
run_all.py                      # the one command; --live for real API calls
requirements.txt                # pinned
.env.example  .gitignore
README.md
ASSUMPTIONS.md
RESULTS_A.md  RESULTS_B.md  DECISION_MATRIX.md  AI_USAGE.md  INTERVIEW_PREP.md
IMPLEMENTATION_PLAN.md          # this file
EXPERIMENT_MANIFEST.json        # written by run_all.py

common/
  llm_client.py                 # ONLY module that calls Gemini: retries, rate limit, cache, logging
  cache/                        # committed on-disk request/response cache (JSON per key)
  logs/                         # api_calls.jsonl (gitignored except a small sample)

project_a/
  schema.py                     # shared input + output dataclasses, one schema for all 3 impls
  sources/                      # official extracts + METADATA.json (SHA-256, URL, retrieval date)
  config/fy_2024_25.yaml        # every year-specific parameter
  config/fy_2025_26.yaml        # added in Stage 4
  rules_engine/                 # Implementation A (deterministic)
  llm_query/                    # Implementation B (LLM per request)
  llm_compiled/                 # Implementation C (LLM->config once) + REVIEW.md
  parser/                       # plain-language -> structured input + deterministic validation
  tests/
    data/cases.csv              # >=200 cases: ID, FY, inputs, expected old/new/regime, status
    data/cases_detail.json      # >=60 cases with worked calculation + clause refs
    data/nl_cases.json          # >=50 plain-language cases
    test_*.py
  calculator_check/cases.csv    # 30 cases for the manual official-calculator check
  calculator_check/results.csv  # header only — candidate fills in
  benchmark.py

project_b/
  data/download.py              # Socrata, 2023 date filter, pagination; raw gitignored
  profile.py
  clean.py
  injector.py                   # 12 types, seeded, labels to separate file
  detectors/rules.py
  detectors/stats_ml.py
  detectors/llm.py
  pipeline.py                   # hybrid
  benchmark.py
```

Rationale for the two folders that look like over-structure: `project_a/rules_engine/` splits old regime, new regime, deductions and surcharge, which together will exceed 300 lines; `project_b/detectors/` is three genuinely separate families that the PDF requires be compared.

---

## 4. Dependencies

Pinned exactly in `requirements.txt` at Stage 2. Intended set, deliberately small:

| Package | Why | Already present locally |
|---|---|---|
| `google-genai` | official Gemini SDK | No — to install |
| `pyyaml` | FY config files | 6.0.1 |
| `pandas` | 311 profiling, test-case tables | 2.2.2 |
| `pyarrow` | Parquet for the 311 data (disk + memory) | 16.1.0 |
| `numpy` | stats detectors | 1.26.4 |
| `scikit-learn` | Isolation Forest, TF-IDF similarity, text classifier | 1.5.1 |
| `requests` | Socrata download | 2.32.5 |
| `python-dotenv` | load `.env` for the key | 1.2.2 |
| `pytest` | test suite | 7.4.4 |
| `pypdf` | extract source text from the official Gazette / Act PDFs | 6.18.0 |

Deliberately **not** used: LangChain / LlamaIndex / any agent framework, FastAPI (the PDF asks for no API), any vector DB, any plotting library.

Python: local default is **3.12.7** (Apple M3, 8 GB RAM, macOS 27.0 build 26A428, 8 cores). Satisfies "3.10+". Stage 7 re-runs `run_all.py` in a fresh venv built from the pinned `requirements.txt`.

---

## 5. Source documents

### 5.1 Already provided locally (to be moved into `project_a/sources/` with SHA-256 and metadata at Stage 2)

| File | What it is | Needed for |
|---|---|---|
| `252143.pdf` | **Finance Act, 2024** (No. 8 of 2024, assented 15 Feb 2024) — the interim Act continuing existing rates for FY 2024-25. 26 pages. | Named by the PDF as a source; cited where it governs |
| `256436.pdf` | **Finance (No. 2) Act, 2024** (No. 15 of 2024, assented 16 Aug 2024). 103 pages. First Schedule **Part III** carries the FY 2024-25 rates; the body amends s.115BAC(1A) and s.16(ia). | Primary authority for FY 2024-25 (AY 2025-26) rates, new-regime slabs, Rs 75,000 standard deduction, surcharge |
| `Finance Act, 2025.pdf` | **Finance Act, 2025** (No. 7 of 2025, assented 29 Mar 2025). 93 pages. | Task 5: FY 2025-26 new-regime slabs, s.87A rebate change, First Schedule Part III |
| `Income-tax-Act-1961_2026_...en.pdf` | Consolidated **Income-tax Act, 1961**, 1117 pages, text-extractable, as amended up to 2026. | Section text: 10(13A), 16(ia), 24(b), 80C, 80CCD, 80D, 87A, 115BAC, 288A, 288B |

Confirmed: all four open and extract text cleanly (checked with `pypdf`). **Verified by me (automated check only — page counts and sample text extraction succeeded).**

### 5.2 Missing — I need you to supply these (I will not write law text from memory)

1. **Income-tax Rules, 1962 — Rule 2A.** This is mandatory. Section 10(13A) only says the HRA exemption is allowed "to such extent as may be prescribed"; the least-of-three formula (actual HRA / rent paid minus 10% of salary / 50% metro or 40% non-metro of salary) lives in **Rule 2A**, not in the Act. Without the official Rule 2A text I cannot implement or cite HRA. Please download the official Rule 2A page or PDF from incometaxindia.gov.in and drop it in this folder.
2. *(Optional but useful)* The official IT Department **tax calculator URL** you intend to use for the 30-case check, so `calculator_check/cases.csv` records which tool was used.

**Resolved 2026-11-28:** the candidate approved me fetching Rule 2A from incometaxindia.gov.in directly (Q3). Done as the first action of Stage 2, with URL, retrieval date and SHA-256 recorded. Item 2 (the calculator URL) is still outstanding but only affects the manual check sheet.

### 5.3 A real risk in the sources, flagged now

The consolidated Income-tax Act PDF is the **2026** version. Its text of s.87A, s.115BAC and s.16 therefore reflects amendments made *after* FY 2024-25. If I read FY 2024-25 limits out of that file I will get the wrong year's numbers.

Mitigation, which I will follow strictly:
- FY 2024-25 rates, slabs, standard deduction and rebate limits come from **Finance (No. 2) Act 2024** (Gazette text, `256436.pdf`).
- FY 2025-26 equivalents come from **Finance Act 2025**.
- The consolidated Act is used only for provisions whose substance is not year-specific (conditions of 80C/80D/24(b), rounding under 288A/288B, the structure of 115BAC), and every such citation records the section *and* which Act text it was read from.

### 5.4 Project B data

NYC Open Data 311 Service Requests, Socrata dataset `erm2-nwe9`, filtered to `created_date` in calendar 2023 (roughly 3 million rows — exact count to be measured, not assumed). Download via the Socrata JSON/CSV endpoint with `$where` on `created_date` plus `$limit`/`$offset` pagination, written to Parquet column-subset to survive 8 GB RAM and 41 GB free disk.

If the full year proves impractical on this machine, I will use a **seeded, documented sample**, record its exact size and seed, and never present sample statistics as full-year statistics. No app token is required for public datasets; an optional `SOCRATA_APP_TOKEN` env var will be supported purely to raise the throttle.

---

## 6. Gemini quota check and call budget

### 6.1 What I checked, and what I could not

**Retrieved 2026-11-28.** `https://ai.google.dev/gemini-api/docs/rate-limits` and `https://ai.google.dev/gemini-api/docs/pricing` both now **301-redirect** to `https://aistudio.google.com/docs/rate-limits` and `https://aistudio.google.com/docs/pricing`.

Honest finding: **the public rate-limits page no longer publishes a per-model free-tier RPM/TPM/RPD table.** It states the limit dimensions (RPM, TPM input, RPD), that limits are **per project, not per API key**, that **RPD resets at midnight Pacific**, that exceeding *any* dimension returns an error, that spend-based limits return `429 RESOURCE_EXHAUSTED`, and that "specified rate limits are not guaranteed". For actual numbers it directs the user to their own signed-in page at `https://aistudio.google.com/rate-limit`. The page says nothing about regional availability of the free tier.

So: **the concrete free-tier RPM/RPD figures for our chosen model are Not completed.** They require your signed-in AI Studio page. This is open question **Q2** below.

### 6.2 Model choice (approved by the candidate 2026-11-28, Q1)

From the pricing page (retrieved 2026-11-28), models with a free tier include Gemini 4 Hydrogen, Gemini 3.8 Flash, Gemini 3.6 Flash, Gemini 3.5 Flash-Lite, and the Transcribe models. Notably **Gemini 2.5 Flash is deprecated and routes to Gemini 3.5 Flash-Lite on 1 December 2026** — three days from now — so pinning a 2.5 model would make this repo's results non-reproducible almost immediately.

Approved split:

| Use | Model | Why |
|---|---|---|
| Project A, Implementations B and C, and the NL parser | **Gemini 3.8 Flash** | reads statute extracts and must be rupee-exact; a weak model here makes Implementation B a straw man, which would be dishonest evidence for "rules beat LLMs" |
| Project B, LLM detectors | **Gemini 3.5 Flash-Lite** | high row volume, cheap, and the task (spot a contradiction in a row) is easy; using the expensive model here would inflate the cost column unfairly |

One `common/llm_client.py` with the model name in config, so switching is a one-line edit (this is also an interview "change it live" target). Temperature 0 everywhere. The **exact model ID returned by the API** gets recorded in `EXPERIMENT_MANIFEST.json` on the first live run; until then the manifest records the alias and says so.

Note a pricing caveat for the cost tables: Gemini 3.8 Flash list prices **change on 1 January 2027** (input $0.75 -> $1.50, output $3.75 -> $7.50 per 1M tokens). Any "equivalent paid cost" figure will state which price schedule and which retrieval date it used.

### 6.3 Call budget (Estimated — to be replaced by measured counts)

| Experiment | Calls | Notes |
|---|---|---|
| A: Implementation B over the full 200-case suite, once | ~200 | one call per case |
| A: Implementation B determinism, 10x on a seeded 20-case subset | 200 | subset IDs listed in `RESULTS_A.md`; never reported as full-suite |
| A: Implementation C compile pass (FY 2024-25) | ~10 | one call per rule group |
| A: Implementation C compile pass (FY 2025-26, Stage 4) | ~10 | |
| A: NL parser over 50 cases | 50 | |
| A: NL parser determinism, 10x on 20 cases | 200 | |
| A: clause-support audit for the auditability metric | ~60 | detail cases only |
| B: LLM detectors, 12 types x corrupted + clean batches, batched rows per call | ~400 | batch ~20 rows/call, sampled not full dataset |
| B: hybrid pipeline end to end | ~150 | LLM only on flagged/sampled rows |
| Headroom for retries and failed runs | ~300 | |
| **Total** | **~1,600 calls** | spread over 2 days |

Every one of these is cached on disk keyed by `hash(model ID + system instruction + prompt + source-document hashes + temperature + generation config + output schema)`, the cache is committed, and `run_all.py` replays from it so you and the graders reproduce the numbers with no key. `--live` is the only mode that calls the API. A cached replay is never reported as a live benchmark.

Contingency if the budget does not fit the real limits: full suite once per implementation where feasible; determinism from the 10x20 seeded subset only; list the sampled case IDs explicitly.

### 6.4 Cost reporting

Two figures, always separately labelled:
1. **Actual spend: $0** (free tier) — will be stated as fact.
2. **Equivalent paid-tier cost (Estimated)** = measured input/output tokens x the official per-model paid rate, with the pricing URL, retrieval date, both rates, and the arithmetic shown.

For Project B additionally: measured CPU time, and estimated infrastructure cost, each labelled, never merged into the LLM figure.

A free-tier caveat worth stating in `README.md`: the pricing page records that free-tier content **is** used to improve Google's products while paid-tier content is not. Hence the rule that only synthetic or public data goes into prompts, and that any injected PII is obviously fake (`555-01xx` phone numbers, `example.com` emails).

---

## 7. Experiment strategy

### 7.1 Project A

**Expected values come from the law text, never from the engine.** Workflow: read the governing clause out of the Gazette PDF -> write the worked arithmetic by hand in `cases_detail.json` -> record the expected rupee figure -> only then run any implementation. Each case carries a status label: *Hand-worked (AI-generated)*, *Verified by me* (only after you check it), or *Not independently verified*. I will never set *Verified by me*.

Test coverage, built before any engine code:
every slab boundary with values just below and above; rebate threshold +/- Rs 1; every surcharge threshold +/- Rs 1; each deduction cap at, below and above; HRA metro/non-metro and the zero-rent and rent-below-10%-of-salary conditions; the Rs 2,00,000 self-occupied home-loan cap and its non-availability in the new regime; all three age bands; a spread of income levels; rounding edges under 288A/288B; and invalid, missing and contradictory inputs.

**Measurement design.** Same input objects to all three implementations. Accuracy is rupee-exact match on both regimes plus the recommended regime. Determinism is 10 identical runs, reported as "% of cases whose full output is byte-identical" (LLM runs on the seeded 20-case subset if quota-bound). Latency: mean, median, P95, and for LLM paths reported separately for cache-hit and live. Cost per 1,000 requests from measured tokens. Auditability: the share of breakdown lines whose cited clause both *exists* in `sources/` and *actually supports* that line — the "actually supports" half is a judgement, so it gets its own column stating who judged it and how.

**Failure policy, non-negotiable.** No hidden rule-based fallback behind a failed LLM call. If Implementation B's call fails, it returns an explicit failure status and **no tax figure**. The benchmark then reports that case as a failure, not as a miss.

**Task 5 protocol.** Finish FY 2024-25, run regression, commit, `git tag fy2024-25`. Then: FY 2025-26 test cases written from Finance Act 2025 independently of any implementation; `fy_2025_26.yaml`; then one commit per implementation, with wall-clock time, `git diff --stat`, what broke, wrong outputs, and silent failures recorded for each. Crucially I will also run the **un-updated** FY 2024-25 code on FY 2025-26 inputs and document what it does before fixing anything — that is where the silent failures live. `RESULTS_A.md` will state plainly that these update times measure an AI agent making the change, not human engineering effort.

### 7.2 Project B

**No label leakage, ever.** `injector.py` writes ground truth to a separate file (`batch_id, row_id, field, type`). Detectors receive only corrupted frames. Labels are joined in only at scoring time. Any supervised model (the complaint-type/descriptor text classifier) trains on a split of the *clean* data with a train/validation/test split by row, and is never shown injected rows or their labels.

**Metric definitions go in `RESULTS_B.md` before the numbers**, because the denominators are where this kind of report usually lies:
- Batch-level types (renamed/dropped column, type change, date-format switch, null spike): detection rate = corrupted batches flagged / corrupted batches; false-alarm rate = clean batches flagged / clean batches.
- Row-level types (the other 8): precision, recall, F1 against injected rows; false-alarm rate = clean rows flagged / clean rows.
- False-alarm rates reported on **both** the clean baseline and the raw data, because the raw 2023 data genuinely contains these problems and a "false alarm" on raw data may be a true find.
- Throughput in rows/s on this laptop with the hardware recorded (Apple M3, 8 GB, macOS 27.0, Python 3.12.7).
- Explanation quality scored 0 = no reason, 1 = names the field, 2 = names the field, the value and the rule broken.

All 36 cells get measured. Where a family is a poor fit (an LLM asked to notice a renamed column; ML asked to find exact duplicates) the implementation stays minimal, is still measured, and the results table says why it is a poor fit — that contrast is part of the evidence the PDF is grading.

### 7.3 Reproducibility

`run_all.py` in order: validate config -> Project A tests (no key needed) -> Project A benchmarks from cache -> profile -> inject -> all detectors -> hybrid pipeline -> write result tables -> write `EXPERIMENT_MANIFEST.json` -> print every incomplete experiment and why. Fixed seeds throughout. Default run makes **no network calls**. `--live` makes real calls and updates the cache. The manifest records Python version, package versions, OS, hardware, seeds, dataset period and sample size, Gemini model and version, temperature, source and config hashes, timestamp, git commit, and cache-vs-live usage.

---

## 8. Risk register

| # | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| R1 | Rule 2A (HRA formula) not in the supplied sources | **Certain** — already confirmed missing | Blocks HRA entirely | Asked you for it (S5.2). Will not write it from memory |
| R2 | Consolidated 2026 Act text used for FY 2024-25 limits -> wrong year's numbers, silently | High | Wrong tax, looks right | Year-specific numbers only from the matching Finance Act Gazette text (S5.3) |
| R3 | Free-tier RPD unknown; could be far below the ~1,600-call budget | High | LLM experiments truncated | Cache everything; seeded 20-case determinism subset; full suite once per implementation; declare sampling explicitly. Need Q2 answered |
| R4 | Gemini model lineup is mid-transition (2.5 deprecations land 1 Dec 2026; price change 1 Jan 2027) | High | Non-reproducible results, stale cost figures | Pin a 3.x model, record exact model ID in the manifest, state the price schedule and retrieval date on every cost figure |
| R5 | 8 GB RAM / 41 GB free disk vs ~3M rows of 311 data | Medium | Full-year profiling may not fit | Column subset + Parquet + chunked processing; documented seeded sample as the declared fallback |
| R6 | Marginal relief (surcharge, and the new-regime 87A edge) is the single most error-prone piece of this spec | High | Wrong tax at exactly the cases they will test | Hand-work every threshold +/-Rs 1 case from the Act text first; flag any ambiguous reading to you rather than choosing silently |
| R7 | 200 hand-worked test cases is the biggest time sink in the whole assignment | High | Stage 2 overrun | Generate the *inputs* programmatically from a boundary grid; hand-work the ~60 detail cases with full arithmetic; label the remainder honestly as derived-from-law-text-by-formula, not hand-worked |
| R8 | 2-day deadline across 7 stages | High | Something gets cut | Timeboxes in S9; I flag an overrun early and propose cuts, PDF requirements always outranking prompt extras |
| R9 | LLM-compiled rules could be approved by me and silently wrong | Medium | Dishonest deliverable | `REVIEW.md` + a hard stop for your explicit approval. I will never mark rules human-reviewed |
| R10 | Official-calculator check cannot be done by me | Certain | A1/A4 stays incomplete | `results.csv` left empty with headers; requirement stays **Not completed** until you fill it |

---

## 9. Stage plan and time boxes

| Stage | Content | Box | Stop condition |
|---|---|---|---|
| 1 | This plan | 1h | **You approve before Stage 2** |
| 2 | A: sources into `sources/` with hashes, `ASSUMPTIONS.md`, `fy_2024_25.yaml`, 200+ cases, 50 NL cases, calculator checklist. No engine code | 4h | report + approval |
| 3 | A: three implementations, parser, benchmark; run tests and benchmark; `llm_compiled/REVIEW.md` -> **hard stop for your approval**; then commit + `git tag fy2024-25` | 5h | report + approval |
| 4 | A: FY 2025-26 tests and config first, then one commit per implementation; times, diffs, breakage, silent failures, regression; `RESULTS_A.md` | 2h | report + approval |
| 5 | B: download, profile, clean baseline, injector + ground truth, injection self-check for all 12 types | 3h | report + approval |
| 6 | B: 36 detectors, benchmarks, hybrid pipeline, end-to-end measurement, `RESULTS_B.md` | 6h | report + approval |
| 7 | `DECISION_MATRIX.md`, `AI_USAGE.md`, `README.md`, `INTERVIEW_PREP.md`, manifest; fresh-venv `run_all.py`; skeptical hiring-panel review; handover | 3h | handover |

Total ~24h of agent work inside a 2-calendar-day window.

---

## 10. Decisions taken, and what is still open

### 10.1 Decided by the candidate on 2026-11-28 (answers to Stage 1 questions)

| Q | Decision |
|---|---|
| Q1 | **Approved:** Gemini **3.8 Flash** for Project A (Implementations B and C) and the NL parser; Gemini **3.5 Flash-Lite** for the Project B detectors. No 2.5-family model is used anywhere. |
| Q3 | **Approved:** I fetch **Rule 2A** of the Income-tax Rules 1962 from incometaxindia.gov.in myself, and record its official URL, retrieval date and SHA-256 in `project_a/sources/METADATA.json`. |
| Q4 | **Approved:** `git init` at the start of Stage 2, one commit per stage, `git tag fy2024-25` at the end of Stage 3. Nothing is pushed by me. |
| Q6 | **Approved:** commit the **extracted section text only** for the consolidated Income-tax Act 1961, plus `METADATA.json` carrying the original PDF's SHA-256 and source URL. The 179 MB original is gitignored and the README says so. The three Gazette Finance Act PDFs (0.5 / 2.5 / 1.6 MB) are committed in full. |

### 10.2 Still open — blocks Stage 3, not Stage 2

| Q | Question | Why it matters |
|---|---|---|
| **Q2** | Paste the **free-tier RPM / TPM / RPD** for Gemini 3.8 Flash and Gemini 3.5 Flash-Lite from `https://aistudio.google.com/rate-limit` (signed in) | The public docs no longer publish per-model free-tier figures, so the ~1,600-call budget in S6.3 is currently **Estimated against unknown limits**. If the real RPD is small, the contingency in S6.3 (seeded 20-case determinism subset, full suite once) becomes the plan rather than the fallback |
| **Q5** | Confirm `GEMINI_API_KEY` is in `.env` by Stage 3 | Stages 1-2 need no key. Stage 3 needs one live pass to populate the committed cache; without it, Implementations B and C and the parser stay **Not completed** |

## 11. What is explicitly out of scope

Capital gains, business income, house-property income other than self-occupied interest, other income heads, 80G/80E/80TTA/80TTB and every other deduction the PDF does not list, NPS employer contributions under 80CCD(2), the old-regime 87A rebate interaction beyond what the Act prescribes for FY 2024-25, any web UI, any API server, any dataset other than NYC 311 2023, and any tax source other than the four official documents named above plus Rule 2A.
