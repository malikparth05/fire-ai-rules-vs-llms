# AI_USAGE.md

The assignment says AI tools are allowed and expected, and that I must be able
to explain and change every line. This file records what was used, for what,
and where it was wrong.

## The tools

| Tool | Used for | Not used for |
|---|---|---|
| **Claude (Claude Code, Opus)** | Writing most of the code and the prose in this repository, from the implementation plan through the test suites, the detectors and the result documents. Driven interactively: I set the stage boundaries, approved or rejected each stage, and made the judgement calls listed in `ASSUMPTIONS.md`. | Deciding what to measure, or what the numbers mean. The metric definitions and the honesty rules came first and the code was written to them. |
| **Gemini (`gemini-3.6-flash`, `gemini-3.5-flash-lite`, `gemini-3.1-flash-lite`, `gemini-4-hydrogen`)** | A component under test, not a coding aid: Implementation B reads the statute per request, Implementation C compiled it once, the parser turns plain language into structured input, and the LLM detector family reviews 311 rows. Every call goes through `common/llm_client.py`. | Anything in the request path of the shipped design. See `RESULTS_A.md` §7.3 for the three measured reasons. |

No other models, tools or people were involved. Total actual API spend: **$0** —
everything ran on the free tier, which is why so much of this repository is
about sampling honestly.

## How the AI was constrained

Three constraints did most of the work, and they are worth stating because they
are the difference between "AI wrote it" and "AI wrote it and I can defend it":

1. **Tests and metric definitions first.** The 207 test cases, the oracle, and
   the metric definitions in `RESULTS_B.md` §8 were written before the code
   they judge. An agent that writes both the implementation and the test it
   passes proves nothing; an agent that writes an implementation against a
   test somebody else fixed is doing ordinary work.
2. **A separate oracle for Project A.** `project_a/tests/oracle.py` is an
   independent transcription of the statute that reads none of the engine's
   config. Implementation A agreeing with it is two readings agreeing — which
   is still not proof, and §5 of `RESULTS_A.md` says so.
3. **Independent oracles for Project B's injector.** Each of the 12
   corruptions is verified by re-deriving the defect from the frame rather than
   by trusting the injector's own labels. This caught two real bugs (below).

## Where the AI was wrong — found and fixed

These are the ones the process caught. They are listed because a list of only
successes would be evidence that nobody was checking.

