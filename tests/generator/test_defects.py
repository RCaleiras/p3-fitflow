"""Synthetic duplicate scans (Task 6 S8, business_rules.md §10).

Duplicates are copies of eligible admitted originals, chosen and offset with the independent
stream 7: `rng = default_rng([seed, 7, 1])`, then `rng.random(n_eligible)` (selection, selected
when below p), then `rng.integers(1, 121, n_eligible)` (offsets). Eligible originals are in
(check_in_at, member_id) order. The tests recompute that documented pattern where exactness matters.
"""

import dataclasses
import random
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pytest
from test_visit_days import no_blocks, population

from fitflow_gen import visits
from fitflow_gen.admission import admit_visits
from fitflow_gen.config import load_config
from fitflow_gen.dates import opening_hours
from fitflow_gen.defects import (
    DUPLICATE_SHARE,
    MAX_OFFSET_SECONDS,
    STREAM_DEFECTS,
    SUBSTREAM_DUPLICATES,
    generate_duplicate_scans,
)
from fitflow_gen.occupancy import true_hourly_occupancy
from fitflow_gen.visits import REALISED_SCHEMA, realise_visits

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "generator.yaml"
WEDNESDAY = date(2025, 5, 14)
SATURDAY = date(2025, 5, 17)


@pytest.fixture(scope="module")
def cfg():
    return load_config(CONFIG_PATH)


def at(h, m=0, s=0, day=WEDNESDAY):
    return datetime(day.year, day.month, day.day, h, m, s)


def close_of(cfg, club_id, day):
    club = next(c for c in cfg.clubs if c.club_id == club_id)
    close = opening_hours(club, day, cfg)[1]
    return datetime(day.year, day.month, day.day, close.hour, close.minute, close.second)


def visit(n, check_in, check_out, club="C01"):
    return {
        "membership_id": f"MS{n:07d}",
        "member_id": f"M{n:06d}",
        "club_id": club,
        "check_in_at": check_in,
        "check_out_at": check_out,
    }


def admitted_table(rows):
    return pa.Table.from_pylist(rows, schema=REALISED_SCHEMA)


def memberships(rows, off_peak=()):
    return pa.Table.from_pylist(
        [
            {"membership_id": r["membership_id"], "plan_id": "P02" if r["membership_id"] in off_peak else "P01"}
            for r in rows
        ]
    )


def eligible_rows(count, first=1):
    """Distinct members, ten o'clock plus n seconds, one hour long: all well inside every limit."""
    return [visit(first + i, at(10) + timedelta(seconds=i), at(11) + timedelta(seconds=i)) for i in range(count)]


def short_rows(count, first):
    """Check-out 100 s after check-in: never eligible."""
    return [
        visit(first + i, at(12) + timedelta(seconds=i), at(12) + timedelta(seconds=i + 100)) for i in range(count)
    ]


def run(cfg, rows, off_peak=()):
    return generate_duplicate_scans(cfg, memberships(rows, off_peak), admitted_table(rows))


def key(row):
    return (row["check_in_at"], row["member_id"])


# --- probability and counts ---------------------------------------------------------------------


def test_probability_is_one_percent_of_all_over_eligible(cfg):
    rows = eligible_rows(300) + short_rows(100, first=1000)  # 400 admitted, 300 eligible

    result = run(cfg, rows)

    assert (result.admitted_count, result.eligible_count) == (400, 300)
    assert result.probability == pytest.approx(DUPLICATE_SHARE * 400 / 300)  # above the plain 1%


def test_probability_equals_the_share_when_everyone_is_eligible(cfg):
    result = run(cfg, eligible_rows(500))

    assert result.probability == pytest.approx(0.01)


def test_selection_follows_the_documented_stream_7_draw_pattern(cfg):
    rows = eligible_rows(2000)
    ordered = sorted(rows, key=key)

    result = run(cfg, rows)

    rng = np.random.default_rng([cfg.seed, STREAM_DEFECTS, SUBSTREAM_DUPLICATES])
    selection = rng.random(2000)
    offsets = rng.integers(1, MAX_OFFSET_SECONDS + 1, size=2000)
    expected = [(o, int(off)) for o, u, off in zip(ordered, selection, offsets) if u < result.probability]
    assert len(expected) > 0
    got = [(r["member_id"], r["offset_seconds"]) for r in result.duplicates.to_pylist()]
    assert sorted(got) == sorted((o["member_id"], off) for o, off in expected)


def test_the_stream_is_seeded_with_stream_number_7(cfg):
    assert STREAM_DEFECTS == 7


def test_a_single_eligible_original_with_p_exactly_one_is_always_duplicated(cfg):
    rows = eligible_rows(1) + short_rows(99, first=1000)  # p = 0.01 x 100 / 1 = 1.0

    result = run(cfg, rows)

    assert result.probability == pytest.approx(1.0)
    assert [r["member_id"] for r in result.duplicates.to_pylist()] == ["M000001"]


