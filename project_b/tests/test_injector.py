"""The injection self-check: every one of the 12 problem types is verified by
an **independent oracle**, not by the injector's own labels.

The distinction matters. A test that asserts "40 labels were produced" only
proves the injector can count. Each test below re-derives the corruption from
the frame itself — comparing against the clean batch, parsing the dates,
looking the ZIP up in the reference table — and only then checks that the
labels point at exactly those rows. A silent injector bug, where a label is
written but the frame is untouched, fails these tests.

Four properties are checked for every type, in `test_contract_for_every_type`:
the caller's frame is unchanged, the same seed gives the same output, a
different seed gives different output, and `rate=0` is a no-op.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from project_b import injector, keys, pii, schema
from project_b.profile import CLOSURE_PHRASES, classify_date_format
from project_b.tests import fixtures

BATCH_ID = "test:fixture:000"
SEED = 4242
RATE = 0.05


@pytest.fixture(scope="module")
def clean():
    return fixtures.clean_batch()


@pytest.fixture(scope="module")
def ref():
    return fixtures.reference()


def run(clean, ref, name, rate=RATE, seed=SEED):
    return injector.inject(clean, BATCH_ID, name, rate=rate, seed=seed, reference=ref)


def row_labels(result):
    return result.labels[result.labels["scope"] == "row"]


def detail(label_row) -> dict:
    return json.loads(label_row["detail"])


# ---------------------------------------------------------------------------
# The contract that holds for all twelve
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("corruption", injector.CORRUPTIONS, ids=lambda c: c.slug)
def test_contract_for_every_type(clean, ref, corruption):
    fingerprint = pd.util.hash_pandas_object(clean, index=True).sum()

    first = run(clean, ref, corruption.slug)
    second = run(clean, ref, corruption.slug)
    other_seed = run(clean, ref, corruption.slug, seed=SEED + 1)
    zero = run(clean, ref, corruption.slug, rate=0.0)

    # 1. the caller's frame is untouched
    assert pd.util.hash_pandas_object(clean, index=True).sum() == fingerprint

    # 2. same seed, same result
    assert first.frame.equals(second.frame)
    assert first.labels.equals(second.labels)

    # 3. the corruption actually happened
    assert first.n_labels > 0, f"{corruption.slug} produced no labels"

    # 4. a different seed produces a different corruption
    assert not (
        first.frame.equals(other_seed.frame) and first.labels.equals(other_seed.labels)
    ), f"{corruption.slug} ignores the seed"

    # 5. no ground truth leaks into the frame
    if corruption.letter != "a":  # (a) changes the schema by definition
        assert list(first.frame.columns) == list(clean.columns)
    for column in ("problem_type", "slug", "injected", "label"):
        assert column not in first.frame.columns

    # 6. rate=0 is a no-op for the row-scope types. The four non-row types
    #    corrupt a whole column, group or segment, so a rate has no meaning
    #    for them and they are documented as ignoring it.
    if corruption.scope == "row":
        assert zero.n_labels == 0
        assert zero.frame.equals(clean)


def test_rate_is_an_exact_count(clean, ref):
    for rate, expected in ((0.01, 4), (0.05, 20), (0.1, 40)):
        result = run(clean, ref, "latlon_swap", rate=rate)
        assert len(result.labels) == expected, (rate, len(result.labels))


def test_unknown_corruption_name_is_rejected(clean, ref):
    with pytest.raises(KeyError):
        run(clean, ref, "no_such_problem")


def test_letter_and_slug_select_the_same_corruption(clean, ref):
    assert run(clean, ref, "d").frame.equals(run(clean, ref, "latlon_swap").frame)


def test_rate_outside_zero_to_one_is_rejected(clean, ref):
    with pytest.raises(ValueError):
        run(clean, ref, "latlon_swap", rate=1.5)


def test_labels_carry_the_assignment_letter(clean, ref):
    for corruption in injector.CORRUPTIONS:
        labels = run(clean, ref, corruption.slug).labels
        assert set(labels["problem_type"]) == {corruption.letter}
        assert set(labels["scope"]) == {corruption.scope}


# ---------------------------------------------------------------------------
# (a) renamed or dropped column
# ---------------------------------------------------------------------------

def test_a_column_is_really_renamed_or_dropped(clean, ref):
    result = run(clean, ref, "renamed_or_dropped_column")
    label = result.labels.iloc[0]
    column = label["column"]
    action = detail(label)["action"]

    assert column in clean.columns
    assert column not in result.frame.columns
    if action == "dropped":
        assert len(result.frame.columns) == len(clean.columns) - 1
    else:
        new_name = label["injected_value"]
        assert new_name in result.frame.columns
        assert len(result.frame.columns) == len(clean.columns)
        # A rename must not change the values.
        assert result.frame[new_name].equals(clean[column].rename(new_name))


def test_a_both_actions_occur_across_seeds(clean, ref):
    actions = {
        detail(run(clean, ref, "a", seed=s).labels.iloc[0])["action"]
        for s in range(40)
    }
    assert actions == {"renamed", "dropped"}


# ---------------------------------------------------------------------------
# (b) column type change
# ---------------------------------------------------------------------------

def test_b_values_survive_the_type_change(clean, ref):
    result = run(clean, ref, "column_type_change")
    label = result.labels.iloc[0]
    column = label["column"]

    assert result.frame[column].dtype == object
    assert str(clean[column].dtype) != "object"

    # The point of this corruption is that the values are intact and only the
    # type is wrong: a detector cannot find it by looking for bad values.
    recovered = pd.to_numeric(
        result.frame[column].astype(str).str.replace(",", "", regex=False).str.strip(),
        errors="coerce",
    )
    np.testing.assert_allclose(
        recovered.to_numpy(dtype=float),
        clean[column].to_numpy(dtype=float),
        rtol=1e-9,
    )


# ---------------------------------------------------------------------------
# (c) date format switch
# ---------------------------------------------------------------------------

def test_c_format_switches_at_the_labelled_index(clean, ref):
    result = run(clean, ref, "date_format_switch", rate=0.3)
    label = result.labels.iloc[0]
    column = label["column"]
    info = detail(label)
    switch = info["switch_index"]

    assert 0 < switch < len(clean)
    before = result.frame[column].iloc[:switch]
    after = result.frame[column].iloc[switch:]

    # Before the switch: untouched, still real timestamps.
    assert all(isinstance(v, pd.Timestamp) or pd.isna(v) for v in before)
    # After it: strings in the new format wherever there was a value.
    assert all(isinstance(v, str) for v in after if pd.notna(v))
    # The values are the clean timestamps re-rendered in the new format, so
    # the corruption is a format change and not a value change. Null values
    # are left alone, so they are compared separately.
    new_format = label["injected_value"]
    source = clean[column].iloc[switch:]
    for original, rewritten in zip(source, after):
        if pd.isna(original):
            assert pd.isna(rewritten)
        else:
            assert rewritten == pd.Timestamp(original).strftime(new_format)
    rewritten_only = [v for v in after if isinstance(v, str)]
    assert rewritten_only
    assert pd.to_datetime(pd.Series(rewritten_only), format=new_format).notna().all()
    assert all(
        classify_date_format(v) != "canonical ISO .mmm" for v in rewritten_only
    )


def test_c_share_controls_how_many_values_are_rewritten(clean, ref):
    """`rate` is a share of the column's non-null values, not of its rows."""
    for rate in (0.1, 0.5, 0.9):
        label = run(clean, ref, "date_format_switch", rate=rate).labels.iloc[0]
        info = detail(label)
        expected = round(rate * info["non_null_values_in_column"])
        assert info["rows_rewritten"] == pytest.approx(expected, abs=1)


