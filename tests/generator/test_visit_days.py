"""Candidate visit days (Task 6 S5; business_rules.md §9, Q4, Q7 weekend weight, Q8 seasonality).

A person's candidate days come from RNG stream 6 seeded [seed, 6, person]: one uniform per
calendar day of the period, drawn whatever the person's memberships look like, compared with
p = min(1, scale x f / 7 x day weight x seasonality). Times, clubs and durations are S6.
"""

import dataclasses
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest

from fitflow_gen.acquisition import generate_joins
from fitflow_gen.billing import build_billing_tables
from fitflow_gen.config import ConfigError, load_config
from fitflow_gen.dates import is_weekend_hours_day
from fitflow_gen.lifecycle import engagement_level, simulate_lifecycle, whole_months
from fitflow_gen.members import INTERNAL_SCHEMA, MEMBER_SCHEMA, MEMBERSHIP_SCHEMA, MemberTables, build_member_tables
from fitflow_gen.payments import BLOCKED_SCHEMA, build_payment_tables
from fitflow_gen.visits import (
    CANDIDATE_SCHEMA,
    STREAM_VISITS,
    accessible_days,
    candidate_visit_days,
    daily_visit_probability,
)

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "generator.yaml"
BASELINE_PATH = ROOT / "tests" / "fixtures" / "generator_baseline_4161fb5.yaml"


@pytest.fixture(scope="module")
def cfg():
    """The release config at the neutral frequency_scale 1.0, so the formula tests state plain values.

    The calibrated scale is a release setting; its effect is tested by
    `test_the_frequency_scale_multiplies_the_probability` and by the frequency acceptance test.
    """
    return with_visit_rules(load_config(CONFIG_PATH), frequency_scale=1.0)


def with_visit_rules(cfg, **changes):
    visit_days = dataclasses.replace(cfg.attendance.visit_days, **changes)
    return dataclasses.replace(cfg, attendance=dataclasses.replace(cfg.attendance, visit_days=visit_days))


def days(first, last):
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def population(rows):
    """rows: dicts with person, club, start, end, baseline, decline (optional), member (optional).

    One membership per row; membership and member ids follow the row order.
    """
    members, memberships, internal = [], [], []
    for i, r in enumerate(rows, start=1):
        member_id = r.get("member", f"M{i:06d}")
        membership_id = r.get("membership", f"MS{i:07d}")
        members.append(
            {
                "member_id": member_id,
                "home_club_id": r.get("club", "C01"),
                "age_band": r.get("age_band", "25-34"),
                "gender": "undisclosed",
                "acquisition_channel": "online",
                "first_join_date": r["start"],
            }
        )
        memberships.append(
            {
                "membership_id": membership_id,
                "member_id": member_id,
                "plan_id": r.get("plan", "P01"),
                "start_date": r["start"],
                "cancel_requested_date": None,
                "end_date": r.get("end"),
                "end_reason": None,
            }
        )
        internal.append(
            {
                "membership_id": membership_id,
                "member_id": member_id,
                "person": r["person"],
                "start_date": r["start"],
                "payment_method": "card",
                "baseline_engagement": r["baseline"],
                "decline_start": r.get("decline", r["start"]),
            }
        )
    return MemberTables(
        member=pa.Table.from_pylist(members, schema=MEMBER_SCHEMA),
        membership=pa.Table.from_pylist(memberships, schema=MEMBERSHIP_SCHEMA),
        internal=pa.Table.from_pylist(internal, schema=INTERNAL_SCHEMA),
    )


def no_blocks():
    return pa.Table.from_pylist([], schema=BLOCKED_SCHEMA)


def blocks(*rows):
    return pa.Table.from_pylist(
        [
            {"membership_id": m, "invoice_id": f"INV{i:07d}", "blocked_from": f, "blocked_until": u}
            for i, (m, f, u) in enumerate(rows, start=1)
        ],
        schema=BLOCKED_SCHEMA,
    )


def days_of(result, member_id):
    return [r["visit_date"] for r in result.to_pylist() if r["member_id"] == member_id]


YEAR_2024 = {"start": date(2024, 1, 1), "end": date(2024, 12, 31)}


# --- the daily probability ---------------------------------------------------------------------


