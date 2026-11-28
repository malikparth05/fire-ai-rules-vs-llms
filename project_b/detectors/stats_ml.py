"""Family (b) of three: statistical and machine-learning detectors, for all 12
problem types.

The design rule for this family
-------------------------------

A statistical detector that reimplements the rule is not evidence of anything.
So wherever possible these detectors use a **different information source**
from their rules counterpart, and the comparison in Task 4 is then meaningful:

| Type | The rule uses | This family uses instead |
|---|---|---|
| (c) | all date shapes present in the column | a changepoint in the canonical-shape rate across row deciles |
| (d) | a declared NYC bounding box | an Isolation Forest fitted on clean coordinates |
| (f) | exact match after upper-casing | TF-IDF character n-gram cosine similarity inside a blocking key |
| (g) | a per-agency baseline and a fixed margin | a two-proportion z-test against that baseline |
| (i) | a hard ZIP→borough table | the same counts as a smoothed probability, so a straddling ZIP is not an error |
| (j) | an allowed-pair table | a text classifier predicting complaint type from the descriptor |
| (k) | closure and pending phrase lists | a text classifier predicting the status class from the resolution text |
| (l) | personal-data regexes | novelty against the reference split's resolution templates |

Four of them are poor fits, and the results table says so rather than hiding
it. Types (a) and (b) are schema facts: statistics has nothing to add to "the
column is not there", and the honest versions here are weaker than the rule by
construction. Type (e) is exact identity: the batch-level duplicate-rate
monitor used here **cannot name the duplicated rows at all**, so its row-level
recall is zero by design, which is a result worth reporting rather than an
omission. Type (h) is an ordering fact, and a negative duration sits outside
any fitted distribution, so the statistical version reduces to the rule with
extra steps.

Fitting
-------

Everything learnable is fitted on the clean **reference** split and never on a
scored row. Fitting is deterministic: fixed `random_state`, fixed vectoriser
parameters, and the fitted objects are cached on the `StatsModels` instance so
that throughput measurements are not dominated by refitting.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics.pairwise import cosine_similarity
from sklearn.pipeline import make_pipeline

from project_b import keys, schema
from project_b.detectors.base import Alert, Context

FAMILY = "stats_ml"
RANDOM_STATE = 20231231

# --- thresholds, all declared here rather than buried in the detectors ------
# (c) a decile whose canonical-shape rate differs from the first decile by
#     more than this is called a changepoint.
DATE_SHAPE_DECILE_DELTA = 0.25
# (d) Isolation Forest contamination; set low because clean coordinates really
#     are clean, and a high value would manufacture outliers.
COORD_CONTAMINATION = 0.01
# (e) batch-level: distinct-row ratio below this is called a duplicate spike.
DISTINCT_RATIO_FLOOR = 0.999
# (f) cosine similarity above which two texts in one blocking key are called
#     near-duplicates.
NEAR_DUP_SIMILARITY = 0.93
# (g) two-proportion z-test significance.
NULL_SPIKE_ALPHA = 0.001
NULL_SPIKE_MIN_ROWS = 30
# (h) duration z-score floor (negative durations are far outside the fitted
#     distribution, which is the point).
DURATION_Z_FLOOR = -3.0
# (i) P(borough | zip) below this is called inconsistent.
ZIP_BOROUGH_MIN_PROB = 0.05
ZIP_BOROUGH_SMOOTHING = 1.0
# (j) and (k) predicted-probability floors for the stated label.
PAIR_MODEL_MIN_PROB = 0.02
STATUS_MODEL_MIN_PROB = 0.10
# (l) novelty: max cosine similarity to any reference template below this is
#     called novel text.
TEMPLATE_NOVELTY_MAX_SIMILARITY = 0.75
# How many reference rows to fit on. Enough for stable estimates, small enough
# that fitting stays under a few seconds on a laptop.
FIT_ROWS = 60_000


def _text(frame: pd.DataFrame, column: str) -> pd.Series:
    return frame[column].astype("string").fillna("").astype(str).str.strip()


def _as_datetime(series: pd.Series) -> pd.Series:
    if pd.api.types.is_datetime64_any_dtype(series):
        return series
    return pd.to_datetime(series.astype(str), errors="coerce", format="mixed")


def _two_proportion_p(hits_a: int, n_a: int, rate_b: float) -> float:
    """One-sided p-value for "rate in A exceeds the known rate B".

    A normal approximation. With n >= 30 and the rates involved here it is
    close enough, and using it rather than an exact binomial keeps the
    throughput number honest — an exact test per (agency, column) pair would
    dominate the measured runtime.
    """
    if n_a == 0:
        return 1.0
    rate_a = hits_a / n_a
    if rate_a <= rate_b:
        return 1.0
    pooled = max(min(rate_b, 1 - 1e-9), 1e-9)
    se = math.sqrt(pooled * (1 - pooled) / n_a)
    if se == 0:
        return 0.0
    z = (rate_a - rate_b) / se
    # Survival function of the standard normal, via erfc.
    return 0.5 * math.erfc(z / math.sqrt(2))


# ---------------------------------------------------------------------------
# Fitted models
# ---------------------------------------------------------------------------

@dataclass
class StatsModels:
    """Everything this family learns, fitted once on the reference split."""

    coordinate_forest: IsolationForest | None = None
    pair_model: object | None = None
    pair_classes: np.ndarray | None = None
    status_model: object | None = None
    status_classes: np.ndarray | None = None
    # Novelty templates are fitted PER COLUMN. Fitting one set across columns
    # made every `descriptor` ("Loud Music/Party") look novel beside a
    # paragraph-long `resolution_description`, which is a false-alarm machine
    # rather than a detector.
    template_models: dict[str, tuple[TfidfVectorizer, object, int]] = field(
        default_factory=dict
    )
    zip_borough_counts: dict[str, dict[str, int]] = field(default_factory=dict)
    agency_null_baseline: dict[str, dict[str, float]] = field(default_factory=dict)
    duration_mean: float = 0.0
    duration_std: float = 1.0
    string_length: dict[str, tuple[float, float]] = field(default_factory=dict)
    column_count: int = 0
    fitted_rows: int = 0
    notes: dict = field(default_factory=dict)

    # -- fitting ---------------------------------------------------------
    @classmethod
    def fit(cls, reference_frame: pd.DataFrame, fit_rows: int = FIT_ROWS) -> "StatsModels":
        frame = reference_frame.head(fit_rows).reset_index(drop=True)
        models = cls(fitted_rows=len(frame), column_count=len(frame.columns))

        # (d) coordinates
        coords = frame[["latitude", "longitude"]].dropna()
        if len(coords) >= 100:
            models.coordinate_forest = IsolationForest(
                n_estimators=100,
                contamination=COORD_CONTAMINATION,
                random_state=RANDOM_STATE,
            ).fit(coords.to_numpy())

        # (i) ZIP -> borough as counts, kept as counts so the detector can
        # smooth them rather than inheriting a hard decision.
        zips = _text(frame, "incident_zip")
        boroughs = _text(frame, "borough")
        counts: dict[str, dict[str, int]] = {}
        for z, b in zip(zips, boroughs):
            if z and b:
                counts.setdefault(z, {}).setdefault(b, 0)
                counts[z][b] += 1
        models.zip_borough_counts = counts

        # (j) complaint type from descriptor text
        descriptors = _text(frame, "descriptor")
        complaints = _text(frame, "complaint_type")
        usable = (descriptors != "") & (complaints != "")
        if usable.sum() >= 200 and complaints[usable].nunique() >= 2:
            pipeline = make_pipeline(
                TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=2),
                LogisticRegression(max_iter=1000, random_state=RANDOM_STATE),
            )
            pipeline.fit(descriptors[usable], complaints[usable])
            models.pair_model = pipeline
            models.pair_classes = pipeline.classes_

        # (k) status class from resolution text
        resolution = _text(frame, "resolution_description")
        status_class = _text(frame, "status").map(
            lambda s: "terminal" if s in schema.TERMINAL_STATUSES else "open"
        )
        usable = resolution != ""
        if usable.sum() >= 200 and status_class[usable].nunique() >= 2:
            pipeline = make_pipeline(
                TfidfVectorizer(analyzer="word", ngram_range=(1, 2), min_df=2),
                LogisticRegression(max_iter=1000, random_state=RANDOM_STATE),
            )
            pipeline.fit(resolution[usable], status_class[usable])
            models.status_model = pipeline
            models.status_classes = pipeline.classes_
        else:
            models.notes["status_model"] = (
                f"not fitted: {int(usable.sum())} usable rows, "
                f"{status_class[usable].nunique()} classes. The clean baseline is "
                "overwhelmingly Closed rows, so this model may be unfittable — "
                "which is itself a finding about problem type (k)."
            )

        # (l) free-text templates for novelty detection, one model per column.
        for column in ("resolution_description", "descriptor"):
            if column not in frame.columns:
                continue
            values = _text(frame, column)
            distinct = values[values != ""].value_counts().head(400).index.tolist()
            if len(distinct) < 2:
                continue
            vectoriser = TfidfVectorizer(
                analyzer="char_wb", ngram_range=(3, 5), min_df=1
            )
            matrix = vectoriser.fit_transform(distinct)
            models.template_models[column] = (vectoriser, matrix, len(distinct))
        models.notes["templates_fitted"] = {
            column: n for column, (_, _, n) in models.template_models.items()
        }

        # (g) per-agency null baseline, from the data rather than the
        # reference JSON, so this family does not depend on the rules family.
        agency = _text(frame, "agency")
        baseline: dict[str, dict[str, float]] = {}
        for column in frame.columns:
            if column in ("agency", "agency_name", "unique_key"):
                continue
            empty = frame[column].isna() | (
                frame[column].astype("string").fillna("").str.strip() == ""
            )
            per_agency = {}
            for name, rows in agency.value_counts().items():
                if rows >= NULL_SPIKE_MIN_ROWS:
                    per_agency[str(name)] = float(empty[agency == name].mean())
            baseline[column] = per_agency
        models.agency_null_baseline = baseline

        # (h) duration distribution
        created = _as_datetime(frame["created_date"])
        closed = _as_datetime(frame["closed_date"])
        durations = (closed - created).dt.total_seconds().dropna()
        if len(durations) > 100:
            models.duration_mean = float(durations.mean())
            models.duration_std = float(durations.std() or 1.0)

        # (b) rendered string length per column, which is what a type change
        # usually disturbs even when the values survive.
        for column in frame.columns:
            lengths = frame[column].astype("string").fillna("").str.len()
            models.string_length[column] = (
                float(lengths.mean()),
                float(lengths.std() or 1.0),
            )
        return models


# ---------------------------------------------------------------------------
# Detectors
# ---------------------------------------------------------------------------

@dataclass
class StatsDetector:
    problem_type: str
    name: str
    models: StatsModels
    family: str = FAMILY
    poor_fit: bool = False
    poor_fit_reason: str = ""

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:  # pragma: no cover
        raise NotImplementedError


class ColumnCountDrift(StatsDetector):
    """(a) Poor fit, measured anyway.

    Statistics cannot say anything about a column that is not there beyond
    "there are fewer columns than there used to be". It cannot name the missing
    column, and it cannot see a rename at all, because a renamed column keeps
    the count the same. Reported as a batch-level alert.
    """

    def __init__(self, models: StatsModels) -> None:
        super().__init__(
            problem_type="a",
            name="column_count_drift",
            models=models,
            poor_fit=True,
            poor_fit_reason=(
                "a rename preserves the column count, so this detector is blind "
                "to half the problem by construction"
            ),
        )

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        expected = self.models.column_count or len(context.expected_columns)
        actual = len(frame.columns)
        if actual == expected:
            return []
        return [
            Alert(
                problem_type="a",
                scope="column",
                column="(batch)",
                value=str(actual),
                message=(
                    f"(batch) arrived with {actual} columns where the fitted "
                    f"baseline had {expected}: the column count changed, though "
                    f"this detector cannot say which column is missing"
                ),
                evidence={"expected_columns": expected, "actual_columns": actual},
            )
        ]


class StringLengthShift(StatsDetector):
    """(b) A type change usually disturbs the rendered length of the values.

    `1025676.0` becoming `1,025,676.0` or ` 1025676.0 ` moves the mean
    character length of the column, which a z-test on length can see without
    looking at dtypes at all. A plain `str()` cast that changes nothing about
    the rendering is invisible to it — a real weakness, and the reason the
    rules family wins this one.
    """

    def __init__(self, models: StatsModels) -> None:
        super().__init__(
            problem_type="b",
            name="rendered_length_zscore",
            models=models,
            poor_fit=True,
            poor_fit_reason=(
                "a cast that preserves the rendering (plain str()) moves no "
                "statistic, so this detector misses it entirely"
            ),
        )

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        alerts: list[Alert] = []
        for column, (mean, std) in self.models.string_length.items():
            if column not in frame.columns:
                continue
            lengths = frame[column].astype("string").fillna("").str.len()
            if not len(lengths):
                continue
            z = (float(lengths.mean()) - mean) / (std if std else 1.0)
            if abs(z) < 4.0:
                continue
            alerts.append(
                Alert(
                    problem_type="b",
                    scope="column",
                    column=column,
                    value=f"{lengths.mean():.2f}",
                    message=(
                        f"column {column!r} has mean rendered length "
                        f"{lengths.mean():.2f} against a fitted baseline of "
                        f"{mean:.2f} (z={z:.1f}): the representation changed, which "
                        f"is not expected inside one column"
                    ),
                    evidence={
                        "baseline_mean_length": mean,
                        "batch_mean_length": float(lengths.mean()),
                        "z": z,
                    },
                )
            )
        return alerts


class DateShapeChangepoint(StatsDetector):
    """(c) A changepoint in the canonical-shape rate across row deciles.

    Different information from the rule, which looks at the set of shapes
    present: this one looks at *where* in the batch the rate changes, so it
    reports a switch position even when both formats are individually valid.
    """

    def __init__(self, models: StatsModels) -> None:
        super().__init__(problem_type="c", name="shape_rate_changepoint", models=models)

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        alerts: list[Alert] = []
        for column in schema.DATE_COLUMNS:
            if column not in frame.columns:
                continue
            series = frame[column]
            if pd.api.types.is_datetime64_any_dtype(series):
                continue
            canonical = series.map(
                lambda v: isinstance(v, pd.Timestamp)
                or bool(
                    pd.notna(v)
                    and pd.Series([str(v)]).str.fullmatch(
                        schema.CANONICAL_DATE_REGEX
                    )[0]
                )
            ).to_numpy()
            if len(canonical) < 20:
                continue
            deciles = np.array_split(canonical, 10)
            rates = [float(d.mean()) if len(d) else 1.0 for d in deciles]
            drop = max(rates) - min(rates)
            if drop < DATE_SHAPE_DECILE_DELTA:
                continue
            first_bad = next(
                (i for i, r in enumerate(rates) if r < max(rates) - DATE_SHAPE_DECILE_DELTA),
                None,
            )
            if first_bad is None:
                continue
            approx_row = int(first_bad * len(canonical) / 10)
            alerts.append(
                Alert(
                    problem_type="c",
                    scope="segment",
                    column=column,
                    value=f"{rates[first_bad]:.2f}",
                    message=(
                        f"column {column!r} canonical-format rate falls to "
                        f"{rates[first_bad]:.2f} from {max(rates):.2f} at decile "
                        f"{first_bad} (around row {approx_row}): the date format "
                        f"changed partway through the batch, which must not happen"
                    ),
                    evidence={
                        "decile_rates": [round(r, 4) for r in rates],
                        "first_bad_decile": first_bad,
                        "approx_switch_row": approx_row,
                    },
                )
            )
        return alerts


class CoordinateOutlierForest(StatsDetector):
    """(d) An Isolation Forest fitted on clean coordinates.

    Learns the shape of the five boroughs from data instead of being told a
    bounding box. The interesting comparison is the false-alarm rate: the
    forest can flag a legitimately remote corner of Staten Island, while the
    box cannot.
    """

    def __init__(self, models: StatsModels) -> None:
        super().__init__(problem_type="d", name="isolation_forest_coords", models=models)

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        if self.models.coordinate_forest is None:
            return []
        lat = pd.to_numeric(frame["latitude"], errors="coerce")
        lon = pd.to_numeric(frame["longitude"], errors="coerce")
        usable = lat.notna() & lon.notna()
        if not usable.any():
            return []
        positions = np.flatnonzero(usable.to_numpy())
        features = np.column_stack([lat[usable].to_numpy(), lon[usable].to_numpy()])
        predictions = self.models.coordinate_forest.predict(features)
        scores = self.models.coordinate_forest.score_samples(features)
        alerts: list[Alert] = []
        for i, pos in enumerate(positions):
            if predictions[i] != -1:
                continue
            alerts.append(
                Alert(
                    problem_type="d",
                    scope="row",
                    row_index=int(pos),
                    row_key=str(frame["unique_key"].iat[pos]),
                    column="latitude,longitude",
                    value=f"{lat.iat[pos]},{lon.iat[pos]}",
                    message=(
                        f"latitude {lat.iat[pos]} and longitude {lon.iat[pos]} are "
                        f"outside the fitted distribution of clean NYC coordinates "
                        f"(isolation score {scores[i]:.3f})"
                    ),
                    evidence={
                        "isolation_score": float(scores[i]),
                        "fitted_on_rows": self.models.fitted_rows,
                    },
                )
            )
        return alerts


class DuplicateRateMonitor(StatsDetector):
    """(e) Poor fit, and the shape of its failure is the finding.

    A batch-level monitor can say "this batch has more repeated rows than
    usual" but cannot name them, so its row-level recall is zero by
    construction while its batch-level detection is perfect. Reporting both
    numbers is the point: it shows what a statistical check buys and what it
    does not.
    """

    def __init__(self, models: StatsModels) -> None:
        super().__init__(
            problem_type="e",
            name="distinct_row_ratio",
            models=models,
            poor_fit=True,
            poor_fit_reason=(
                "batch-level only: it cannot name the duplicated rows, so "
                "row-level recall is zero by construction"
            ),
        )

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        hashes = keys.content_hash(frame)
        distinct_ratio = len(np.unique(hashes)) / max(len(hashes), 1)
        if distinct_ratio >= DISTINCT_RATIO_FLOOR:
            return []
        return [
            Alert(
                problem_type="e",
                scope="column",
                column="(batch)",
                value=f"{distinct_ratio:.4f}",
                message=(
                    f"(batch) distinct-row ratio is {distinct_ratio:.4f}, below the "
                    f"{DISTINCT_RATIO_FLOOR} floor: the batch contains duplicate "
                    f"rows, though this detector cannot say which"
                ),
                evidence={
                    "distinct_ratio": distinct_ratio,
                    "rows": int(len(hashes)),
                    "distinct_rows": int(len(np.unique(hashes))),
                },
            )
        ]


class NearDuplicateSimilarity(StatsDetector):
    """(f) TF-IDF character n-grams inside a blocking key.

    This is where this family should beat the rule: cosine similarity does not
    care about a trailing full stop or a doubled space. Blocking on agency and
    complaint type keeps it to O(n·k) rather than O(n²).
    """

    def __init__(self, models: StatsModels) -> None:
        super().__init__(problem_type="f", name="tfidf_cosine_block", models=models)

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        created = _as_datetime(frame["created_date"])
        blocking = (
            _text(frame, "agency")
            + "|"
            + _text(frame, "complaint_type")
            + "|"
            + _text(frame, "incident_address").str.upper()
        )
        texts = (
            _text(frame, "descriptor") + " " + _text(frame, "resolution_description")
        )
        alerts: list[Alert] = []
        for block, positions in blocking.groupby(blocking).groups.items():
            index = [frame.index.get_loc(i) for i in positions]
            if len(index) < 2 or "|" not in str(block) or str(block).endswith("|"):
                continue
            block_texts = [texts.iat[i] for i in index]
            if not any(t.strip() for t in block_texts):
                continue
            try:
                vectoriser = TfidfVectorizer(
                    analyzer="char_wb", ngram_range=(3, 4), min_df=1
                )
                matrix = vectoriser.fit_transform(block_texts)
            except ValueError:
                continue
            similarity = cosine_similarity(matrix)
            for a in range(len(index)):
                for b in range(a + 1, len(index)):
                    if similarity[a, b] < NEAR_DUP_SIMILARITY:
                        continue
                    gap = abs(
                        (created.iat[index[b]] - created.iat[index[a]]).total_seconds()
                    )
                    if not (0 <= gap <= keys.NEAR_DUP_WINDOW_SECONDS):
                        continue
                    later = index[b] if created.iat[index[b]] >= created.iat[index[a]] else index[a]
                    earlier = index[a] if later == index[b] else index[b]
                    alerts.append(
                        Alert(
                            problem_type="f",
                            scope="row",
                            row_index=int(later),
                            row_key=str(frame["unique_key"].iat[later]),
                            column="descriptor,created_date",
                            value=f"{similarity[a, b]:.3f}",
                            message=(
                                f"descriptor and created_date: text similarity "
                                f"{similarity[a, b]:.3f} to unique_key "
                                f"{frame['unique_key'].iat[earlier]} "
                                f"{gap / 60:.0f} minutes earlier exceeds the "
                                f"{NEAR_DUP_SIMILARITY} near-duplicate threshold"
                            ),
                            evidence={
                                "similarity": float(similarity[a, b]),
                                "near_duplicate_of_unique_key": str(
                                    frame["unique_key"].iat[earlier]
                                ),
                                "seconds_apart": float(gap),
                            },
                        )
                    )
        return alerts


class NullSpikeZTest(StatsDetector):
    """(g) A two-proportion z-test against the agency's own fitted baseline."""

    def __init__(self, models: StatsModels) -> None:
        super().__init__(problem_type="g", name="null_rate_ztest", models=models)

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        agency = _text(frame, "agency")
        alerts: list[Alert] = []
        for column, baseline in self.models.agency_null_baseline.items():
            if column not in frame.columns:
                continue
            empty = frame[column].isna() | (
                frame[column].astype("string").fillna("").str.strip() == ""
            )
            for name, rows in agency.value_counts().items():
                if rows < NULL_SPIKE_MIN_ROWS:
                    continue
                mask = (agency == name).to_numpy()
                hits = int(empty.to_numpy()[mask].sum())
                rate = hits / rows
                base = baseline.get(str(name))
                if base is None:
                    continue
                p = _two_proportion_p(hits, int(rows), base)
                if p >= NULL_SPIKE_ALPHA:
                    continue
                alerts.append(
                    Alert(
                        problem_type="g",
                        scope="group",
                        column=column,
                        value=f"{rate:.1%}",
                        message=(
                            f"column {column!r} is empty in {rate:.1%} of {name}'s "
                            f"{rows} rows against a fitted baseline of {base:.1%}: "
                            f"a two-proportion z-test rejects the baseline at "
                            f"p={p:.2e}"
                        ),
                        evidence={
                            "agency": str(name),
                            "rows": int(rows),
                            "empty_rate": rate,
                            "baseline_rate": base,
                            "p_value": p,
                        },
                    )
                )
        return alerts