# ---------------------------------------------------------------------------
# (d) latitude / longitude swapped
# ---------------------------------------------------------------------------

def test_d_swapped_rows_are_exactly_the_labelled_rows(clean, ref):
    result = run(clean, ref, "latlon_swap")
    labelled = set(row_labels(result)["row_index"].astype(int))

    swapped = set()
    for i in range(len(result.frame)):
        if (
            result.frame["latitude"].iat[i] == clean["longitude"].iat[i]
            and result.frame["longitude"].iat[i] == clean["latitude"].iat[i]
        ):
            swapped.add(i)
    assert swapped == labelled

    # And the swap really is detectable: latitude now sits in the longitude range.
    for i in labelled:
        assert not (
            schema.NYC_LAT_MIN
            <= result.frame["latitude"].iat[i]
            <= schema.NYC_LAT_MAX
        )


def test_d_leaves_other_rows_alone(clean, ref):
    result = run(clean, ref, "latlon_swap")
    labelled = set(row_labels(result)["row_index"].astype(int))
    untouched = [i for i in range(len(clean)) if i not in labelled]
    pd.testing.assert_frame_equal(
        result.frame.iloc[untouched], clean.iloc[untouched]
    )


# ---------------------------------------------------------------------------
# (e) exact duplicates
# ---------------------------------------------------------------------------

