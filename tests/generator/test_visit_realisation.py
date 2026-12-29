"""Visit realisation (Task 6 S6): check-in, true check-out and club for each candidate day.

One generator per person, seeded [seed, 6, person]: one uniform per calendar day of the
period (S5), then the row-major block rng.random((D, 3)) with columns (club switch, club pick,
check-in), then the separate block rng.standard_normal(D) for durations, D being the number of
period days. A visit on period day d uses row d and normal d (Q-5, S10-Q5-STREAM6-V2), so it
keeps its values when other days gain or lose visits. Defects (stream 7) and admission control
are later slices; see the visits.py module docstring for the full draw contract.
"""

import dataclasses
import functools
import math
import random
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import pytest
import yaml
from test_visit_days import blocks, no_blocks, population

from fitflow_gen import visits as visits_module
from fitflow_gen.acquisition import generate_joins
from fitflow_gen.billing import build_billing_tables
from fitflow_gen.config import ConfigError, load_config, parse_config
from fitflow_gen.dates import is_weekend_hours_day, opening_hours
from fitflow_gen.lifecycle import simulate_lifecycle
from fitflow_gen.members import build_member_tables
from fitflow_gen.payments import build_payment_tables
from fitflow_gen.visits import (
    REALISED_SCHEMA,
    STREAM_VISITS,
    _context,
    accessible_days,
    active_member_days,
    candidate_visit_days,
    daily_visit_probability,
    realise_visits,
    weekly_visit_frequency,
)

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "generator.yaml"
BASELINE_PATH = ROOT / "tests" / "fixtures" / "generator_baseline_4161fb5.yaml"
YEAR_2024 = {"start": date(2024, 1, 1), "end": date(2024, 12, 31)}
MEDIAN_SECONDS = 62 * 60
SIGMA = 0.35


@pytest.fixture(scope="module")
def cfg():
    return load_config(CONFIG_PATH)


def realised(cfg, rows, intervals=None):
    return realise_visits(cfg, population(rows), intervals if intervals is not None else no_blocks())


def visits_of(table, member_id):
    return [r for r in table.to_pylist() if r["member_id"] == member_id]


def seconds(t):
    return t.hour * 3600 + t.minute * 60 + t.second


def club_of(cfg, club_id):
    return next(c for c in cfg.clubs if c.club_id == club_id)


def _rows(n=24, **extra):
    return [{"person": p, "baseline": 1.0 + (p % 5) * 0.5, **YEAR_2024, **extra} for p in range(n)]


def _fixed(n, **extra):
    """n people with the same, overridable, inputs (extra may override baseline)."""
    base = {"baseline": 5.0, **YEAR_2024, **extra}
    return [{"person": p, **base} for p in range(n)]


def _day_index(cfg, day):
    """Position of `day` in the data period: the row of the per-day visit draws."""
    return (day - cfg.period_start).days


def _by_member_day(visits):
    return {(r["member_id"], r["check_in_at"].date()): r for r in visits}


def _with_frequency_scale(cfg, scale):
    attendance = cfg.attendance
    visit_days = dataclasses.replace(attendance.visit_days, frequency_scale=scale)
    return dataclasses.replace(cfg, attendance=dataclasses.replace(attendance, visit_days=visit_days))


# --- the generator contract: daily draws, then the visit draws from the same stream ---------------


def test_a_persons_visits_replay_exactly_from_the_one_stream_6_generator(cfg):
    person = 17
    tables = population([{"person": person, "baseline": 2.5, **YEAR_2024}])
    period = np.arange(cfg.period_start, cfg.period_end + timedelta(days=1), dtype="datetime64[D]")
    rng = np.random.default_rng([cfg.seed, STREAM_VISITS, person])
    daily = rng.random(len(period))  # 1,096 draws, one per calendar day
    allowed = accessible_days(cfg, tables.membership, no_blocks())["MS0000001"]
    positions = np.searchsorted(period, allowed)
    p = daily_visit_probability(cfg, 2.5, date(2024, 1, 1), allowed)
    days = allowed[daily[positions] < p].tolist()
    n = len(days)
    triples = rng.random((len(period), 3))  # per period day: club switch, club pick, check-in
    normals = rng.standard_normal(len(period))  # per period day: duration
    assert n > 50

    result = realise_visits(cfg, tables, no_blocks()).to_pylist()

    assert len(result) == n
    capped = []
    ordered = sorted(result, key=lambda r: r["check_in_at"])
    for visit, day in zip(ordered, days):
        u, z = triples[_day_index(cfg, day)], normals[_day_index(cfg, day)]
        opens, closes = opening_hours(club_of(cfg, "C01"), day, cfg)
        start = _hand_second(u[2], "25-34", seconds(opens), seconds(closes), is_weekend_hours_day(day, cfg))
        duration = max(1, round(math.exp(math.log(MEDIAN_SECONDS) + SIGMA * z)))
        midnight = datetime(day.year, day.month, day.day)
        assert visit["club_id"] == "C01"
        assert visit["check_in_at"] == midnight + timedelta(seconds=start)
        assert visit["check_out_at"] == midnight + timedelta(seconds=min(start + duration, seconds(closes)))
        capped.append(start + duration > seconds(closes))

    # The cap is really exercised, and it spends no draw: visits after a capped one still replay.
    assert any(capped) and not all(capped)
    assert capped.index(True) < n - 1


