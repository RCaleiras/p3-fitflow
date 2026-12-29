"""Check-in weights (Task 6 D3/D6, phase E5): pure functions, not yet wired into realise_visits.

`check_in_segments` splits the allowed check-in window into [start, end) pieces of constant weight
w(t) = peak(t) x age(t); `pick_check_in` maps the existing uniform `when` through the inverse CDF
of those weights to a whole second in [start, end). The expected profiles below are written by hand
from the approved rules, and the per-second oracle does not use the segment algorithm.
"""

import dataclasses
import math
import random
from pathlib import Path

import numpy as np
import pytest

from fitflow_gen.config import AgeMultipliers, load_config
from fitflow_gen.visits import Segment, check_in_segments, pick_check_in

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "generator.yaml"


def hms(h, m=0, s=0):
    return h * 3600 + m * 60 + s


WEEKDAY_FULL = (hms(6), hms(23))  # club open 06:00-23:00
WEEKEND_FULL = (hms(8), hms(20))  # weekend or holiday hours 08:00-20:00
OFF_PEAK = (hms(10), hms(16))  # attendance.off_peak_weekday_window
BANDS = ["55+", "18-24", "25-34", "35-44", "45-54"]


@pytest.fixture(scope="module")
def weights():
    return load_config(CONFIG_PATH).attendance.visit_realisation.check_in_weights


def segments_of(weights, band, window, weekend, off_peak=OFF_PEAK):
    return check_in_segments(weights, band, window, off_peak, weekend)


def profile(segments):
    """The segments with equal neighbours merged, as (start_hour, end_hour, weight) in hours."""
    merged = []
    for seg in segments:
        if merged and math.isclose(merged[-1][2], seg.weight):
            merged[-1] = (merged[-1][0], seg.end, merged[-1][2])
        else:
            merged.append((seg.start, seg.end, seg.weight))
    return [(a / 3600, b / 3600, w) for a, b, w in merged]


def assert_profile(segments, expected):
    got = profile(segments)
    assert [(a, b) for a, b, _ in got] == [(a, b) for a, b, _ in expected]
    assert [w for _, _, w in got] == pytest.approx([w for _, _, w in expected])


def weight_at(segments, t):
    return next(s.weight for s in segments if s.start <= t < s.end)


# --- the approved weights, independent of the implementation --------------------------------------


def oracle_weight(t, band, weekend):
    peak = 3.0 if any(hms(a) <= t < hms(b) for a, b in [(7, 9), (12, 13), (18, 21)]) else 1.0
    if band == "55+":
        if t >= hms(18):
            age = 0.7
        elif t < hms(12) or (not weekend and hms(10) <= t < hms(16)):
            age = 1.4
        else:
            age = 1.0
    elif band == "18-24":
        age = 1.3 if t >= hms(18) else 1.0
    else:
        age = 1.0
    return peak * age


def oracle_pick(window, weight_of, when):
    """Whole second whose cumulative per-second weight first exceeds when x total."""
    seconds = np.arange(*window)
    cumulative = np.cumsum([weight_of(int(t)) for t in seconds])
    return int(seconds[np.searchsorted(cumulative, when * cumulative[-1], side="right")])


# --- the weight profiles ---------------------------------------------------------------------------


def test_a_55_plus_weekday_profile_applies_1_4_once_and_0_7_in_the_evening(weights):
    segments = segments_of(weights, "55+", WEEKDAY_FULL, weekend=False)

    assert_profile(
        segments,
        [(6, 7, 1.4), (7, 9, 4.2), (9, 12, 1.4), (12, 13, 4.2), (13, 16, 1.4), (16, 18, 1.0), (18, 21, 2.1), (21, 23, 0.7)],
    )
    assert weight_at(segments, hms(10, 30)) == pytest.approx(1.4)  # morning and off-peak, once: not 1.96


