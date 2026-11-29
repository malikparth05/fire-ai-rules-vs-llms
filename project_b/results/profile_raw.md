# Raw-data profile — NYC 311, created in calendar 2023

Rows profiled: **3,224,723** in 53 weekly part(s). Socrata reported 3,224,723 rows for the same filter; full extract: **True**.
Retrieved 2026-11-28T17:11:59.973221+00:00; dataset last updated 2026-11-28T02:39:11+00:00.

`kind` separates three different things: **defect** (the value is wrong), 
**known_unknown** (the data declares it does not know), and **shape** (true of 
the data, not a defect, but it bounds what a detector may assume).

| ID | Finding | Kind | Count | Denominator | Rate |
|---|---|---|---:|---:|---:|
| P01 | Empty values by column | shape | 1,196,071 | 70,943,906 | 1.6859% |
| P02.1 | Date-format shapes in created_date | shape | 0 | 3,224,723 | 0.0000% |
| P02.2 | Date-format shapes in closed_date | shape | 0 | 3,224,723 | 0.0000% |
| P02.3 | Date-format shapes in resolution_action_updated_date | shape | 0 | 3,224,723 | 0.0000% |
| P03 | created_date outside calendar 2023 | defect | 0 | 3,224,723 | 0.0000% |
| P04 | closed_date earlier than created_date | defect | 4,313 | 3,224,723 | 0.1337% |
| P05 | status disagrees with whether closed_date is set | defect | 25,745 | 3,224,723 | 0.7984% |
| P06 | resolution_description contradicts status | defect | 77,028 | 3,224,723 | 2.3887% |
| P07 | Repeated unique_key | defect | 0 | 3,224,723 | 0.0000% |
| P08 | Exact duplicate rows (identical in all 21 non-key columns) | defect | 38,588 | 3,224,723 | 1.1966% |
| P09 | Near-duplicate candidate pairs | defect | 301,866 | 3,224,723 | 9.3610% |
| P10 | Coordinate problems | defect | 0 | 3,224,723 | 0.0000% |
| P11 | ZIP code and borough disagree | defect | 1,614 | 3,186,200 | 0.0507% |
| P12 | incident_zip is not five digits | defect | 3 | 3,224,723 | 0.0001% |
| P13 | borough is 'Unspecified' | known_unknown | 5,994 | 3,224,723 | 0.1859% |
| P14 | complaint_type / descriptor pairs seen exactly once | shape | 84 | 1,226 | 6.8515% |
| P15 | Leading/trailing or doubled whitespace in categorical fields | defect | 1,084 | 32,247,230 | 0.0034% |
| P16 | Empty-value rate per agency, per field (the null-spike baseline) | shape | 14 | 14 | 100.0000% |
| P17 | Personal data in free-text fields | defect | 113,339 | 3,224,723 | 3.5147% |
| P18 | Numeric columns holding values that are not numbers | defect | 0 | 16,123,615 | 0.0000% |

## Detail

### P01 — Empty values by column

*Method:* count of values that are empty or whitespace-only, per column, over every row

*Reading:* Emptiness is the baseline a null-spike detector has to beat. The per-agency breakdown in P16 is the part that matters: a global rate hides the fact that agencies differ by an order of magnitude.

