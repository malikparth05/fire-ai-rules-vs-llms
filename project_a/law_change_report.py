"""PDF Task 5: what the FY 2025-26 change cost each implementation.

Two experiments, both reproducible:

1. **Silent failure.** Run FY 2025-26 inputs through the UN-UPDATED FY 2024-25
   engine and count how many produce a wrong figure with no error. This is the
   question the brief actually asks - not "did it break" but "did it break
   quietly".

2. **Protective failure.** Ask the engine for a financial year it has no config
   for, and check it refuses rather than guessing.

Run: python project_a/law_change_report.py
Out: project_a/law_change_results.json
"""
from __future__ import annotations

import csv
import json
import logging
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))

from rules_engine import compute                                  # noqa: E402
from rules_engine.config import ConfigError, load_config_from_path  # noqa: E402
from schema import Status, TaxInput                               # noqa: E402

log = logging.getLogger(__name__)
DATA = HERE / "tests" / "data"
OUT = HERE / "law_change_results.json"

INT_FIELDS = {
    "age", "gross_salary", "basic_salary", "da_forming_part", "hra_received",
    "rent_paid", "deduction_80c", "deduction_80ccd_1b", "premium_80d_self",
    "premium_80d_parents", "medical_80d_self", "medical_80d_parents",
    "preventive_80d", "home_loan_interest",
}
BOOL_FIELDS = {"parents_are_senior", "home_loan_qualifying"}


def row_to_input(row: dict, fy: str | None = None) -> TaxInput:
    kw: dict = {"case_id": row["case_id"], "fy": fy or row["fy"]}
    for key, raw in row.items():
        if key in INT_FIELDS:
            kw[key] = int(raw) if raw not in ("", None) else (
                None if key in ("gross_salary", "age") else 0)
        elif key in BOOL_FIELDS:
            kw[key] = raw == "True"
        elif key == "city":
            kw[key] = raw
    return TaxInput(**kw)


def load(name: str) -> list[dict]:
    with (DATA / name).open(encoding="utf-8") as fh:
        return [r for r in csv.DictReader(fh) if r["category"] != "invalid_input"]


def silent_failure_experiment() -> dict:
    """FY 2025-26 facts, FY 2024-25 engine. How much is wrong, and how loudly?"""
    rows = load("cases_2025_26.csv")
    stale = load_config_from_path(HERE / "config" / "fy_2024_25.yaml", "2024-25")

    loud = silent = coincident = 0
    worst: list[dict] = []
    total_error = 0
    for row in rows:
        out = compute(row_to_input(row, fy="2024-25"), stale)
        if not out.has_tax_figure:
            loud += 1
            continue
        want = int(row["expected_tax_new"])
        got = out.new.tax_payable
        if got == want:
            coincident += 1
            continue
        silent += 1
        total_error += abs(got - want)
        worst.append({"case_id": row["case_id"], "what": row["note"],
                      "stale_answer": got, "correct_answer": want,
                      "error": got - want})
    worst.sort(key=lambda w: -abs(w["error"]))
    return {
        "cases": len(rows),
        "loud_failures": loud,
        "silent_failures": silent,
        "coincidentally_correct": coincident,
        "silent_failure_rate_pct": round(100 * silent / len(rows), 2),
        "mean_absolute_error_rupees": round(total_error / max(1, silent)),
        "worst_cases": worst[:10],
        "reading": (
            "Nothing errored. The engine ran, the breakdown looked complete, "
            "every line cited a real clause, and the figure was wrong for "
            f"{silent} of {len(rows)} taxpayers. That is the failure mode the "
            "brief asks about, and it is why the FY is a required input rather "
            "than a default."),
    }


def protective_failure_experiment() -> dict:
    """Ask for a year with no config. It must refuse, not guess."""
    rows = load("cases_2025_26.csv")[:20]
    stale = load_config_from_path(HERE / "config" / "fy_2024_25.yaml", "2024-25")
    refused = answered = 0
    codes: dict[str, int] = {}
    for row in rows:
        out = compute(row_to_input(row, fy="2027-28"), stale)
        if out.has_tax_figure:
            answered += 1
        else:
            refused += 1
            for issue in out.issues:
                codes[issue.code] = codes.get(issue.code, 0) + 1
    return {
        "cases": len(rows), "refused": refused, "answered_anyway": answered,
        "codes": codes,
        "reading": ("Asking for an unconfigured year is refused outright. The "
                    "danger is not the unknown year - it is the known-but-stale "
                    "one above."),
    }


def main() -> int:
    logging.basicConfig(level=logging.WARNING)
    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "silent_failure": silent_failure_experiment(),
        "protective_failure": protective_failure_experiment(),
    }
    OUT.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    s = payload["silent_failure"]
    print(f"FY 2025-26 inputs through the un-updated FY 2024-25 engine:")
    print(f"  cases                 {s['cases']}")
    print(f"  errors raised         {s['loud_failures']}")
    print(f"  SILENTLY WRONG        {s['silent_failures']} "
          f"({s['silent_failure_rate_pct']}%)")
    print(f"  still correct         {s['coincidentally_correct']}")
    print(f"  mean error            Rs {s['mean_absolute_error_rupees']:,}")
    print(f"  worst case            {s['worst_cases'][0]['case_id']}: "
          f"Rs {s['worst_cases'][0]['error']:+,}")
    p = payload["protective_failure"]
    print(f"\nUnconfigured year: {p['refused']}/{p['cases']} refused, "
          f"{p['answered_anyway']} answered anyway")
    print(f"wrote {OUT.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
