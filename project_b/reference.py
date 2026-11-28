"""Reference tables learned from the clean **reference split** only.

Everything here is derived from data, which makes it the opposite of
`project_b/schema.py` (declared constants). Keeping the two apart matters for
reading the results: a detection rate that depends on a learned threshold is a
different claim from one that depends on a rule anybody can read.

The split discipline is the point
---------------------------------

These tables are built from the 40% `reference` split and used to judge the
60% `benchmark` split. Nothing is ever learned from a batch that is scored.
Two consequences, both intended:

*   A complaint/descriptor pair that is valid but rare may be missing from
    `allowed_pairs` simply because it never appeared in the reference split.
    When a detector then flags it in a benchmark batch, that is a **real**
    false alarm and it is counted as one. A table built from all the data
    would have hidden that cost.
*   The injector also reads these tables — it has to, because "a descriptor
    that does not belong to this complaint type" is only definable against
    some notion of which pairs are legitimate. That makes the *rules*
    detector for types (i) and (j) partly tautological, and RESULTS_B.md says
    so: for those two types the informative numbers are the false-alarm rate
    on uncorrupted batches, and how the statistical and LLM families do
    without the table.

Run: `python -m project_b.reference`
"""
from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from project_b import schema
from project_b.clean import CLEAN_DIR, clean_part_paths

REFERENCE_DIR = Path(__file__).resolve().parent / "reference"

# A (complaint_type, descriptor) pair needs at least this many rows in the
# reference split to be treated as legitimate. Set deliberately low: the
# profile found that 15.7% of pairs occur exactly once in a two-week extract
# (finding P14), so a high threshold would throw away genuine rare pairs and
# turn the allowed-pair rule into a false-alarm machine. The cost of a low
# threshold is the mirror image — a corrupted pair that happens to appear five
# times would be accepted — and the benchmark reports both sides.
MIN_PAIR_ROWS = 5

# How many resolution templates to keep per status class.
TEMPLATES_PER_CLASS = 40
MIN_TEMPLATE_ROWS = 20


def _text(series: pd.Series) -> pd.Series:
    return series.fillna("").astype(str)