```json
{
  "location_type": {
    "empty": 383525,
    "rate_pct": 11.8933
  },
  "city": {
    "empty": 163864,
    "rate_pct": 5.0815
  },
  "street_name": {
    "empty": 123423,
    "rate_pct": 3.8274
  },
  "incident_address": {
    "empty": 123347,
    "rate_pct": 3.825
  },
  "closed_date": {
    "empty": 61852,
    "rate_pct": 1.9181
  },
  "latitude": {
    "empty": 48579,
    "rate_pct": 1.5065
  },
  "longitude": {
    "empty": 48579,
    "rate_pct": 1.5065
  },
  "x_coordinate_state_plane": {
    "empty": 48493,
    "rate_pct": 1.5038
  },
  "y_coordinate_state_plane": {
    "empty": 47839,
    "rate_pct": 1.4835
  },
  "resolution_description": {
    "empty": 46058,
    "rate_pct": 1.4283
  },
  "descriptor": {
    "empty": 39318,
    "rate_pct": 1.2193
  },
  "incident_zip": {
    "empty": 38520,
    "rate_pct": 1.1945
  },
  "resolution_action_updated_date": {
    "empty": 22674,
    "rate_pct": 0.7031
  },
  "unique_key": {
    "empty": 0,
    "rate_pct": 0.0
  },
  "created_date": {
    "empty": 0,
    "rate_pct": 0.0
  },
  "agency": {
    "empty": 0,
    "rate_pct": 0.0
  },
  "agency_name": {
    "empty": 0,
    "rate_pct": 0.0
  },
  "complaint_type": {
    "empty": 0,
    "rate_pct": 0.0
  },
  "status": {
    "empty": 0,
    "rate_pct": 0.0
  },
  "borough": {
    "empty": 0,
    "rate_pct": 0.0
  },
  "community_board": {
    "empty": 0,
    "rate_pct": 0.0
  },
  "open_data_channel_type": {
    "empty": 0,
    "rate_pct": 0.0
  }
}
```

### P02.1 — Date-format shapes in created_date

*Method:* regex shape classification without parsing; see classify_date_format()

*Reading:* All non-empty values share one shape, so a format switch in this extract would be visible as a second shape appearing.

```json
{
  "canonical ISO .mmm": 3224723
}
```

### P02.2 — Date-format shapes in closed_date

*Method:* regex shape classification without parsing; see classify_date_format()

*Reading:* All non-empty values share one shape, so a format switch in this extract would be visible as a second shape appearing.

```json
{
  "canonical ISO .mmm": 3162871,
  "empty": 61852
}
```

### P02.3 — Date-format shapes in resolution_action_updated_date

*Method:* regex shape classification without parsing; see classify_date_format()

*Reading:* All non-empty values share one shape, so a format switch in this extract would be visible as a second shape appearing.

```json
{
  "canonical ISO .mmm": 3202049,
  "empty": 22674
}
```

### P03 — created_date outside calendar 2023

*Method:* parsed with the canonical format, compared against the 2023 boundaries

*Reading:* The extract was filtered server-side on created_date, so a non-zero count would mean the filter and the stored value disagree.

### P04 — closed_date earlier than created_date

*Method:* both parsed with the canonical format; counted where closed < created

*Reading:* Problem type (h) occurs naturally in this data, which is why the (h) false-alarm rate is reported on the raw data as well as on the clean baseline.

Examples:

```json
[
  {
    "unique_key": "56426495",
    "created_date": "2023-01-03T09:34:00.000",
    "closed_date": "2022-12-30T09:34:00.000",
    "status": "Pending",
    "minutes_backwards": 5760.0
  },
  {
    "unique_key": "56426498",
    "created_date": "2023-01-03T09:37:00.000",
    "closed_date": "2022-12-30T09:37:00.000",
    "status": "Pending",
    "minutes_backwards": 5760.0
  },
  {
    "unique_key": "56426894",
    "created_date": "2023-01-03T09:42:00.000",
    "closed_date": "2022-12-30T09:42:00.000",
    "status": "Pending",
    "minutes_backwards": 5760.0
  },
  {
    "unique_key": "56426901",
    "created_date": "2023-01-03T09:40:00.000",
    "closed_date": "2022-12-30T09:39:00.000",
    "status": "Pending",
    "minutes_backwards": 5761.0
  },
  {
    "unique_key": "56427332",
    "created_date": "2023-01-03T09:58:00.000",
    "closed_date": "2022-12-30T09:58:00.000",
    "status": "Pending",
    "minutes_backwards": 5760.0
  }
]
```

### P05 — status disagrees with whether closed_date is set

*Method:* crosstab of status against closed_date being non-empty

*Reading:* A non-terminal status with a closed_date, or Closed with none. Counted separately from P06, which reads the resolution text.