@pytest.mark.parametrize("weekend_flag", [True])
def test_a_55_plus_weekend_or_holiday_profile_has_no_off_peak_afternoon(weights, weekend_flag):
    segments = segments_of(weights, "55+", WEEKEND_FULL, weekend=weekend_flag)

    assert_profile(
        segments, [(8, 9, 4.2), (9, 12, 1.4), (12, 13, 3.0), (13, 18, 1.0), (18, 20, 2.1)]
    )


def test_the_same_afternoon_hour_differs_between_a_weekday_and_a_weekend_day_for_55_plus(weights):
    weekday = segments_of(weights, "55+", WEEKDAY_FULL, weekend=False)
    weekend = segments_of(weights, "55+", WEEKEND_FULL, weekend=True)

    assert weight_at(weekday, hms(14)) == pytest.approx(1.4)  # inside the off-peak window
    assert weight_at(weekend, hms(14)) == 1.0  # not 1.4 merely because it is the off-peak hours
    assert weight_at(weekday, hms(12, 30)) == pytest.approx(4.2)
    assert weight_at(weekend, hms(12, 30)) == pytest.approx(3.0)  # peak only, not 3 x 1.4


def test_a_holiday_on_a_weekday_follows_the_weekend_profile_and_the_next_weekday_does_not(weights):
    holiday = segments_of(weights, "55+", WEEKEND_FULL, weekend=True)  # weekend=True is ctx.weekend
    next_day = segments_of(weights, "55+", WEEKDAY_FULL, weekend=False)

    assert [weight_at(holiday, hms(h)) for h in (9, 14, 19)] == pytest.approx([1.4, 1.0, 2.1])
    assert [weight_at(next_day, hms(h)) for h in (9, 14, 19)] == pytest.approx([1.4, 1.4, 2.1])
    assert weight_at(holiday, hms(15, 59, 59)) == 1.0 and weight_at(next_day, hms(15, 59, 59)) == pytest.approx(1.4)


def test_an_18_24_profile_weighs_the_evening_1_3_times_on_both_kinds_of_day(weights):
    assert_profile(
        segments_of(weights, "18-24", WEEKDAY_FULL, weekend=False),
        [(6, 7, 1.0), (7, 9, 3.0), (9, 12, 1.0), (12, 13, 3.0), (13, 18, 1.0), (18, 21, 3.9), (21, 23, 1.3)],
    )
    assert_profile(
        segments_of(weights, "18-24", WEEKEND_FULL, weekend=True),
        [(8, 9, 3.0), (9, 12, 1.0), (12, 13, 3.0), (13, 18, 1.0), (18, 20, 3.9)],
    )


@pytest.mark.parametrize("band", ["25-34", "35-44", "45-54"])
def test_the_middle_age_bands_only_have_the_peak_weight(weights, band):
    assert_profile(
        segments_of(weights, band, WEEKDAY_FULL, weekend=False),
        [(6, 7, 1.0), (7, 9, 3.0), (9, 12, 1.0), (12, 13, 3.0), (13, 18, 1.0), (18, 21, 3.0), (21, 23, 1.0)],
    )
    assert_profile(
        segments_of(weights, band, WEEKEND_FULL, weekend=True),
        [(8, 9, 3.0), (9, 12, 1.0), (12, 13, 3.0), (13, 18, 1.0), (18, 20, 3.0)],
    )


def test_an_age_band_that_is_not_configured_weighs_one(weights):
    assert segments_of(weights, "99+", WEEKDAY_FULL, weekend=False) == segments_of(
        weights, "25-34", WEEKDAY_FULL, weekend=False
    )


def test_an_off_peak_plan_window_keeps_the_same_weights_inside_the_window(weights):
    assert_profile(
        segments_of(weights, "55+", OFF_PEAK, weekend=False),
        [(10, 12, 1.4), (12, 13, 4.2), (13, 16, 1.4)],
    )
    assert_profile(
        segments_of(weights, "55+", WEEKEND_FULL, weekend=True),
        [(8, 9, 4.2), (9, 12, 1.4), (12, 13, 3.0), (13, 18, 1.0), (18, 20, 2.1)],
    )