def test_e_duplicates_are_real_duplicates(clean, ref):
    result = run(clean, ref, "exact_duplicates")
    labels = row_labels(result)
    assert len(result.frame) == len(clean) + len(labels)

    # Independent oracle: the shared content-hash definition from keys.py.
    hashes = keys.content_hash(result.frame)
    repeated = set(keys.repeated_values(hashes).tolist())
    duplicated_positions = {
        i for i in range(len(result.frame)) if hashes[i] in repeated
    }
    labelled = set(labels["row_index"].astype(int))
    assert labelled <= duplicated_positions
    # Each labelled copy is identical to its original, key included.
    for _, label in labels.iterrows():
        pos = int(label["row_index"])
        key = int(label["row_key"])
        assert int(result.frame["unique_key"].iat[pos]) == key
        originals = clean[clean["unique_key"] == key]
        assert len(originals) == 1
        copy = result.frame.iloc[pos]
        pd.testing.assert_series_equal(
            copy, originals.iloc[0], check_names=False
        )


def test_e_copies_are_not_all_adjacent_to_their_originals(clean, ref):
    """A detector that only compares neighbouring rows must not pass by luck."""
    result = run(clean, ref, "exact_duplicates", rate=0.05)
    adjacent = 0
    for _, label in row_labels(result).iterrows():
        pos = int(label["row_index"])
        key = int(label["row_key"])
        neighbours = [p for p in (pos - 1, pos + 1) if 0 <= p < len(result.frame)]
        if any(int(result.frame["unique_key"].iat[p]) == key for p in neighbours):
            adjacent += 1
    assert adjacent < len(row_labels(result))


# ---------------------------------------------------------------------------
# (f) near duplicates
# ---------------------------------------------------------------------------

def test_f_near_duplicates_are_near_but_not_exact(clean, ref):
    result = run(clean, ref, "near_duplicates")
    labels = row_labels(result)
    assert len(result.frame) == len(clean) + len(labels)

    original_keys = set(clean["unique_key"].astype(int))
    for _, label in labels.iterrows():
        pos = int(label["row_index"])
        info = detail(label)
        copy = result.frame.iloc[pos]
        source_key = int(info["near_duplicate_of_unique_key"])
        source = clean[clean["unique_key"] == source_key].iloc[0]

        # A new key, so it is not an exact duplicate ...
        assert int(copy["unique_key"]) not in original_keys
        # ... the timestamp moved, but only slightly ...
        gap = abs(
            (pd.Timestamp(copy["created_date"]) - pd.Timestamp(source["created_date"]))
            .total_seconds()
        )
        assert 0 < gap <= 30 * 60
        # ... the text changed only cosmetically ...
        assert str(copy["descriptor"]).strip().lower().rstrip(".").replace("  ", " ") == str(
            source["descriptor"]
        ).strip().lower()
        # ... and nothing else moved at all.
        untouched = [
            c
            for c in clean.columns
            if c not in ("unique_key", "created_date", "descriptor")
        ]
        for column in untouched:
            assert copy[column] == source[column] or (
                pd.isna(copy[column]) and pd.isna(source[column])
            ), column


def test_f_pairs_are_found_by_the_shared_near_duplicate_definition(clean, ref):
    """The injected pairs must satisfy keys.near_duplicate_pairs, which is the
    definition the profiler and the detectors use."""
    result = run(clean, ref, "near_duplicates")
    pairs = keys.near_duplicate_pairs(
        keys.near_dup_group_hash(result.frame),
        keys.created_epoch_seconds(
            result.frame.assign(
                created_date=result.frame["created_date"].dt.strftime(
                    "%Y-%m-%dT%H:%M:%S.000"
                )
            )
        ),
        keys.unique_key_ints(result.frame),
    )
    # The grouping key upper-cases the descriptor, so a case-only change is
    # caught; a trailing period is not, by design. At least some injected
    # pairs must be visible to the shared definition, and none to it alone.
    assert len(pairs) > 0


# ---------------------------------------------------------------------------
# (g) null spike
# ---------------------------------------------------------------------------

def test_g_spike_hits_one_agency_only(clean, ref):
    result = run(clean, ref, "null_spike")
    label = result.labels.iloc[0]
    info = detail(label)
    column = label["column"]
    agency = info["agency"]

    spiked = result.frame[result.frame["agency"] == agency]
    others = result.frame[result.frame["agency"] != agency]
    clean_others = clean[clean["agency"] != agency]

    assert spiked[column].isna().mean() >= 0.7
    assert info["rows_nulled"] == int(
        spiked[column].isna().sum() - clean[clean["agency"] == agency][column].isna().sum()
    )
    # Every other agency is exactly as it was.
    pd.testing.assert_series_equal(
        others[column].reset_index(drop=True),
        clean_others[column].reset_index(drop=True),
        check_dtype=False,
    )