```json
{
  "Assigned": {
    "closed_date_present": 905,
    "closed_date_empty": 541
  },
  "Closed": {
    "closed_date_present": 3155996,
    "closed_date_empty": 20251
  },
  "In Progress": {
    "closed_date_present": 9,
    "closed_date_empty": 38290
  },
  "Open": {
    "closed_date_present": 738,
    "closed_date_empty": 1330
  },
  "Pending": {
    "closed_date_present": 3826,
    "closed_date_empty": 977
  },
  "Started": {
    "closed_date_present": 16,
    "closed_date_empty": 430
  },
  "Unspecified": {
    "closed_date_present": 1381,
    "closed_date_empty": 33
  }
}
```

Examples:

```json
[
  {
    "unique_key": "56420192",
    "status": "Open",
    "closed_date": "2023-01-02T18:03:44.000",
    "reading": "open status that carries a closed_date"
  },
  {
    "unique_key": "56426495",
    "status": "Pending",
    "closed_date": "2022-12-30T09:34:00.000",
    "reading": "open status that carries a closed_date"
  },
  {
    "unique_key": "56426498",
    "status": "Pending",
    "closed_date": "2022-12-30T09:37:00.000",
    "reading": "open status that carries a closed_date"
  },
  {
    "unique_key": "56426894",
    "status": "Pending",
    "closed_date": "2022-12-30T09:42:00.000",
    "reading": "open status that carries a closed_date"
  },
  {
    "unique_key": "56426901",
    "status": "Pending",
    "closed_date": "2022-12-30T09:39:00.000",
    "reading": "open status that carries a closed_date"
  }
]
```

### P06 — resolution_description contradicts status

*Method:* phrase lists: an open status whose resolution text asserts closure, or a Closed status whose text asserts the work is still to come

*Reading:* A keyword rule, so its own precision is the question problem type (k) exists to answer; this count is the rule's view of the raw data, not a verified ground truth.

Examples:

```json
[
  {
    "unique_key": "56412505",
    "status": "Closed",
    "resolution_description": "The complaint you filed is a duplicate of a condition already reported by another tenant for a building-wide condition. The original complaint is still open. HPD may attempt to contact you to verify t"
  },
  {
    "unique_key": "56412515",
    "status": "Closed",
    "resolution_description": "The complaint you filed is a duplicate of a condition already reported by another tenant for a building-wide condition. The original complaint is still open. HPD may attempt to contact you to verify t"
  },
  {
    "unique_key": "56412525",
    "status": "Closed",
    "resolution_description": "The complaint you filed is a duplicate of a condition already reported by another tenant for a building-wide condition. The original complaint is still open. HPD may attempt to contact you to verify t"
  },
  {
    "unique_key": "56412555",
    "status": "Closed",
    "resolution_description": "The complaint you filed is a duplicate of a condition already reported by another tenant for a building-wide condition. The original complaint is still open. HPD may attempt to contact you to verify t"
  },
  {
    "unique_key": "56412615",
    "status": "Closed",
    "resolution_description": "The complaint you filed is a duplicate of a condition already reported by another tenant for a building-wide condition. The original complaint is still open. HPD may attempt to contact you to verify t"
  }
]
```

### P07 — Repeated unique_key

*Method:* exact integer comparison of every unique_key in the extract

*Reading:* unique_key is the dataset's primary key; a repeat would break every join downstream.

```json
{
  "distinct_keys_repeated": 0,
  "rows_involved": 0
}
```

### P08 — Exact duplicate rows (identical in all 21 non-key columns)

*Method:* 64-bit content hash over the 21 non-key columns in pass 1; a second pass re-reads a bounded sample of the repeated-hash groups and compares every field, so the hash-based count can be checked against verified duplicates rather than assumed

*Reading:* Same report filed twice with two different unique_keys: the data already contains problem type (e).

```json
{
  "distinct_duplicate_groups": 18477,
  "groups_verified_field_by_field": 2000,
  "groups_confirmed": 2000,
  "hash_collisions_rejected": 0,
  "rows_seen_in_verified_groups": 4153
}
```

