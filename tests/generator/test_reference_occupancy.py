"""dbt-style reference occupancy (Task 6 S8, G1 decision 1, D4; metric_definitions.md §8-§9).

A validation calculation on the published scan records only: duplicates removed (LAG over raw
scans per member and club, a scan <= 120 s after the previous one is dropped), one
PERCENTILE_CONT(0.5) duration median per club over the full period from complete visits,
floored to whole seconds, imputed check-out = check-in + median capped at closing, flagged.
It never feeds back into true occupancy, admission or the generated visits.
"""

import dataclasses
from datetime import date, datetime, timedelta
from pathlib import Path

import pyarrow as pa
import pytest
from test_defects import admitted_table, close_of, eligible_rows, memberships

from fitflow_gen.config import load_config
from fitflow_gen.defects import assign_missing_checkouts, generate_duplicate_scans
from fitflow_gen.occupancy import true_hourly_occupancy
from fitflow_gen.reference_occupancy import (
    DEDUPE_WINDOW_SECONDS,
    PUBLISHED_SCAN_COLUMNS,
    capacity_breaches,
    club_median_seconds,
    deduplicate_scans,
    percentile_cont_median,
    reference_occupancy,
)

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "generator.yaml"
DAY = date(2025, 5, 14)  # a Wednesday


@pytest.fixture(scope="module")
def cfg():
    return load_config(CONFIG_PATH)


def at(h, m=0, s=0, day=DAY):
    return datetime(day.year, day.month, day.day, h, m, s)


def scan(member, check_in, check_out, club="C01"):
    return {
        "membership_id": f"MS{member:07d}",
        "member_id": f"M{member:06d}",
        "club_id": club,
        "check_in_at": check_in,
        "check_out_at": check_out,
    }


def published(rows):
    return pa.Table.from_pylist(
        rows,
        schema=pa.schema(
            [
                pa.field("membership_id", pa.string()),
                pa.field("member_id", pa.string()),
                pa.field("club_id", pa.string()),
                pa.field("check_in_at", pa.timestamp("s")),
                pa.field("check_out_at", pa.timestamp("s")),
            ]
        ),
    )


def check_ins(table):
    return [(r["member_id"], r["check_in_at"]) for r in table.to_pylist()]


# --- deduplication ------------------------------------------------------------------------------


def test_a_scan_120_seconds_after_the_previous_is_dropped_and_121_is_kept():
    rows = [
        scan(1, at(10), at(11)),
        scan(1, at(10, 2, 0), at(11)),  # 120 s: duplicate
        scan(2, at(10), at(11)),
        scan(2, at(10, 2, 1), at(11)),  # 121 s: a separate scan
    ]

    kept = deduplicate_scans(published(rows))

    assert check_ins(kept) == [("M000001", at(10)), ("M000002", at(10)), ("M000002", at(10, 2, 1))]
    assert DEDUPE_WINDOW_SECONDS == 120


def test_comparison_is_with_the_previous_raw_scan_not_the_previous_kept_one():
    # 0 s, 100 s, 200 s: the third is 100 s after the second (dropped) raw scan, so it goes too,
    # although it is 200 s after the kept first scan.
    rows = [scan(1, at(10), at(11)), scan(1, at(10, 1, 40), at(11)), scan(1, at(10, 3, 20), at(11))]

    assert check_ins(deduplicate_scans(published(rows))) == [("M000001", at(10))]


def test_the_first_scan_is_kept_even_when_its_check_out_is_missing():
    rows = [scan(1, at(10, 0, 30), at(11)), scan(1, at(10), None)]

    kept = deduplicate_scans(published(rows)).to_pylist()

    assert [(r["check_in_at"], r["check_out_at"]) for r in kept] == [(at(10), None)]


def test_scans_of_another_member_or_club_are_never_duplicates():
    rows = [scan(1, at(10), at(11)), scan(2, at(10, 0, 5), at(11)), scan(1, at(10, 0, 5), at(11), club="C02")]

    assert deduplicate_scans(published(rows)).num_rows == 3


# --- the median ------------------------------------------------------------------------------------