def test_probability_is_scale_times_weekly_frequency_over_7_times_day_weight_and_season(cfg):
    # 2024-01-10 is a Wednesday in January (seasonality 1.20); tenure 0 months.
    p = daily_visit_probability(cfg, 2.1, date(2024, 1, 1), np.array(["2024-01-10"], dtype="datetime64[D]"))

    weekday_weight = 7 / 6.4  # weekdays 1, weekends 0.7, rescaled so a week still sums to 7
    assert p == pytest.approx([2.1 / 7 * weekday_weight * 1.20])


def test_a_weekend_day_has_seven_tenths_of_a_weekday_before_seasonality(cfg):
    plain = with_visit_rules(cfg, seasonality=(1.0,) * 12)
    wed, sat = np.array(["2024-03-13", "2024-03-16"], dtype="datetime64[D]")

    p_wed = daily_visit_probability(plain, 1.5, date(2024, 1, 1), np.array([wed]))[0]
    p_sat = daily_visit_probability(plain, 1.5, date(2024, 1, 1), np.array([sat]))[0]

    assert p_sat / p_wed == pytest.approx(0.7)


def test_over_a_full_week_the_expected_visits_equal_the_weekly_frequency(cfg):
    plain = with_visit_rules(cfg, seasonality=(1.0,) * 12)
    week = np.arange("2024-03-11", "2024-03-18", dtype="datetime64[D]")  # Monday to Sunday

    p = daily_visit_probability(plain, 1.5, date(2024, 3, 11), week)

    assert p.sum() == pytest.approx(1.5)


WEEKDAY_WEIGHT = 7 / 6.4  # the fixed normaliser: weekdays 1, weekend days and holidays 0.7
WEEKEND_WEIGHT = 0.7 * 7 / 6.4


def _plain_probability(cfg, *days):
    plain = with_visit_rules(cfg, seasonality=(1.0,) * 12)
    return daily_visit_probability(plain, 1.5, date(2024, 3, 1), np.array(days, dtype="datetime64[D]"))  # tenure 0


def test_a_weekday_has_the_normaliser_as_its_day_weight(cfg):
    thursday, = _plain_probability(cfg, "2024-03-28")

    assert thursday == pytest.approx(1.5 / 7 * WEEKDAY_WEIGHT)


def test_saturday_sunday_and_a_weekday_holiday_all_weigh_0_7_times_the_normaliser(cfg):
    saturday, sunday, good_friday = _plain_probability(cfg, "2024-03-23", "2024-03-24", "2024-03-29")

    expected = 1.5 / 7 * WEEKEND_WEIGHT
    assert saturday == pytest.approx(expected)
    assert sunday == pytest.approx(expected)
    assert good_friday == pytest.approx(expected)


def test_a_holiday_on_a_weekend_is_weighed_once(cfg):
    easter_sunday, ordinary_sunday = _plain_probability(cfg, "2024-03-31", "2024-03-24")

    assert easter_sunday == ordinary_sunday


def test_a_week_with_a_holiday_is_not_renormalised(cfg):
    week = [str(d) for d in np.arange("2024-03-25", "2024-04-01", dtype="datetime64[D]")]  # Good Friday inside

    p = _plain_probability(cfg, *week)

    assert p.sum() == pytest.approx(1.5 * (4 + 3 * 0.7) / 6.4)
    assert p.sum() < 1.5


def test_seasonality_scales_each_month(cfg):
    plain = with_visit_rules(cfg, seasonality=(1.0,) * 12)
    aug = np.array(["2024-08-14"], dtype="datetime64[D]")  # a Wednesday

    p = daily_visit_probability(cfg, 1.5, date(2024, 1, 1), aug)[0]
    p_plain = daily_visit_probability(plain, 1.5, date(2024, 1, 1), aug)[0]

    assert p / p_plain == pytest.approx(0.75)


def test_the_frequency_scale_multiplies_the_probability(cfg):
    day = np.array(["2024-05-15"], dtype="datetime64[D]")

    base = daily_visit_probability(cfg, 1.5, date(2024, 1, 1), day)[0]
    scaled = daily_visit_probability(with_visit_rules(cfg, frequency_scale=1.2), 1.5, date(2024, 1, 1), day)[0]

    assert scaled / base == pytest.approx(1.2)


