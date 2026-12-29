"""The published `visit` table (Task 6 S9; approved Q3).

Columns visit_id, member_id, club_id, check_in_at, check_out_at (nullable), timestamp[s], IDs
VIS00000001... assigned in (check_in_at, member_id) order with a duplicate sorting after its
original. Internal scan-processing fields never reach the table.
"""

from datetime import date, datetime, timedelta

import pyarrow as pa
import pytest

from fitflow_gen.defects import SCAN_RECORD_SCHEMA
from fitflow_gen.visit_table import VISIT_SCHEMA, build_visit_table

DAY = date(2025, 5, 14)


def at(h, m=0, s=0):
    return datetime(DAY.year, DAY.month, DAY.day, h, m, s)


def record(member, check_in, check_out, true_check_out=None, duplicate=False, club="C01", source=None, offset=0):
    return {
        "membership_id": f"MS{member:07d}",
        "member_id": f"M{member:06d}",
        "club_id": club,
        "check_in_at": check_in,
        "check_out_at": check_out,
        "true_check_out_at": true_check_out or check_out or check_in + timedelta(hours=1),
        "is_duplicate": duplicate,
        "original_check_in_at": source or check_in,
        "offset_seconds": offset,
    }


def records(rows):
    return pa.Table.from_pylist(rows, schema=SCAN_RECORD_SCHEMA)


def test_the_published_schema_is_exactly_the_approved_columns():
    assert VISIT_SCHEMA.names == ["visit_id", "member_id", "club_id", "check_in_at", "check_out_at"]
    assert [str(f.type) for f in VISIT_SCHEMA] == ["string", "string", "string", "timestamp[s]", "timestamp[s]"]
    assert [f.nullable for f in VISIT_SCHEMA] == [False, False, False, False, True]


def test_internal_scan_fields_do_not_leak_into_the_table():
    table = build_visit_table(records([record(1, at(10), at(11), true_check_out=at(11))]))

    assert table.schema.equals(VISIT_SCHEMA)
    for internal in ("true_check_out_at", "is_duplicate", "original_check_in_at", "offset_seconds", "membership_id"):
        assert internal not in table.column_names


def test_ids_are_sequential_in_check_in_then_member_order():
    rows = [record(2, at(10), at(11)), record(1, at(10), at(11)), record(3, at(9), at(10))]

    table = build_visit_table(records(rows)).to_pylist()

    assert [(r["visit_id"], r["member_id"]) for r in table] == [
        ("VIS00000001", "M000003"),
        ("VIS00000002", "M000001"),
        ("VIS00000003", "M000002"),
    ]


def test_a_duplicate_scan_is_its_own_row_after_its_original():
    rows = [
        record(1, at(10, 0, 40), None, true_check_out=at(11), duplicate=True, source=at(10), offset=40),
        record(1, at(10), None, true_check_out=at(11)),
    ]

    table = build_visit_table(records(rows)).to_pylist()

    assert [(r["visit_id"], r["check_in_at"]) for r in table] == [
        ("VIS00000001", at(10)),
        ("VIS00000002", at(10, 0, 40)),
    ]


def test_a_missing_published_check_out_stays_null_and_the_true_one_is_never_substituted():
    rows = [record(1, at(10), None, true_check_out=at(11)), record(2, at(10, 5), at(10, 50))]

    table = build_visit_table(records(rows))

    assert table.column("check_out_at").to_pylist() == [None, at(10, 50)]
    assert at(11) not in table.column("check_out_at").to_pylist()


def test_the_output_does_not_depend_on_the_input_row_order():
    rows = [record(m, at(8 + m % 5), at(9 + m % 5)) for m in range(1, 30)]

    forward = build_visit_table(records(rows))
    backward = build_visit_table(records(list(reversed(rows))))

    assert forward.equals(backward)


def test_visit_ids_are_unique_and_one_per_input_record():
    rows = [record(m, at(8) + timedelta(seconds=m), at(9)) for m in range(1, 200)]

    table = build_visit_table(records(rows))

    assert table.num_rows == len(rows)
    assert len(set(table.column("visit_id").to_pylist())) == len(rows)


def test_no_records_give_an_empty_table_with_the_published_schema():
    table = build_visit_table(records([]))

    assert table.num_rows == 0
    assert table.schema.equals(VISIT_SCHEMA)


def test_a_repeated_check_in_and_member_key_is_an_error():
    rows = [record(1, at(10), at(11)), record(1, at(10), at(11), duplicate=True)]

    with pytest.raises(ValueError, match="repeated"):
        build_visit_table(records(rows))


def test_a_published_check_out_before_check_in_is_an_error():
    with pytest.raises(ValueError, match="before"):
        build_visit_table(records([record(1, at(10), at(9))]))


def test_a_record_table_missing_a_column_is_an_error():
    with pytest.raises(ValueError, match="club_id"):
        build_visit_table(records([record(1, at(10), at(11))]).drop_columns(["club_id"]))
