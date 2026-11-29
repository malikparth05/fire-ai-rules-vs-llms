#!/usr/bin/env python3
"""The one command: reproduce every number this repository reports.

    python run_all.py              # no network, no API key needed
    python run_all.py --fast       # skips the two full-year passes over 3.2 M rows
    python run_all.py --live       # real Gemini calls; spends free-tier quota

What "reproduce" means here, precisely
--------------------------------------

A default run makes **no network calls**. Project A's LLM implementations and
Project B's LLM family replay the committed on-disk cache; a cache miss raises
rather than silently reaching the API, so a replay can never be mistaken for a
fresh benchmark. Latency from a replay is reported in its own field and never
mixed with live latency.

Three things a default run cannot reproduce, and it says so rather than
printing a number anyway:

1.  **The 3.2 M-row NYC 311 extract is not in the repository** — it is 230 MB
    and re-downloadable. Without it, Project B's profile, clean baseline,
    reference tables and benchmark are skipped, and the command to fetch the
    data is printed. The committed artifacts in `project_b/results/` are the
    evidence for those numbers; this script verifies it can regenerate them
    when the data is present.
2.  **Implementation B's FY 2024-25 figures.** Making the prompt pack
    year-aware changed the prompt text, and the cache key covers the prompt, so
    those responses no longer replay. That is the cache key working correctly:
    a changed prompt is a different experiment. Those figures are reproducible
    from commit `24856fc`, and the runs behind them are archived in
    `project_a/results_archive/`.
3.  **Implementation C** returns `config_error` until a human approves the
    LLM-compiled rules. That is deliberate — no tool here, and no agent working
    here, may set that flag — and it is listed as incomplete at the end of
    every run.

The 30-case check against the Income Tax Department's official calculator
**has been run** (2026-11-29, 57 of 60 regime figures exact). It is an external
observation, so a default run cannot repeat it; what `A-calculator-check` does
is recompute this repo's side of every row from `rules_engine` and re-compare
against the readings in `project_a/calculator_check/results.csv`. If the engine
drifts, the stage reports a new divergence rather than replaying an old pass.

Every stage reports `passed`, `failed`, `skipped` or `not_completed` with a
reason. The run ends with an explicit list of every experiment that is not
complete, because a summary that only shows what worked is not an honest
summary. `EXPERIMENT_MANIFEST.json` records the environment, the seeds, the
model ids, the source hashes and the status of every stage.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RUNS_DIR = ROOT / "project_a" / "runs"
MANIFEST = ROOT / "EXPERIMENT_MANIFEST.json"
RAW_DIR = ROOT / "project_b" / "data" / "raw"
CLEAN_DIR = ROOT / "project_b" / "data" / "clean"
RESULTS_B = ROOT / "project_b" / "results"

DOWNLOAD_HINT = "python -m project_b.data.download   # ~3.2 M rows, ~90 min, resumable"


# ---------------------------------------------------------------------------
# Known incomplete experiments, declared rather than discovered
# ---------------------------------------------------------------------------

KNOWN_INCOMPLETE = [
    {
        "id": "A1-hra-not-independently-checked",
        "what": "Rule 2A's HRA arithmetic, checked against a third party",
        "status": "known_weakness",
        "why": (
            "The official calculator's Advance tab takes 'Net Salary Income' - "
            "salary after exempt allowances - and has no field for an HRA "
            "exemption. On the four HRA cases the figure entered therefore "
            "already contained this repo's own Rule 2A result."
        ),
        "consequence": (
            "The other 26 cases are independently checked; HRA itself is still "
            "only agreement between the engine and tests/oracle.py. The "
            "commission question in ASSUMPTIONS.md 11.2 is untested because no "
            "worksheet case uses commission."
        ),
    },
    {
        "id": "A2c-compiled-rules-defects",
        "what": "Implementation C's two accepted defects",
        "status": "known_weakness",
        "why": (
            "The compiled rules were approved by a named human on 2026-11-29 "
            "and Implementation C now answers from them, at 97.58% (FY "
            "2024-25) and 97.62% (FY 2025-26). Two groups were accepted "
            "UNCORRECTED: section_80d compiled senior_citizen_age as 18 "
            "against s.80D(4)'s 'sixty', and hra compiled only the four "
            "cities Rule 2A names. Both are recorded in approval.json with a "
            "ruling."
        ),
        "consequence": (
            "C returns a wrong figure with no error on four cases per year, "
            "which is the point: patching the compiler's output would delete "
            "the evidence for why the human-approval gate exists. C is a "
            "measurement of what an LLM produces from the statute, not a "
            "second production engine. The approval also records that it was "
            "given on the basis of the review summary and the named defects, "
            "not a group-by-group rederivation."
        ),
    },
    {
        "id": "A4-B-fy2024-25-sample-size",
        "what": "Implementation B's FY 2024-25 figures, at full sample size",
        "status": "known_weakness",
        "why": (
            "B's FY 2024-25 run now replays in this tree rather than only "
            "from an archive, but on a thin sample. The re-run was cut short "
            "by the free tier: 10 cases attempted, 3 answered before the "
            "daily cap. The cap counts failed attempts too, so 503s and read "
            "timeouts earlier in the day had already spent most of it."
        ),
        "consequence": (
            "The in-tree figure is 100% rupee-exact over 3 answered cases at "
            "a 30% answer rate - directionally the same as the archived "
            "20-case run (100% over 12, 60% answer rate) but with a far wider "
            "error bar. RESULTS_A.md section 1 quotes the archived run as the "
            "better-powered measurement and names both. The fuller run is at "
            "project_a/results_archive/"
            "benchmark_fy2024_25_B_gemini-4-hydrogen.json."
        ),
    },
    {
        "id": "A3-parser-sample-size",
        "what": "The parser measured on all 50 descriptions rather than 19",
        "status": "known_weakness",
        "why": (
            "The free tier allows 20 calls per model per day and one was spent "
            "probing which models still answer, so the re-measurement ran on 19 "
            "of the 50 descriptions, stratified to keep the extract/clarify and "
            "English/Hinglish proportions of the full set."
        ),
        "consequence": (
            "The parser's rates carry a wide error bar: 100% correct "
            "clarification is 11 of 11 clarify cases, not 30 of 30. The "
            "remaining 31 descriptions have never been put to a model."
        ),
    },
    {
        "id": "B5-pipeline-llm-stage-model",
        "status": "known_weakness",
        "what": "The hybrid pipeline's stage 3, measured on one flash-lite model only",
        "why": (
            "Stage 3's two remaining types, (j) and (l), were measured on "
            "gemini-3.1-flash-lite - the model that still had free-tier quota "
            "when the run was made, not one chosen for the task. The reasoning "
            "models were exhausted by Project A. A stronger model would "
            "adjudicate better and cost more; neither direction is measured."
        ),
        "consequence": (
            "The published LLM cost of $0.3808 per million rows and the "
            "adjudication quality behind (j)'s 0.981 and (l)'s 0.995 catch "
            "rates both belong to this one model. The cost scales with the "
            "model's token price - RESULTS_B.md section 9 gives the per-model "
            "rates - and the detection figures are a lower bound. The "
            "ROUTING conclusions do not depend on the model: (k) was dropped "
            "from stage 3 because it reached 0 rows no cheap stage had already "
            "flagged, which is structural and holds for any model."
        ),
    },
    {
        "id": "B6-adjudication-has-no-benchmark",
        "status": "known_weakness",
        "what": "A benchmark on which stage 3's adjudication could justify itself",
        "why": (
            "results/pipeline.json now measures three stage-3 routings on the "
            "same batches - off, the shipped (j)+(l), and the wider "
            "(j)+(k)+(l) - and the measurement says stage 3 makes the "
            "pipeline WORSE: (j) 1.000 -> 0.981, (l) 1.000 -> 0.995, every "
            "false-positive count unchanged, $0.3808 per million rows spent. "
            "Classifying the 70 rejected rows against the labels shows why: "
            "15 were real defects the model threw away and ZERO were genuine "
            "false alarms. The cause is the benchmark, not the model - the "
            "clean baseline is built by EXCLUDING every row the 12 checks "
            "fire on, so the rows adjudication exists for were removed before "
            "any corruption was injected."
        ),
        "consequence": (
            "Stage 3 ships on the strength of the section 9b raw-data "
            "experiment alone (regexes 40/40 false alarms on the city's own "
            "phone numbers against the model's 0/40, over 112,123 real rows), "
            "and the injected benchmark contradicts it. Both are published. "
            "What is MISSING is a second baseline that keeps the hard cases - "
            "institutional phone numbers, rare-but-valid complaint/descriptor "
            "pairs, ZIPs that straddle two boroughs - on which the three arms "
            "could be re-run and adjudication either justified or deleted. "
            "Until that exists, $0.3808 per million rows is a bet backed by "
            "one 50-row experiment, and RESULTS_B.md section 10 says so."
        ),
    },
    {
        "id": "B4-llm-model-substitution",
        "what": "The LLM family measured on the intended reasoning model",
        "status": "not_completed",
        "why": (
            "The reasoning model's daily quota was exhausted by Project A and "
            "gemini-4-hydrogen returned 503 UNAVAILABLE, so the 12 LLM cells "
            "were measured on flash-lite models — chosen by what had quota "
            "left, not by what suits the task."
        ),
        "consequence": (
            "Every LLM figure in RESULTS_B.md section 9 is a lower bound on "
            "what the family can do."
        ),
    },
]


# ---------------------------------------------------------------------------
# Stages
# ---------------------------------------------------------------------------

@dataclass
class Stage:
    id: str
    what: str
    command: list[str] | None = None
    needs_raw: bool = False
    needs_clean: bool = False
    slow: bool = False
    writes: tuple[str, ...] = ()
    # Filled in by the runner.
    status: str = "pending"
    reason: str = ""
    seconds: float = 0.0
    tail: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "what": self.what,
            "command": " ".join(self.command) if self.command else None,
            "status": self.status,
            "reason": self.reason,
            "seconds": round(self.seconds, 2),
            "writes": list(self.writes),
            "output_tail": self.tail[-600:] if self.tail else "",
        }


def build_stages(live: bool, fast: bool) -> list[Stage]:
    py = sys.executable
    live_flag = ["--live"] if live else []
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    return [
        Stage(
            id="A-tests",
            what="Project A test suite (statute, three implementations, parser)",
            command=[py, "-m", "pytest", "project_a/tests", "-q"],
        ),
        Stage(
            id="B-tests",
            what="Project B test suite (injector oracles, detectors, pipeline)",
            command=[py, "-m", "pytest", "project_b/tests", "-q"],
        ),
        Stage(
            id="A-benchmark-2024-25",
            what="Project A benchmark, FY 2024-25 (A on all cases, B and C from cache)",
            command=[
                py, "project_a/benchmark.py", "--fy", "2024-25",
                # Implementation B's cached FY 2024-25 experiment is a 10-case
                # sample: the free tier ran out partway through, so 3 of the
                # 10 produced a figure. Asking for 20 here would attempt ten
                # cases no model has ever seen and report them as failures.
                "--sample", "10",
                # The cache key covers the model id, so the model that
                # produced the cached responses has to be named here or every
                # one of them is a miss and B reports not_completed.
                "--llm-model", "gemini-4-hydrogen",
                # The parser's cached experiment is 19 descriptions, not 20:
                # one of the day's 20 free-tier calls went on probing which
                # models still answer. Asking for 20 here would add a case no
                # model has ever seen and report it as a failed parse.
                "--parser-sample", "19",
                # Write the CANONICAL artifact, not only a stamped per-run
                # copy. DECISION_MATRIX row A3 and RESULTS_A section 0 both
                # cite project_a/benchmark_results.json, and RESULTS_A line 4
                # promises `python run_all.py` regenerates its figures. While
                # this stage wrote only to runs/ (gitignored), the committed
                # file was never refreshed: it still recorded C as
                # not_completed, from before the approval, and contradicted
                # the 97.58% the documents report.
                "--out", "project_a/benchmark_results.json",
                *live_flag,
            ],
            writes=("project_a/benchmark_results.json",),
        ),
        Stage(
            id="A-benchmark-2025-26",
            what="Project A benchmark, FY 2025-26 (the law-change year)",
            command=[
                py, "project_a/benchmark.py", "--fy", "2025-26",
                # The same three arguments the FY 2024-25 stage above explains,
                # and for the same reasons. Without them this stage ran the
                # default model against a cache keyed on another one, so B
                # reported not_completed and the parser raised CacheMiss on
                # NL-032 - while the stage still exited 0 and the
                # INCOMPLETE EXPERIMENTS list, being hand-written, said
                # nothing about it. RESULTS_A's FY 2025-26 figures were
                # therefore not reproducible by the one command.
                "--sample", "20",
                "--llm-model", "gemini-3.1-flash-lite",
                "--parser-sample", "19",
                "--out", "project_a/benchmark_results_2025_26.json",
                *live_flag,
            ],
            writes=("project_a/benchmark_results_2025_26.json",),
        ),
        Stage(
            id="A-law-change",
            what="Task 5 silent-failure experiment: FY 2025-26 inputs through the old engine",
            command=[py, "project_a/law_change_report.py"],
            writes=("project_a/law_change_results.json",),
        ),
        Stage(
            id="A-calculator-check",
            what="Task 1: re-derive the 30-case comparison against the official calculator",
            command=[py, "project_a/calculator_check/verify.py"],
        ),
        Stage(
            id="B-profile",
            what="Project B Task 1: profile the raw 2023 extract (21 findings)",
            command=[py, "-m", "project_b.profile"],
            needs_raw=True,
            slow=True,
            writes=("project_b/results/profile_raw.json", "project_b/results/profile_raw.md"),
        ),
        Stage(
            id="B-clean",
            what="Project B clean baseline (27 named checks) and the schema contract",
            command=[py, "-m", "project_b.clean"],
            needs_raw=True,
            slow=True,
            writes=("project_b/results/clean_report.json", "project_b/data/clean/"),
        ),
        Stage(
            id="B-reference",
            what="Reference tables learned from the clean reference split only",
            command=[py, "-m", "project_b.reference"],
            needs_clean=True,
            writes=("project_b/reference/reference_tables.json",),
        ),
        Stage(
            id="B-injector-self-check",
            what="Project B Task 2: all 12 corruptions on a real clean batch",
            command=[py, "-m", "project_b.injector", "--self-check"],
            needs_clean=True,
            writes=("project_b/results/injector_self_check.json",),
        ),
        Stage(
            id="B-benchmark",
            what="Project B Task 4: 24 cells (rules, statistics) at two injection rates",
            command=[
                py, "-m", "project_b.benchmark", "--batches", "3",
                "--batch-size", "5000", "--rates", "0.02,0.20",
            ],
            needs_clean=True,
            writes=("project_b/results/benchmark.json",),
        ),
        Stage(
            id="B-benchmark-llm",
            what="Project B Task 4: the 12 LLM cells, replayed from the committed cache",
            command=[
                py, "-m", "project_b.benchmark_llm",
                # No --deep-model / --probe-model here on purpose. They used to
                # be pinned in this file, which made run_all.py a SECOND place
                # the models were recorded: the module default said one thing,
                # the committed artifact another, and this file a third. A
                # replay that disagrees with the artifact it is replaying
                # misses the cache entirely, and the per-module command printed
                # in RESULTS_B.md did exactly that - all 28 cells failed.
                # The module now reads the models back out of
                # results/benchmark_llm.json, so the artifact is the single
                # source of truth and both commands reproduce it.
                *live_flag,
            ],
            needs_clean=True,
            writes=("project_b/results/benchmark_llm.json",),
        ),
        Stage(
            id="B-pipeline",
            what="Project B Task 5: the hybrid pipeline end to end",
            command=[
                py, "-m", "project_b.pipeline", "--batches", "3",
                # --llm-model is likewise not pinned here; the module reads it
                # from results/pipeline.json. Pinned, this stage and the
                # documented per-module command could disagree, and the
                # pipeline's failure mode was the worse of the two: a cache
                # miss there does not fail the run, it prints a complete
                # three-stage result that made zero LLM calls.
                #
                # Both branches of this used to pass --live-llm, so a DEFAULT
                # run made live API calls while the module docstring promised
                # it made none. It also leaked three free-tier calls per run
                # that could never be replayed: the cache key covers the
                # prompt, the prompt carries the sampled rows, and the sample
                # differs run to run, so every entry it wrote was a miss next
                # time. Worse, a grader with no GEMINI_API_KEY hit an AuthError
                # on a stage documented as needing no key.
                *(["--live-llm"] if live else []),
            ],
            needs_clean=True,
            writes=("project_b/results/pipeline.json",),
        ),
        Stage(
            id="B-experiment-pii",
            what="The personal-data discrimination experiment (city hotline vs tenant)",
            command=[
                py, "-m", "project_b.experiment_pii",
                "--model", "gemini-3.1-flash-lite",
                # Was a hardcoded --live. It never actually leaked calls,
                # because the committed cache covered every prompt and a hit
                # returns before the network is touched — but that is luck,
                # not a guarantee: one cache miss here would have reached the
                # API on a default run and given a grader with no key an
                # AuthError. Found by the test that now pins this.
                *live_flag,
            ],
            needs_raw=True,
            needs_clean=True,
            writes=("project_b/results/experiment_pii.json",),
        ),
        Stage(
            id="B-report",
            what="Regenerate RESULTS_B.md from the artifacts",
            command=[py, "-m", "project_b.report"],
            writes=("RESULTS_B.md",),
        ),
        Stage(
            id="decision-matrix",
            what="Regenerate DECISION_MATRIX.md from both projects' artifacts",
            command=[py, "decision_matrix.py"],
            writes=("DECISION_MATRIX.md",),
        ),
    ]


# ---------------------------------------------------------------------------
# Environment capture
# ---------------------------------------------------------------------------

def sha256_of(path: Path) -> str | None:
    if not path.exists() or path.is_dir():
        return None
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def git_state() -> dict:
    def run(*args: str) -> str:
        try:
            return subprocess.run(
                ["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=30
            ).stdout.strip()
        except Exception:
            return ""

    dirty = run("status", "--porcelain")
    return {
        "commit": run("rev-parse", "HEAD"),
        "branch": run("rev-parse", "--abbrev-ref", "HEAD"),
        "dirty": bool(dirty),
        "dirty_paths": [line[3:] for line in dirty.splitlines()[:20]],
    }


def package_versions() -> dict:
    from importlib import metadata

    wanted = [
        "google-genai", "PyYAML", "pandas", "pyarrow", "numpy",
        "scikit-learn", "requests", "python-dotenv", "pytest", "pypdf",
    ]
    out = {}
    for name in wanted:
        try:
            out[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            out[name] = "NOT INSTALLED"
    return out


def hardware() -> dict:
    info = {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "python": platform.python_version(),
        "python_executable": sys.executable,
    }
    if sys.platform == "darwin":
        for key, label in (
            ("hw.model", "model"),
            ("hw.memsize", "memory_bytes"),
            ("hw.ncpu", "cpus"),
        ):
            try:
                info[label] = subprocess.run(
                    ["sysctl", "-n", key], capture_output=True, text=True, timeout=10
                ).stdout.strip()
            except Exception:
                pass
    return info


def seeds_and_models() -> dict:
    from common import llm_client
    from project_b import clean as clean_mod
    from project_b import injector
    from project_b import benchmark_llm, reference as reference_mod

    return {
        "seeds": {
            "injector_default": injector.DEFAULT_SEED,
            "llm_sample_seed": benchmark_llm.SAMPLE_SEED,
            "split_rule": clean_mod.REFERENCE_SHARE_PCT,
            "stats_random_state": __import__(
                "project_b.detectors.stats_ml", fromlist=["RANDOM_STATE"]
            ).RANDOM_STATE,
        },
        "thresholds": {
            "reference_min_pair_rows": reference_mod.MIN_PAIR_ROWS,
            "zip_borough_min_agreement": clean_mod.ZIP_BOROUGH_MIN_AGREEMENT,
            "default_batch_size": clean_mod.DEFAULT_BATCH_SIZE,
        },
        "models": {
            "reasoning_default": llm_client.DEFAULT_MODEL_REASONING,
            "bulk_default": llm_client.DEFAULT_MODEL_BULK,
            "temperature": llm_client.LLMConfig().temperature,
            "max_output_tokens": llm_client.LLMConfig().max_output_tokens,
            "min_interval_s": llm_client.LLMConfig().min_interval_s,
            "max_retry_wait_s": llm_client.LLMConfig().max_retry_wait_s,
            "measured_free_tier_limits": {
                "requests_per_minute_per_model": 5,
                "requests_per_day_per_model": 20,
                "source": "the API's own 429 bodies, 2026-11-28; not published in the docs",
            },
            "pricing_retrieved": llm_client.PRICING[
                llm_client.DEFAULT_MODEL_REASONING
            ].retrieved,
            "pricing_source": llm_client.PRICING[
                llm_client.DEFAULT_MODEL_REASONING
            ].source_url,
        },
    }


def dataset_state() -> dict:
    meta_path = RAW_DIR / "METADATA.json"
    out: dict = {"raw_present": meta_path.exists()}
    if meta_path.exists():
        meta = json.loads(meta_path.read_text())
        out.update(
            {
                "dataset_id": meta.get("dataset_id"),
                "where": meta.get("where"),
                "rows_downloaded": meta.get("rows_downloaded"),
                "rows_reported_by_socrata": meta.get("rows_reported_by_socrata"),
                "is_full_extract": meta.get("is_full_extract"),
                "retrieved_at_utc": meta.get("retrieved_at_utc"),
                "dataset_rows_updated_at": meta.get("dataset_rows_updated_at"),
                "parts": len(meta.get("parts", [])),
            }
        )
    clean_report = RESULTS_B / "clean_report.json"
    if clean_report.exists():
        report = json.loads(clean_report.read_text())
        out["clean_rows_out"] = report.get("rows_out")
        out["clean_retention_pct"] = report.get("retention_pct")
    return out


def source_hashes() -> dict:
    out: dict = {}
    sources_meta = ROOT / "project_a" / "sources" / "METADATA.json"
    if sources_meta.exists():
        out["project_a_sources_metadata_sha256"] = sha256_of(sources_meta)
    for config in sorted((ROOT / "project_a" / "config").glob("*.yaml")):
        out[f"config/{config.name}"] = sha256_of(config)
    for path in (
        ROOT / "project_b" / "reference" / "reference_tables.json",
        ROOT / "project_b" / "reference" / "schema_contract.json",
        ROOT / "project_b" / "data" / "clean" / "zip_to_borough.json",
    ):
        if path.exists():
            out[str(path.relative_to(ROOT))] = sha256_of(path)
    return out


def cache_state() -> dict:
    cache_dir = ROOT / "common" / "cache"
    entries = list(cache_dir.glob("*.json")) if cache_dir.exists() else []
    return {
        "committed_cache_entries": len(entries),
        "note": (
            "A default run replays these and makes no network call. A cache miss "
            "raises CacheMiss rather than reaching the API, so a replay can never "
            "be presented as a live benchmark."
        ),
    }


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

def run_stage(stage: Stage, *, dry_run: bool) -> None:
    if stage.needs_raw and not (RAW_DIR / "METADATA.json").exists():
        stage.status = "skipped"
        stage.reason = (
            "the 3.2 M-row NYC 311 extract is not present (230 MB, gitignored). "
            f"Fetch it with:  {DOWNLOAD_HINT}"
        )
        return
    if stage.needs_clean and not list((CLEAN_DIR / "benchmark").glob("*.parquet")):
        stage.status = "skipped"
        stage.reason = (
            "the clean baseline has not been built. Run the B-clean stage first "
            "(it needs the raw extract)."
        )
        return
    if dry_run:
        stage.status = "skipped"
        stage.reason = "--dry-run"
        return

    started = time.perf_counter()
    print(f"\n=== {stage.id}: {stage.what}")
    print(f"    $ {' '.join(stage.command or [])}")
    try:
        completed = subprocess.run(
            stage.command or [],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=7200,
        )
    except subprocess.TimeoutExpired:
        stage.status = "failed"
        stage.reason = "timed out after 2 hours"
        stage.seconds = time.perf_counter() - started
        return
    stage.seconds = time.perf_counter() - started
    stage.tail = (completed.stdout or "") + (completed.stderr or "")
    if completed.returncode == 0:
        stage.status = "passed"
    else:
        stage.status = "failed"
        stage.reason = f"exit code {completed.returncode}"
    for line in stage.tail.strip().splitlines()[-4:]:
        print(f"    | {line[:160]}")
    print(f"    -> {stage.status} in {stage.seconds:.1f}s")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__.splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument(
        "--live", action="store_true",
        help="make real Gemini calls and spend free-tier quota (20/model/day)",
    )
    ap.add_argument(
        "--fast", action="store_true",
        help="skip the two full-year passes over 3.2 M rows (~13 minutes)",
    )
    ap.add_argument("--only", default=None, help="comma-separated stage ids")
    ap.add_argument("--dry-run", action="store_true", help="list the stages and stop")
    a = ap.parse_args(argv)

    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    started = datetime.now(timezone.utc)
    stages = build_stages(live=a.live, fast=a.fast)
    if a.only:
        wanted = {s.strip() for s in a.only.split(",")}
        stages = [s for s in stages if s.id in wanted]

    print(f"run_all.py — {len(stages)} stage(s), live={a.live}, fast={a.fast}")
    if not a.live:
        print("  replay mode: no network calls; LLM stages read the committed cache")

    for stage in stages:
        if a.fast and stage.slow:
            stage.status = "skipped"
            stage.reason = "--fast (this stage makes two passes over 3.2 M rows)"
            print(f"\n=== {stage.id}: skipped (--fast)")
            continue
        run_stage(stage, dry_run=a.dry_run)

    # ---- summary ----
    print("\n" + "=" * 78)
    print(f"{'stage':28s} {'status':14s} {'seconds':>9s}  reason")
    print("-" * 78)
    for stage in stages:
        print(
            f"{stage.id:28s} {stage.status:14s} {stage.seconds:9.1f}  "
            f"{stage.reason[:70]}"
        )

    failed = [s for s in stages if s.status == "failed"]
    skipped = [s for s in stages if s.status == "skipped"]

    print("\n" + "=" * 78)
    print("INCOMPLETE EXPERIMENTS — what this repository does NOT claim")
    print("=" * 78)
    for item in KNOWN_INCOMPLETE:
        print(f"\n[{item['status']}] {item['id']}: {item['what']}")
        print(f"    why: {item['why']}")
        print(f"    consequence: {item['consequence']}")
    if skipped:
        print("\n[skipped in this run]")
        for stage in skipped:
            print(f"    {stage.id}: {stage.reason}")

    manifest = {
        "generated_at_utc": started.isoformat(),
        "finished_at_utc": datetime.now(timezone.utc).isoformat(),
        "invocation": {
            "argv": sys.argv,
            "live": a.live,
            "fast": a.fast,
            "network_calls_made": a.live,
        },
        "git": git_state(),
        "environment": hardware(),
        "packages": package_versions(),
        "seeds_thresholds_models": seeds_and_models(),
        "dataset": dataset_state(),
        "source_and_config_hashes": source_hashes(),
        "cache": cache_state(),
        "stages": [stage.to_dict() for stage in stages],
        "known_incomplete": KNOWN_INCOMPLETE,
        "summary": {
            "passed": sum(1 for s in stages if s.status == "passed"),
            "failed": len(failed),
            "skipped": len(skipped),
        },
    }
    MANIFEST.write_text(json.dumps(manifest, indent=2) + "\n")
    print(f"\nManifest -> {MANIFEST.relative_to(ROOT)}")

    if failed:
        print(f"\n{len(failed)} stage(s) FAILED: {', '.join(s.id for s in failed)}")
        return 1
    print("\nAll stages that could run, ran.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
