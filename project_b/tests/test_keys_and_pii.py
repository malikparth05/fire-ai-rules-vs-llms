"""Tests for the two modules every other module depends on: the duplicate
definitions (`keys.py`) and the personal-data patterns (`pii.py`).

These are where a quiet mistake would do the most damage. If `content_hash`
ignored a column, every duplicate count in Project B would be wrong and
nothing would fail. If `PHONE_RE` matched a bare 10-digit number, the type (l)
false-alarm rate would be a measurement of NYC house numbers.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from project_b import keys, pii
from project_b.tests import fixtures


# ---------------------------------------------------------------------------
# keys.py
# ---------------------------------------------------------------------------

def test_content_hash_ignores_unique_key_and_nothing_else():
    frame = fixtures.clean_batch(n_rows=20)
    base = keys.content_hash(frame)

    changed_key = frame.copy()
    changed_key.loc[0, "unique_key"] = 999_999_999
    assert keys.content_hash(changed_key)[0] == base[0]

    for column in frame.columns:
        if column == "unique_key":
            continue
        tweaked = frame.copy()
        if pd.api.types.is_numeric_dtype(tweaked[column]):
            tweaked.loc[0, column] = tweaked.loc[0, column] + 1
        elif pd.api.types.is_datetime64_any_dtype(tweaked[column]):
            tweaked.loc[0, column] = tweaked.loc[0, column] + pd.Timedelta(minutes=1)
        else:
            tweaked.loc[0, column] = str(tweaked.loc[0, column]) + "X"
        assert keys.content_hash(tweaked)[0] != base[0], column


def test_near_dup_group_hash_excludes_rows_without_an_address():
    frame = fixtures.clean_batch(n_rows=5)
    frame.loc[0, "incident_address"] = ""
    hashes = keys.near_dup_group_hash(frame)
    assert hashes[0] == keys.NO_GROUP
    assert all(h != keys.NO_GROUP for h in hashes[1:])


def test_near_dup_group_hash_is_case_insensitive_on_text():
    frame = fixtures.clean_batch(n_rows=2)
    frame.loc[1, :] = frame.loc[0, :]
    frame.loc[1, "unique_key"] = 1
    frame.loc[1, "descriptor"] = str(frame.loc[0, "descriptor"]).lower()
    frame.loc[1, "incident_address"] = str(frame.loc[0, "incident_address"]).lower()
    hashes = keys.near_dup_group_hash(frame)
    assert hashes[0] == hashes[1]


def test_near_duplicate_pairs_respects_the_window():
    group = np.array([7, 7, 7], dtype="uint64")
    key = np.array([1, 2, 3], dtype="int64")
    when = np.array([0, 1800, 1800 + 7200], dtype="int64")
    pairs = keys.near_duplicate_pairs(group, when, key)
    assert pairs == [(1, 2, 1800)]  # the third row is beyond the hour


def test_near_duplicate_pairs_ignores_other_groups_and_unparseable_dates():
    group = np.array([1, 2, keys.NO_GROUP, 1], dtype="uint64")
    key = np.array([10, 20, 30, 40], dtype="int64")
    when = np.array([0, 10, 10, -1], dtype="int64")
    assert keys.near_duplicate_pairs(group, when, key) == []


def test_created_epoch_seconds_refuses_to_guess_a_format():
    frame = pd.DataFrame(
        {"created_date": ["2023-01-01T00:00:00.000", "01/01/2023 12:00:00 AM", ""]}
    )
    seconds = keys.created_epoch_seconds(frame)
    assert seconds[0] > 0
    # A non-canonical format is -1, not a guess. Guessing is what a
    # date-format switch exploits.
    assert seconds[1] == -1
    assert seconds[2] == -1


def test_repeated_values():
    assert list(keys.repeated_values(np.array([1, 2, 2, 3, 3, 3]))) == [2, 3]
    assert keys.repeated_values(np.array([], dtype="int64")).size == 0


# ---------------------------------------------------------------------------
# pii.py
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "text,kinds",
    [
        ("Call tenant at (212) 555-0199 about the leak", {"phone"}),
        ("please call 212-639-9675 for the report", {"phone"}),
        ("+1 718.555.0100", {"phone"}),
        ("email jane.doe@example.com for access", {"email"}),
        ("contact John Smith on the 3rd floor", {"name"}),
        ("Tenant Dana Whitfield, phone (917) 555-0143", {"name", "phone"}),
    ],
)
def test_patterns_match_what_they_should(text, kinds):
    assert {kind for kind, _ in pii.find_pii(text)} == kinds


@pytest.mark.parametrize(
    "text",
    [
        "Request 56408061 closed at 123 EAST 45 STREET",   # a key and a house number
        "Precinct 112 responded",
        "2125550199",                                       # a bare 10-digit run
        "The Department of Buildings closed this complaint.",
        "BBL 4021460028",
        "",
    ],
)
def test_patterns_do_not_match_ordinary_311_text(text):
    assert pii.find_pii(text) == []


def test_redaction_removes_every_hit():
    text = "Tenant Dana Whitfield, phone (917) 555-0143, email d.w@example.org"
    redacted = pii.redact(text)
    assert pii.find_pii(redacted) == []
    assert "555-0143" not in redacted
    assert "example.org" not in redacted
    assert "<phone redacted>" in redacted


def test_no_pattern_has_a_capturing_group():
    """`Series.str.contains` warns on one, and only group(0) is ever read."""
    for name, pattern in pii.PATTERNS.items():
        assert pattern.groups == 0, name
