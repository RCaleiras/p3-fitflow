"""Attendance calendar: opening hours, off-peak window and national holidays
(business_rules.md §3; Task 6 Q6, S4).

Holidays use weekend opening hours; the three closure days stay closed. A holiday is
off-peak all day and weighs like a weekend day (U9); those rules are tested with the visits.
"""

import copy
from datetime import date, time
from pathlib import Path

import pytest
import yaml

from fitflow_gen.config import ConfigError, load_config, parse_config
from fitflow_gen.dates import is_public_holiday, is_weekend_hours_day, opening_hours

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "generator.yaml"
BASELINE_PATH = ROOT / "tests" / "fixtures" / "generator_baseline_4161fb5.yaml"


@pytest.fixture(scope="module")
def cfg():
    return load_config(CONFIG_PATH)


@pytest.fixture
def raw():
    with CONFIG_PATH.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def club(cfg, club_id):
    return next(c for c in cfg.clubs if c.club_id == club_id)


# --- configured values -------------------------------------------------------------------------


def test_opening_hours_are_configured_per_club_format(cfg):
    hours = cfg.attendance.opening_hours

    assert set(hours) == {"flagship", "standard", "compact"}
    for fmt in ("flagship", "standard"):
        assert (hours[fmt].weekday_open, hours[fmt].weekday_close) == (time(6), time(23))
    assert (hours["compact"].weekday_open, hours["compact"].weekday_close) == (time(6), time(22))
    for fmt in hours:
        assert (hours[fmt].weekend_open, hours[fmt].weekend_close) == (time(8), time(20))


def test_the_weekday_off_peak_window_is_10_to_16(cfg):
    assert cfg.attendance.off_peak_weekday_window == (time(10), time(16))


def test_there_are_13_national_holidays_in_each_year_and_no_others(cfg):
    holidays = cfg.attendance.public_holidays

    assert len(holidays) == 39
    for year in (2023, 2024, 2025):
        assert len({d for d in holidays if d.year == year}) == 13


@pytest.mark.parametrize(
    "good_friday, easter_sunday, corpus_christi",
    [
        (date(2023, 4, 7), date(2023, 4, 9), date(2023, 6, 8)),
        (date(2024, 3, 29), date(2024, 3, 31), date(2024, 5, 30)),
        (date(2025, 4, 18), date(2025, 4, 20), date(2025, 6, 19)),
    ],
)
def test_the_movable_holidays_follow_easter(cfg, good_friday, easter_sunday, corpus_christi):
    for day in (good_friday, easter_sunday, corpus_christi):
        assert is_public_holiday(day, cfg)
    assert good_friday.weekday() == 4 and easter_sunday.weekday() == 6 and corpus_christi.weekday() == 3


def test_the_fixed_holidays_repeat_every_year(cfg):
    fixed = [(1, 1), (4, 25), (5, 1), (6, 10), (8, 15), (10, 5), (11, 1), (12, 1), (12, 8), (12, 25)]

    for year in (2023, 2024, 2025):
        for month, day in fixed:
            assert is_public_holiday(date(year, month, day), cfg)


@pytest.mark.parametrize(
    "day",
    [
        date(2023, 2, 21),  # Carnival: not a national holiday
        date(2024, 2, 13),
        date(2025, 3, 4),
        date(2024, 6, 13),  # St Anthony, Lisbon municipal
        date(2024, 6, 24),  # St John, Porto municipal
        date(2024, 9, 15),  # Setúbal municipal
        date(2024, 3, 30),  # Holy Saturday
    ],
)
def test_carnival_and_municipal_days_are_ordinary_days(cfg, day):
    assert not is_public_holiday(day, cfg)


def test_the_closure_days_are_all_national_holidays(cfg):
    for year in (2023, 2024, 2025):
        for month, day in cfg.closed_days:
            assert is_public_holiday(date(year, month, day), cfg)


def test_weekday_holidays_that_are_not_closure_days_number_8_6_and_7(cfg):
    counts = {}
    for d in cfg.attendance.public_holidays:
        closed = (d.month, d.day) in cfg.closed_days
        if d.weekday() < 5 and not closed:
            counts[d.year] = counts.get(d.year, 0) + 1

    assert counts == {2023: 8, 2024: 6, 2025: 7}


# --- opening hours by club and day -------------------------------------------------------------


@pytest.mark.parametrize(
    "club_id, day, expected",
    [
        ("C01", date(2024, 3, 12), (time(6), time(23))),  # Tuesday
        ("C03", date(2024, 3, 15), (time(6), time(23))),  # Friday
        ("C04", date(2024, 9, 17), (time(6), time(22))),  # compact, weekday
        ("C01", date(2024, 3, 16), (time(8), time(20))),  # Saturday
        ("C04", date(2024, 9, 22), (time(8), time(20))),  # Sunday
    ],
)
def test_weekday_and_weekend_hours_follow_the_club_format(cfg, club_id, day, expected):
    assert opening_hours(club(cfg, club_id), day, cfg) == expected