# --- errors, never capped ---------------------------------------------------------------------------


def test_no_eligible_original_among_admitted_ones_is_an_error(cfg):
    with pytest.raises(ValueError, match="eligible"):
        run(cfg, short_rows(10, first=1))


def test_probability_above_one_is_an_error_not_a_cap(cfg):
    rows = eligible_rows(1) + short_rows(199, first=1000)  # p = 0.01 x 200 / 1 = 2

    with pytest.raises(ValueError, match="exceeds 1"):
        run(cfg, rows)


def test_no_admitted_visits_gives_no_duplicates_and_no_error(cfg):
    result = run(cfg, [])

    assert result.duplicates.num_rows == 0
    assert (result.admitted_count, result.eligible_count, result.probability) == (0, 0, 0.0)


def test_a_repeated_original_key_is_an_error(cfg):
    rows = eligible_rows(3) + [eligible_rows(1)[0]]

    with pytest.raises(ValueError, match="duplicate"):
        run(cfg, rows)


# --- eligibility: check_in + 120 s strictly before every limit ------------------------------------


def eligible_count(cfg, rows, off_peak=()):
    padding = eligible_rows(100, first=5000)  # keeps p valid
    return run(cfg, rows + padding, off_peak).eligible_count - 100


def test_checkout_exactly_120_seconds_after_check_in_is_ineligible(cfg):
    on_limit = visit(1, at(10), at(10, 2, 0))
    one_over = visit(2, at(10, 5), at(10, 7, 1))

    assert eligible_count(cfg, [on_limit]) == 0
    assert eligible_count(cfg, [one_over]) == 1


def test_a_missing_checkout_defect_does_not_change_eligibility(cfg):
    # The input is the true check-out, which is present for every admitted visit. A visit whose
    # true check-out lies beyond the duplicate window stays eligible whatever is published later.
    assert eligible_count(cfg, [visit(1, at(10), at(11))]) == 1


def test_club_closing_exactly_120_seconds_after_check_in_is_ineligible(cfg):
    close = close_of(cfg, "C01", WEDNESDAY)
    on_limit = visit(1, close - timedelta(seconds=120), close)
    one_over = visit(2, close - timedelta(seconds=121), close)

    assert eligible_count(cfg, [on_limit]) == 0
    assert eligible_count(cfg, [one_over]) == 1


def test_off_peak_window_end_on_a_weekday_is_a_limit(cfg):
    on_limit = visit(1, at(15, 58), at(17, 0))
    one_over = visit(2, at(15, 57, 59), at(17, 0))
    rows = [on_limit, one_over]

    assert eligible_count(cfg, [on_limit], off_peak={on_limit["membership_id"]}) == 0
    assert eligible_count(cfg, [one_over], off_peak={one_over["membership_id"]}) == 1
    assert eligible_count(cfg, rows) == 2  # the same visits on a standard plan are both fine


def test_off_peak_window_does_not_apply_at_the_weekend(cfg):
    row = visit(1, at(15, 58, day=SATURDAY), at(17, 0, day=SATURDAY))

    assert eligible_count(cfg, [row], off_peak={row["membership_id"]}) == 1


def test_a_visit_at_a_club_closed_that_day_is_an_error(cfg):
    row = visit(1, at(10, day=date(2025, 12, 25)), at(11, day=date(2025, 12, 25)))

    with pytest.raises(ValueError, match="closed"):
        run(cfg, [row] + eligible_rows(100, first=5000))


# --- what a duplicate looks like -------------------------------------------------------------------


@pytest.fixture(scope="module")
def big(cfg):
    rows = eligible_rows(5000)
    return rows, run(cfg, rows)


def test_offsets_are_integers_from_1_through_120(cfg, big):
    _, result = big
    offsets = [r["offset_seconds"] for r in result.duplicates.to_pylist()]

    assert len(offsets) > 20
    assert min(offsets) >= 1 and max(offsets) <= 120
    assert result.duplicates.schema.field("offset_seconds").type == pa.int64()


def test_duplicate_check_in_is_original_check_in_plus_offset(cfg, big):
    rows, result = big
    by_key = {key(r): r for r in rows}

    for d in result.duplicates.to_pylist():
        original = by_key[(d["original_check_in_at"], d["member_id"])]
        assert d["check_in_at"] == original["check_in_at"] + timedelta(seconds=d["offset_seconds"])


def test_duplicate_copies_checkout_member_club_and_membership_exactly(cfg, big):
    rows, result = big
    by_key = {key(r): r for r in rows}

    for d in result.duplicates.to_pylist():
        original = by_key[(d["original_check_in_at"], d["member_id"])]
        for column in ("membership_id", "member_id", "club_id", "check_out_at"):
            assert d[column] == original[column]