class DurationOutlier(StatsDetector):
    """(h) Poor fit: a negative duration is outside any fitted distribution.

    Kept and measured because the contrast is the finding — this is a case
    where the statistical detector reduces to the rule with extra steps and a
    worse explanation, and that is worth showing rather than asserting.
    """

    def __init__(self, models: StatsModels) -> None:
        super().__init__(
            problem_type="h",
            name="duration_zscore",
            models=models,
            poor_fit=True,
            poor_fit_reason=(
                "closed < created is an ordering fact, not a distributional one; "
                "the z-test adds cost and a vaguer explanation for no gain"
            ),
        )

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        created = _as_datetime(frame["created_date"])
        closed = _as_datetime(frame["closed_date"])
        duration = (closed - created).dt.total_seconds()
        z = (duration - self.models.duration_mean) / self.models.duration_std
        bad = duration.notna() & ((z < DURATION_Z_FLOOR) | (duration < 0))
        alerts: list[Alert] = []
        for pos in np.flatnonzero(bad.to_numpy()):
            alerts.append(
                Alert(
                    problem_type="h",
                    scope="row",
                    row_index=int(pos),
                    row_key=str(frame["unique_key"].iat[pos]),
                    column="closed_date",
                    value=closed.iat[pos],
                    message=(
                        f"closed_date {closed.iat[pos]} gives a duration of "
                        f"{duration.iat[pos] / 3600:.1f} hours, z={z.iat[pos]:.1f} "
                        f"against the fitted distribution: outside the expected range"
                    ),
                    evidence={
                        "duration_seconds": float(duration.iat[pos]),
                        "z": float(z.iat[pos]),
                    },
                )
            )
        return alerts