def test_a_weekday_national_holiday_uses_weekend_hours(cfg):
    good_friday = date(2024, 3, 29)

    assert good_friday.weekday() == 4
    assert is_weekend_hours_day(good_friday, cfg)
    assert opening_hours(club(cfg, "C01"), good_friday, cfg) == (time(8), time(20))
    assert opening_hours(club(cfg, "C04"), date(2025, 6, 19), cfg) == (time(8), time(20))  # Corpus Christi


def test_a_weekday_that_is_not_a_holiday_does_not_use_weekend_hours(cfg):
    assert not is_weekend_hours_day(date(2024, 3, 28), cfg)  # Thursday before Good Friday
    assert is_weekend_hours_day(date(2024, 3, 30), cfg)  # Saturday


@pytest.mark.parametrize("day", [date(2023, 12, 25), date(2024, 1, 1), date(2025, 5, 1)])
def test_closure_days_have_no_opening_hours(cfg, day):
    assert all(opening_hours(c, day, cfg) is None for c in cfg.clubs)


def test_a_club_has_no_opening_hours_before_its_open_date(cfg):
    c04 = club(cfg, "C04")

    assert opening_hours(c04, date(2024, 8, 30), cfg) is None
    assert opening_hours(c04, date(2024, 9, 1), cfg) == (time(8), time(20))  # a Sunday


def test_leap_day_is_an_ordinary_day_with_weekday_hours(cfg):
    assert opening_hours(club(cfg, "C02"), date(2024, 2, 29), cfg) == (time(6), time(23))  # Thursday


# --- an old configuration without an attendance section -----------------------------------------


def test_the_frozen_baseline_config_still_loads_without_an_attendance_calendar():
    assert load_config(BASELINE_PATH).attendance is None


def test_asking_an_unconfigured_calendar_for_a_day_type_is_an_error():
    cfg = load_config(BASELINE_PATH)

    with pytest.raises(ConfigError, match="attendance"):
        is_public_holiday(date(2024, 3, 29), cfg)
    with pytest.raises(ConfigError, match="attendance"):
        opening_hours(cfg.clubs[0], date(2024, 3, 29), cfg)


# --- validation --------------------------------------------------------------------------------


def _hours(c, fmt, **kw):
    c["attendance"]["opening_hours"][fmt].update(kw)


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda c: c["attendance"]["opening_hours"].pop("compact"), "opening_hours"),
        (lambda c: c["attendance"]["opening_hours"].update(mega={"weekday": ["06:00", "22:00"], "weekend": ["08:00", "20:00"]}), "opening_hours"),
        (lambda c: _hours(c, "flagship", weekday=["23:00", "06:00"]), "before"),
        (lambda c: _hours(c, "flagship", weekday=["06:00", "06:00"]), "before"),
        (lambda c: _hours(c, "flagship", weekday=["06:30", "23:00"]), "on the hour"),
        (lambda c: _hours(c, "flagship", weekend=["8", "20:00"]), "HH:MM"),
        (lambda c: _hours(c, "flagship", weekend=["08:00"]), "[open, close]"),
        (lambda c: _hours(c, "flagship", weekend=["08:00", "24:00"]), "HH:MM"),
        (lambda c: c["attendance"].update(off_peak_weekday_window=["10:00", "10:00"]), "before"),
        (lambda c: c["attendance"].update(off_peak_weekday_window=["05:00", "16:00"]), "within"),
        (lambda c: c["attendance"].update(off_peak_weekday_window=["10:00", "22:30"]), "on the hour"),
        (lambda c: c["attendance"].update(off_peak_weekday_window=["10:00", "23:00"]), "within"),  # compact closes at 22
        (lambda c: c["attendance"].update(public_holidays=[]), "public_holidays"),
        (lambda c: c["attendance"]["public_holidays"].append(date(2022, 12, 25)), "period"),
        (lambda c: c["attendance"]["public_holidays"].append(date(2026, 1, 1)), "period"),
        (lambda c: c["attendance"]["public_holidays"].append(c["attendance"]["public_holidays"][0]), "duplicate"),
        (lambda c: c["attendance"]["public_holidays"].append("not-a-date"), "ISO date"),
        (lambda c: c.pop("closed_days") and None, "closed_days"),
    ],
)
def test_bad_attendance_calendars_are_rejected_naming_the_field(raw, mutate, message):
    bad = copy.deepcopy(raw)
    mutate(bad)

    with pytest.raises(ConfigError, match=message):
        parse_config(bad)


def test_a_closure_day_that_is_not_a_listed_holiday_is_rejected(raw):
    bad = copy.deepcopy(raw)
    bad["closed_days"].append("03-15")

    with pytest.raises(ConfigError, match="03-15"):
        parse_config(bad)