def test_a_missing_evening_multiplier_weighs_one_and_never_falls_back_to_the_morning_one(weights):
    only_morning = dataclasses.replace(
        weights, age_multipliers={"55+": AgeMultipliers(morning_or_off_peak=1.4)}
    )

    assert_profile(
        segments_of(only_morning, "55+", WEEKDAY_FULL, weekend=False),
        [(6, 7, 1.4), (7, 9, 4.2), (9, 12, 1.4), (12, 13, 4.2), (13, 16, 1.4), (16, 18, 1.0), (18, 21, 3.0), (21, 23, 1.0)],
    )


# --- the boundaries are start-inclusive, end-exclusive ---------------------------------------------


@pytest.mark.parametrize("boundary_hour", [7, 9, 10, 12, 13, 16, 18, 21])
@pytest.mark.parametrize("band", BANDS)
@pytest.mark.parametrize("weekend", [False, True])
def test_every_boundary_belongs_to_the_interval_it_starts(weights, boundary_hour, band, weekend):
    window = WEEKEND_FULL if weekend else WEEKDAY_FULL
    segments = segments_of(weights, band, window, weekend)
    boundary = hms(boundary_hour)
    if not window[0] < boundary < window[1]:
        pytest.skip("boundary outside the day's opening hours")

    for t in (boundary - 1, boundary, boundary + 1):
        assert weight_at(segments, t) == pytest.approx(oracle_weight(t, band, weekend))


def test_the_peak_and_age_boundaries_change_the_weight_exactly_at_the_boundary_second(weights):
    weekday = segments_of(weights, "55+", WEEKDAY_FULL, weekend=False)

    assert weight_at(weekday, hms(8, 59, 59)) == pytest.approx(4.2)
    assert weight_at(weekday, hms(9)) == pytest.approx(1.4)
    assert weight_at(weekday, hms(17, 59, 59)) == 1.0
    assert weight_at(weekday, hms(18)) == pytest.approx(2.1)
    assert weight_at(weekday, hms(20, 59, 59)) == pytest.approx(2.1)
    assert weight_at(weekday, hms(21)) == pytest.approx(0.7)
    assert weight_at(weekday, hms(15, 59, 59)) == pytest.approx(1.4)
    assert weight_at(weekday, hms(16)) == 1.0


# --- the shape of the segments --------------------------------------------------------------------


@pytest.mark.parametrize("band", BANDS)
@pytest.mark.parametrize(
    "window, weekend",
    [(WEEKDAY_FULL, False), (WEEKEND_FULL, True), (OFF_PEAK, False), ((hms(7, 30), hms(8, 30)), False), ((hms(8, 30), hms(9, 30)), True)],
)
def test_the_segments_tile_the_window_exactly_with_positive_weights(weights, band, window, weekend):
    segments = segments_of(weights, band, window, weekend)

    assert segments[0].start == window[0] and segments[-1].end == window[1]
    assert all(a.end == b.start for a, b in zip(segments, segments[1:]))
    assert all(s.start < s.end and s.weight > 0 for s in segments)


def test_a_window_starting_inside_a_peak_band_keeps_the_peak_weight_from_its_first_second(weights):
    segments = segments_of(weights, "25-34", (hms(8, 30), hms(9, 30)), weekend=False)

    assert [(s.start, s.end, s.weight) for s in segments] == [
        (hms(8, 30), hms(9), 3.0),
        (hms(9), hms(9, 30), 1.0),
    ]


def test_a_one_second_window_has_a_single_segment(weights):
    segments = segments_of(weights, "55+", (hms(12), hms(12, 0, 1)), weekend=False)

    assert segments == (Segment(hms(12), hms(12, 0, 1), pytest.approx(4.2)),)


@pytest.mark.parametrize("window", [(hms(10), hms(10)), (hms(12), hms(10))])
def test_an_empty_window_is_an_error(weights, window):
    with pytest.raises(ValueError):
        segments_of(weights, "25-34", window, weekend=False)


# --- the inverse CDF ------------------------------------------------------------------------------