Examples:

```json
[
  {
    "unique_keys": [
      "56413341",
      "56416372",
      "56416818"
    ],
    "created_date": "2023-01-01T16:01:18.000",
    "agency": "HPD",
    "complaint_type": "UNSANITARY CONDITION",
    "descriptor": "PESTS",
    "incident_address": "30 RICHMAN PLAZA"
  },
  {
    "unique_keys": [
      "56419778",
      "56425393"
    ],
    "created_date": "2023-01-02T11:03:39.000",
    "agency": "HPD",
    "complaint_type": "PLUMBING",
    "descriptor": "TOILET",
    "incident_address": "655 MORRIS AVENUE"
  },
  {
    "unique_keys": [
      "56419789",
      "56419965"
    ],
    "created_date": "2023-01-02T09:30:57.000",
    "agency": "HPD",
    "complaint_type": "ELECTRIC",
    "descriptor": "LIGHTING",
    "incident_address": "769 ST MARKS AVENUE"
  },
  {
    "unique_keys": [
      "56420642",
      "56422278"
    ],
    "created_date": "2023-01-02T16:14:54.000",
    "agency": "HPD",
    "complaint_type": "UNSANITARY CONDITION",
    "descriptor": "PESTS",
    "incident_address": "3612 BARNES AVENUE"
  },
  {
    "unique_keys": [
      "56421040",
      "56422672"
    ],
    "created_date": "2023-01-02T08:01:54.000",
    "agency": "HPD",
    "complaint_type": "UNSANITARY CONDITION",
    "descriptor": "GARBAGE/RECYCLING STORAGE",
    "incident_address": "430 61 STREET"
  }
]
```

### P09 — Near-duplicate candidate pairs

*Method:* same (agency, complaint_type, descriptor, address, borough) and created_date within 3600s; rows with an empty address are excluded from grouping (project_b/keys.py)

*Reading:* Candidates, not confirmed defects: two genuine complaints about the same address within an hour are indistinguishable from one filed twice without reading the text. That ambiguity is the reason an LLM is worth measuring on type (f).

```json
{
  "pairs_sampled_for_verification": 301866,
  "confirmed_in_sample": 182
}
```

Examples:

```json
[
  {
    "unique_keys": [
      59029813,
      59023215
    ],
    "seconds_apart": 275,
    "differing_columns": [
      "unique_key",
      "created_date",
      "closed_date",
      "resolution_action_updated_date",
      "open_data_channel_type"
    ],
    "complaint_type": "Illegal Dumping",
    "descriptor_pair": [
      "Removal Request",
      "Removal Request"
    ],
    "incident_address": "500 EAST   13 STREET"
  },
  {
    "unique_keys": [
      58014652,
      58016059
    ],
    "seconds_apart": 324,
    "differing_columns": [
      "unique_key",
      "created_date",
      "closed_date",
      "resolution_action_updated_date"
    ],
    "complaint_type": "Noise - Residential",
    "descriptor_pair": [
      "Loud Music/Party",
      "Loud Music/Party"
    ],
    "incident_address": "640 PUTNAM AVENUE"
  },
  {
    "unique_keys": [
      58016059,
      58018536
    ],
    "seconds_apart": 864,
    "differing_columns": [
      "unique_key",
      "created_date",
      "closed_date",
      "resolution_action_updated_date"
    ],
    "complaint_type": "Noise - Residential",
    "descriptor_pair": [
      "Loud Music/Party",
      "Loud Music/Party"
    ],
    "incident_address": "640 PUTNAM AVENUE"
  },
  {
    "unique_keys": [
      58408447,
      58412191
    ],
    "seconds_apart": 382,
    "differing_columns": [
      "unique_key",
      "created_date",
      "closed_date",
      "resolution_action_updated_date"
    ],
    "complaint_type": "Noise - Residential",
    "descriptor_pair": [
      "Loud Music/Party",
      "Loud Music/Party"
    ],
    "incident_address": "640 PUTNAM AVENUE"
  },
  {
    "unique_keys": [
      59284240,
      59284239
    ],
    "seconds_apart": 147,
    "differing_columns": [
      "unique_key",
      "created_date",
      "closed_date",
      "resolution_action_updated_date"
    ],
    "complaint_type": "Illegal Parking",
    "descriptor_pair": [
      "Blocked Bike Lane",
      "Blocked Bike Lane"
    ],
    "incident_address": "374 7 AVENUE"
  }
]
```

