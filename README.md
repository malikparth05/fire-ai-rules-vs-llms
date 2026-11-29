# Rules vs LLMs — Fire AI take-home

Two systems, built three ways each, measured, and defended with the
measurements rather than with the architecture diagram.

The short version of what the evidence says: **an LLM belongs in very few
places, and the few are identifiable in advance by measurement.** In the
income-tax engine it belongs in the input parser and in an offline,
human-approved statute compiler — and nowhere in the request path, because a
model substitution moved accuracy from 100% to 35% on the same prompt. In the
data-quality layer it belongs on about 1% of rows, and the clearest case for it
is one the standard benchmark could not see: on injected personal data the
regexes and the model both score a perfect 1.000, but on the city's own 311
number printed in agency boilerplate — 112,123 rows of the real year — the
regexes raise 40 false alarms out of 40 and the model raises none.

## One command

```bash
python run_all.py
```

No network, no API key. Project A's LLM implementations and Project B's LLM
family replay a committed on-disk cache; a cache miss raises rather than
silently reaching the API, so a replay can never be mistaken for a fresh
benchmark. The run ends with an explicit list of every experiment that is
**not** complete, and writes `EXPERIMENT_MANIFEST.json` with the environment,
seeds, model ids, source hashes and the status of every stage.

```bash
python run_all.py --fast   # skip the two full-year passes over 3.2 M rows
python run_all.py --live   # real Gemini calls; spends free-tier quota
```

Project B's numbers need the NYC 311 extract, which is 230 MB and gitignored:

```bash
python -m project_b.data.download   # 3,224,723 rows, ~90 min, resumable
```

Without it, the data-dependent stages are skipped with that command printed,
and the committed artifacts in `project_b/results/` remain the evidence for
the published figures.

## Asking it a question

There is no web frontend, and the assignment does not ask for one — the
deliverables are code, tests and one reproducing command. What there is, is a
way to interrogate the engine in a few seconds, which is what the defence
interview actually needs:

```bash
python -m project_a.ask --age 45 --salary 1800000 --80c 150000
```

```
  OLD REGIME                          NEW REGIME
    Total income      1,600,000         Total income      1,725,000
    Cess                 11,700         Cess                  8,300
    TAX PAYABLE         304,200         TAX PAYABLE         215,800

  RECOMMENDED: new regime, saving Rs 88,400
```

No network and no API key for the structured form. Four switches matter:

| | |
|---|---|
| `--why` | every line with the clause it comes from, s.15 through s.288B |
| `--fy 2025-26` | the same facts under the changed law — the number moves to Rs 1,50,800 |
| `--impl compiled` | answer from the LLM-compiled rules instead of the hand-written ones |
| `"I'm 45, 18 lakh gross, 1.5L in PPF"` | plain language, which asks a clarifying question rather than guessing |

The comparison switch is the fastest demonstration of why the approval gate
exists. A 50-year-old with a Rs 50,000 self premium: s.80D caps that at
Rs 25,000 below sixty, the hand-written rules do, and the compiled config —
which read `senior_citizen_age` as 18 — allows the whole premium:

```bash
python -m project_a.ask --age 50 --salary 1200000 --80d-self 50000 --impl rules
#   TAX PAYABLE  156,000
python -m project_a.ask --age 50 --salary 1200000 --80d-self 50000 --impl compiled
#   TAX PAYABLE  148,200     <- Rs 7,800 light, no error raised
```

Refusals are part of the interface, not failures of it: an unconfigured
financial year exits 2 rather than defaulting, a negative salary exits 1 with
the validation code, and a description missing a fact returns the question
instead of an assumption.

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env     # then put a Gemini API key in it, only needed for --live
```

**Python 3.10+**, as the assignment asks; built and measured on 3.12.7.
`requirements.txt` installs on 3.10: `google-genai` is pinned to 2.33.0, the
newest release that still declares `Requires-Python >=3.10`. An earlier pin of
3.6.1 required 3.11, so the documented setup step failed on 3.10 before the one
command could even run. The SDK is also imported lazily and only on a live
call, so the default offline run never touches it at all.

## What to read, in order

| File | What it is |
|---|---|
| **`RESULTS_A.md`** | Income-tax engine: the three implementations compared, the FY 2025-26 change log, the silent-failure experiment, and the final design |
| **`RESULTS_B.md`** | Data-quality layer: the raw-year profile, all 36 detector cells, the hybrid pipeline, and the scale design. **Generated** by `python -m project_b.report` — do not hand-edit |
| **`DECISION_MATRIX.md`** | One row per component or check, marked rule / statistical / LLM / hybrid, each with the measurement that decided it. **Generated** by `python decision_matrix.py` |
| **`AI_USAGE.md`** | Which AI tools were used for what, and where they were wrong |
| **`ASSUMPTIONS.md`** | Every judgement call, with the direction of the bias it introduces. Statute readings for A, measurement choices for B |
| `IMPLEMENTATION_PLAN.md` | The plan this was built to, kept as written rather than tidied afterwards |
| `EXPERIMENT_MANIFEST.json` | Written by `run_all.py`: environment, seeds, hashes, per-stage status |

## Layout

```
run_all.py                  the one command
decision_matrix.py          renders DECISION_MATRIX.md from the artifacts

common/llm_client.py        the only module that talks to Gemini
common/cache/               committed request/response cache — what makes a replay possible