class ZipBoroughProbability(StatsDetector):
    """(i) The same counts as the rule, but smoothed into a probability.

    The point of the contrast: ZIP 10463 straddles the Bronx and Manhattan, so
    the hard table calls one of them an error while this detector gives both
    enough probability mass to stay quiet. The cost is that a genuine mismatch
    in a rare ZIP may also stay quiet.
    """

    def __init__(self, models: StatsModels) -> None:
        super().__init__(problem_type="i", name="zip_borough_probability", models=models)

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        counts = self.models.zip_borough_counts
        zips = _text(frame, "incident_zip")
        boroughs = _text(frame, "borough")
        alerts: list[Alert] = []
        for pos in range(len(frame)):
            zip_code = zips.iat[pos]
            borough = boroughs.iat[pos]
            seen = counts.get(zip_code)
            if not seen or not borough:
                continue
            total = sum(seen.values()) + ZIP_BOROUGH_SMOOTHING * len(schema.BOROUGHS)
            probability = (
                seen.get(borough, 0) + ZIP_BOROUGH_SMOOTHING
            ) / total
            if probability >= ZIP_BOROUGH_MIN_PROB:
                continue
            likeliest = max(seen, key=seen.get)
            alerts.append(
                Alert(
                    problem_type="i",
                    scope="row",
                    row_index=int(pos),
                    row_key=str(frame["unique_key"].iat[pos]),
                    column="incident_zip",
                    value=zip_code,
                    message=(
                        f"incident_zip {zip_code} with borough {borough} has "
                        f"smoothed probability {probability:.4f}, below "
                        f"{ZIP_BOROUGH_MIN_PROB}: this ZIP is "
                        f"{likeliest} in the fitted counts"
                    ),
                    evidence={
                        "probability": probability,
                        "likeliest_borough": likeliest,
                        "counts": seen,
                    },
                )
            )
        return alerts


