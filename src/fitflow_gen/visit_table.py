"""The published `visit` table (Task 6 S9; approved Q3).

One row per published scan record: every admitted original visit and every duplicate scan
(a duplicate is a separate raw scan, to be removed downstream by the dedupe rule). A missing
published check-out stays NULL. Rows are ordered by (check_in_at, member_id), so a duplicate
scan sorts after its original, and visit_id is VIS00000001... in that order. The internal scan
fields (true check-out, duplicate flag, source check-in, offset) and membership_id are dropped.
"""

from __future__ import annotations

import pyarrow as pa

VISIT_ID_PREFIX = "VIS"
VISIT_ID_DIGITS = 8

VISIT_SCHEMA = pa.schema(
    [
        pa.field("visit_id", pa.string(), nullable=False),
        pa.field("member_id", pa.string(), nullable=False),
        pa.field("club_id", pa.string(), nullable=False),
        pa.field("check_in_at", pa.timestamp("s"), nullable=False),
        pa.field("check_out_at", pa.timestamp("s"), nullable=True),
    ]
)

_SOURCE_COLUMNS = VISIT_SCHEMA.names[1:]


def build_visit_table(records: pa.Table) -> pa.Table:
    """Published visit rows from scan records (`ScanRecords.records` or any table with the columns)."""
    absent = [c for c in _SOURCE_COLUMNS if c not in records.column_names]
    if absent:
        raise ValueError(f"scan records lack columns {absent}")
    rows = records.select(_SOURCE_COLUMNS).to_pylist()
    rows.sort(key=lambda r: (r["check_in_at"], r["member_id"]))
    previous = None
    for row in rows:
        key = (row["check_in_at"], row["member_id"])
        if key == previous:
            raise ValueError(f"repeated scan key (check_in_at, member_id) = {key}")
        if row["check_out_at"] is not None and row["check_out_at"] < row["check_in_at"]:
            raise ValueError(f"scan of {row['member_id']} at {row['check_in_at']}: check-out is before check-in")
        previous = key
    published = [
        {"visit_id": f"{VISIT_ID_PREFIX}{number:0{VISIT_ID_DIGITS}d}", **row} for number, row in enumerate(rows, start=1)
    ]
    return pa.Table.from_pylist(published, schema=VISIT_SCHEMA)