def test_probability_is_capped_at_one(cfg):
    p = daily_visit_probability(cfg, 50.0, date(2024, 1, 1), np.array(["2024-01-10"], dtype="datetime64[D]"))

    assert p.tolist() == [1.0]


@pytest.mark.parametrize(
    "decline_start",
    [date(2023, 1, 31), date(2023, 5, 15), date(2024, 1, 1), date(2024, 2, 29), date(2022, 12, 31)],
)
def test_engagement_follows_the_lifecycle_decline_from_decline_start(cfg, decline_start):
    rules = cfg.lifecycle.engagement
    plain = with_visit_rules(cfg, seasonality=(1.0,) * 12, frequency_scale=1.0)
    sample = [d for d in days(date(2024, 1, 1), date(2025, 12, 31)) if d >= decline_start]
    wed = [d for d in sample if d.weekday() == 2 and not is_weekend_hours_day(d, cfg)]  # weekday weight only, no cap in play
    expected = [
        engagement_level(1.4, whole_months(decline_start, d), rules) / 7 * 7 / 6.4 for d in wed
    ]

    p = daily_visit_probability(plain, 1.4, decline_start, np.array(wed, dtype="datetime64[D]"))

    assert p == pytest.approx(expected)


def test_a_later_decline_start_means_a_higher_expected_frequency(cfg):
    day = np.array(["2025-06-11"], dtype="datetime64[D]")

    old = daily_visit_probability(cfg, 1.5, date(2023, 1, 1), day)[0]
    rejoined = daily_visit_probability(cfg, 1.5, date(2025, 6, 1), day)[0]

    assert rejoined > old


# --- which days can be candidates --------------------------------------------------------------


def test_with_certain_visits_every_accessible_day_is_a_candidate_and_nothing_else(cfg):
    always = with_visit_rules(cfg, frequency_scale=1.0)
    tables = population([{"person": 0, "baseline": 1000.0, **YEAR_2024}])
    interval = blocks(("MS0000001", date(2024, 3, 10), date(2024, 3, 16)), ("MS0000001", date(2024, 7, 1), date(2024, 6, 1)))

    result = candidate_visit_days(always, tables, interval)

    expected = accessible_days(always, tables.membership, interval)["MS0000001"].tolist()
    assert days_of(result, "M000001") == expected
    assert date(2024, 3, 12) not in expected  # blocked
    assert date(2024, 5, 1) not in expected  # closed
    assert date(2024, 7, 3) in expected  # the empty interval blocks nothing


def test_candidates_stay_inside_the_membership_and_the_data_period(cfg):
    tables = population(
        [
            {"person": 0, "baseline": 1000.0, "start": date(2022, 11, 1), "end": date(2023, 1, 10)},
            {"person": 1, "baseline": 1000.0, "start": date(2025, 12, 20), "end": date(2026, 2, 1)},
        ]
    )

    result = candidate_visit_days(cfg, tables, no_blocks())

    assert min(days_of(result, "M000001")) == date(2023, 1, 2)  # 1 January is closed
    assert max(days_of(result, "M000001")) == date(2023, 1, 10)
    assert max(days_of(result, "M000002")) == date(2025, 12, 31)


def test_a_club_that_is_not_yet_open_gets_no_candidates(cfg):
    tables = population([{"person": 0, "club": "C04", "baseline": 1000.0, "start": date(2024, 8, 20), "end": date(2024, 9, 5)}])

    result = candidate_visit_days(cfg, tables, no_blocks())

    assert min(days_of(result, "M000001")) == date(2024, 9, 1)


def test_the_result_has_one_row_per_member_and_day_in_member_then_date_order(cfg):
    tables = population([{"person": p, "baseline": 3.0, **YEAR_2024} for p in range(20)])

    result = candidate_visit_days(cfg, tables, no_blocks())
    keys = [(r["member_id"], r["visit_date"]) for r in result.to_pylist()]

    assert result.schema == CANDIDATE_SCHEMA
    assert len(set(keys)) == len(keys)
    assert keys == sorted(keys)
    assert result.num_rows > 0