def test_a_visit_keeps_its_club_times_and_duration_when_other_days_gain_visits(cfg):
    # Q-5: the visit draws are indexed by period day, so raising frequency_scale only adds visits.
    rows = _rows(12)

    low = realised(_with_frequency_scale(cfg, 1.0), rows).to_pylist()
    high = realised(_with_frequency_scale(cfg, 1.3), rows).to_pylist()

    low_visits, high_visits = _by_member_day(low), _by_member_day(high)
    assert len(high_visits) > len(low_visits) > 1000
    assert low_visits.keys() <= high_visits.keys()
    assert all(high_visits[key] == visit for key, visit in low_visits.items())


def test_the_daily_draws_are_unchanged_so_the_candidate_days_are_the_s5_days(cfg):
    tables = population([{"person": p, "baseline": 1.0 + p * 0.2, **YEAR_2024} for p in range(12)])

    candidates = candidate_visit_days(cfg, tables, no_blocks()).to_pylist()
    result = realise_visits(cfg, tables, no_blocks()).to_pylist()

    assert [(r["member_id"], r["visit_date"]) for r in candidates] == sorted(
        (r["member_id"], r["check_in_at"].date()) for r in result
    )


def test_each_person_gets_one_generator_seeded_stream_6_and_nothing_else_is_seeded(cfg, monkeypatch):
    seen = []
    real = np.random.default_rng

    def spy(seed=None):
        seen.append(tuple(seed) if seed is not None else None)
        return real(seed)

    monkeypatch.setattr(np.random, "default_rng", spy)
    rows = [{"person": p, "baseline": 1.5, **YEAR_2024} for p in (3, 8, 21)]

    realise_visits(cfg, population(rows), no_blocks())

    assert sorted(seen) == [(cfg.seed, 6, 3), (cfg.seed, 6, 8), (cfg.seed, 6, 21)]


def test_a_person_with_no_visits_gives_an_empty_table_with_the_realised_schema(cfg):
    tables = population([{"person": 5, "baseline": 0.5, "start": date(2022, 1, 1), "end": date(2022, 6, 1)}])

    result = realise_visits(cfg, tables, no_blocks())

    assert result.num_rows == 0
    assert result.schema == REALISED_SCHEMA


# --- determinism and independence --------------------------------------------------------------


def test_identical_inputs_give_identical_visits_and_a_new_seed_changes_them(cfg):
    tables = population(_rows())

    first = realise_visits(cfg, tables, no_blocks())

    assert first.equals(realise_visits(cfg, tables, no_blocks()))
    assert not first.equals(realise_visits(dataclasses.replace(cfg, seed=cfg.seed + 1), tables, no_blocks()))


def _key(r):
    return (r["club_id"], r["check_in_at"], r["check_out_at"])


def test_one_persons_visits_do_not_depend_on_other_people_or_processing_order(cfg):
    rows = _rows()
    everyone = realise_visits(cfg, population(rows), no_blocks())
    alone_rows = [{**rows[9], "member": "M000010", "membership": "MS0000010"}]
    alone = realise_visits(cfg, population(alone_rows), no_blocks())
    reordered = realise_visits(cfg, population(rows[::-1]), no_blocks())

    assert [_key(r) for r in visits_of(everyone, "M000010")] == [_key(r) for r in visits_of(alone, "M000010")]
    n = len(rows)
    for i in range(1, n + 1):  # reversed input: row i becomes row n + 1 - i
        assert [_key(v) for v in visits_of(everyone, f"M{i:06d}")] == [
            _key(v) for v in visits_of(reordered, f"M{n + 1 - i:06d}")
        ]


def test_changing_one_persons_inputs_leaves_everyone_elses_visits_unchanged(cfg):
    rows = _rows()
    changed = [dict(r) for r in rows]
    changed[4].update(baseline=0.3, plan="P02", start=date(2024, 5, 1))

    a = realise_visits(cfg, population(rows), no_blocks())
    b = realise_visits(cfg, population(changed), no_blocks())

    for i in range(1, len(rows) + 1):
        if i != 5:
            assert visits_of(a, f"M{i:06d}") == visits_of(b, f"M{i:06d}")


# --- candidates preserved, one visit per member-day, timing validity -----------------------------


def test_every_candidate_day_becomes_exactly_one_visit_and_no_other_day_does(cfg):
    rows = _fixed(8, baseline=1000.0)  # certain: every accessible day is a candidate

    result = realised(cfg, rows)
    keys = [(r["member_id"], r["check_in_at"].date()) for r in result.to_pylist()]

    expected = accessible_days(cfg, population(rows).membership, no_blocks())
    assert len(keys) == len(set(keys)) == sum(len(d) for d in expected.values())


def test_blocked_and_closed_days_get_no_visit_and_empty_intervals_block_nothing(cfg):
    rows = [{"person": 0, "baseline": 1000.0, **YEAR_2024}]
    intervals = blocks(
        ("MS0000001", date(2024, 3, 4), date(2024, 3, 10)),
        ("MS0000001", date(2024, 7, 5), date(2024, 7, 1)),
    )

    days = {r["check_in_at"].date() for r in realised(cfg, rows, intervals).to_pylist()}

    assert not {date(2024, 3, d) for d in range(4, 11)} & days
    assert date(2024, 5, 1) not in days and date(2024, 12, 25) not in days
    assert date(2024, 7, 3) in days