class ComplaintDescriptorModel(StatsDetector):
    """(j) A text classifier predicting complaint type from the descriptor.

    Different information from the allowed-pair table: the model generalises
    over descriptor *text*, so a rare but valid pair it has never seen can
    still get a high probability. That is where it should beat the table.
    """

    def __init__(self, models: StatsModels) -> None:
        super().__init__(problem_type="j", name="descriptor_text_classifier", models=models)

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        if self.models.pair_model is None:
            return []
        descriptors = _text(frame, "descriptor")
        complaints = _text(frame, "complaint_type")
        usable = (descriptors != "") & (complaints != "")
        if not usable.any():
            return []
        positions = np.flatnonzero(usable.to_numpy())
        probabilities = self.models.pair_model.predict_proba(descriptors[usable])
        classes = list(self.models.pair_classes)
        alerts: list[Alert] = []
        for i, pos in enumerate(positions):
            stated = complaints.iat[pos]
            if stated not in classes:
                continue
            probability = float(probabilities[i, classes.index(stated)])
            if probability >= PAIR_MODEL_MIN_PROB:
                continue
            predicted = classes[int(np.argmax(probabilities[i]))]
            alerts.append(
                Alert(
                    problem_type="j",
                    scope="row",
                    row_index=int(pos),
                    row_key=str(frame["unique_key"].iat[pos]),
                    column="descriptor",
                    value=descriptors.iat[pos],
                    message=(
                        f"descriptor {descriptors.iat[pos]!r} gives complaint_type "
                        f"{stated!r} probability {probability:.4f}, below "
                        f"{PAIR_MODEL_MIN_PROB}: the text is inconsistent with the "
                        f"stated type (model predicts {predicted!r})"
                    ),
                    evidence={
                        "stated_probability": probability,
                        "predicted_complaint_type": predicted,
                        "fitted_on_rows": self.models.fitted_rows,
                    },
                )
            )
        return alerts