def test_duplicates_are_never_of_duplicates_and_each_original_is_used_once(cfg, big):
    rows, result = big
    original_keys = {key(r) for r in rows}
    sources = [(d["original_check_in_at"], d["member_id"]) for d in result.duplicates.to_pylist()]

    assert set(sources) <= original_keys
    assert len(sources) == len(set(sources))
    assert all(
        (d["check_in_at"], d["member_id"]) not in original_keys for d in result.duplicates.to_pylist()
    )  # a duplicate's own key is not an original's, so it cannot be a source of another


def test_a_duplicate_is_never_after_its_originals_limits(cfg, big):
    _, result = big
    for d in result.duplicates.to_pylist():
        assert d["check_in_at"] < d["check_out_at"]
        assert d["check_in_at"] < close_of(cfg, d["club_id"], d["check_in_at"].date())


def test_removing_duplicates_recovers_the_admitted_originals_exactly(cfg, big):
    rows, result = big
    combined = result.combined()

    recovered = combined.filter(pc.invert(combined.column("is_duplicate"))).drop_columns(["is_duplicate"])

    assert combined.num_rows == len(rows) + result.duplicates.num_rows
    assert recovered.equals(result.originals)
    assert result.originals.equals(admitted_table(sorted(rows, key=key)))
    assert combined.column("is_duplicate").to_pylist().count(True) == result.duplicates.num_rows


# --- determinism and fixed draws ---------------------------------------------------------------------


def test_identical_inputs_and_seed_give_identical_duplicates(cfg):
    rows = eligible_rows(1500)

    assert run(cfg, rows).duplicates.equals(run(cfg, rows).duplicates)


def test_a_different_seed_gives_different_duplicates(cfg):
    rows = eligible_rows(1500)
    other = dataclasses.replace(cfg, seed=cfg.seed + 1)

    assert not run(cfg, rows).duplicates.equals(run(other, rows).duplicates)


def test_input_row_order_does_not_change_the_result(cfg):
    rows = eligible_rows(1500)
    shuffled = rows[:]
    random.Random(7).shuffle(shuffled)

    a, b = run(cfg, rows), run(cfg, shuffled)

    assert a.duplicates.equals(b.duplicates)
    assert a.originals.equals(b.originals)


def test_adding_ineligible_visits_does_not_shift_offsets_of_the_same_originals(cfg):
    base = eligible_rows(1000)
    more = base + short_rows(400, first=9000)  # raises p and changes who is selected

    small, large = run(cfg, base), run(cfg, more)

    small_offsets = {r["member_id"]: r["offset_seconds"] for r in small.duplicates.to_pylist()}
    large_offsets = {r["member_id"]: r["offset_seconds"] for r in large.duplicates.to_pylist()}
    assert large.probability > small.probability
    assert set(small_offsets) < set(large_offsets)  # a larger p only adds selections
    assert all(large_offsets[m] == off for m, off in small_offsets.items())


# --- isolation from S6, S7, publication and the baseline ----------------------------------------------


def test_duplicates_do_not_touch_stream_6_or_the_global_random_state(cfg, monkeypatch):
    rows = eligible_rows(500)
    before = np.random.get_state()[1].copy()

    def boom(*args, **kwargs):
        raise AssertionError("stream 6 must not be used by S8")

    monkeypatch.setattr(visits, "_person_rng", boom)
    run(cfg, rows)

    assert (np.random.get_state()[1] == before).all()


def test_s6_and_s7_outputs_are_unchanged_and_rejected_visits_are_never_duplicated(cfg):
    people = population(
        [{"person": i, "club": "C01", "start": date(2024, 1, 1), "end": date(2024, 3, 31), "baseline": 3.5} for i in range(300)]
    )
    realised_before = realise_visits(cfg, people, no_blocks())
    small = dataclasses.replace(
        cfg, clubs=tuple(dataclasses.replace(c, max_safe_occupancy=1) for c in cfg.clubs)
    )
    admission = admit_visits(small, realised_before)
    assert admission.rejected.num_rows > 0 and admission.admitted.num_rows > 100

    result = generate_duplicate_scans(small, people.membership, admission.admitted)

    rejected_keys = {key(r) for r in admission.rejected.to_pylist()}
    assert result.duplicates.num_rows > 0
    assert not {(d["original_check_in_at"], d["member_id"]) for d in result.duplicates.to_pylist()} & rejected_keys
    assert result.originals.equals(admission.admitted)
    assert realise_visits(cfg, people, no_blocks()).equals(realised_before)
    assert admit_visits(small, realised_before).admitted.equals(admission.admitted)