def test_an_interval_for_an_unknown_membership_is_an_error(cfg):
    with pytest.raises(ValueError, match="MS9999999"):
        realised(cfg, _rows(2), blocks(("MS9999999", date(2024, 3, 1), date(2024, 3, 2))))


def test_a_config_without_attendance_rules_cannot_realise_visits():
    with pytest.raises(ConfigError, match="attendance"):
        realise_visits(load_config(BASELINE_PATH), population(_rows(1)), no_blocks())


def test_times_are_whole_seconds_on_the_candidate_day_inside_opening_hours(cfg):
    result = realised(cfg, _fixed(30, baseline=6.0)).to_pylist()
    c01 = club_of(cfg, "C01")

    assert len(result) > 3000
    for r in result:
        day = r["check_in_at"].date()
        opens, closes = opening_hours(c01, day, cfg)
        midnight = datetime(day.year, day.month, day.day)
        assert r["check_in_at"].microsecond == 0 and r["check_out_at"].microsecond == 0
        assert midnight + timedelta(seconds=seconds(opens)) <= r["check_in_at"]
        assert r["check_in_at"] < r["check_out_at"] <= midnight + timedelta(seconds=seconds(closes))


# --- duration sampling, closing cap and no redraw -------------------------------------------------


class _ControlledGenerator:
    """A person's real stream-6 generator, except that the normal block is a supplied sequence.

    Uniforms are the real draws. Every draw is recorded, and a fourth draw is an error, so an
    implementation that redraws a capped visit fails here instead of looping.
    """

    def __init__(self, inner, normals):
        self._inner = inner
        self._normals = normals
        self.calls = []

    def random(self, size=None):
        self._record("random", size)
        return self._inner.random(size)

    def standard_normal(self, size=None):
        self._record("standard_normal", size)
        return np.array([self._normals[i % len(self._normals)] for i in range(size)], dtype=float)

    def _record(self, name, size):
        if len(self.calls) >= 3:
            raise AssertionError(f"extra draw {name}({size}) after {self.calls}")
        self.calls.append((name, size))


@pytest.fixture
def controlled_normals(monkeypatch):
    """Install a generator factory; returns install(normals) -> the generators, in creation order."""
    made = []
    real = np.random.default_rng

    def install(normals):
        def factory(seed=None):
            made.append(_ControlledGenerator(real(seed), normals))
            return made[-1]

        monkeypatch.setattr(np.random, "default_rng", factory)
        return made

    return install


def _uncapped_seconds(z):
    """The configured duration for normal variate z: max(1, exp(ln(median) + sigma z)) seconds."""
    return max(1, round(math.exp(math.log(MEDIAN_SECONDS) + SIGMA * z)))


def _close_seconds(cfg, visit):
    return seconds(opening_hours(club_of(cfg, visit["club_id"]), visit["check_in_at"].date(), cfg)[1])


def _seconds_of_day(moment):
    return moment.hour * 3600 + moment.minute * 60 + moment.second


def test_a_duration_is_the_lognormal_formula_of_the_visits_own_normal_variate(cfg, controlled_normals):
    normals = [0.0, 1.0, -1.0, -50.0]
    controlled_normals(normals)

    result = realise_visits(cfg, population(_fixed(6, baseline=3.0)), no_blocks())

    seen = {z: 0 for z in normals}
    for i in range(1, 7):
        for visit in visits_of(result, f"M{i:06d}"):  # normal d belongs to period day d
            z = normals[_day_index(cfg, visit["check_in_at"].date()) % len(normals)]
            left = _close_seconds(cfg, visit) - _seconds_of_day(visit["check_in_at"])
            realised_seconds = (visit["check_out_at"] - visit["check_in_at"]).total_seconds()
            if _uncapped_seconds(z) <= left:
                assert realised_seconds == _uncapped_seconds(z)
                seen[z] += 1
    assert all(count > 100 for count in seen.values())
    # Hand-checked anchors: the median at z = 0 (62 min) and the one-second floor far in the tail.
    assert _uncapped_seconds(0.0) == 3720
    assert _uncapped_seconds(-50.0) == 1
    assert _uncapped_seconds(1.0) == round(3720 * math.exp(0.35))


def test_a_sampled_duration_that_passes_closing_is_capped_exactly_at_closing(cfg, controlled_normals):
    controlled_normals([0.0])  # every visit samples exactly 62 minutes

    result = realise_visits(cfg, population(_fixed(20, baseline=5.0)), no_blocks()).to_pylist()

    capped = uncapped = 0
    for visit in result:
        start = _seconds_of_day(visit["check_in_at"])
        close = _close_seconds(cfg, visit)
        end = _seconds_of_day(visit["check_out_at"])
        if start + MEDIAN_SECONDS > close:
            capped += 1
            assert end == close
            assert end - start < MEDIAN_SECONDS
        else:
            uncapped += 1
            assert end == start + MEDIAN_SECONDS
    assert capped > 0 and uncapped > 0


def test_a_capped_visit_consumes_no_extra_draw_and_the_draw_blocks_are_exactly_three(cfg, controlled_normals):
    made = controlled_normals([50.0])  # every sampled duration is far beyond closing: all visits capped
    rows = [{"person": p, "baseline": 5.0, **YEAR_2024} for p in (2, 5, 9)]

    result = realise_visits(cfg, population(rows), no_blocks())

    assert len(made) == 3
    for index, generator in enumerate(made, start=1):
        n = len(visits_of(result, f"M{index:06d}"))
        assert n > 100
        assert generator.calls == [("random", 1096), ("random", (1096, 3)), ("standard_normal", 1096)]
    for visit in result.to_pylist():
        assert _seconds_of_day(visit["check_out_at"]) == _close_seconds(cfg, visit)