def test_a_person_with_two_memberships_has_one_candidate_per_day(cfg):
    rows = [
        {"person": 7, "baseline": 1000.0, "start": date(2024, 3, 1), "end": date(2024, 3, 31), "member": "M000001", "membership": "MS0000001"},
        {"person": 7, "baseline": 1000.0, "start": date(2024, 4, 1), "end": date(2024, 4, 30), "member": "M000001", "membership": "MS0000002",
         "decline": date(2024, 3, 1)},
    ]
    tables = population(rows)

    result = candidate_visit_days(cfg, tables, no_blocks())

    assert len(days_of(result, "M000001")) == len(set(days_of(result, "M000001"))) == 61  # March and April, no closure days


def test_an_interval_for_an_unknown_membership_is_an_error(cfg):
    tables = population([{"person": 0, "baseline": 1.5, **YEAR_2024}])

    with pytest.raises(ValueError, match="MS9999999"):
        candidate_visit_days(cfg, tables, blocks(("MS9999999", date(2024, 3, 1), date(2024, 3, 2))))


def test_a_config_without_an_attendance_section_cannot_generate_candidates():
    old = load_config(BASELINE_PATH)

    with pytest.raises(ConfigError, match="attendance"):
        candidate_visit_days(old, population([{"person": 0, "baseline": 1.5, **YEAR_2024}]), no_blocks())


# --- stream 6: one independent stream per person -------------------------------------------------


def test_a_persons_days_are_exactly_their_own_stream_6_uniforms_against_the_probability(cfg):
    tables = population([{"person": 41, "baseline": 2.0, **YEAR_2024}])
    period = np.arange(cfg.period_start, cfg.period_end + timedelta(days=1), dtype="datetime64[D]")
    u = np.random.default_rng([cfg.seed, STREAM_VISITS, 41]).random(len(period))
    allowed = accessible_days(cfg, tables.membership, no_blocks())["MS0000001"]
    positions = np.searchsorted(period, allowed)
    p = daily_visit_probability(cfg, 2.0, date(2024, 1, 1), allowed)
    expected = allowed[u[positions] < p].tolist()

    result = candidate_visit_days(cfg, tables, no_blocks())

    assert days_of(result, "M000001") == expected
    assert len(expected) > 50


def _rows(n=30):
    return [{"person": p, "baseline": 1.0 + (p % 5) * 0.4, **YEAR_2024} for p in range(n)]


def test_one_persons_days_do_not_depend_on_who_else_is_present_or_in_what_order(cfg):
    rows = _rows()
    everyone = candidate_visit_days(cfg, population(rows), no_blocks())
    target = rows[12]

    alone = candidate_visit_days(cfg, population([{**target, "member": "M000013", "membership": "MS0000013"}]), no_blocks())
    shuffled = rows[::-1]
    reordered = candidate_visit_days(cfg, population(shuffled), no_blocks())

    ids = {r["person"]: f"M{i:06d}" for i, r in enumerate(rows, start=1)}
    rid = {r["person"]: f"M{i:06d}" for i, r in enumerate(shuffled, start=1)}
    assert days_of(everyone, ids[12]) == days_of(alone, "M000013")
    for person in ids:
        assert days_of(everyone, ids[person]) == days_of(reordered, rid[person])


def test_changing_another_persons_inputs_leaves_everyone_else_unchanged(cfg):
    rows = _rows()
    changed = [dict(r) for r in rows]
    changed[3]["baseline"] = 0.2
    changed[3]["start"] = date(2024, 6, 1)
    a = candidate_visit_days(cfg, population(rows), no_blocks())
    b = candidate_visit_days(cfg, population(changed), no_blocks())

    for i in range(1, len(rows) + 1):
        if i != 4:
            assert days_of(a, f"M{i:06d}") == days_of(b, f"M{i:06d}")
    assert days_of(a, "M000004") != days_of(b, "M000004")


def test_a_blocked_interval_removes_days_without_moving_any_other_day(cfg):
    rows = [{"person": 5, "baseline": 2.0, **YEAR_2024}]
    clean = candidate_visit_days(cfg, population(rows), no_blocks())
    blocked = candidate_visit_days(cfg, population(rows), blocks(("MS0000001", date(2024, 4, 1), date(2024, 4, 30))))

    clean_days = days_of(clean, "M000001")
    assert days_of(blocked, "M000001") == [d for d in clean_days if not date(2024, 4, 1) <= d <= date(2024, 4, 30)]
    assert any(date(2024, 4, 1) <= d <= date(2024, 4, 30) for d in clean_days)


