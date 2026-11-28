"""One extra experiment, one API call: can the LLM tell a person's phone
number from the city's own?

Why this is separate from the Task 4 measurement
------------------------------------------------

The benchmark measures type (l) the way the other eleven are measured: inject
synthetic personal data into clean rows and see who finds it. On that test the
regexes score recall 1.000 and precision 1.000, and so does the LLM. Which
makes the LLM look pointless — and that conclusion would be wrong, because the
test does not contain the hard case.

The raw-year profile is where the hard case is. Finding P17: 113,339
personal-data regex hits across the 2023 extract, but only 97 distinct texts
produce them, and 112,123 of the hit rows carry a text that recurs at least
100 times. Those are the city's own numbers — 311, and the agency switchboards
— printed in resolution boilerplate. A regex cannot tell them from a
complainant's mobile, because they are the same shape. **The clean baseline
excludes every one of those rows**, so the benchmark never asks the question.

This experiment asks it: one call, on a sample built from the raw data's own
boilerplate plus injected synthetic personal data, scored as two separate
numbers —

*   **recall** on the injected personal data, and
*   **the false-alarm rate on institutional contact details**, which is the
    number the regexes cannot do anything about.

One call, so the result is an indication and not a rate. It is reported as
such.

Run: `python -m project_b.experiment_pii --live [--model ...]`
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from common import llm_client
from project_b import clean as clean_mod
from project_b import injector
from project_b.clean import CLEAN_DIR, RESULTS_DIR, iter_batches
from project_b.data.download import RAW_DIR, part_paths
from project_b.detectors import llm as llm_family
from project_b.detectors import rules as rules_family
from project_b.detectors.base import Context, load_contract
from project_b.pii import PATTERNS, redact
from project_b.reference import Reference

INSTITUTIONAL_ROWS = 40
INJECTED_ROWS = 10
SAMPLE_SEED = 31415


def institutional_rows(
    wanted: int, raw_dir: Path = RAW_DIR, max_parts: int = 3
) -> pd.DataFrame:
    """Raw rows whose free text carries a contact detail from a recurring template.

    "Recurring" is the test, exactly as in profile finding P17: a contact
    detail that appears in many identical texts is institutional. Here the
    threshold is simply that the text occurs more than once in the rows
    scanned, which on three weeks of data means hundreds of occurrences.
    """
    collected: list[pd.DataFrame] = []
    found = 0
    for path in part_paths(raw_dir)[:max_parts]:
        frame = pd.read_parquet(path)
        text = frame["resolution_description"].fillna("").astype(str)
        hit = pd.Series(False, index=frame.index)
        for pattern in PATTERNS.values():
            hit |= text.str.contains(pattern, regex=True, na=False)
        candidates = frame[hit]
        if candidates.empty:
            continue
        # Keep only texts that recur: those are templates, not personal data.
        counts = candidates["resolution_description"].value_counts()
        recurring = set(counts[counts > 1].index)
        candidates = candidates[
            candidates["resolution_description"].isin(recurring)
        ]
        # One row per distinct template, so the sample is varied rather than
        # forty copies of the same sentence.
        candidates = candidates.drop_duplicates(subset=["resolution_description"])
        collected.append(candidates)
        found += len(candidates)
        if found >= wanted:
            break
    if not collected:
        raise RuntimeError("no institutional contact details found in the raw parts")
    return clean_mod.cast_types(
        pd.concat(collected, ignore_index=True).head(wanted)
    )


def build_sample(
    reference: Reference, clean_dir: Path = CLEAN_DIR, raw_dir: Path = RAW_DIR
) -> tuple[pd.DataFrame, set[int], set[int], dict]:
    """A frame of institutional rows plus rows with injected personal data.

    Returns `(frame, injected_positions, institutional_positions, composition)`.
    """
    batch_id, batch = next(iter_batches("benchmark", batch_size=2_000, clean_dir=clean_dir, max_batches=1))
    injected = injector.inject(
        batch,
        batch_id,
        "personal_data_in_free_text",
        rate=0.02,
        seed=injector.DEFAULT_SEED,
        reference=reference,
    )
    labelled = sorted({int(i) for i in injected.labels["row_index"]})
    rng = np.random.default_rng(SAMPLE_SEED)
    chosen = sorted(
        int(p) for p in rng.choice(labelled, size=min(INJECTED_ROWS, len(labelled)), replace=False)
    )
    with_pii = injected.frame.iloc[chosen].reset_index(drop=True)

    institutional = institutional_rows(INSTITUTIONAL_ROWS, raw_dir=raw_dir)
    institutional = institutional[with_pii.columns]

    frame = pd.concat([with_pii, institutional], ignore_index=True)
    order = rng.permutation(len(frame))
    frame = frame.iloc[order].reset_index(drop=True)

    injected_positions = {
        i for i, original in enumerate(order) if original < len(with_pii)
    }
    institutional_positions = set(range(len(frame))) - injected_positions
    composition = {
        "rows": len(frame),
        "rows_with_injected_personal_data": len(injected_positions),
        "rows_with_institutional_contact_details": len(institutional_positions),
        "institutional_source": "raw 2023 extract, recurring resolution templates",
        "injected_source": "synthetic, reserved values only (555-01xx, RFC 2606 domains)",
        "sample_seed": SAMPLE_SEED,
    }
    return frame, injected_positions, institutional_positions, composition


def run(
    live: bool = False,
    model: str | None = None,
    clean_dir: Path = CLEAN_DIR,
    raw_dir: Path = RAW_DIR,
    out_dir: Path = RESULTS_DIR,
) -> dict:
    started = datetime.now(timezone.utc)
    reference = Reference.load()
    contract = load_contract()
    frame, injected, institutional, composition = build_sample(
        reference, clean_dir=clean_dir, raw_dir=raw_dir
    )
    context = Context.from_contract("experiment:pii", reference, contract)
    positions = list(range(len(frame)))

    # The regexes first, as the baseline. No API call needed.
    rule_alerts = rules_family.BY_TYPE["l"].run(frame, context)
    rule_flagged = {a.row_index for a in rule_alerts if a.row_index is not None}
    rule_result = {
        "recall_on_injected": len(rule_flagged & injected) / max(len(injected), 1),
        "false_alarms_on_institutional": len(rule_flagged & institutional),
        "institutional_rows": len(institutional),
        "false_alarm_rate_on_institutional": len(rule_flagged & institutional)
        / max(len(institutional), 1),
    }

    detector = llm_family.build_detector("l", live=live, model=model)
    llm_result: dict = {"status": "not completed"}
    try:
        alerts = detector.run(
            frame, context, positions=positions, case_id="experiment:pii:discrimination"
        )
        llm_flagged = {a.row_index for a in alerts if a.row_index is not None}
        llm_result = {
            "status": "measured",
            "model": detector.last_usage.get("model"),
            "calls": 1,
            "recall_on_injected": len(llm_flagged & injected) / max(len(injected), 1),
            "false_alarms_on_institutional": len(llm_flagged & institutional),
            "institutional_rows": len(institutional),
            "false_alarm_rate_on_institutional": len(llm_flagged & institutional)
            / max(len(institutional), 1),
            "usage": detector.last_usage,
            "examples": [
                {
                    "row": a.row_index,
                    "was_injected": a.row_index in injected,
                    "reason": a.message[:200],
                    "redacted_text": redact(
                        str(frame["resolution_description"].iat[a.row_index])
                    )[:200]
                    if a.row_index is not None and a.row_index >= 0
                    else None,
                }
                for a in alerts[:8]
            ],
        }
    except llm_client.LLMError as exc:
        llm_result = {
            "status": "not completed",
            "failure": type(exc).__name__,
            "detail": str(exc)[:300],
        }

    report = {
        "generated_at_utc": started.isoformat(),
        "question": (
            "Can the LLM tell personal data from an agency's own contact "
            "details? The regexes cannot: they are the same shape."
        ),
        "live": live,
        "sample": composition,
        "calls": 1,
        "single_call_caveat": (
            "One call. These are indications on one 50-row sample, not rates."
        ),
        "rules_baseline": rule_result,
        "llm": llm_result,
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "experiment_pii.json").write_text(json.dumps(report, indent=2) + "\n")
    print(
        f"Sample: {composition['rows']} rows — "
        f"{composition['rows_with_injected_personal_data']} with injected personal "
        f"data, {composition['rows_with_institutional_contact_details']} with the "
        f"city's own contact details\n"
        f"  regexes: recall {rule_result['recall_on_injected']:.2f}, "
        f"false alarms on institutional rows "
        f"{rule_result['false_alarms_on_institutional']}/"
        f"{rule_result['institutional_rows']} "
        f"({rule_result['false_alarm_rate_on_institutional']:.2f})"
    )
    if llm_result["status"] == "measured":
        print(
            f"  LLM:     recall {llm_result['recall_on_injected']:.2f}, "
            f"false alarms on institutional rows "
            f"{llm_result['false_alarms_on_institutional']}/"
            f"{llm_result['institutional_rows']} "
            f"({llm_result['false_alarm_rate_on_institutional']:.2f})"
        )
    else:
        print(f"  LLM:     not completed ({llm_result.get('failure')})")
    print(f"      -> {out_dir / 'experiment_pii.json'}")
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--live", action="store_true")
    ap.add_argument("--model", default=None)
    ap.add_argument("--clean", type=Path, default=CLEAN_DIR)
    ap.add_argument("--raw", type=Path, default=RAW_DIR)
    ap.add_argument("--out", type=Path, default=RESULTS_DIR)
    a = ap.parse_args(argv)
    run(live=a.live, model=a.model, clean_dir=a.clean, raw_dir=a.raw, out_dir=a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
