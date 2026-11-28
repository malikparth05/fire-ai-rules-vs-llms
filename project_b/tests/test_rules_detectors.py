"""Tests for the rules detector family.

Two things are checked for every one of the 12 types:

*   **It fires on the corruption.** The detector is run on an injected batch
    and its alerts are compared against the injector's labels — by row index
    for row-scope types, by existence for the rest.
*   **It is silent on the clean batch.** A detector that flags clean rows has
    a false-alarm rate, and for most of these rules on this fixture it should
    be exactly zero. Where it is not zero, the test says so explicitly rather
    than being relaxed until it passes.

The weak rule is tested as weak: `test_f_rule_misses_some_near_duplicates`
asserts that the near-duplicate rule *fails* to find every injected pair. If
someone later strengthens it, that test fails and the results table has to be
re-measured rather than quietly becoming wrong.
"""
from __future__ import annotations

import pandas as pd
import pytest

from project_b import injector
from project_b.detectors import rules
from project_b.detectors.base import Alert, Context, alerts_frame, score_explanation
from project_b.tests import fixtures

BATCH_ID = "test:rules:000"
SEED = 31337
RATE = 0.05


@pytest.fixture(scope="module")
def clean():
    return fixtures.clean_batch()


@pytest.fixture(scope="module")
def ref():
    return fixtures.reference()


@pytest.fixture(scope="module")
def context(clean, ref):
    return Context(
        batch_id=BATCH_ID,
        reference=ref,
        expected_columns=tuple(clean.columns),
        expected_dtypes={c: str(clean[c].dtype) for c in clean.columns},
        expected_rows=len(clean),
    )


def corrupt(clean, ref, letter, rate=RATE, seed=SEED):
    return injector.inject(
        clean, BATCH_ID, injector.BY_LETTER[letter].slug, rate=rate, seed=seed, reference=ref
    )


def flagged_rows(alerts) -> set[int]:
    return {a.row_index for a in alerts if a.row_index is not None}


def labelled_rows(result) -> set[int]:
    rows = result.labels[result.labels["scope"] == "row"]
    return {int(i) for i in rows["row_index"]}


# ---------------------------------------------------------------------------
# Properties that hold for all twelve
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("letter", [c.letter for c in injector.CORRUPTIONS])
def test_each_rule_fires_on_its_own_corruption(clean, ref, context, letter):
    result = corrupt(clean, ref, letter)
    alerts = rules.BY_TYPE[letter].run(result.frame, context)
    assert alerts, f"rule for type ({letter}) found nothing in a corrupted batch"
    assert {a.problem_type for a in alerts} == {letter}


@pytest.mark.parametrize("letter", [c.letter for c in injector.CORRUPTIONS])
def test_no_rule_fires_on_the_clean_batch(clean, context, letter):
    alerts = rules.BY_TYPE[letter].run(clean, context)
    assert alerts == [], (
        f"rule for type ({letter}) raised {len(alerts)} false alarms on the "
        f"clean fixture: {[a.message for a in alerts][:3]}"
    )


@pytest.mark.parametrize("letter", [c.letter for c in injector.CORRUPTIONS])
def test_every_alert_explains_itself(clean, ref, context, letter):
    result = corrupt(clean, ref, letter)
    alerts = rules.BY_TYPE[letter].run(result.frame, context)
    scores = [score_explanation(a) for a in alerts]
    assert min(scores) >= 1, f"type ({letter}) produced an alert naming no field"
    # These rules all have a specific value to point at, so they should all
    # reach 2. A rule that stops doing so has become less actionable.
    assert sum(scores) / len(scores) == 2.0, (
        f"type ({letter}) mean explanation score is "
        f"{sum(scores) / len(scores):.2f}, not 2.0"
    )


@pytest.mark.parametrize("letter", [c.letter for c in injector.CORRUPTIONS])
def test_scope_matches_the_problem(clean, ref, context, letter):
    expected = injector.BY_LETTER[letter].scope
    result = corrupt(clean, ref, letter)
    alerts = rules.BY_TYPE[letter].run(result.frame, context)
    assert {a.scope for a in alerts} == {expected}


@pytest.mark.parametrize("letter", ["d", "h", "i", "j", "k"])
def test_row_scope_rules_flag_exactly_the_injected_rows(clean, ref, context, letter):
    """The five row-scope rules that should be exact on this fixture.

    Type (e) is excluded and has its own test: a duplicate pair is two
    identical rows, so which one is "the copy" cannot be decided from the
    data.
    """
    result = corrupt(clean, ref, letter)
    alerts = rules.BY_TYPE[letter].run(result.frame, context)
    assert flagged_rows(alerts) == labelled_rows(result)