def test_realised_durations_follow_the_configured_median_and_sigma_away_from_closing(cfg):
    # Check-ins at least a 4.5-sigma duration before that day's own closing time (weekends and
    # holidays close at 20:00, weekdays at 23:00). A 4.5-sigma duration is 3720 s x e^(0.35 x 4.5),
    # about 5 h, and is exceeded with probability 3.4e-6, so the cap cannot bind in this sample.
    # Check-in is drawn independently of the duration, so choosing by check-in does not bias it.
    margin = MEDIAN_SECONDS * math.exp(SIGMA * 4.5)
    result = realised(cfg, _fixed(60, baseline=3.0)).to_pylist()
    chosen = [r for r in result if _close_seconds(cfg, r) - _seconds_of_day(r["check_in_at"]) >= margin]
    durations = [(r["check_out_at"] - r["check_in_at"]).total_seconds() for r in chosen]

    assert len(chosen) > 4000
    assert all(_seconds_of_day(r["check_out_at"]) < _close_seconds(cfg, r) for r in chosen)  # none capped
    assert abs(np.median(durations) / MEDIAN_SECONDS - 1) < 0.03
    assert abs(np.std(np.log(durations)) - SIGMA) < 0.02


# --- plan-access windows ------------------------------------------------------------------------


def test_an_off_peak_plan_checks_in_10_to_16_on_weekdays_and_any_open_hour_at_weekends(cfg):
    result = realised(cfg, _fixed(40, plan="P02")).to_pylist()
    weekday = [r for r in result if not is_weekend_hours_day(r["check_in_at"].date(), cfg)]
    weekend = [r for r in result if is_weekend_hours_day(r["check_in_at"].date(), cfg)]

    assert len(weekday) > 1000 and len(weekend) > 400
    assert all(10 <= r["check_in_at"].hour < 16 for r in weekday)
    assert min(r["check_in_at"].hour for r in weekend) == 8
    assert max(r["check_in_at"].hour for r in weekend) >= 18


def test_a_standard_plan_uses_the_whole_opening_day_including_early_and_late_hours(cfg):
    result = realised(cfg, _fixed(40)).to_pylist()
    weekday_hours = {r["check_in_at"].hour for r in result if not is_weekend_hours_day(r["check_in_at"].date(), cfg)}

    assert 6 in weekday_hours and 22 in weekday_hours


def test_a_weekday_holiday_uses_holiday_hours_and_an_off_peak_plan_is_not_limited_to_the_weekday_window(cfg):
    good_friday = date(2024, 3, 29)
    standard = [r for r in realised(cfg, _fixed(60, baseline=1000.0)).to_pylist() if r["check_in_at"].date() == good_friday]
    off_peak = [
        r
        for r in realised(cfg, _fixed(60, baseline=1000.0, plan="P02")).to_pylist()
        if r["check_in_at"].date() == good_friday
    ]

    assert standard and off_peak
    assert all(8 <= r["check_in_at"].hour < 20 for r in standard)  # weekend hours
    assert all(8 <= r["check_in_at"].hour < 20 for r in off_peak)  # [08:00, 20:00): start in, end out
    assert min(r["check_in_at"].hour for r in off_peak) < 10  # not the 10-16 weekday window
    assert max(r["check_in_at"].hour for r in off_peak) >= 16


# --- Premium cross-club -------------------------------------------------------------------------


@pytest.mark.parametrize("plan", ["P01", "P02", "P03"])
def test_only_premium_members_ever_visit_another_club(cfg, plan):
    result = realised(cfg, _fixed(15, plan=plan, club="C02"))

    assert {r["club_id"] for r in result.to_pylist()} == {"C02"}


def test_premium_cross_club_visits_follow_the_replayed_switch_pick_and_eligibility_rules(cfg):
    person = 4
    tables = population([{"person": person, "club": "C01", "plan": "P04", "baseline": 6.0, **YEAR_2024}])
    period = np.arange(cfg.period_start, cfg.period_end + timedelta(days=1), dtype="datetime64[D]")
    rng = np.random.default_rng([cfg.seed, STREAM_VISITS, person])
    daily = rng.random(len(period))
    allowed = accessible_days(cfg, tables.membership, no_blocks())["MS0000001"]
    positions = np.searchsorted(period, allowed)
    days = allowed[daily[positions] < daily_visit_probability(cfg, 6.0, date(2024, 1, 1), allowed)].tolist()
    triples = rng.random((len(period), 3))

    result = sorted(realise_visits(cfg, tables, no_blocks()).to_pylist(), key=lambda r: r["check_in_at"])

    moved = 0
    assert len(result) == len(days)
    for visit, day in zip(result, days):
        u = triples[_day_index(cfg, day)]
        others = [c for c in cfg.clubs if c.club_id != "C01" and opening_hours(c, day, cfg) is not None]
        expected = others[math.floor(u[1] * len(others))].club_id if u[0] < 0.15 and others else "C01"
        assert visit["club_id"] == expected, day
        moved += expected != "C01"
    assert 0 < moved < len(result) / 3