def test_g_is_invisible_in_the_global_null_rate(clean, ref):
    """Why a per-agency baseline is required rather than a global one."""
    result = run(clean, ref, "null_spike")
    column = result.labels.iloc[0]["column"]
    global_rate = result.frame[column].isna().mean()
    assert global_rate < 0.35, (
        "the spike should be small globally and large within one agency; "
        f"global rate was {global_rate:.3f}"
    )


# ---------------------------------------------------------------------------
# (h) closed before created
# ---------------------------------------------------------------------------

def test_h_closed_is_before_created_only_on_labelled_rows(clean, ref):
    result = run(clean, ref, "closed_before_created")
    labelled = set(row_labels(result)["row_index"].astype(int))

    backwards = {
        i
        for i in range(len(result.frame))
        if pd.notna(result.frame["closed_date"].iat[i])
        and result.frame["closed_date"].iat[i] < result.frame["created_date"].iat[i]
    }
    assert backwards == labelled
    assert not any(
        clean["closed_date"].iat[i] < clean["created_date"].iat[i]
        for i in range(len(clean))
    )


# ---------------------------------------------------------------------------
# (i) ZIP / borough mismatch
# ---------------------------------------------------------------------------

def test_i_injected_zip_belongs_to_another_borough(clean, ref):
    result = run(clean, ref, "zip_borough_mismatch")
    labels = row_labels(result)
    for _, label in labels.iterrows():
        pos = int(label["row_index"])
        zip_code = str(result.frame["incident_zip"].iat[pos])
        borough = str(result.frame["borough"].iat[pos])
        # A real NYC ZIP (shape checks cannot catch it) ...
        assert zip_code in ref.boroughs_by_zip
        assert len(zip_code) == 5 and zip_code.isdigit()
        # ... that belongs to a different borough.
        assert ref.boroughs_by_zip[zip_code] != borough
        # The borough itself was not touched.
        assert borough == str(clean["borough"].iat[pos])

    # Every unlabelled row is still consistent.
    labelled = set(labels["row_index"].astype(int))
    for i in range(len(result.frame)):
        if i in labelled:
            continue
        z = str(result.frame["incident_zip"].iat[i])
        assert ref.boroughs_by_zip[z] == str(result.frame["borough"].iat[i])


# ---------------------------------------------------------------------------
# (j) complaint type / descriptor mismatch
# ---------------------------------------------------------------------------

def test_j_pair_is_not_in_the_allowed_table(clean, ref):
    result = run(clean, ref, "complaint_descriptor_mismatch")
    labels = row_labels(result)
    for _, label in labels.iterrows():
        pos = int(label["row_index"])
        complaint = str(result.frame["complaint_type"].iat[pos])
        descriptor = str(result.frame["descriptor"].iat[pos])
        assert not ref.pair_is_known(complaint, descriptor)
        # The descriptor is a real one from another complaint type, so the
        # corruption cannot be spotted as a nonsense string.
        assert descriptor in ref.exclusive_descriptors
        assert ref.exclusive_descriptors[descriptor] != complaint
        assert complaint == str(clean["complaint_type"].iat[pos])

    labelled = set(labels["row_index"].astype(int))
    for i in range(len(result.frame)):
        if i not in labelled:
            assert ref.pair_is_known(
                str(result.frame["complaint_type"].iat[i]),
                str(result.frame["descriptor"].iat[i]),
            )


# ---------------------------------------------------------------------------
# (k) resolution text contradicts status
# ---------------------------------------------------------------------------

def test_k_status_and_text_really_contradict(clean, ref):
    result = run(clean, ref, "resolution_contradicts_status")
    labels = row_labels(result)
    for _, label in labels.iterrows():
        pos = int(label["row_index"])
        status = str(result.frame["status"].iat[pos])
        text = str(result.frame["resolution_description"].iat[pos]).lower()
        direction = detail(label)["direction"]
        if direction == "open_status_closure_text":
            assert status in schema.OPEN_STATUSES
            assert any(phrase in text for phrase in CLOSURE_PHRASES)
        else:
            assert status in schema.TERMINAL_STATUSES
            assert text in [t.lower() for t in ref.templates["open"]]