| # | What the AI got wrong | How it was caught | Why it mattered |
|---|---|---|---|
| 1 | `ResponseCache` was injected as `cache or ResponseCache()`. `ResponseCache` defines `__len__`, so an **empty** injected cache is falsy and was silently replaced by the repository-wide default. | A test that injected an empty cache found its entries in `common/cache/`. | Test runs would have polluted the committed cache, which is the evidence behind every replayed number. |
| 2 | The determinism measurement called the same implementation ten times through the cache, so it would have reported 100% by construction for every implementation including the LLM. | Reading the benchmark code while writing `RESULTS_A.md`. | It would have published a meaningless 100% as a headline figure. `RESULTS_A.md` §1 now separates the tax figure from the whole output: the query-time LLM is 100% on one and 0% on the other. |
| 3 | A dead `senior_citizen_age` key sat in the config, read by nothing. | Config-coverage test. | A config key nobody reads is a trap for the next person who edits it. |
| 4 | The personal-data name pattern was case-sensitive on its keyword, so it matched "contact John Smith" but missed every "Caller John Smith" and "Tenant John Smith" — which is how real 311 text is written. | A unit test with real-looking 311 phrasing. | Type (l)'s recall would have been measured on a pattern that misses the common case. |
| 5 | In Project B's injector, labels written before a row-adding corruption (exact or near duplicates) kept pointing at their old positions after rows were inserted above them. | A test that injects (d) then (e) and checks the (d) labels still describe the right rows. | Silent and scoring-destroying: every multi-problem batch would have scored against the wrong rows with nothing to show it. |
| 6 | `cast_types` declared dtypes but never enforced them, so `pd.to_numeric` returned `int64` for a batch with no missing values and `float64` for one with a gap. The schema contract is derived from those dtypes. | The type-change detector raised a false alarm on raw data; investigating it found the cause was mine, not the data's. | A detector reporting a defect that the pipeline itself introduced. |
| 7 | The hybrid pipeline let the LLM's verdict **replace** the rules' alerts, so every flagged row beyond the per-batch review cap was silently downgraded to clean. Type (j)'s catch rate read 0.085 against the rule's 1.000. | Reading the pipeline's own per-type numbers and finding one that could not be right. | The same document's scale design calls this exact behaviour untrustworthy. It is now fixed, and a regression test pins it: an unreviewed row keeps its alert, marked. |
| 8 | The date-format-switch injector placed its switch point by row index rather than by non-null value, so on `closed_date` — empty for still-open requests — it could write a label while changing nothing in the frame. | The type (c) detector tests started failing after the fixture gained open-status rows. | A detector would have been scored as missing a corruption that was never made. |
| 9 | The client obeyed the server's `retryDelay` literally. For an exhausted **daily** quota that delay is the time until midnight Pacific — 51,765 seconds was observed — so a run appeared to hang for fourteen hours. | Watching a benchmark run produce no output. | Now capped: past a ceiling the call fails and the caller decides. |
| 10 | Implementation C's runner hardcoded FY 2024-25's compiled config and approval file and ignored the `fy` argument it was given. The first human approval would have made the FY 2025-26 benchmark compute 2025-26 facts with 2024-25 compiled rules. | Reading `runner.py` while wiring up the approval gate, after noticing `load_compiled_config(fy)` never used `fy`. | The worst failure shape in the whole project, in the component built to prevent it: a complete, clause-cited, confidently wrong answer with no error raised — the same thing `law_change_report.py` measures at 165 wrong of 210. It was invisible only because `approved: false` made the refusal fire first, so no test could ever reach the bug. Four tests now pin per-year isolation. |
| 11 | `run_all.py` passed `--live-llm` in **both** branches of `*(["--live-llm"] if live else ["--live-llm"])`, so the default run — the one documented as making no network calls and needing no API key — made live API calls on every invocation. | Counting this session's free-tier calls per model in `common/logs/api_calls.jsonl` and finding 14 on a model I had deliberately called once. | It falsified the repository's single loudest claim, leaked three free-tier calls per run, and would have given any grader without a `GEMINI_API_KEY` an `AuthError` on a stage promised to work without one. The conditional reads as correct at a glance, which is why no one saw it. |
| 12 | The type (k) LLM sample was seeded with `abs(hash(batch_id))`. Python salts `str` hashing per process, so the "seeded" sample was different on every run. | Investigating why #11's calls never came back as cache hits: same `case_id`, always a miss. | Two silent failures from one line. The sample was never reproducible, in a repository whose entire claim is that one command reproduces every number. And since the cache key covers the prompt and the prompt carries the sampled rows, the (k) stage could never replay — every run spent calls writing cache entries the next run would not use. Fixed with a SHA-256 seed; the pipeline's figures now replay offline exactly. |
| 13 | The repository's own fix for type (k) was estimated at 0.30 end to end and reported as such. Measured, it is **0.696**. | Implementing the fix and running it, rather than leaving the estimate in place. | The estimate was wrong in the flattering direction for the wrong reason: it multiplied 0.660 classifier recall by 0.450 LLM recall, assuming only LLM-confirmed rows would alert. But the per-batch cap of 40 means most flagged rows are never reviewed, and an unreviewed row keeps its alert — a behaviour the same document describes two sections earlier. The estimate was modelling a pipeline that does not exist. A composed estimate is only as good as your model of your own system. |
| 14 | Two documented replay commands reproduced nothing, and one of them failed *silently*. The LLM cache key covers the model id; both `benchmark_llm` and `pipeline` had been measured on whichever model still had free-tier quota that day, while their module defaults named another. `python -m project_b.benchmark_llm` failed all 28 cells. `python -m project_b.pipeline` was worse: it printed a complete three-stage pipeline result having made **zero** LLM calls. | Running the commands printed in `RESULTS_B.md` §1 exactly as written, rather than the `run_all.py` stage that happened to pin the models. | The submission rule the brief is strictest about — "a single command reproduces every number you report" — was false for the two commands that matter most, and the pipeline's failure mode published a two-stage result as a three-stage one. `run_all.py` hid it by pinning the models in a third place, so the repository had three disagreeing records of which model a measurement used. Both modules now read the model back out of the committed artifact, and `run_all.py` pins nothing; a run that made no calls is never inherited, so one bad replay cannot poison the next. |
| 15 | Every cached LLM cell reported `seconds = 0`, so the LLM family had **no** throughput figure and `$0.00` per million rows — two of the five measurements Task 4 asks for, missing from 12 of 36 cells, in a document whose status table said all 36 were measured. | Reading the brief's Task 4 list against `benchmark_llm.json` field by field, instead of against the summary table. | The absence looked like a zero rather than a gap, which is the failure mode this repository is otherwise careful about. The latency had been recorded in `common/logs/api_calls.jsonl` all along, so nothing had to be estimated: `llm_client` now stores it in the cache entry beside the response (never inside it, so no checksum moves), and `common/backfill_cache_latency.py` recovered the existing 184 of 186 entries by joining on `request_id`. The 2 that would not join carry no latency rather than a zero. |
| 16 | **The sharpest one, and it went the other way.** The pipeline's stage 3 was justified by the per-type figures in §8 and §9 — an LLM adjudicating what a tautological cheap check flagged. Measured against a `no_llm` arm on the same batches, it makes the pipeline *worse*: (j) 1.000 → 0.981, (l) 1.000 → 0.995, every false-positive count unchanged, $0.3808 per million rows spent. Classifying the 70 rejected rows against the labels: 15 were real defects the model threw away and **0** were genuine false alarms. | Asking what the floor was. There was no arm with the LLM switched off, so "the LLM adjudicates" had never been tested against "there is no LLM". | Type (k) was already removed from stage 3 on the same kind of evidence, which is what prompted the question for the other two. The cause turned out to be the benchmark, not the model: §4's clean baseline is built by *excluding* every row the 12 checks fire on, so the rows adjudication exists for were gone before any corruption was injected — and §9b's raw-data experiment, where the regexes raise 40 of 40 false alarms and the model 0, says those rows are 112,123 of the real year. Two measurements, flatly disagreeing. Both are now published, the decision matrix marks (j) and (l) **contested**, and the missing piece — a baseline that keeps the hard cases — is the first entry in what I would build next. A per-type justification is not a pipeline justification. |