def test_percentile_cont_median_of_odd_and_even_counts():
    assert percentile_cont_median([300, 60, 120]) == 120
    assert percentile_cont_median([60, 121]) == 90.5
    assert percentile_cont_median([4, 1, 3, 2]) == 2.5


def test_percentile_cont_of_nothing_is_an_error():
    with pytest.raises(ValueError):
        percentile_cont_median([])


def test_club_median_uses_complete_visits_of_that_club_only_and_is_floored():
    rows = [
        scan(1, at(9), at(9, 1, 0)),  # C01 60 s
        scan(2, at(9), at(9, 2, 1)),  # C01 121 s -> median 90.5 -> 90
        scan(3, at(9), None),  # incomplete: ignored
        scan(4, at(9), at(19), club="C02"),  # another club: ignored for C01
    ]

    assert club_median_seconds(published(rows)) == {"C01": 90, "C02": 36000}


def test_a_half_second_median_is_floored_not_rounded():
    rows = [scan(1, at(9), at(9, 1, 0)), scan(2, at(9), at(9, 2, 3))]  # 60 s and 123 s -> 91.5

    assert club_median_seconds(published(rows)) == {"C01": 91}  # round() would give 92


def test_the_median_is_taken_after_deduplication(cfg):
    rows = [
        scan(1, at(9), at(10)),  # 3,600 s
        scan(1, at(9, 1, 40), at(10)),  # its duplicate scan, 3,500 s: must not count
        scan(2, at(9), at(9, 50)),  # 3,000 s
    ]

    assert reference_occupancy(cfg, published(rows)).club_median_seconds == {"C01": 3300}  # not 3,500


def test_a_club_with_scans_but_no_complete_visit_is_an_error():
    rows = [scan(1, at(9), at(10)), scan(2, at(9), None, club="C02")]

    with pytest.raises(ValueError, match="C02"):
        club_median_seconds(published(rows))


# --- imputation and occupancy -----------------------------------------------------------------------


def test_missing_check_outs_are_imputed_with_their_own_club_median_and_flagged(cfg):
    rows = [
        scan(1, at(9), at(9, 30)),  # C01 median 1,800 s
        scan(2, at(9), at(10), club="C02"),  # C02 median 3,600 s
        scan(3, at(12), None),
        scan(4, at(12), None, club="C02"),
    ]

    result = reference_occupancy(cfg, published(rows))

    by_member = {r["member_id"]: r for r in result.visits.to_pylist()}
    assert by_member["M000003"]["reference_check_out_at"] == at(12, 30)
    assert by_member["M000004"]["reference_check_out_at"] == at(13)
    assert [by_member[m]["is_imputed"] for m in ("M000001", "M000002", "M000003", "M000004")] == [
        False, False, True, True,
    ]
    assert by_member["M000001"]["reference_check_out_at"] == at(9, 30)  # complete: the published value
    assert by_member["M000003"]["check_out_at"] is None  # the published value is kept as it was
    assert result.club_median_seconds == {"C01": 1800, "C02": 3600}


def test_an_imputed_check_out_is_capped_at_that_club_closing_time(cfg):
    close = close_of(cfg, "C01", DAY)
    rows = [scan(1, at(8), at(11)), scan(2, close - timedelta(minutes=10), None)]  # median 3 h

    result = reference_occupancy(cfg, published(rows))

    late = next(r for r in result.visits.to_pylist() if r["member_id"] == "M000002")
    assert late["reference_check_out_at"] == close
    assert late["is_imputed"] is True


def test_reference_occupancy_is_hourly_overlap_in_whole_seconds(cfg):
    rows = [scan(1, at(10, 30), at(11, 30)), scan(2, at(10, 15), at(11)), scan(3, at(11), None)]  # medians 3600, 2700 -> 3150

    result = reference_occupancy(cfg, published(rows))

    assert result.club_median_seconds == {"C01": 3150}
    assert result.occupancy == {
        ("C01", at(10)): 1800 + 2700,
        ("C01", at(11)): 1800 + 3150,
    }