def test_c04_is_never_chosen_before_it_opens_and_can_be_chosen_after(cfg):
    rows = _fixed(40, plan="P04", baseline=1000.0, start=date(2024, 8, 1), end=date(2024, 10, 31))

    result = realised(cfg, rows).to_pylist()
    c04 = [r["check_in_at"].date() for r in result if r["club_id"] == "C04"]

    assert c04 and min(c04) >= date(2024, 9, 1)
    assert {r["club_id"] for r in result if r["check_in_at"].date() < date(2024, 9, 1)} <= {"C01", "C02", "C03"}


def test_a_cross_club_visit_uses_the_visited_clubs_opening_hours(cfg):
    rows = _fixed(60, plan="P04", baseline=1000.0, start=date(2024, 10, 1), end=date(2024, 10, 31))

    result = realised(cfg, rows).to_pylist()
    at_c04 = [r for r in result if r["club_id"] == "C04" and not is_weekend_hours_day(r["check_in_at"].date(), cfg)]

    assert at_c04
    for r in at_c04:
        assert r["check_in_at"].hour < 22  # C04 closes at 22:00 on weekdays
        assert r["check_out_at"] <= datetime.combine(r["check_in_at"].date(), datetime.min.time()) + timedelta(hours=22)


def test_the_cross_club_share_is_about_15_percent_of_premium_visits_diagnostic(cfg):
    result = realised(cfg, _fixed(150, plan="P04", baseline=3.0)).to_pylist()
    share = sum(r["club_id"] != "C01" for r in result) / len(result)

    assert len(result) > 20000
    assert abs(share - 0.15) < 4 * math.sqrt(0.15 * 0.85 / len(result))


# --- active vs accessible member-days -------------------------------------------------------------


def _memberships(rows):
    return population([{"person": i, "baseline": 1.0, **r} for i, r in enumerate(rows)]).membership


def test_active_days_include_blocked_and_closure_days_that_accessible_days_drop(cfg):
    table = _memberships([{"start": date(2024, 4, 29), "end": date(2024, 5, 5)}])  # includes 1 May (closed)
    intervals = blocks(("MS0000001", date(2024, 5, 3), date(2024, 5, 4)))

    active = active_member_days(cfg, table)
    accessible = sum(len(d) for d in accessible_days(cfg, table, intervals).values())

    assert active == 7
    assert accessible == 4  # 7 minus the closure day and the two blocked days
    assert active - accessible == 3


def test_active_days_are_inclusive_clipped_to_the_period_and_to_the_data_end(cfg):
    table = _memberships(
        [
            {"start": date(2024, 3, 4), "end": date(2024, 3, 4)},  # a single day
            {"start": date(2022, 12, 20), "end": date(2023, 1, 3)},  # starts before the period
            {"start": date(2025, 12, 28), "end": date(2026, 2, 1)},  # scheduled end after the data end
            {"start": date(2025, 12, 30), "end": None},  # still running
            {"start": date(2022, 1, 1), "end": date(2022, 12, 31)},  # entirely before the period
        ]
    )

    assert active_member_days(cfg, table) == 1 + 3 + 4 + 2 + 0


def test_active_days_ignore_blocked_intervals_and_count_closure_days(cfg):
    table = population(_rows(5)).membership

    assert active_member_days(cfg, table) == 5 * 366  # 2024 is a leap year; closures included


def test_the_weekly_frequency_is_visits_over_active_member_days_divided_by_7():
    assert weekly_visit_frequency(1800, 7000) == pytest.approx(1.8)
    with pytest.raises(ValueError, match="active"):
        weekly_visit_frequency(10, 0)


# --- configuration -------------------------------------------------------------------------------


def test_realisation_values_are_configured(cfg):
    rules = cfg.attendance.visit_realisation

    assert (rules.duration_median_minutes, rules.duration_sigma, rules.premium_other_club_share) == (62, 0.35, 0.15)


@pytest.mark.parametrize(
    "key, value",
    [
        ("duration_median_minutes", 0),
        ("duration_sigma", -0.1),
        ("premium_other_club_share", 1.2),
        ("premium_other_club_share", 0),
    ],
)
def test_bad_realisation_values_are_rejected(key, value):
    with CONFIG_PATH.open(encoding="utf-8") as f:
        raw = yaml.safe_load(f)
    raw["attendance"]["visit_realisation"][key] = value

    with pytest.raises(ConfigError, match=key):
        parse_config(raw)


# --- the generated population --------------------------------------------------------------------


@pytest.fixture(scope="module")
def generated(cfg):
    joins = generate_joins(cfg)
    lifecycle = simulate_lifecycle(cfg, joins)
    members = build_member_tables(cfg, joins, lifecycle)
    billing = build_billing_tables(cfg, lifecycle.memberships, members.internal)
    intervals = build_payment_tables(cfg, lifecycle.memberships, members.internal, billing).blocked_intervals
    return members, intervals, realise_visits(cfg, members, intervals)


