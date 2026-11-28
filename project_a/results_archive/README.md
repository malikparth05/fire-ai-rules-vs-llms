# results_archive — the runs RESULTS_A.md actually quotes

`benchmark_results.json` holds whichever invocation wrote it last. The figures
in `RESULTS_A.md` come from several different runs, because the free tier
allows 20 requests per model per day and no single run could carry them all.
Those runs are archived here so every quoted number has a file behind it.

| File | What it is |
|---|---|
| `benchmark_fy2024_25_B_gemini-4-hydrogen.json` | Implementation B, FY 2024-25, 20-case sample on `gemini-4-hydrogen`: 12 answered, 12/12 rupee-exact |
| `benchmark_fy2025_26_B_gemini-3.1-flash-lite.json` | Implementation B, FY 2025-26, same 20 cases on `gemini-3.1-flash-lite`: 20 answered, 35% exact |
| `benchmark_fy2024_25_parser_gemini-3.5-flash-lite.json` | The parser, 20 of 50 plain-language cases on `gemini-3.5-flash-lite`: 88.57% field extraction, 0 failed parses. This is the run from commit `cf641fa`; the parser's sampled case ids are in it, which is where RESULTS_A.md §3 points |

## Why Implementation B and the parser cannot simply be replayed today

Making the prompt pack year-aware changed the prompt text — passage labels now
name the assessment year. The cache key covers the prompt, so those edits
invalidated every cached Implementation B response for FY 2024-25. That is the
cache key doing its job: a changed prompt is a different experiment and must
not silently reuse the old answer.

The same applies to the parser, for the same reason and with the same date:
its prompt changed too, so a replay in the current tree reports
`NOT COMPLETED - every parse failed (CacheMiss)` rather than 88.57%.

The consequence is honest and worth stating: **B's FY 2024-25 figures are
reproducible from commit `24856fc` and the parser's from `cf641fa`, not from
the current tree.** Re-running either against the current prompt would cost 20
calls of quota each, and the result would be a different experiment.

`run_all.py` writes one results file per run into `project_a/runs/` rather
than overwriting a single file, and lists both of these as incomplete at the
end of every run.