def build(
    clean_dir: Path = CLEAN_DIR,
    out_dir: Path = REFERENCE_DIR,
) -> dict:
    paths = clean_part_paths("reference", clean_dir)
    if not paths:
        raise FileNotFoundError(
            f"no clean reference parts in {clean_dir} — run `python -m project_b.clean`"
        )
    started = datetime.now(timezone.utc)

    pair_counts: Counter[tuple[str, str]] = Counter()
    descriptor_by_complaint: dict[str, Counter[str]] = defaultdict(Counter)
    complaint_by_descriptor: dict[str, Counter[str]] = defaultdict(Counter)
    category_counts: dict[str, Counter[str]] = defaultdict(Counter)
    agency_rows: Counter[str] = Counter()
    agency_empty: dict[str, Counter[str]] = defaultdict(Counter)
    status_text: dict[str, Counter[str]] = defaultdict(Counter)
    numeric_frames: list[pd.DataFrame] = []
    rows = 0

    for i, path in enumerate(paths, start=1):
        df = pd.read_parquet(path)
        rows += len(df)
        complaint = _text(df["complaint_type"])
        descriptor = _text(df["descriptor"])
        pair_counts.update(zip(complaint, descriptor))
        for c, d in zip(complaint, descriptor):
            descriptor_by_complaint[c][d] += 1
            complaint_by_descriptor[d][c] += 1
        for col in schema.CATEGORICAL_COLUMNS:
            category_counts[col].update(_text(df[col]))
        agency = _text(df["agency"])
        agency_rows.update(agency)
        for col in ("location_type", "city", "community_board", "resolution_description"):
            empty = _text(df[col]).str.strip() == ""
            if empty.any():
                agency_empty[col].update(agency[empty])
        status = _text(df["status"])
        resolution = _text(df["resolution_description"])
        klass = status.map(
            lambda s: "terminal" if s in schema.TERMINAL_STATUSES else "open"
        )
        for k, text in zip(klass, resolution):
            if text:
                status_text[k][text] += 1
        numeric_frames.append(
            df[["latitude", "longitude", "x_coordinate_state_plane", "y_coordinate_state_plane"]]
            .describe()
            .T.assign(part=path.name)
        )
        print(f"  reference [{i:>2}/{len(paths)}] {path.name}: {len(df):,} rows")
        del df

    allowed_pairs = {
        f"{c}||{d}": n for (c, d), n in pair_counts.items() if n >= MIN_PAIR_ROWS
    }
    # Descriptors that belong to exactly one complaint type are the ones a
    # mismatch can be built from without ambiguity: moving such a descriptor
    # onto another complaint type is wrong by construction, not just unusual.
    exclusive_descriptors = {
        d: next(iter(c)) for d, c in complaint_by_descriptor.items() if len(c) == 1 and d
    }

    numeric = pd.concat(numeric_frames)
    numeric_summary = {
        col: {
            "rows": float(numeric.loc[col, "count"].sum()),
            "min": float(numeric.loc[col, "min"].min()),
            "max": float(numeric.loc[col, "max"].max()),
            "mean_of_part_means": float(numeric.loc[col, "mean"].mean()),
            "mean_of_part_stds": float(numeric.loc[col, "std"].mean()),
        }
        for col in (
            "latitude",
            "longitude",
            "x_coordinate_state_plane",
            "y_coordinate_state_plane",
        )
    }

    tables = {
        "built_at_utc": started.isoformat(),
        "built_from": {
            "split": "reference",
            "clean_parts": len(paths),
            "rows": rows,
        },
        "thresholds": {
            "min_pair_rows": MIN_PAIR_ROWS,
            "templates_per_class": TEMPLATES_PER_CLASS,
            "min_template_rows": MIN_TEMPLATE_ROWS,
        },
        "allowed_pairs": allowed_pairs,
        "distinct_pairs_seen": len(pair_counts),
        "pairs_below_threshold": len(pair_counts) - len(allowed_pairs),
        "descriptors_by_complaint_type": {
            c: dict(counter.most_common(25)) for c, counter in descriptor_by_complaint.items()
        },
        "exclusive_descriptors": exclusive_descriptors,
        "category_frequencies": {
            col: dict(counter.most_common(200)) for col, counter in category_counts.items()
        },
        "agency_profile": {
            "rows_per_agency": dict(agency_rows.most_common()),
            "empty_rate_by_agency": {
                col: {
                    a: round(counter.get(a, 0) / agency_rows[a], 6)
                    for a in agency_rows
                    if agency_rows[a] >= 200
                }
                for col, counter in agency_empty.items()
            },
            "note": (
                "Measured on the CLEAN reference split, so the columns the clean "
                "definition requires to be present have a zero rate by "
                "construction. The informative ones are the columns clean does not "
                "constrain: location_type, city, community_board."
            ),
        },
        "resolution_templates": {
            klass: [
                {"text": text, "rows": n}
                for text, n in counter.most_common(TEMPLATES_PER_CLASS)
                if n >= MIN_TEMPLATE_ROWS
            ]
            for klass, counter in status_text.items()
        },
        "numeric_summary": numeric_summary,
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "reference_tables.json").write_text(json.dumps(tables, indent=2) + "\n")
    print(
        f"Reference tables from {rows:,} clean reference rows: "
        f"{len(allowed_pairs):,} allowed pairs "
        f"({tables['pairs_below_threshold']:,} pairs below the {MIN_PAIR_ROWS}-row "
        f"threshold were excluded), "
        f"{len(exclusive_descriptors):,} exclusive descriptors\n"
        f"      -> {out_dir / 'reference_tables.json'}"
    )
    return tables


class Reference:
    """Loaded reference tables, with the lookups the injector and detectors need."""

    def __init__(self, tables: dict, zip_to_borough: dict[str, str]) -> None:
        self.tables = tables
        self.zip_to_borough = zip_to_borough
        self.allowed_pairs: set[tuple[str, str]] = {
            tuple(k.split("||", 1)) for k in tables["allowed_pairs"]
        }
        self.descriptors_by_complaint: dict[str, list[str]] = {
            c: list(d) for c, d in tables["descriptors_by_complaint_type"].items()
        }
        self.exclusive_descriptors: dict[str, str] = tables["exclusive_descriptors"]
        self.boroughs_by_zip: dict[str, str] = zip_to_borough
        self.zips_by_borough: dict[str, list[str]] = defaultdict(list)
        for z, b in sorted(zip_to_borough.items()):
            self.zips_by_borough[b].append(z)
        self.templates: dict[str, list[str]] = {
            klass: [t["text"] for t in entries]
            for klass, entries in tables["resolution_templates"].items()
        }

    def pair_is_known(self, complaint_type: str, descriptor: str) -> bool:
        return (complaint_type, descriptor) in self.allowed_pairs

    @classmethod
    def load(
        cls, reference_dir: Path = REFERENCE_DIR, clean_dir: Path = CLEAN_DIR
    ) -> "Reference":
        tables_path = reference_dir / "reference_tables.json"
        zip_path = clean_dir / "zip_to_borough.json"
        for path, how in (
            (tables_path, "python -m project_b.reference"),
            (zip_path, "python -m project_b.clean"),
        ):
            if not path.exists():
                raise FileNotFoundError(f"{path} not found — run `{how}` first")
        return cls(
            json.loads(tables_path.read_text()),
            json.loads(zip_path.read_text())["mapping"],
        )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--clean", type=Path, default=CLEAN_DIR)
    ap.add_argument("--out", type=Path, default=REFERENCE_DIR)
    a = ap.parse_args(argv)
    build(clean_dir=a.clean, out_dir=a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