### P10 — Coordinate problems

*Method:* parsed as float; box = lat [40.45, 40.95], lon [-74.3, -73.65]

*Reading:* `swap_shaped` counts rows where latitude falls in the longitude range and vice versa — the signature of problem type (d). A count of zero means a rule can flag a swap with no false alarms on this data, which is exactly the kind of finding that decides rules over an LLM.

```json
{
  "missing_either": 48579,
  "zeroed": 0,
  "outside_nyc_box": 0,
  "swap_shaped": 0,
  "latlon_missing_but_state_plane_present": 0,
  "latlon_present_but_state_plane_missing": 0,
  "observed_lat_range": [
    40.4988067008969,
    40.912868795316655
  ],
  "observed_lon_range": [
    -74.25495171973925,
    -73.70037631858673
  ]
}
```

### P11 — ZIP code and borough disagree

*Method:* for each 5-digit ZIP, rows whose borough is not that ZIP's modal borough among the five named boroughs; derived from this extract only, with no external ZIP table

*Reading:* Circular by construction — the reference is the data. A real ZIP that genuinely straddles a borough line will appear here, so this is a disagreement count, not an error count. It is still the right baseline for type (i), because it is exactly what a detector with no external table can know.

```json
{
  "zips_with_disagreement": 7,
  "distinct_zips": 392
}
```

Examples:

```json
[
  {
    "incident_zip": "10463",
    "modal_borough": "BRONX",
    "modal_rows": 26535,
    "other": {
      "MANHATTAN": 1584
    }
  },
  {
    "incident_zip": "11370",
    "modal_borough": "QUEENS",
    "modal_rows": 7696,
    "other": {
      "BRONX": 12
    }
  },
  {
    "incident_zip": "11416",
    "modal_borough": "QUEENS",
    "modal_rows": 8724,
    "other": {
      "BROOKLYN": 7
    }
  },
  {
    "incident_zip": "11208",
    "modal_borough": "BROOKLYN",
    "modal_rows": 37755,
    "other": {
      "QUEENS": 4
    }
  },
  {
    "incident_zip": "11237",
    "modal_borough": "BROOKLYN",
    "modal_rows": 23895,
    "other": {
      "QUEENS": 4
    }
  }
]
```

### P12 — incident_zip is not five digits

*Method:* non-empty values failing ^[0-9]{5}$

Examples:

```json
[
  {
    "unique_key": "56867722",
    "incident_zip": "N/A",
    "borough": "Unspecified"
  },
  {
    "unique_key": "57046995",
    "incident_zip": "na",
    "borough": "Unspecified"
  },
  {
    "unique_key": "58960408",
    "incident_zip": "NA",
    "borough": "Unspecified"
  }
]
```

### P13 — borough is 'Unspecified'

*Method:* exact match on the literal the dataset uses for an unknown borough

*Reading:* Declared missingness, not corruption. Counted separately so it never inflates a detection rate.

```json
{
  "BROOKLYN": 1000859,
  "QUEENS": 776644,
  "MANHATTAN": 685350,
  "BRONX": 627784,
  "STATEN ISLAND": 128092,
  "Unspecified": 5994
}
```

### P14 — complaint_type / descriptor pairs seen exactly once

*Method:* full crosstab of the two columns over the extract

*Reading:* The long tail is why type (j) is hard: a detector that flags any unseen pair will flag genuine rare-but-valid pairs too. The frequency threshold used to build the allowed-pair table is in project_b/reference.py, and the benchmark reports what it costs.

```json
{
  "distinct_complaint_types": 216,
  "distinct_descriptors": 1056,
  "distinct_pairs": 1226
}
```