class ResolutionStatusModel(StatsDetector):
    """(k) A text classifier predicting the status class from the resolution text.

    Its weakness is in the training data, not the method: the clean baseline is
    overwhelmingly `Closed`, so the open class is thin. That imbalance is
    reported next to the result rather than hidden by resampling.
    """

    def __init__(self, models: StatsModels) -> None:
        super().__init__(problem_type="k", name="resolution_text_classifier", models=models)

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        if self.models.status_model is None:
            return []
        resolution = _text(frame, "resolution_description")
        status = _text(frame, "status")
        usable = resolution != ""
        if not usable.any():
            return []
        positions = np.flatnonzero(usable.to_numpy())
        probabilities = self.models.status_model.predict_proba(resolution[usable])
        classes = list(self.models.status_classes)
        alerts: list[Alert] = []
        for i, pos in enumerate(positions):
            stated = (
                "terminal" if status.iat[pos] in schema.TERMINAL_STATUSES else "open"
            )
            if stated not in classes:
                continue
            probability = float(probabilities[i, classes.index(stated)])
            if probability >= STATUS_MODEL_MIN_PROB:
                continue
            alerts.append(
                Alert(
                    problem_type="k",
                    scope="row",
                    row_index=int(pos),
                    row_key=str(frame["unique_key"].iat[pos]),
                    column="status,resolution_description",
                    value=status.iat[pos],
                    message=(
                        f"status {status.iat[pos]!r} and resolution_description "
                        f"disagree: the text gives the stated class {stated!r} "
                        f"probability {probability:.4f}, below "
                        f"{STATUS_MODEL_MIN_PROB}"
                    ),
                    evidence={
                        "stated_class": stated,
                        "stated_probability": probability,
                        "resolution_excerpt": resolution.iat[pos][:160],
                    },
                )
            )
        return alerts