def test_generated_visits_match_the_candidates_and_keep_every_hard_constraint(cfg, generated):
    members, intervals, result = generated
    candidates = candidate_visit_days(cfg, members, intervals)
    home = {r["member_id"]: r["home_club_id"] for r in members.member.to_pylist()}
    plan = {r["membership_id"]: r["plan_id"] for r in members.membership.to_pylist()}
    premium = {p.plan_id for p in cfg.plans if p.access_scope == "all_clubs"}
    off_peak = {p.plan_id for p in cfg.plans if p.off_peak_only}
    clubs = {c.club_id: c for c in cfg.clubs}
    rows = result.to_pylist()

    assert result.schema == REALISED_SCHEMA
    assert sorted((r["member_id"], r["check_in_at"].date()) for r in rows) == [
        (r["member_id"], r["visit_date"]) for r in candidates.to_pylist()
    ]
    cross = 0
    for r in rows:
        day = r["check_in_at"].date()
        opens, closes = opening_hours(clubs[r["club_id"]], day, cfg)
        midnight = datetime(day.year, day.month, day.day)
        assert midnight + timedelta(seconds=seconds(opens)) <= r["check_in_at"] < r["check_out_at"]
        assert r["check_out_at"] <= midnight + timedelta(seconds=seconds(closes))
        if plan[r["membership_id"]] in off_peak and not is_weekend_hours_day(day, cfg):
            assert 10 <= r["check_in_at"].hour < 16
        if r["club_id"] != home[r["member_id"]]:
            cross += 1
            assert plan[r["membership_id"]] in premium
    assert cross > 0
    assert len({(r["member_id"], r["check_in_at"].date()) for r in rows}) == len(rows)


def test_generated_active_days_exceed_accessible_days_and_give_the_diagnostic_frequency(cfg, generated):
    members, intervals, result = generated
    active = active_member_days(cfg, members.membership)
    accessible = sum(len(d) for d in accessible_days(cfg, members.membership, intervals).values())

    assert active > accessible
    assert result.num_rows > 0
    # The diagnostic is defined at the neutral scale, whatever scale the release config carries.
    neutral = realise_visits(_with_frequency_scale(cfg, 1.0), members, intervals)
    assert 1.3 < weekly_visit_frequency(neutral.num_rows, active) < 1.8  # s = 1.0: below target by design


def test_realised_visits_are_published_only_as_the_visit_table(cfg):
    from fitflow_gen.pipeline import build_raw_tables

    tables = build_raw_tables(cfg)

    # S9 publishes the `visit` table (checked in test_visit_table); no other table carries visit
    # times, and the internal decline_start stays out of every table.
    others = {c for name, t in tables.items() if name != "visit" for c in t.column_names}
    assert not {"check_in_at", "check_out_at", "decline_start"} & others
    assert "decline_start" not in tables["visit"].column_names


# --- the approved acceptance interval (S10 Stage 2) --------------------------------------------------
# Realised weekly visit frequency = ORIGINAL realised visits (before duplicate scans, which are scan
# records and not visits) / (active member-days / 7), where active member-days are the calendar days
# of every membership within the data period, closure and blocked days included. The approved
# interval is 1.78-1.82. The diagnostic test above keeps describing the uncalibrated s = 1.0 config.

FREQUENCY_INTERVAL = (1.78, 1.82)


def frequency_accepted(original_visits, active_days):
    low, high = FREQUENCY_INTERVAL
    return low <= weekly_visit_frequency(original_visits, active_days) <= high


def test_the_frequency_interval_includes_both_edges_and_excludes_values_just_outside():
    assert frequency_accepted(178, 700) and frequency_accepted(182, 700)  # exactly 1.78 and 1.82
    assert not frequency_accepted(1779, 7000) and not frequency_accepted(1821, 7000)
    assert frequency_accepted(1780, 7000) and frequency_accepted(1820, 7000)


@pytest.mark.slow
def test_realised_original_visits_over_active_member_days_per_week_are_within_the_approved_interval(cfg, generated):
    members, _intervals, realised = generated
    active_days = active_member_days(cfg, members.membership)

    frequency = weekly_visit_frequency(realised.num_rows, active_days)  # originals only: no duplicate scans exist yet

    assert FREQUENCY_INTERVAL[0] <= frequency <= FREQUENCY_INTERVAL[1], f"{frequency:.4f}"


# --- the configured off-peak window (F20, A3) ---------------------------------------------------


def _with_off_peak_window(cfg, start, end):
    attendance = dataclasses.replace(cfg.attendance, off_peak_weekday_window=(start, end))
    return dataclasses.replace(cfg, attendance=attendance)


@pytest.mark.parametrize(
    "start, end, first_hour, last_hour",
    [(time(11), time(15), 11, 14), (time(8), time(12), 8, 11)],
)
def test_an_off_peak_plan_checks_in_within_the_configured_weekday_window(cfg, start, end, first_hour, last_hour):
    changed = _with_off_peak_window(cfg, start, end)

    result = realised(changed, _fixed(40, plan="P02")).to_pylist()
    weekday = [r for r in result if not is_weekend_hours_day(r["check_in_at"].date(), cfg)]
    weekend = [r for r in result if is_weekend_hours_day(r["check_in_at"].date(), cfg)]

    assert len(weekday) > 1000 and len(weekend) > 400
    assert all(seconds(start) <= seconds(r["check_in_at"]) < seconds(end) for r in weekday)
    assert min(r["check_in_at"].hour for r in weekday) == first_hour  # the start is included
    assert max(r["check_in_at"].hour for r in weekday) == last_hour  # the last hour before the end is used
    assert min(r["check_in_at"].hour for r in weekend) == 8  # the weekend is not restricted
    assert max(r["check_in_at"].hour for r in weekend) >= 18


# --- holidays are weekend-hours days (U9, E4) -----------------------------------------------------


