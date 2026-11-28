"""Shared vocabulary for Project B: columns, canonical formats, and the
plausibility bounds every detector family is allowed to assume.

Everything here is a *declared constant*, not a learned threshold. Learned
thresholds live in `project_b/reference.py` and are derived from the data with
the derivation recorded, so that the two kinds of knowledge never get confused
in the results.
"""
from __future__ import annotations

from typing import Final

# ---------------------------------------------------------------------------
# Columns
# ---------------------------------------------------------------------------

DATE_COLUMNS: Final[tuple[str, ...]] = (
    "created_date",
    "closed_date",
    "resolution_action_updated_date",
)

# Columns that must hold a number if they hold anything at all.
NUMERIC_COLUMNS: Final[tuple[str, ...]] = (
    "unique_key",
    "latitude",
    "longitude",
    "x_coordinate_state_plane",
    "y_coordinate_state_plane",
)

# Free text, so: the place personal data hides and the place an LLM earns its
# keep.
FREE_TEXT_COLUMNS: Final[tuple[str, ...]] = (
    "descriptor",
    "resolution_description",
    "incident_address",
)

CATEGORICAL_COLUMNS: Final[tuple[str, ...]] = (
    "agency",
    "agency_name",
    "complaint_type",
    "descriptor",
    "location_type",
    "status",
    "borough",
    "city",
    "open_data_channel_type",
    "community_board",
)

# ---------------------------------------------------------------------------
# Canonical formats
# ---------------------------------------------------------------------------

# What Socrata serves for this dataset: '2023-01-01T00:32:00.000'.
CANONICAL_DATE_FORMAT: Final[str] = "%Y-%m-%dT%H:%M:%S.%f"
CANONICAL_DATE_REGEX: Final[str] = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}"

# ---------------------------------------------------------------------------
# Plausibility bounds
# ---------------------------------------------------------------------------

# A generous box around the five boroughs. Deliberately generous: the point is
# to catch swapped or zeroed coordinates, not to adjudicate the shoreline.
NYC_LAT_MIN: Final[float] = 40.45
NYC_LAT_MAX: Final[float] = 40.95
NYC_LON_MIN: Final[float] = -74.30
NYC_LON_MAX: Final[float] = -73.65

BOROUGHS: Final[tuple[str, ...]] = (
    "BRONX",
    "BROOKLYN",
    "MANHATTAN",
    "QUEENS",
    "STATEN ISLAND",
)

# `borough` uses this literal for "we do not know", so it is a known-unknown
# rather than a defect.
BOROUGH_UNKNOWN: Final[str] = "Unspecified"

# Statuses that assert the request is finished.
TERMINAL_STATUSES: Final[tuple[str, ...]] = ("Closed",)
# Statuses that assert it is not.
OPEN_STATUSES: Final[tuple[str, ...]] = (
    "Open",
    "Assigned",
    "In Progress",
    "Pending",
    "Started",
)