class TemplateNovelty(StatsDetector):
    """(l) Novelty against the reference split's resolution templates.

    There is no supervised option here: the clean baseline contains no personal
    data, so there is nothing to train a classifier on. Instead this exploits a
    real property of 311 free text — it is overwhelmingly templated — and flags
    text that is unlike any known template. It will therefore also flag
    legitimately unusual text, which is exactly the trade-off worth measuring
    against the regexes.
    """

    def __init__(self, models: StatsModels) -> None:
        super().__init__(problem_type="l", name="template_novelty", models=models)

    def run(self, frame: pd.DataFrame, context: Context) -> list[Alert]:
        if not self.models.template_models:
            return []
        alerts: list[Alert] = []
        for column, (vectoriser, templates, fitted) in self.models.template_models.items():
            if column not in frame.columns:
                continue
            text = _text(frame, column)
            usable = text != ""
            if not usable.any():
                continue
            positions = np.flatnonzero(usable.to_numpy())
            matrix = vectoriser.transform(text[usable])
            similarity = cosine_similarity(matrix, templates)
            best = similarity.max(axis=1)
            for i, pos in enumerate(positions):
                if best[i] >= TEMPLATE_NOVELTY_MAX_SIMILARITY:
                    continue
                alerts.append(
                    Alert(
                        problem_type="l",
                        scope="row",
                        row_index=int(pos),
                        row_key=str(frame["unique_key"].iat[pos]),
                        column=column,
                        value=f"{best[i]:.3f}",
                        message=(
                            f"column {column!r} text has maximum similarity "
                            f"{best[i]:.3f} to any known template, below "
                            f"{TEMPLATE_NOVELTY_MAX_SIMILARITY}: unexpected free "
                            f"text, which is where personal data appears"
                        ),
                        evidence={
                            "max_template_similarity": float(best[i]),
                            "templates_fitted": fitted,
                            "column": column,
                        },
                    )
                )
        return alerts


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

def build_detectors(models: StatsModels) -> tuple[StatsDetector, ...]:
    return (
        ColumnCountDrift(models),
        StringLengthShift(models),
        DateShapeChangepoint(models),
        CoordinateOutlierForest(models),
        DuplicateRateMonitor(models),
        NearDuplicateSimilarity(models),
        NullSpikeZTest(models),
        DurationOutlier(models),
        ZipBoroughProbability(models),
        ComplaintDescriptorModel(models),
        ResolutionStatusModel(models),
        TemplateNovelty(models),
    )


def by_type(models: StatsModels) -> dict[str, StatsDetector]:
    return {d.problem_type: d for d in build_detectors(models)}