def test_duplicates_stay_internal_to_the_writer_and_publish_only_through_the_visit_table():
    # S9 wires the defects into the pipeline; the writer stays generic and the published
    # visit table carries no duplicate flag or offset (test_visit_table, test_visit_pipeline).
    import fitflow_gen.writer as writer

    source = Path(writer.__file__).read_text(encoding="utf-8")
    assert "defects" not in source
    assert "duplicate" not in source.lower()


# --- hardening: true check-out and scan-versus-visit semantics ------------------------------------


def test_eligibility_uses_the_true_check_out_column_and_ignores_any_other_checkout_value(cfg):
    padding = eligible_rows(100, first=5000)
    on_limit = visit(1, at(10), at(10, 2, 0))  # true check-out exactly check-in + 120 s
    one_over = visit(2, at(10, 5), at(10, 7, 1))  # true check-out one second beyond
    long_stay = visit(3, at(10, 10), at(11, 10))
    rows = [on_limit, one_over, long_stay] + padding
    # A published-style column that disagrees with the true check-out must have no effect:
    # null for the visit that is eligible, and a far later value for the one that is not.
    published = {1: at(20), 2: None, 3: None}
    table = admitted_table(rows).append_column(
        "published_check_out_at",
        pa.array([published.get(int(r["member_id"][1:])) for r in rows], type=pa.timestamp("s")),
    )

    result = generate_duplicate_scans(cfg, memberships(rows), table)

    assert result.eligible_count - 100 == 2  # one_over and long_stay; on_limit stays ineligible
    assert result.originals.column_names == REALISED_SCHEMA.names


def test_a_null_true_check_out_is_an_error_not_an_ineligible_or_eligible_visit(cfg):
    rows = eligible_rows(100, first=5000) + [visit(1, at(10), None)]

    with pytest.raises(ValueError, match="check-out"):
        generate_duplicate_scans(cfg, memberships(rows), pa.Table.from_pylist(rows))


def test_duplicates_are_scan_records_not_extra_visits_in_true_occupancy(cfg):
    rows = eligible_rows(3000)
    result = run(cfg, rows)
    assert result.duplicates.num_rows > 0
    combined = result.combined()
    physical = combined.filter(pc.invert(combined.column("is_duplicate"))).drop_columns(["is_duplicate"])

    true_load = true_hourly_occupancy(result.originals.to_pylist())
    physical_load = true_hourly_occupancy(physical.to_pylist())
    naive_load = true_hourly_occupancy(combined.drop_columns(["is_duplicate"]).to_pylist())

    assert physical_load == true_load  # excluding scan records recovers the physical occupancy
    assert sum(naive_load.values()) > sum(true_load.values())  # counting them would inflate it
    assert result.originals.equals(admitted_table(sorted(rows, key=key)))  # originals untouched


def with_off_peak_window(cfg, start, end):
    attendance = dataclasses.replace(cfg.attendance, off_peak_weekday_window=(start, end))
    return dataclasses.replace(cfg, attendance=attendance)


def test_off_peak_limit_follows_the_configured_weekday_window(cfg):
    narrow = with_off_peak_window(cfg, time(11), time(15))
    on_limit = visit(1, at(14, 58), at(17, 0))
    one_over = visit(2, at(14, 57, 59), at(17, 0))
    after_end = visit(3, at(15, 30), at(17, 0))
    weekend = visit(4, at(14, 58, day=SATURDAY), at(17, 0, day=SATURDAY))

    assert eligible_count(narrow, [on_limit], off_peak={on_limit["membership_id"]}) == 0
    assert eligible_count(narrow, [after_end], off_peak={after_end["membership_id"]}) == 0
    assert eligible_count(narrow, [one_over], off_peak={one_over["membership_id"]}) == 1
    assert eligible_count(narrow, [weekend], off_peak={weekend["membership_id"]}) == 1
    assert eligible_count(narrow, [on_limit, after_end]) == 2  # a standard plan has no such limit


def test_a_later_configured_window_end_moves_the_off_peak_limit_with_it(cfg):
    wide = with_off_peak_window(cfg, time(10), time(18))
    inside = visit(1, at(16, 30), at(19, 0))
    on_limit = visit(2, at(17, 58), at(19, 0))

    assert eligible_count(wide, [inside], off_peak={inside["membership_id"]}) == 1
    assert eligible_count(wide, [on_limit], off_peak={on_limit["membership_id"]}) == 0


GOOD_FRIDAY = date(2024, 3, 29)  # a weekday national holiday on which the clubs open 08:00-20:00


def test_a_holiday_is_not_subject_to_the_weekday_off_peak_limit(cfg):
    holiday = visit(1, at(15, 59, day=GOOD_FRIDAY), at(17, 0, day=GOOD_FRIDAY))
    weekday = visit(2, at(15, 59), at(17, 0))

    assert eligible_count(cfg, [holiday], off_peak={holiday["membership_id"]}) == 1
    assert eligible_count(cfg, [weekday], off_peak={weekday["membership_id"]}) == 0