## The one the brief asks for: where the AI was wrong, and how it was caught

The brief asks for one place. This is the one worth telling, because of how it
was found rather than what it was.

**What was wrong.** `run_all.py` built the Project B pipeline stage like this:

```python
*(["--live-llm"] if live else ["--live-llm"]),
```

Both branches of the conditional are identical. The flag was passed
unconditionally, so **every** run of `run_all.py` made live Gemini calls —
including the default run that this repository's own module docstring promises
makes none and needs no API key. Three consequences, in rising order of
seriousness: it leaked three free-tier calls per run; it would have given any
grader without a `GEMINI_API_KEY` an `AuthError` on a stage documented as
working without one; and it falsified the single loudest claim the repository
makes about itself.

**How it was caught.** Not by reading the code — that line survived several
readings, because it scans as a normal conditional and the eye supplies the
`[]` it expects to see in the else branch. It was caught by **counting**.
Free-tier quota is 20 calls per model per day, so the day's spend had to be
tracked to plan what could still be measured. Totalling
`common/logs/api_calls.jsonl` by model showed 14 live calls against
`gemini-3.1-flash-lite` — a model that had been called deliberately exactly
once. The arithmetic did not work, and the only way to spend 13 calls nobody
had asked for was for something to be calling the API that claimed not to be.

The log itself is gitignored — it grows on every run — so the entries that
reached the network are committed as `common/logs/sample_api_calls.jsonl`, with
the selection rule and a command to re-count the tally in
`common/logs/README.md`. Read it with its date in mind: later runs kept
appending, so the committed sample shows 48 calls on that model for that day,
not the 14 this was found at. The reading was a moment, not a total.

**What was underneath it.** Chasing why those calls never came back as cache
hits found a second bug. The type (k) LLM sample was seeded with
`abs(hash(batch_id))`, and Python salts `str` hashing per process, so the
"seeded" sample was different on every run. Printing the same expression three
times gave three different values. That meant the sample was never
reproducible — in a repository whose entire claim is that one command
reproduces every number — and, because the cache key covers the prompt and the
prompt carries the sampled rows, that stage could never replay. Every run
spent calls writing cache entries the next run would not use.

**What changed as a result.** A guarantee that nothing measures is not a
guarantee. "Makes no network calls" was asserted in a docstring and never
checked, so it was free to become false. It is now checked the way it is
claimed: the live-call count in the log is compared before and after a default
run, and the answer has to be zero. The same reasoning applies to the
reproducibility claim — the pipeline's figures are now verified by running it
live, then running it again offline and diffing, rather than by asserting that
replay works.

**Attribution, since it matters here.** The table above was compiled by the
agent that wrote most of this code, which is the wrong author for a section
about its own mistakes. This find is reported the same way: it surfaced during
an agent-assisted audit, from a quota count rather than a code review. The
honest lesson is not "read your code more carefully" — the line had been read.
It is that an agent writes plausible code faster than anyone can review it, so
the defence that actually worked was insisting every figure carry a
denominator. An impossible number is visible in a way that a subtly wrong
function is not.

## What I would tell a reviewer about using an agent here

Two things that are true and not flattering.

**The agent is fast enough to outrun your ability to check it.** Most of the
sixteen errors above were found by reading numbers, not by reading code — the
code all looked reasonable. The defence that worked was insisting that every
figure carry a denominator and a status label, because an impossible number is
visible in a way that a subtly wrong function is not.

**It will happily measure the wrong thing well.** Items #2, #13, #14, #15 and
#16 are cases where the code was fine and the *measurement* was wrong in the
flattering direction: determinism read through a cache that supplied the
determinism; a composed estimate of 0.30 for a pipeline that measures 0.696; two
replay commands that reproduced nothing, one of them printing a three-stage
result from zero LLM calls; an absent latency reported as $0.00; and stage 3
justified per type with no arm that switched it off. #12 belongs beside them —
a per-process hash seed meant the "seeded" sample was never the same twice.

Worth separating from those: #5, #6 and #8 were also measurement bugs, but they
ran *against* the repository — a detector scored as missing a corruption that
was never made, and one reporting a defect the pipeline itself had introduced.
Those surface on their own, because a number that makes your work look bad gets
investigated. The flattering ones are the dangerous half, and the only thing
that caught them was arithmetic that refused to add up — which is why
`project_b/injector.py` keeps ground truth in a separate table, why every
corruption is checked by an independent oracle, and why #16 exists at all: the
question "what is the floor?" had never been asked.