def test_identical_inputs_give_identical_candidates_and_a_new_seed_gives_different_ones(cfg):
    tables = population(_rows())

    first = candidate_visit_days(cfg, tables, no_blocks())
    again = candidate_visit_days(cfg, tables, no_blocks())
    other = candidate_visit_days(dataclasses.replace(cfg, seed=cfg.seed + 1), tables, no_blocks())

    assert first.equals(again)
    assert not first.equals(other)


def test_the_stream_6_draws_do_not_touch_streams_1_to_5(cfg):
    # Same inputs to the earlier steps give the same earlier output, whatever S5 drew.
    joins = generate_joins(cfg)
    before = simulate_lifecycle(cfg, joins)
    candidate_visit_days(cfg, population(_rows()), no_blocks())
    after = simulate_lifecycle(cfg, joins)

    assert before.memberships.equals(after.memberships)


# --- the realised rate, on a synthetic population ------------------------------------------------


def test_the_realised_visit_count_matches_the_expected_count_within_four_standard_deviations(cfg):
    rows = [{"person": p, "baseline": 1.0 + (p % 7) * 0.3, **YEAR_2024} for p in range(400)]
    tables = population(rows)
    allowed = accessible_days(cfg, tables.membership, no_blocks())
    expected_p = np.concatenate(
        [daily_visit_probability(cfg, r["baseline"], r["start"], allowed[f"MS{i:07d}"]) for i, r in enumerate(rows, start=1)]
    )

    realised = candidate_visit_days(cfg, tables, no_blocks()).num_rows

    sigma = float(np.sqrt((expected_p * (1 - expected_p)).sum()))
    assert abs(realised - expected_p.sum()) <= 4 * sigma
    assert expected_p.sum() > 10_000


# --- the generated data --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def generated(cfg):
    joins = generate_joins(cfg)
    lifecycle = simulate_lifecycle(cfg, joins)
    members = build_member_tables(cfg, joins, lifecycle)
    billing = build_billing_tables(cfg, lifecycle.memberships, members.internal)
    payments = build_payment_tables(cfg, lifecycle.memberships, members.internal, billing)
    return members, payments.blocked_intervals, candidate_visit_days(cfg, members, payments.blocked_intervals)


def test_generated_candidates_are_accessible_open_days_of_the_right_member(cfg, generated):
    members, intervals, result = generated
    allowed = accessible_days(cfg, members.membership, intervals)
    owner = {r["membership_id"]: r["member_id"] for r in members.membership.to_pylist()}
    club = {r["member_id"]: r["home_club_id"] for r in members.member.to_pylist()}
    by_member = {}
    for m, ms in owner.items():
        by_member.setdefault(ms, set()).update(allowed[m].tolist())

    rows = result.to_pylist()
    assert len(rows) > 1_000_000
    assert len({(r["member_id"], r["visit_date"]) for r in rows}) == len(rows)
    for r in rows[:: max(1, len(rows) // 20000)]:
        assert r["visit_date"] in by_member[r["member_id"]]
        assert r["club_id"] == club[r["member_id"]]


def test_generated_realised_frequency_matches_the_expected_count_within_four_sd(cfg, generated):
    members, intervals, result = generated
    allowed = accessible_days(cfg, members.membership, intervals)
    expected = 0.0
    variance = 0.0
    for r in members.internal.to_pylist():
        p = daily_visit_probability(cfg, r["baseline_engagement"], r["decline_start"], allowed[r["membership_id"]])
        expected += p.sum()
        variance += (p * (1 - p)).sum()

    assert abs(result.num_rows - expected) <= 4 * variance**0.5


def test_candidates_are_not_part_of_any_published_table(cfg, generated):
    from fitflow_gen.pipeline import build_raw_tables

    published = build_raw_tables(cfg)

    # S9 publishes the `visit` table; the candidate days themselves are still internal.
    assert "visit_date" not in {c for t in published.values() for c in t.column_names}