def test_the_inverse_cdf_matches_a_hand_computed_two_segment_case():
    segments = [Segment(0, 10, 1.0), Segment(10, 20, 3.0)]  # masses 10 and 30, total 40

    assert pick_check_in(segments, 0.0) == 0
    assert pick_check_in(segments, 0.1) == 4  # target 4 in the first segment
    assert pick_check_in(segments, 0.25) == 10  # target 10: the start of the second segment
    assert pick_check_in(segments, 0.5) == 13  # target 20: 10 + 10 / 3
    assert pick_check_in(segments, 0.99) == 19  # target 39.6: 10 + 29.6 / 3


def test_the_extreme_uniforms_stay_inside_the_window():
    segments = [Segment(100, 200, 2.5), Segment(200, 201, 7.0), Segment(201, 300, 0.5)]

    assert pick_check_in(segments, 0.0) == 100
    assert pick_check_in(segments, 1 - 2**-53) == 299  # the last second, never `end`
    assert pick_check_in([Segment(5, 6, 2.0)], 0.0) == 5
    assert pick_check_in([Segment(5, 6, 2.0)], 1 - 2**-53) == 5


def test_a_uniform_never_reaches_the_end_of_the_window_for_any_weights(weights):
    rng = np.random.default_rng(7)
    for band in BANDS:
        for window, weekend in [(WEEKDAY_FULL, False), (WEEKEND_FULL, True), (OFF_PEAK, False)]:
            segments = segments_of(weights, band, window, weekend)
            whens = np.concatenate([rng.random(300), [0.0, 1 - 2**-53, 0.5]])
            picks = [pick_check_in(segments, float(w)) for w in whens]
            assert min(picks) >= window[0] and max(picks) < window[1]


@pytest.mark.parametrize("band", BANDS)
@pytest.mark.parametrize("window, weekend", [(WEEKDAY_FULL, False), (WEEKEND_FULL, True), (OFF_PEAK, False)])
def test_the_inverse_cdf_agrees_with_a_per_second_oracle(weights, band, window, weekend):
    segments = segments_of(weights, band, window, weekend)
    rng = np.random.default_rng(20260117)

    for when in rng.random(60):
        expected = oracle_pick(window, lambda t: oracle_weight(t, band, weekend), float(when))
        assert pick_check_in(segments, float(when)) == expected


@pytest.mark.parametrize("window, weekend", [(WEEKDAY_FULL, False), (WEEKEND_FULL, True), (OFF_PEAK, False)])
def test_with_neutral_weights_the_pick_is_the_uniform_formula(weights, window, weekend):
    neutral = dataclasses.replace(weights, peak_weight=1.0, age_multipliers={})
    segments = segments_of(neutral, "55+", window, weekend)
    start, end = window
    length = end - start
    rng = np.random.default_rng(99)
    whens = list(rng.random(5000))
    for k in range(1, length, 997):  # uniforms hugging a whole second from both sides
        whens += [k / length, float(np.nextafter(k / length, 0)), float(np.nextafter(k / length, 1))]
    whens = [float(w) for w in whens if 0 <= w < 1]

    assert all(pick_check_in(segments, w) == start + int(w * length) for w in whens)


# --- errors, determinism, no new draws --------------------------------------------------------------


@pytest.mark.parametrize("when", [-0.1, -1e-12, 1.0, 1.5, float("nan"), float("inf")])
def test_a_uniform_outside_0_1_is_an_error(when):
    with pytest.raises(ValueError):
        pick_check_in([Segment(0, 10, 1.0)], when)


def test_no_segments_is_an_error():
    with pytest.raises(ValueError):
        pick_check_in([], 0.5)


def test_the_functions_are_deterministic_and_draw_nothing(weights, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("a pure function must not draw random numbers")

    monkeypatch.setattr(np.random, "default_rng", boom)
    monkeypatch.setattr(random, "random", boom)

    first = segments_of(weights, "55+", WEEKDAY_FULL, weekend=False)
    second = segments_of(weights, "55+", WEEKDAY_FULL, weekend=False)

    assert first == second
    assert pick_check_in(first, 0.37) == pick_check_in(second, 0.37)