def test_e_rule_flags_one_row_of_each_injected_duplicate_pair(clean, ref, context):
    """Which member of an identical pair is "the duplicate" is undecidable.

    The injector labels the row it inserted; the rule blames the second
    occurrence it meets. When a copy happens to be inserted *above* its
    original, those are different rows — and no detector could tell them
    apart, because the two rows are byte-identical. So the measurement that
    means something is per duplicate *group*, not per row index, and the
    benchmark scores type (e) that way.
    """
    from project_b import keys

    result = corrupt(clean, ref, "e")
    alerts = rules.BY_TYPE["e"].run(result.frame, context)
    hashes = keys.content_hash(result.frame)

    injected_groups = {hashes[i] for i in labelled_rows(result)}
    flagged_groups = {hashes[i] for i in flagged_rows(alerts)}
    assert flagged_groups == injected_groups
    assert len(alerts) == len(labelled_rows(result))


def test_l_rule_flags_the_injected_rows_but_may_alert_more_than_once(clean, ref, context):
    """Several patterns can hit one row, so alerts outnumber rows.

    The benchmark counts distinct flagged rows, not alerts; this test pins the
    behaviour so that the benchmark's de-duplication is deliberate rather than
    a coincidence.
    """
    result = corrupt(clean, ref, "l")
    alerts = rules.BY_TYPE["l"].run(result.frame, context)
    assert flagged_rows(alerts) == labelled_rows(result)
    assert len(alerts) > len(flagged_rows(alerts))


def test_f_rule_misses_some_near_duplicates(clean, ref, context):
    """The near-duplicate rule is deliberately weak, and stays measured as such.

    It can only match rows that are identical after upper-casing and
    stripping, so a resubmission with a trailing full stop or a doubled space
    escapes it. That gap is the argument for an LLM on type (f); if this test
    starts failing because the rule got stronger, the comparison has to be
    re-measured.
    """
    result = corrupt(clean, ref, "f", rate=0.1)
    alerts = rules.BY_TYPE["f"].run(result.frame, context)
    found = flagged_rows(alerts)
    injected = labelled_rows(result)
    assert found <= injected, "the rule flagged rows that were not injected"
    assert found < injected, "the rule is expected to miss some near-duplicates"
    recall = len(found) / len(injected)
    assert 0.5 <= recall < 1.0, f"unexpected recall {recall:.2f}"


# ---------------------------------------------------------------------------
# Type-specific behaviour worth pinning down
# ---------------------------------------------------------------------------

def test_a_rule_distinguishes_a_rename_from_a_drop(clean, ref, context):
    renamed = clean.rename(columns={"incident_zip": "zip"})
    dropped = clean.drop(columns=["incident_zip"])

    rename_alerts = rules.BY_TYPE["a"].run(renamed, context)
    assert len(rename_alerts) == 1
    assert "rename" in rename_alerts[0].message
    assert rename_alerts[0].evidence["unexpected"] == ["zip"]

    drop_alerts = rules.BY_TYPE["a"].run(dropped, context)
    assert len(drop_alerts) == 1
    assert "missing" in drop_alerts[0].message
    assert drop_alerts[0].evidence["unexpected"] == []


def test_b_rule_names_both_dtypes(clean, ref, context):
    result = corrupt(clean, ref, "b")
    alert = rules.BY_TYPE["b"].run(result.frame, context)[0]
    assert alert.evidence["expected_dtype"] != alert.evidence["actual_dtype"]
    assert alert.evidence["expected_dtype"] in alert.message
    assert alert.evidence["actual_dtype"] in alert.message


def test_b_rule_ignores_a_missing_column(clean, context):
    """A dropped column is problem (a); (b) must not also claim it."""
    assert rules.BY_TYPE["b"].run(clean.drop(columns=["latitude"]), context) == []


def test_c_rule_reports_where_the_format_changed(clean, ref, context):
    result = corrupt(clean, ref, "c", rate=0.3)
    alert = rules.BY_TYPE["c"].run(result.frame, context)[0]
    truth = result.labels.iloc[0]
    import json

    expected_switch = json.loads(truth["detail"])["switch_index"]
    assert alert.evidence["switch_index"] == expected_switch
    assert len(alert.evidence["shapes"]) >= 2