Examples:

```json
[
  {
    "complaint_type": "For Hire Vehicle Report",
    "descriptor": "Car Service Company Complaint"
  },
  {
    "complaint_type": "Internal Code",
    "descriptor": "Noise: Other Noise Sources (Use Comments) - For Dep Internal Use Only (YNZZ)"
  },
  {
    "complaint_type": "Indoor Air Quality",
    "descriptor": "N/A"
  },
  {
    "complaint_type": "Traffic Signal Condition",
    "descriptor": "Supervisory"
  },
  {
    "complaint_type": "Consumer Complaint",
    "descriptor": "Rental Hall"
  }
]
```

### P15 — Leading/trailing or doubled whitespace in categorical fields

*Method:* raw value differs from its stripped form, or contains two or more consecutive whitespace characters

*Reading:* Harmless to a human, fatal to a GROUP BY. Cheap to normalise, so the clean baseline normalises it and records how many rows changed.

```json
{
  "descriptor": 1084
}
```

Examples:

```json
[
  {
    "column": "descriptor",
    "unique_key": "56437376",
    "value": "'Noise:  lawn care equipment (NCL)'"
  },
  {
    "column": "descriptor",
    "unique_key": "56465095",
    "value": "'Noise:  lawn care equipment (NCL)'"
  }
]
```

### P16 — Empty-value rate per agency, per field (the null-spike baseline)

*Method:* emptiness by (agency, column) for agencies with at least 1,000 rows; the eight highest per column are shown

*Reading:* Problem type (g) is a null spike *in one agency's records*, so the detector's threshold has to clear this natural spread. Agencies that legitimately never set a field are the reason a global null rate is the wrong baseline.

```json
{
  "descriptor": {
    "DHS": {
      "rows": 47627,
      "empty": 39317,
      "empty_pct": 82.552
    },
    "DEP": {
      "rows": 170274,
      "empty": 1,
      "empty_pct": 0.001
    },
    "DOT": {
      "rows": 193947,
      "empty": 0,
      "empty_pct": 0.0
    },
    "DSNY": {
      "rows": 302029,
      "empty": 0,
      "empty_pct": 0.0
    },
    "NYPD": {
      "rows": 1392519,
      "empty": 0,
      "empty_pct": 0.0
    },
    "HPD": {
      "rows": 686947,
      "empty": 0,
      "empty_pct": 0.0
    },
    "DOB": {
      "rows": 100958,
      "empty": 0,
      "empty_pct": 0.0
    },
    "DCWP": {
      "rows": 20927,
      "empty": 0,
      "empty_pct": 0.0
    }
  },
  "incident_zip": {
    "DHS": {
      "rows": 47627,
      "empty": 12303,
      "empty_pct": 25.832
    },
    "DOT": {
      "rows": 193947,
      "empty": 9472,
      "empty_pct": 4.884
    },
    "DOE": {
      "rows": 1399,
      "empty": 46,
      "empty_pct": 3.288
    },
    "TLC": {
      "rows": 35814,
      "empty": 668,
      "empty_pct": 1.865
    },
    "DSNY": {
      "rows": 302029,
      "empty": 5567,
      "empty_pct": 1.843
    },
    "NYPD": {
      "rows": 1392519,
      "empty": 9222,
      "empty_pct": 0.662
    },
    "DOB": {
      "rows": 100958,
      "empty": 508,
      "empty_pct": 0.503
    },
    "DOHMH": {
      "rows": 85189,
      "empty": 198,
      "empty_pct": 0.232
    }
  },
  "latitude": {
    "DOT": {
      "rows": 193947,
      "empty": 26635,
      "empty_pct": 13.733
    },
    "DSNY": {
      "rows": 302029,
      "empty": 7535,
      "empty_pct": 2.495
    },
    "TLC": {
      "rows": 35814,
      "empty": 652,
      "empty_pct": 1.821
    },
    "DOE": {
      "rows": 1399,
      "empty": 23,
      "empty_pct": 1.644
    },
    "DCWP": {
      "rows": 20927,
      "empty": 280,
      "empty_pct": 1.338
    },
    "DEP": {
      "rows": 170274,
      "empty": 1853,
      "empty_pct": 1.088
    },
    "DHS": {
      "rows": 47627,
      "empty": 363,
      "empty_pct": 0.762
    },
    "NYPD": {
      "rows": 1392519,
      "empty": 9614,
      "empty_pct": 0.69
    }
  },
  "resolution_description": {
    "EDC": {
      "rows": 59127,
      "empty": 13600,
      "empty_pct": 23.001
    },
    "TLC": {
      "rows": 35814,
      "empty": 1725,
      "empty_pct": 4.817
    },
    "DOHMH": {
      "rows": 85189,
      "empty": 3539,
      "empty_pct": 4.154
    },
    "DEP": {
      "rows": 170274,
      "empty": 4247,
      "empty_pct": 2.494
    },
    "DSNY": {
      "rows": 302029,
      "empty": 6584,
      "empty_pct": 2.18
    },
    "HPD": {
      "rows": 686947,
      "empty": 13612,
      "empty_pct": 1.982
    },
    "DPR": {
      "rows": 127794,
      "empty": 1958,
      "empty_pct": 1.532
    },
    "DOB": {
      "rows": 100958,
      "empty": 533,
      "empty_pct": 0.528
    }
  },
  "closed_date": {
    "DHS": {
      "rows": 47627,
      "empty": 20137,
      "empty_pct": 42.281
    },
    "EDC": {
      "rows": 59127,
      "empty": 13600,
      "empty_pct": 23.001
    },
    "DCWP": {
      "rows": 20927,
      "empty": 2886,
      "empty_pct": 13.791
    },
    "DPR": {
      "rows": 127794,
      "empty": 10377,
      "empty_pct": 8.12
    },
    "TLC": {
      "rows": 35814,
      "empty": 2278,
      "empty_pct": 6.361
    },
    "DOHMH": {
      "rows": 85189,
      "empty": 4449,
      "empty_pct": 5.223
    },
    "DOT": {
      "rows": 193947,
      "empty": 1558,
      "empty_pct": 0.803
    },
    "DEP": {
      "rows": 170274,
      "empty": 1188,
      "empty_pct": 0.698
    }
  }
}
```