def test_capacity_breaches_use_the_strict_below_capacity_rule(cfg):
    occupancy = {("C01", at(10)): 3599, ("C01", at(11)): 3600, ("C02", at(10)): 99_999_999}
    small = dataclasses.replace(cfg, clubs=tuple(dataclasses.replace(c, max_safe_occupancy=1) for c in cfg.clubs))

    assert capacity_breaches(small, occupancy) == [("C01", at(11), 3600), ("C02", at(10), 99_999_999)]
    assert capacity_breaches(cfg, {("C01", at(10)): 3599}) == []


# --- separation from true occupancy -------------------------------------------------------------------


def test_reference_reads_only_published_columns_and_ignores_the_true_check_out(cfg):
    rows = [scan(1, at(9), at(10)), scan(2, at(12), None)]
    table = published(rows).append_column("true_check_out_at", pa.array([at(10), at(12, 1)], pa.timestamp("s")))

    result = reference_occupancy(cfg, table)

    assert result.visits.column_names == [*PUBLISHED_SCAN_COLUMNS, "reference_check_out_at", "is_imputed"]
    imputed = result.visits.to_pylist()[1]["reference_check_out_at"]
    assert imputed == at(13)  # the club median (1 h), not the true check-out


@pytest.fixture(scope="module")
def pipeline_like(cfg):
    # Varied true durations (30-120 min), so a club median differs from most true durations.
    rows = [
        {**r, "check_out_at": r["check_in_at"] + timedelta(seconds=1800 + (i * 377) % 5400)}
        for i, r in enumerate(eligible_rows(4000))
    ]
    scans = generate_duplicate_scans(cfg, memberships(rows), admitted_table(rows))
    records = assign_missing_checkouts(cfg, scans, share=0.3)
    return scans, records


def test_deduplicating_published_records_recovers_the_original_scans_exactly(cfg, pipeline_like):
    scans, records = pipeline_like
    assert records.records.num_rows > scans.originals.num_rows

    kept = deduplicate_scans(records.records.select(PUBLISHED_SCAN_COLUMNS))

    originals = [r for r in records.records.select([*PUBLISHED_SCAN_COLUMNS, "is_duplicate"]).to_pylist() if not r["is_duplicate"]]
    assert kept.to_pylist() == [{k: r[k] for k in PUBLISHED_SCAN_COLUMNS} for r in originals]


def test_true_and_reference_occupancy_are_separate_results(cfg, pipeline_like):
    scans, records = pipeline_like
    true_before = true_hourly_occupancy(scans.originals.to_pylist())

    reference = reference_occupancy(cfg, records.records)

    assert true_hourly_occupancy(scans.originals.to_pylist()) == true_before
    assert reference.occupancy != true_before  # imputation changes the reference only
    assert sum(r["is_imputed"] for r in reference.visits.to_pylist()) == records.missing_count


# --- malformed input --------------------------------------------------------------------------------------


def test_a_missing_published_column_is_an_error(cfg):
    with pytest.raises(ValueError, match="club_id"):
        reference_occupancy(cfg, published([scan(1, at(9), at(10))]).drop_columns(["club_id"]))


def test_a_published_check_out_before_check_in_is_an_error(cfg):
    with pytest.raises(ValueError, match="before"):
        reference_occupancy(cfg, published([scan(1, at(10), at(9))]))


def test_a_scan_outside_the_data_period_is_an_error(cfg):
    with pytest.raises(ValueError, match="period"):
        reference_occupancy(cfg, published([scan(1, at(10, day=date(2026, 1, 5)), at(11, day=date(2026, 1, 5)))]))


def test_a_scan_on_a_day_the_club_is_closed_is_an_error(cfg):
    christmas = date(2025, 12, 25)
    rows = [scan(1, at(9), at(10)), scan(2, at(10, day=christmas), None)]

    with pytest.raises(ValueError, match="closed"):
        reference_occupancy(cfg, published(rows))


def test_an_unknown_club_is_an_error(cfg):
    with pytest.raises(ValueError, match="unknown club"):
        reference_occupancy(cfg, published([scan(1, at(9), at(10), club="C99")]))


def test_no_scans_give_an_empty_reference(cfg):
    result = reference_occupancy(cfg, published([]))

    assert (result.visits.num_rows, result.club_median_seconds, result.occupancy) == (0, {}, {})