def test_the_context_weekend_flag_is_the_weekend_hours_day_including_holidays(cfg):
    ctx = _context(cfg, population(_fixed(1)), no_blocks())

    expected = [is_weekend_hours_day(d, cfg) for d in ctx.period.tolist()]
    assert ctx.weekend.tolist() == expected
    assert ctx.weekend[_day_index(cfg, date(2024, 3, 29))]  # Good Friday, a weekday holiday
    assert ctx.weekend[_day_index(cfg, date(2024, 3, 23))]  # Saturday
    assert ctx.weekend[_day_index(cfg, date(2024, 3, 24))]  # Sunday
    assert not ctx.weekend[_day_index(cfg, date(2024, 3, 28))]  # Thursday
    assert not ctx.weekend[_day_index(cfg, date(2024, 3, 27))]  # Wednesday


@pytest.mark.parametrize("closed_day", [date(2024, 1, 1), date(2024, 12, 25)])
def test_a_holiday_on_which_the_clubs_are_closed_gets_no_visits_whatever_its_weight(cfg, closed_day):
    result = realised(cfg, _fixed(60, baseline=1000.0)).to_pylist()

    assert [r for r in result if r["check_in_at"].date() == closed_day] == []
    assert any(r["check_in_at"].date() == closed_day + timedelta(days=1) for r in result)


# --- weighted check-in (D3, D6, E6): hand-written oracle, independent of check_in_segments ---------

HOUR = 3600
HAND_PEAKS = ((7 * HOUR, 9 * HOUR), (12 * HOUR, 13 * HOUR), (18 * HOUR, 21 * HOUR))  # written out, not read from config


def _hand_weight(second, band, weekend):
    """Weight of one second of the day: peak x age, from the approved rules written out by hand."""
    weight = 3.0 if any(lo <= second < hi for lo, hi in HAND_PEAKS) else 1.0
    if band == "55+":
        if second >= 18 * HOUR:
            weight *= 0.7
        elif second < 12 * HOUR or (not weekend and 10 * HOUR <= second < 16 * HOUR):
            weight *= 1.4
    elif band == "18-24" and second >= 18 * HOUR:
        weight *= 1.3
    return weight


@functools.lru_cache(maxsize=None)
def _hand_cumulative(band, start, end, weekend):
    return np.cumsum([_hand_weight(s, band, weekend) for s in range(start, end)])


def _hand_second(when, band, start, end, weekend):
    """Per-second inverse CDF: the first second whose cumulative weight exceeds when x total."""
    cumulative = _hand_cumulative(band, start, end, weekend)
    return start + int(np.searchsorted(cumulative, when * cumulative[-1], side="right"))


def _day_kind(cfg, day):
    if not is_weekend_hours_day(day, cfg):
        return "weekday"
    return "weekend" if day.weekday() >= 5 else "holiday"


def _hand_window(cfg, club_id, day, off_peak_plan):
    """(start, end, weekend) of the allowed check-in window; the 10:00-16:00 limit is written out."""
    opens, closes = opening_hours(club_of(cfg, club_id), day, cfg)
    start, end = seconds(opens), seconds(closes)
    weekend = is_weekend_hours_day(day, cfg)
    if off_peak_plan and not weekend:
        start, end = max(start, 10 * HOUR), min(end, 16 * HOUR)
    return start, end, weekend


@pytest.mark.parametrize("plan", ["P01", "P02"])
@pytest.mark.parametrize("band", ["55+", "18-24", "25-34", "35-44"])
def test_every_check_in_is_the_hand_weighted_second_of_the_members_own_uniform(cfg, band, plan):
    people = range(4)
    rows = [{"person": p, "baseline": 6.0, "age_band": band, "plan": plan, **YEAR_2024} for p in people]
    period = np.arange(cfg.period_start, cfg.period_end + timedelta(days=1), dtype="datetime64[D]")

    result = realise_visits(cfg, population(rows), no_blocks())

    kinds = set()
    for index, person in enumerate(people, start=1):
        rng = np.random.default_rng([cfg.seed, STREAM_VISITS, person])
        rng.random(len(period))
        triples = rng.random((len(period), 3))
        for visit in visits_of(result, f"M{index:06d}"):
            day = visit["check_in_at"].date()
            start, end, weekend = _hand_window(cfg, "C01", day, plan == "P02")
            expected = _hand_second(triples[_day_index(cfg, day)][2], band, start, end, weekend)
            assert _seconds_of_day(visit["check_in_at"]) == expected, (person, day)
            kinds.add(_day_kind(cfg, day))
    assert kinds == {"weekday", "weekend", "holiday"}


class _FixedWhen:
    """A person's real stream-6 generator whose check-in uniform (column 2 of the triples) is `when`.

    Every draw still comes from the real generator, so the other uniforms and the normals are the
    real ones; only the value the check-in reads is replaced.
    """

    def __init__(self, inner, when):
        self._inner = inner
        self._when = when

    def random(self, size=None):
        values = self._inner.random(size)
        if isinstance(size, tuple) and size[1:] == (3,):
            values[:, 2] = self._when
        return values

    def standard_normal(self, size=None):
        return self._inner.standard_normal(size)


@pytest.fixture
def fixed_when(monkeypatch):
    real = np.random.default_rng

    def install(when):
        monkeypatch.setattr(np.random, "default_rng", lambda seed=None: _FixedWhen(real(seed), when))

    return install