project_a/
  schema.py                 one input/output schema shared by all three implementations
  sources/                  official statute extracts, with SHA-256 and retrieval dates
  config/fy_2024_25.yaml    every year-specific parameter
  config/fy_2025_26.yaml    the Finance Act 2025 change
  rules_engine/             Implementation A — hand-coded rules
  llm_query/                Implementation B — an LLM reads the statute per request
  llm_compiled/             Implementation C — an LLM compiled the statute once; REVIEW.md is the audit
  parser/                   plain language -> structured input, with clarifying questions
  tests/                    207 cases for FY 2024-25, 210 for FY 2025-26, 50 plain-language cases
  calculator_check/         30 cases checked against the official calculator
  benchmark.py              Task 4: accuracy, determinism, latency, cost, clause support
  law_change_report.py      Task 5: what breaks, and how much of it breaks silently

project_b/
  data/download.py          NYC 311, calendar 2023, 53 weekly windows, resumable
  profile.py                Task 1: 21 findings with denominators
  clean.py                  the clean baseline: 27 named checks, 40/60 reference/benchmark split
  reference.py              tables learned from the reference split only
  injector.py               Task 2: all 12 problem types, ground truth in a separate table
  detectors/rules.py        family 1 of 3
  detectors/stats_ml.py     family 2 of 3
  detectors/llm.py          family 3 of 3
  benchmark.py              Tasks 3-4 for rules and statistics
  benchmark_llm.py          Task 4 for the LLM family, on declared samples
  pipeline.py               Task 5: the hybrid
  experiment_pii.py         the one test that separates regex from model
  report.py                 renders RESULTS_B.md
  results/                  every committed artifact the documents quote
```

## Tests

```bash
python -m pytest -q
```

765 tests — 492 under `project_a/tests`, 233 under `project_b/tests`, and 40
shared and root tests that the narrower
`python -m pytest project_a/tests project_b/tests -q` leaves out. They run
offline: Project B's fixtures need no download, and every test that touches
the LLM client uses an injected transport, so the suite never spends quota
and never writes to the committed
cache (see `conftest.py` — the cache and the call log are evidence, and tests
must not pollute them).

## The honesty rules this repository is built to

These are not decoration; they are enforced by tests and by the shape of the
code.

1. **Every result carries a status label** — Implemented, Tested, Benchmarked,
   Verified by me (manually), Estimated, or Not completed. An implementation
   that could not run is reported as `not_completed` with the reason; it never
   scores 0%, because "could not be measured" and "measured and wrong" are
   different findings.
2. **Every rate carries its denominator.** Project B reports three separate
   false-alarm denominators — the clean baseline, the raw data, and per-row —
   because collapsing them into one "precision" number is how a data-quality
   layer gets trusted for the wrong reason.
3. **A cached replay is never presented as a live benchmark.** Replay latency
   is a separate field. `live=False` raises on a cache miss.
4. **Sampled figures are declared.** The Gemini free tier allows 20 requests
   per model per day, measured from the API's own 429 bodies. Every LLM figure
   states its sample size and why those cases were chosen.
5. **An approval cannot read as more thorough than it was.** Tests assert
   that an approval of the LLM-compiled rules names a human, a date, the one
   financial year it covers, and the basis it was given on — and that any
   group accepted with a known defect names that defect and rules on it.
   `section_80d` may never be recorded as a clean acceptance. The gate is per
   financial year: an approval of FY 2024-25 approves FY 2024-25 and nothing
   else, and `runner.py` enforces it.
6. **A completed check is pinned to its evidence, not to a verdict.** Now that
   the official-calculator check has been run,
   `project_a/calculator_check/verify.py` recomputes this repo's side of every
   row from `rules_engine` and re-compares against the recorded readings. A
   test asserts every worksheet case has a reading, so a partial check cannot
   read as a complete one, and an engine change that introduces a new
   disagreement surfaces instead of an old pass being replayed.
7. **Unflattering findings stay in.** Three of the 60 official-calculator
   figures disagree and the disagreement is documented rather than smoothed
   over. Rule 2A's HRA arithmetic is the one part the calculator's input shape
   could not check, and that is said in both places it matters. The parser is
   measured on 19 of 50 descriptions. The pipeline's LLM stage costs $0.3808
   per million rows in paid-tier-equivalent terms, priced from cached
   `gemini-3.1-flash-lite` timings that exclude live-call latency — and the
   three-arm A/B in section 10 of `RESULTS_B.md` reports that the stage does
   not clear that cost on the injected benchmark.

## What only a human can do

**Nothing is outstanding.** All three items that were once on this list have
been done, and they are recorded here rather than deleted, because what a
human had to do is part of the argument this repository is making.

The "where the AI was wrong" example the brief asks for used to be on this
list, deliberately left blank with the candidates named. It is now written —
`AI_USAGE.md`, "The one the brief asks for": `run_all.py` passed `--live-llm`
in both branches of a conditional, so the default run that this repository
documents as making no network calls made them on every invocation. It was
caught by counting the day's free-tier spend, not by reading the line, which
had survived several readings. The table of sixteen above it already satisfied
the brief; that section is the one the brief actually asked for.

Approving the LLM-compiled rules used to be on this list. It was done on
2026-11-29 and Implementation C now answers from the compiled config at 97.58%
(FY 2024-25) and 97.62% (FY 2025-26). Two groups were accepted **uncorrected**
and both are named in `approval.json` with a ruling: `section_80d` compiled
`senior_citizen_age` as 18 where s.80D(4) says sixty, and `hra` compiled only
the four cities Rule 2A names rather than their modern aliases. Correcting
them would delete the evidence for why the gate exists. Nothing in this
repository set that flag — two attempts by an agent to write it were refused
by its own tooling, which is the behaviour you want.

The 30-case official-calculator check used to be on this list. It has since
been run (2026-11-29, 57 of 60 regime figures exact) by driving the Income Tax
Department's calculator through a browser rather than by hand, and
`project_a/calculator_check/README.md` says exactly what that is and is not
worth.