### P17 — Personal data in free-text fields

*Method:* tight regexes from project_b/pii.py over descriptor, resolution_description and incident_address

*Reading:* Every example is redacted before it is written. Counts are hits, not rows, and the regexes are deliberately tight — a bare 10-digit run is not treated as a phone number because house numbers and unique_key would match. **The split in `detail` is the finding that matters:** most hits are the same agency boilerplate repeated thousands of times (a 311 or Health Department number printed in a resolution template), which is institutional contact detail and not personal data. A regex cannot tell the two apart; repetition can, and judging a one-off case still needs reading. That is the argument for measuring an LLM on type (l).

```json
{
  "hits_by_column_and_kind": {
    "resolution_description": {
      "email": 4621,
      "phone": 108680,
      "name": 38
    }
  },
  "rows_in_recurring_templates": 112123,
  "rows_with_one_off_text": 1216,
  "template_threshold_rows": 100,
  "distinct_hit_texts": 97,
  "hit_text_counter_truncated": false,
  "top_recurring_templates": [
    {
      "column": "resolution_description",
      "rows": 31636,
      "redacted_text": "The Department of Environmental Protection (DEP) didn't observe a violation of the NYC Air or Noise Code at the time of inspection and couldn't issue a summons.  If the problem still exists, please go to nyc.gov/311 or call 311 to file a new Service Request. If you're outside of New York City, pleas"
    },
    {
      "column": "resolution_description",
      "rows": 17321,
      "redacted_text": "The Department of Buildings attempted to investigate this complaint twice but could not gain access to the location. If the problem still exists, please call 311 and file a new complaint with additional access information. If you are outside of New York City, please call (212) NEW-YORK (<phone redac"
    },
    {
      "column": "resolution_description",
      "rows": 15041,
      "redacted_text": "The Department of Environment Protection inspected your complaint but could not find the problem you reported. If the condition persists, please call 311 (or <phone redacted> if calling from a non-New York City area code) with more detailed information to submit a new complaint."
    },
    {
      "column": "resolution_description",
      "rows": 10740,
      "redacted_text": "The Department of Buildings reviewed this complaint and closed it. If the problem still exists, please call 311 and file a new complaint. If you are outside of New York City, please call (212) NEW-YORK (<phone redacted>)."
    },
    {
      "column": "resolution_description",
      "rows": 8136,
      "redacted_text": "The NYC Health Department has responded to your service request. For inspection results, please call <phone redacted> or email <email redacted> to request an inspection report. This service request has been closed."
    }
  ],
  "one_off_examples": [
    {
      "column": "resolution_description",
      "rows": 85,
      "redacted_text": "Please call 311 for further information. If you are outside of New York City, please call (212) NEW-YORK (<phone redacted>)."
    },
    {
      "column": "resolution_description",
      "rows": 71,
      "redacted_text": "The Department of Consumer and Worker Protection (DCWP) determined this issue isn't within its jurisdiction.  You should contact the New York State Department of State. Call <phone redacted> or visit dos.ny.gov."
    },
    {
      "column": "resolution_description",
      "rows": 70,
      "redacted_text": "The Department of Consumer and Worker Protection (DCWP) determined this issue isn't within its jurisdiction.  You should contact the Department of Motor Vehicles. Call <phone redacted> or <phone redacted>. You can also visit dmv.ny.gov."
    },
    {
      "column": "resolution_description",
      "rows": 68,
      "redacted_text": "HPD attempted to conduct an inspection in response to this complaint, but was unable to complete the inspection. Please submit a new service request with 311 if the condition still exists. For more information on the reason why HPD was unable to inspect, contact HPD at the <name redacted>"
    },
    {
      "column": "resolution_description",
      "rows": 66,
      "redacted_text": "The Department of Consumer and Worker Protection (DCWP) determined this issue isn't within its jurisdiction.  You can pursue your complaint in the Court System. Call <phone redacted> or visit nycourts.gov."
    }
  ],
  "all_distinct_hit_texts": [
    {
      "column": "resolution_description",
      "rows": 31636,
      "redacted_text": "The Department of Environmental Protection (DEP) didn't observe a violation of the NYC Air or Noise Code at the time o
```