WINDOWS = {("weekday", "P01"): (6 * HOUR, 23 * HOUR), ("weekday", "P02"): (10 * HOUR, 16 * HOUR)}
WINDOWS |= {(kind, plan): (8 * HOUR, 20 * HOUR) for kind in ("weekend", "holiday") for plan in ("P01", "P02")}
JUST_BELOW_ONE = 1 - 2**-53


@pytest.mark.parametrize(
    "band, kind, plan, when, expected",
    [
        # Totals and cut points worked out by hand from the profiles in the approved decision.
        ("25-34", "weekday", "P01", 0.5, 52200),  # 29 weight-hours, half = 14.5: 14:30
        ("55+", "weekday", "P01", 0.5, 44957),  # 32.1, half 16.05: 12:00 + 1757 s
        ("18-24", "weekday", "P01", 0.5, 58140),  # 32.3, half 16.15: 16:09
        ("55+", "weekend", "P01", 0.5, 45480),  # 20.6, half 10.3: 12:38
        ("55+", "holiday", "P01", 0.5, 45480),  # a holiday weighs like a weekend
        ("18-24", "weekend", "P01", 0.5, 53640),  # 21.8, half 10.9: 13:00 + 1.9 h = 14:54
        ("55+", "weekday", "P02", 0.5, 45600),  # off-peak plan, 11.2, half 5.6: 12:40
        ("55+", "weekday", "P01", 0.0, 6 * HOUR),  # the first second of the window
        ("55+", "weekday", "P01", JUST_BELOW_ONE, 23 * HOUR - 1),  # the last second, never the closing second
        ("55+", "weekend", "P01", JUST_BELOW_ONE, 20 * HOUR - 1),
        ("18-24", "weekday", "P02", 0.0, 10 * HOUR),
        ("18-24", "weekday", "P02", JUST_BELOW_ONE, 16 * HOUR - 1),
    ],
)
def test_a_known_uniform_gives_the_hand_computed_second_inside_the_allowed_window(
    cfg, fixed_when, band, kind, plan, when, expected
):
    fixed_when(when)
    rows = [{"person": p, "baseline": 6.0, "age_band": band, "plan": plan, **YEAR_2024} for p in range(3)]

    result = realise_visits(cfg, population(rows), no_blocks()).to_pylist()

    chosen = [r for r in result if _day_kind(cfg, r["check_in_at"].date()) == kind]
    start, end = WINDOWS[(kind, plan)]
    assert len(chosen) >= 3
    assert {_hand_window(cfg, "C01", r["check_in_at"].date(), plan == "P02")[:2] for r in chosen} == {(start, end)}
    assert {_seconds_of_day(r["check_in_at"]) for r in chosen} == {expected}
    assert start <= expected < end


def test_the_context_carries_each_members_age_band_from_the_member_table(cfg):
    bands = ["55+", "18-24", "25-34"]
    rows = [{"person": p, "baseline": 1.0, "age_band": b, **YEAR_2024} for p, b in enumerate(bands)]

    ctx = _context(cfg, population(rows), no_blocks())

    assert ctx.age_band == {"M000001": "55+", "M000002": "18-24", "M000003": "25-34"}


def test_weighted_check_in_draws_nothing_beyond_the_three_stream_6_blocks(cfg, controlled_normals, monkeypatch):
    made = controlled_normals([0.0])
    monkeypatch.setattr(random, "random", lambda: pytest.fail("the standard library generator was used"))
    mix = [("55+", "P01"), ("18-24", "P02"), ("25-34", "P04")]
    rows = [{"person": p, "baseline": 5.0, "age_band": b, "plan": plan, **YEAR_2024} for p, (b, plan) in enumerate(mix)]

    result = realise_visits(cfg, population(rows), no_blocks())

    assert len(made) == 3
    assert result.num_rows > 300
    for generator in made:
        assert generator.calls == [("random", 1096), ("random", (1096, 3)), ("standard_normal", 1096)]


def test_segments_are_built_once_per_distinct_band_window_and_day_type_and_not_kept_between_calls(cfg, monkeypatch):
    calls = []
    real = visits_module.check_in_segments

    def counting(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(visits_module, "check_in_segments", counting)
    bands = ["55+", "18-24", "55+", "25-34"]
    tables = population([{"person": p, "baseline": 6.0, "age_band": b, **YEAR_2024} for p, b in enumerate(bands)])
    band_of = dict(zip(tables.member.column("member_id").to_pylist(), bands))

    result = realise_visits(cfg, tables, no_blocks()).to_pylist()

    distinct = {
        (band_of[r["member_id"]], opening_hours(club_of(cfg, "C01"), r["check_in_at"].date(), cfg), is_weekend_hours_day(r["check_in_at"].date(), cfg))
        for r in result
    }
    assert len(result) > 1000
    assert len(calls) == len(distinct)
    assert len(distinct) < 15

    realise_visits(cfg, tables, no_blocks())
    assert len(calls) == 2 * len(distinct)  # a fresh cache per call


def test_an_empty_check_in_window_is_still_an_error_before_any_weighting(cfg):
    changed = _with_off_peak_window(cfg, time(3), time(5))  # the clubs open at 06:00 or later

    with pytest.raises(ValueError, match="no check-in window"):
        realised(changed, _fixed(3, plan="P02", baseline=6.0, age_band="55+"))