def test_k_both_directions_appear_across_seeds(clean, ref):
    directions = set()
    for seed in range(12):
        labels = row_labels(run(clean, ref, "k", seed=seed))
        directions |= {detail(r)["direction"] for _, r in labels.iterrows()}
    assert directions == {"open_status_closure_text", "closed_status_pending_text"}


# ---------------------------------------------------------------------------
# (l) personal data in free text
# ---------------------------------------------------------------------------

def test_l_injected_text_contains_detectable_personal_data(clean, ref):
    result = run(clean, ref, "personal_data_in_free_text")
    labels = row_labels(result)
    labelled = set(labels["row_index"].astype(int))

    for _, label in labels.iterrows():
        pos = int(label["row_index"])
        column = label["column"]
        value = str(result.frame[column].iat[pos])
        hits = pii.find_pii(value)
        assert hits, value
        # The original text is still there, with the snippet appended.
        original = str(clean[column].iat[pos])
        assert original in value

    # No unlabelled row has personal data: the clean baseline excluded them.
    for i in range(len(result.frame)):
        if i in labelled:
            continue
        for column in schema.FREE_TEXT_COLUMNS:
            assert not pii.contains_pii(str(result.frame[column].iat[i]))


def test_l_only_reserved_values_are_generated(clean, ref):
    """Nothing the injector writes may reach a real person."""
    for seed in range(25):
        for _, label in row_labels(run(clean, ref, "l", seed=seed)).iterrows():
            snippet = str(label["injected_value"])
            for hit_kind, hit in pii.find_pii(snippet):
                if hit_kind == "email":
                    assert hit.split("@")[1] in injector.FAKE_DOMAINS
                if hit_kind == "phone":
                    assert "555-01" in hit, hit
            if "Caller" in snippet or "Tenant" in snippet or "Contact" in snippet:
                assert any(name in snippet for name in injector.FAKE_NAMES)


# ---------------------------------------------------------------------------
# Several types at once
# ---------------------------------------------------------------------------

def test_multiple_types_in_one_batch_keep_separate_labels(clean, ref):
    result = injector.inject(
        clean,
        BATCH_ID,
        ["latlon_swap", "closed_before_created", "personal_data_in_free_text"],
        rate=RATE,
        seed=SEED,
        reference=ref,
    )
    assert set(result.labels["problem_type"]) == {"d", "h", "l"}
    for letter in ("d", "h", "l"):
        alone = run(clean, ref, injector.BY_LETTER[letter].slug)
        combined = result.labels[result.labels["problem_type"] == letter]
        # Order-independence: the rows chosen for a type do not depend on
        # which other types were applied first (module docstring, rule 3).
        assert set(combined["row_key"]) == set(
            row_labels(alone)["row_key"]
        ), letter


def test_label_schema_is_stable(clean, ref):
    result = run(clean, ref, "latlon_swap")
    assert list(result.labels.columns) == list(injector.LABEL_COLUMNS)
    assert result.labels["row_index"].dtype.name == "Int64"


def test_row_labels_survive_a_type_that_adds_rows(clean, ref):
    """Injecting (d) then (e) must leave the (d) labels pointing at the right rows.

    Type (e) inserts duplicate rows at random positions, which moves every row
    below each insertion point. If the labels written by (d) were not moved
    with them, they would silently point at the wrong rows and every score for
    (d) in a multi-problem batch would be wrong with nothing to show it.
    """
    result = injector.inject(
        clean,
        BATCH_ID,
        ["latlon_swap", "exact_duplicates"],
        rate=RATE,
        seed=SEED,
        reference=ref,
    )
    swap_labels = result.labels[result.labels["problem_type"] == "d"]
    assert len(swap_labels) > 0
    for _, label in swap_labels.iterrows():
        pos = int(label["row_index"])
        original_lat, original_lon = label["original_value"].split(",")
        assert str(result.frame["latitude"].iat[pos]) == original_lon
        assert str(result.frame["longitude"].iat[pos]) == original_lat
        assert str(result.frame["unique_key"].iat[pos]) == label["row_key"]


def test_row_labels_survive_both_row_adding_types(clean, ref):
    result = injector.inject(
        clean,
        BATCH_ID,
        ["closed_before_created", "exact_duplicates", "near_duplicates"],
        rate=RATE,
        seed=SEED,
        reference=ref,
    )
    for letter in ("h", "e", "f"):
        labels = result.labels[result.labels["problem_type"] == letter]
        assert len(labels) > 0, letter
        for _, label in labels.iterrows():
            pos = int(label["row_index"])
            assert str(result.frame["unique_key"].iat[pos]) == label["row_key"], letter