def test_d_rule_catches_a_swap_even_though_both_values_look_valid(clean, ref, context):
    """A swapped pair is two individually plausible numbers in the wrong order."""
    result = corrupt(clean, ref, "d")
    alerts = rules.BY_TYPE["d"].run(result.frame, context)
    for alert in alerts:
        lat = alert.evidence["latitude"]
        lon = alert.evidence["longitude"]
        assert -74.3 <= lat <= -73.65   # a longitude sitting in latitude
        assert 40.45 <= lon <= 40.95    # and the reverse


def test_e_rule_blames_the_copy_not_the_original(clean, ref, context):
    result = corrupt(clean, ref, "e")
    alerts = rules.BY_TYPE["e"].run(result.frame, context)
    for alert in alerts:
        original = alert.evidence["duplicate_of_row_index"]
        assert original < alert.row_index


def test_g_rule_names_the_agency_and_the_rates(clean, ref, context):
    result = corrupt(clean, ref, "g")
    alerts = rules.BY_TYPE["g"].run(result.frame, context)
    assert alerts
    import json

    truth = json.loads(result.labels.iloc[0]["detail"])
    assert any(
        a.evidence["agency"] == truth["agency"]
        and a.column == result.labels.iloc[0]["column"]
        for a in alerts
    )
    for alert in alerts:
        assert alert.evidence["empty_rate"] > alert.evidence["baseline_rate"]


def test_i_rule_says_which_borough_the_zip_belongs_to(clean, ref, context):
    result = corrupt(clean, ref, "i")
    for alert in rules.BY_TYPE["i"].run(result.frame, context):
        assert alert.evidence["zip_belongs_to"] != alert.evidence["borough_in_row"]
        assert alert.evidence["zip_belongs_to"] in alert.message


def test_l_rule_never_prints_the_personal_data_it_found(clean, ref, context):
    """Reporting the problem must not duplicate it."""
    result = corrupt(clean, ref, "l")
    alerts = rules.BY_TYPE["l"].run(result.frame, context)
    blob = " ".join(a.message + str(a.evidence) for a in alerts)
    assert "555-01" not in blob
    assert "@example." not in blob
    assert "redacted" in blob


# ---------------------------------------------------------------------------
# The explanation scorer itself
# ---------------------------------------------------------------------------

def test_explanation_scores_follow_the_rubric():
    no_field = Alert(problem_type="h", scope="column", message="something is wrong")
    assert score_explanation(no_field) == 0

    field_only = Alert(
        problem_type="h",
        scope="column",
        column="closed_date",
        message="closed_date looks odd",
    )
    assert score_explanation(field_only) == 1

    field_and_value_no_rule = Alert(
        problem_type="h",
        scope="column",
        column="closed_date",
        value="2023-01-01",
        message="closed_date is 2023-01-01",
    )
    assert score_explanation(field_and_value_no_rule) == 1

    full = Alert(
        problem_type="h",
        scope="column",
        column="closed_date",
        value="2023-01-01",
        message="closed_date 2023-01-01 is before created_date: a request cannot close first",
    )
    assert score_explanation(full) == 2


def test_a_composite_alert_must_name_every_field_and_value():
    partial = Alert(
        problem_type="d",
        scope="row",
        row_index=0,
        column="latitude,longitude",
        value="40.7,-73.9",
        message="latitude 40.7 is outside the NYC range",
    )
    assert score_explanation(partial) == 1  # one field named, not both

    complete = Alert(
        problem_type="d",
        scope="row",
        row_index=0,
        column="latitude,longitude",
        value="40.7,-73.9",
        message="latitude 40.7 and longitude -73.9 are outside their ranges: swapped",
    )
    assert score_explanation(complete) == 2


def test_row_scope_alert_requires_a_row_index():
    with pytest.raises(ValueError):
        Alert(problem_type="d", scope="row", message="no index")


def test_unknown_scope_is_rejected():
    with pytest.raises(ValueError):
        Alert(problem_type="d", scope="galaxy", message="nope")


def test_alerts_frame_is_empty_but_typed_when_nothing_fired():
    frame = alerts_frame([])
    assert len(frame) == 0
    assert "explanation_score" in frame.columns


def test_every_problem_type_has_exactly_one_rule():
    assert sorted(rules.BY_TYPE) == [c.letter for c in injector.CORRUPTIONS]
    assert len(rules.DETECTORS) == 12
    assert {d.family for d in rules.DETECTORS} == {"rules"}