Examples:

```json
[
  {
    "unique_key": "56414270",
    "column": "resolution_description",
    "kind": "email",
    "redacted_value": "The NYC Health Department has responded to your service request. For inspection results, please call <phone redacted> or email <email redacted> to request an inspection report. This service request ha"
  },
  {
    "unique_key": "56418215",
    "column": "resolution_description",
    "kind": "email",
    "redacted_value": "The NYC Health Department has responded to your service request. For inspection results, please call <phone redacted> or email <email redacted> to request an inspection report. This service request ha"
  },
  {
    "unique_key": "56420678",
    "column": "resolution_description",
    "kind": "email",
    "redacted_value": "The NYC Health Department has responded to your service request. For inspection results, please call <phone redacted> or email <email redacted> to request an inspection report. This service request ha"
  },
  {
    "unique_key": "56421059",
    "column": "resolution_description",
    "kind": "email",
    "redacted_value": "The NYC Health Department has responded to your service request. For inspection results, please call <phone redacted> or email <email redacted> to request an inspection report. This service request ha"
  },
  {
    "unique_key": "56423241",
    "column": "resolution_description",
    "kind": "email",
    "redacted_value": "The Department of Sanitation (DSNY) will only remove abandoned motor vehicles (no boats) without license plates from private property.\u00c2\u00a0 If a motor vehicle is left abandoned on your property, you may "
  }
]
```

### P18 — Numeric columns holding values that are not numbers

*Method:* non-empty values in the five numeric columns that fail pandas numeric parsing

*Reading:* Everything was read as text on purpose (see download.py), so this is a statement about the data and not about a parser's defaults.

