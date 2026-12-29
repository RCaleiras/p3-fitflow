"""True hourly occupancy (metric_definitions.md §9, Task 6 criterion 1).

Occupancy of a club-hour = seconds that visits overlap the slot [h:00, h+1:00) ÷ 3600. The
ceiling is strict and in integer seconds: Σ overlap < capacity × 3600.
"""

from datetime import datetime

import pytest

from fitflow_gen.occupancy import below_capacity, overlap_seconds_by_hour, true_hourly_occupancy


def at(hh, mm=0, ss=0, day=14):
    return datetime(2025, 5, day, hh, mm, ss)


def visit(club, check_in, check_out):
    return {"club_id": club, "check_in_at": check_in, "check_out_at": check_out}


# --- one visit split over hour slots -----------------------------------------------------------


def test_a_visit_inside_one_hour_counts_its_whole_duration_in_that_slot():
    assert overlap_seconds_by_hour(at(18, 10), at(18, 55)) == {at(18): 45 * 60}


def test_a_visit_crossing_one_boundary_is_split_between_the_two_slots():
    assert overlap_seconds_by_hour(at(18, 30), at(19, 15)) == {at(18): 1800, at(19): 900}


def test_a_check_in_exactly_on_the_hour_counts_only_toward_the_later_slot():
    assert overlap_seconds_by_hour(at(19), at(19, 45)) == {at(19): 2700}


def test_a_check_out_exactly_on_the_hour_adds_nothing_to_the_next_slot():
    assert overlap_seconds_by_hour(at(18, 10), at(19)) == {at(18): 3000}


def test_a_long_visit_fills_the_middle_slots_completely():
    assert overlap_seconds_by_hour(at(17, 59, 30), at(20, 0, 30)) == {
        at(17): 30,
        at(18): 3600,
        at(19): 3600,
        at(20): 30,
    }


def test_a_check_out_capped_at_a_22_00_close_adds_nothing_after_the_close():
    # C04 closes at 22:00 on weekdays: a 75-minute visit from 21:20 is capped at 22:00 (Q5).
    assert overlap_seconds_by_hour(at(21, 20), at(22)) == {at(21): 2400}


def test_a_visit_crossing_midnight_lands_in_the_slots_of_both_days():
    assert overlap_seconds_by_hour(at(23, 30), at(0, 15, day=15)) == {at(23): 1800, at(0, day=15): 900}


def test_a_zero_length_visit_occupies_no_slot():
    assert overlap_seconds_by_hour(at(10), at(10)) == {}


def test_overlaps_are_whole_seconds():
    overlaps = overlap_seconds_by_hour(at(6, 0, 1), at(7, 0, 2))

    assert overlaps == {at(6): 3599, at(7): 2}
    assert all(type(v) is int for v in overlaps.values())


@pytest.mark.parametrize(
    "check_in, check_out, message",
    [
        (at(10), at(9, 59, 59), "before"),
        (at(10), None, "check-out"),
        (datetime(2025, 5, 14, 10, 0, 0, 500_000), at(11), "whole seconds"),
        (at(10), datetime(2025, 5, 14, 11, 0, 0, 1), "whole seconds"),
    ],
)
def test_invalid_visit_times_are_rejected(check_in, check_out, message):
    with pytest.raises(ValueError, match=message):
        overlap_seconds_by_hour(check_in, check_out)


# --- club-hour totals --------------------------------------------------------------------------


def test_overlaps_add_up_per_club_and_slot_and_clubs_stay_separate():
    visits = [
        visit("C01", at(18, 30), at(19, 15)),  # 1800 in 18:00, 900 in 19:00
        visit("C01", at(18), at(19)),  # 3600 in 18:00
        visit("C01", at(19, 45), at(20, 30)),  # 900 in 19:00, 1800 in 20:00
        visit("C02", at(18, 30), at(19, 15)),
    ]

    assert true_hourly_occupancy(visits) == {
        ("C01", at(18)): 5400,
        ("C01", at(19)): 1800,
        ("C01", at(20)): 1800,
        ("C02", at(18)): 1800,
        ("C02", at(19)): 900,
    }


def test_no_visits_give_no_occupied_slots():
    assert true_hourly_occupancy([]) == {}


def test_visit_order_does_not_change_the_totals():
    visits = [visit("C01", at(h, 17), at(h + 1, 3)) for h in range(6, 22)]

    assert true_hourly_occupancy(visits) == true_hourly_occupancy(list(reversed(visits)))


# --- the strict ceiling ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "seconds, expected",
    [
        (0, True),
        (220 * 3600 - 1, True),  # one second short of the capacity
        (220 * 3600, False),  # exactly full is not below capacity
        (220 * 3600 + 1, False),
    ],
)
def test_a_slot_is_below_capacity_only_when_strictly_under_capacity_times_3600(seconds, expected):
    assert below_capacity(seconds, 220) is expected
