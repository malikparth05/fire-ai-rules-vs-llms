"""A synthetic clean batch and reference tables, for tests that must not
depend on a 3.2 M-row download.

The split of work is deliberate:

*   **These fixtures** are what the unit tests use. They are built in-process,
    satisfy every clean-baseline invariant by construction, and make the tests
    runnable in a fresh clone with no network and no data.
*   **`python -m project_b.injector --self-check`** runs the same 12
    corruptions against a real clean batch from the actual extract and writes
    `project_b/results/injector_self_check.json`. That is the evidence the
    injector works on the data; the tests are the evidence it works at all.

A fixture that quietly violated a clean invariant would make the oracles in
`test_injector.py` meaningless, so `test_fixtures.py` checks the fixture
against `project_b.clean`'s own checks.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from project_b import schema
from project_b.reference import Reference

# Five ZIPs per borough, each unambiguous — enough for the type (i) injector to
# always have a wrong-borough ZIP available.
FIXTURE_ZIP_TO_BOROUGH: dict[str, str] = {
    "10001": "MANHATTAN", "10002": "MANHATTAN", "10003": "MANHATTAN",
    "10451": "BRONX", "10452": "BRONX", "10453": "BRONX",
    "11201": "BROOKLYN", "11202": "BROOKLYN", "11203": "BROOKLYN",
    "11354": "QUEENS", "11355": "QUEENS", "11356": "QUEENS",
    "10301": "STATEN ISLAND", "10302": "STATEN ISLAND", "10303": "STATEN ISLAND",
}

# (complaint_type, descriptor) pairs. Each descriptor belongs to exactly one
# complaint type, which is what the type (j) injector needs.
FIXTURE_PAIRS: dict[str, tuple[str, ...]] = {
    "Noise - Residential": ("Loud Music/Party", "Banging/Pounding"),
    "HEAT/HOT WATER": ("ENTIRE BUILDING", "APARTMENT ONLY"),
    "Illegal Parking": ("Blocked Hydrant", "Double Parked Blocking Traffic"),
    "Street Condition": ("Pothole", "Failed Street Repair"),
    "Water System": ("Hydrant Leaking", "Catch Basin Clogged"),
}

FIXTURE_AGENCIES = ("NYPD", "HPD", "DOT", "DEP")

TERMINAL_TEMPLATES = (
    "The Police Department responded to the complaint and took action to fix the condition.",
    "The Department of Housing Preservation and Development inspection was performed and a violation was issued.",
    "The Department of Transportation inspected the condition and the issue was resolved.",
    "The Department of Environmental Protection investigated and no further action is required.",
)
OPEN_TEMPLATES = (
    "Your complaint has been assigned to an inspector and will be inspected.",
    "The condition is under investigation by the agency.",
    "An inspection is scheduled and the agency will respond.",
)


def clean_batch(n_rows: int = 400, seed: int = 11) -> pd.DataFrame:
    """A typed, clean batch with the same columns and dtypes as `clean.py` writes."""
    rng = np.random.default_rng(seed)
    zips = list(FIXTURE_ZIP_TO_BOROUGH)
    complaints = list(FIXTURE_PAIRS)

    # The last 10% of rows are open requests. Real 311 data is mostly Closed
    # and so is the clean baseline, but a fixture with a single status class
    # cannot exercise the (k) text classifier at all — and "the model could
    # not be fitted" is a finding that belongs in the results, not a gap in
    # the tests.
    open_from = int(0.9 * n_rows)
    rows = []
    for i in range(n_rows):
        zip_code = zips[int(rng.integers(len(zips)))]
        borough = FIXTURE_ZIP_TO_BOROUGH[zip_code]
        complaint = complaints[int(rng.integers(len(complaints)))]
        descriptor = FIXTURE_PAIRS[complaint][int(rng.integers(len(FIXTURE_PAIRS[complaint])))]
        agency = FIXTURE_AGENCIES[int(rng.integers(len(FIXTURE_AGENCIES)))]
        created = pd.Timestamp("2023-03-01") + pd.Timedelta(minutes=int(7 * i + rng.integers(0, 5)))
        is_open = i >= open_from
        closed = (
            pd.NaT if is_open else created + pd.Timedelta(hours=int(rng.integers(1, 72)))
        )
        rows.append(
            {
                "unique_key": 70_000_000 + i,
                "created_date": created,
                "closed_date": closed,
                "resolution_action_updated_date": closed,
                "agency": agency,
                "agency_name": f"{agency} full name",
                "complaint_type": complaint,
                "descriptor": descriptor,
                "location_type": "Street/Sidewalk",
                "incident_zip": zip_code,
                # Unique per row, so no two rows form a natural near-duplicate.
                "incident_address": f"{100 + i} FIXTURE STREET",
                "street_name": "FIXTURE STREET",
                "city": "NEW YORK",
                "status": "Open" if is_open else "Closed",
                "resolution_description": (
                    OPEN_TEMPLATES[i % len(OPEN_TEMPLATES)]
                    if is_open
                    else TERMINAL_TEMPLATES[i % len(TERMINAL_TEMPLATES)]
                ),
                "borough": borough,
                "community_board": f"0{1 + (i % 9)} {borough}",
                "latitude": 40.70 + float(rng.random()) * 0.2,
                "longitude": -73.95 - float(rng.random()) * 0.2,
                "x_coordinate_state_plane": 1_000_000.0 + float(rng.integers(0, 50_000)),
                "y_coordinate_state_plane": 200_000.0 + float(rng.integers(0, 50_000)),
                "open_data_channel_type": "ONLINE",
            }
        )
    df = pd.DataFrame(rows)

    # The null-spike injector needs an agency with at least
    # NULL_SPIKE_MIN_AGENCY_ROWS rows, so a full-size fixture guarantees it.
    # Small fixtures (used for the raw-frame builder below) do not need to.
    if n_rows >= 400:
        from project_b.injector import NULL_SPIKE_MIN_AGENCY_ROWS

        for agency in FIXTURE_AGENCIES:
            assert (df["agency"] == agency).sum() >= NULL_SPIKE_MIN_AGENCY_ROWS, agency

    for col in df.columns:
        if col == "unique_key":
            df[col] = df[col].astype("int64")
        elif col in schema.DATE_COLUMNS:
            df[col] = pd.to_datetime(df[col])
        elif col in (
            "latitude",
            "longitude",
            "x_coordinate_state_plane",
            "y_coordinate_state_plane",
        ):
            df[col] = df[col].astype("float64")
        else:
            df[col] = df[col].astype("string")
    return df


def reference(n_rows: int = 400, seed: int = 11) -> Reference:
    """Reference tables consistent with `clean_batch`."""
    batch = clean_batch(n_rows=n_rows, seed=seed)
    pairs = {
        f"{c}||{d}": 100 for c, descriptors in FIXTURE_PAIRS.items() for d in descriptors
    }
    exclusive = {
        d: c for c, descriptors in FIXTURE_PAIRS.items() for d in descriptors
    }
    tables = {
        "built_at_utc": "fixture",
        "built_from": {"split": "fixture", "clean_parts": 0, "rows": len(batch)},
        "thresholds": {"min_pair_rows": 5},
        "allowed_pairs": pairs,
        "distinct_pairs_seen": len(pairs),
        "pairs_below_threshold": 0,
        "descriptors_by_complaint_type": {
            c: {d: 100 for d in descriptors} for c, descriptors in FIXTURE_PAIRS.items()
        },
        "exclusive_descriptors": exclusive,
        "category_frequencies": {},
        "agency_profile": {"rows_per_agency": {}, "empty_rate_by_agency": {}},
        "resolution_templates": {
            "terminal": [{"text": t, "rows": 100} for t in TERMINAL_TEMPLATES],
            "open": [{"text": t, "rows": 100} for t in OPEN_TEMPLATES],
        },
        "numeric_summary": {},
    }
    return Reference(tables, dict(FIXTURE_ZIP_TO_BOROUGH))


# ---------------------------------------------------------------------------
# A raw (all-text) frame with one planted defect per clean check
# ---------------------------------------------------------------------------

def raw_frame() -> tuple[pd.DataFrame, dict[str, list[str]]]:
    """A text frame shaped like the download, plus the planted defects.

    Returns `(frame, planted)` where `planted` maps a check name from
    `clean.CHECK_ORDER` to the `unique_key`s that should fail it. The test then
    asserts that each check fires on exactly those rows — which is how a check
    that stops matching, or starts matching too much, gets caught.
    """
    base = clean_batch(n_rows=40, seed=5)

    def stamp(value) -> str:
        """A timestamp as the download renders it; NaT becomes an empty field."""
        return (
            ""
            if pd.isna(value)
            else pd.Timestamp(value).strftime("%Y-%m-%dT%H:%M:%S.000")
        )

    rows: list[dict] = []
    for _, row in base.iterrows():
        rows.append(
            {
                "unique_key": str(int(row["unique_key"])),
                "created_date": stamp(row["created_date"]),
                "closed_date": stamp(row["closed_date"]),
                "resolution_action_updated_date": stamp(
                    row["resolution_action_updated_date"]
                ),
                "agency": str(row["agency"]),
                "agency_name": str(row["agency_name"]),
                "complaint_type": str(row["complaint_type"]),
                "descriptor": str(row["descriptor"]),
                "location_type": str(row["location_type"]),
                "incident_zip": str(row["incident_zip"]),
                "incident_address": str(row["incident_address"]),
                "street_name": str(row["street_name"]),
                "city": str(row["city"]),
                "status": str(row["status"]),
                "resolution_description": str(row["resolution_description"]),
                "borough": str(row["borough"]),
                "community_board": str(row["community_board"]),
                "latitude": f"{row['latitude']:.6f}",
                "longitude": f"{row['longitude']:.6f}",
                "x_coordinate_state_plane": f"{row['x_coordinate_state_plane']:.0f}",
                "y_coordinate_state_plane": f"{row['y_coordinate_state_plane']:.0f}",
                "open_data_channel_type": str(row["open_data_channel_type"]),
            }
        )

    planted: dict[str, list[str]] = {}

    def plant(check: str, template_index: int, **changes) -> str:
        """Append a copy of row `template_index` with `changes` applied."""
        row = dict(rows[template_index])
        row["unique_key"] = str(90_000_000 + len(planted) * 10)
        row["incident_address"] = f"{900 + len(planted)} PLANTED STREET"
        row.update(changes)
        rows.append(row)
        planted.setdefault(check, []).append(row["unique_key"])
        return row["unique_key"]

    plant("unique_key_missing_or_not_numeric", 0)
    rows[-1]["unique_key"] = "not-a-number"
    planted["unique_key_missing_or_not_numeric"] = ["not-a-number"]

    plant("created_date_not_canonical", 1, created_date="03/05/2023 11:30:00 AM")
    plant("created_date_outside_2023", 2, created_date="2022-12-31T23:00:00.000")
    plant("closed_date_not_canonical", 3, closed_date="05-03-2023 14:00")
    plant("closed_date_before_created_date", 4, closed_date="2023-03-01T00:00:00.000",
          created_date="2023-03-02T00:00:00.000")
    plant("status_unknown", 5, status="Escalated")
    # Closed with no closed_date, rather than Open with one: an Open row would
    # also contradict its closure text and trip the next check too.
    plant("status_disagrees_with_closed_date", 6, closed_date="")
    plant("resolution_description_empty", 7, resolution_description="")
    # Open status with a closure text. closed_date is cleared so that this
    # row plants exactly one defect: left set, it would also trip
    # status_disagrees_with_closed_date and the test could not tell the two
    # checks apart.
    plant(
        "resolution_text_contradicts_status",
        8,
        status="Open",
        closed_date="",
        resolution_description=TERMINAL_TEMPLATES[0],
    )
    plant("agency_empty", 9, agency="")
    plant("complaint_type_empty", 10, complaint_type="")
    plant("descriptor_empty", 11, descriptor="")
    # "11999" is five digits and absent from the fixture ZIP table, so this
    # row plants only the borough defect: a mapped ZIP would also disagree
    # with "Unspecified" and trip the ZIP/borough check.
    plant("borough_not_a_named_borough", 12, borough="Unspecified",
          incident_zip="11999")
    plant("incident_zip_not_five_digits", 13, incident_zip="1120")
    plant("incident_zip_disagrees_with_borough", 14, incident_zip="10001",
          borough="BROOKLYN")
    plant("incident_address_empty", 15, incident_address="")
    plant("coordinates_missing", 16, latitude="", longitude="")
    plant("coordinates_not_numeric", 17, latitude="n/a", longitude="n/a")
    zeroed_key = plant("coordinates_zeroed", 18, latitude="0", longitude="0")
    plant("coordinates_outside_nyc_box", 19, latitude="51.507351", longitude="-0.127758")
    # (0, 0) is outside the NYC box as well as zeroed — the two checks overlap
    # by construction, and the zeroed check exists only because a zeroed pair
    # is worth naming separately from a wrong one.
    planted["coordinates_outside_nyc_box"].append(zeroed_key)
    plant("state_plane_missing_or_not_numeric", 20, x_coordinate_state_plane="")
    plant(
        "personal_data_in_free_text",
        21,
        resolution_description="Caller Dana Whitfield can be reached on (212) 555-0188.",
    )

    # (e) exact duplicate: the same content twice, two keys. Both rows fail.
    source = dict(rows[22])
    twin_a = dict(source)
    twin_a["unique_key"] = "91000000"
    twin_a["incident_address"] = "950 PLANTED STREET"
    twin_b = dict(twin_a)
    twin_b["unique_key"] = "91000001"
    rows.extend([twin_a, twin_b])
    planted["exact_duplicate_row"] = [twin_a["unique_key"], twin_b["unique_key"]]

    # (f) near duplicate: same group key, 10 minutes apart. Both rows fail.
    near_a = dict(rows[23])
    near_a["unique_key"] = "92000000"
    near_a["incident_address"] = "960 PLANTED STREET"
    near_a["created_date"] = "2023-03-10T09:00:00.000"
    # Keep the pair internally consistent: moving created_date without moving
    # closed_date would plant a second, unintended defect (closed < created).
    near_a["closed_date"] = "2023-03-11T09:00:00.000"
    near_a["resolution_action_updated_date"] = near_a["closed_date"]
    near_b = dict(near_a)
    near_b["unique_key"] = "92000001"
    near_b["created_date"] = "2023-03-10T09:10:00.000"
    near_b["resolution_description"] = TERMINAL_TEMPLATES[1]
    rows.extend([near_a, near_b])
    planted["near_duplicate_row"] = [near_a["unique_key"], near_b["unique_key"]]
    # An exact duplicate is also a near-duplicate — same group key, zero
    # seconds apart — so the exact-duplicate twins fail this check too. The
    # clean baseline excludes both kinds, and the benchmark scores them
    # separately because the injector labels them separately.
    planted["near_duplicate_row"].extend(planted["exact_duplicate_row"])

    frame = pd.DataFrame(rows).astype(str)
    return frame, planted
