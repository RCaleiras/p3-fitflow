import dataclasses
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from fitflow_gen.acquisition import generate_joins
from fitflow_gen.config import EngagementRules, load_config
from fitflow_gen.dates import anniversary, is_closed
from fitflow_gen.lifecycle import (
    cancel_probability,
    draw_baseline_engagement,
    engagement_level,
    is_low_engagement,
    notice_end_date,
    simulate_lifecycle,
)


# --- notice rule (business_rules.md §6: 30-day notice to end of billing period) ---


@pytest.mark.parametrize(
    "start, requested, expected",
    [
        # Periods: 03-15..04-14, 04-15..05-14. Request + 30 days lands in the second.
        (date(2024, 3, 15), date(2024, 3, 20), date(2024, 5, 14)),
        (date(2024, 3, 15), date(2024, 4, 10), date(2024, 5, 14)),
        (date(2024, 3, 15), date(2024, 3, 16), date(2024, 5, 14)),
        # Request on a billing date: + 30 days is the last day of that same period.
        (date(2024, 3, 15), date(2024, 3, 15), date(2024, 4, 14)),
        # Fallback periods: 01-31..02-27, 02-28..03-30, 03-31..04-29.
        (date(2023, 1, 31), date(2023, 1, 31), date(2023, 3, 30)),
        (date(2023, 1, 31), date(2023, 2, 27), date(2023, 3, 30)),
        (date(2023, 1, 31), date(2023, 3, 1), date(2023, 4, 29)),
    ],
)
def test_notice_ends_on_last_day_of_billing_period_containing_request_plus_30(
    start, requested, expected
):
    assert notice_end_date(start, requested) == expected


def test_notice_rejects_request_before_membership_start():
    with pytest.raises(ValueError, match="before"):
        notice_end_date(date(2024, 3, 15), date(2024, 3, 14))


# --- engagement (business_rules.md §9) ---------------------------------------

ENGAGEMENT = EngagementRules(
    mean_weekly_visits=1.8,
    gamma_shape=1.5,
    monthly_decline=0.02,
    floor=0.7,
    low_visits_per_30_days=3,
)


@pytest.mark.parametrize(
    "baseline, tenure_months, expected",
    [
        (2.0, 0, 2.0),
        (2.0, 5, 1.8),  # -2% of the starting level per month
        (1.0, 10, 0.8),
        (2.0, 15, 1.4),  # floor (70%) reached at month 15
        (2.0, 40, 1.4),  # and never declines further
    ],
)
def test_engagement_declines_two_percent_a_month_to_a_70_percent_floor(
    baseline, tenure_months, expected
):
    assert engagement_level(baseline, tenure_months, ENGAGEMENT) == pytest.approx(expected)


@pytest.mark.parametrize(
    "weekly_visits, expected",
    [
        (0.69, True),  # 2.96 expected visits in 30 days
        (0.70, False),  # exactly 3.0
        (1.80, False),
    ],
)
def test_low_engagement_means_fewer_than_3_expected_visits_in_30_days(weekly_visits, expected):
    assert is_low_engagement(weekly_visits, ENGAGEMENT) is expected


def test_baseline_engagement_has_approved_mean_and_low_share():
    levels = draw_baseline_engagement(np.random.default_rng(0), 200_000, ENGAGEMENT)

    assert levels.mean() == pytest.approx(1.8, abs=0.01)
    # Gamma(shape 1.5, mean 1.8): P(level < 0.7) = 0.239, computed by hand from the CDF.
    low_share = np.mean([is_low_engagement(x, ENGAGEMENT) for x in levels[:20_000]])
    assert low_share == pytest.approx(0.239, abs=0.01)


# --- churn arithmetic (business_rules.md §8: how the multipliers combine) -----

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "generator.yaml"
AGE_18_24, AGE_35_44, AGE_55_PLUS = 0, 2, 4
ENGAGED, LOW = 1.8, 0.5  # expected visits per week
ORDINARY_DAY = date(2024, 6, 10)


@pytest.fixture(scope="module")
def churn_rules():
    rules = load_config(CONFIG_PATH).lifecycle
    return dataclasses.replace(rules, base_monthly_cancel_rate=0.02)


@pytest.mark.parametrize(
    "tenure_months, weekly, age, on, expected",
    [
        (6, ENGAGED, AGE_35_44, ORDINARY_DAY, 0.02),  # base only
        (0, ENGAGED, AGE_35_44, ORDINARY_DAY, 0.04),  # tenure months 1-3: x2
        (2, ENGAGED, AGE_35_44, ORDINARY_DAY, 0.04),
        (3, ENGAGED, AGE_35_44, ORDINARY_DAY, 0.02),  # fourth month: no longer early
        (6, LOW, AGE_35_44, ORDINARY_DAY, 0.036),  # low engagement: x1.8
        (6, ENGAGED, AGE_18_24, ORDINARY_DAY, 0.026),
        (6, ENGAGED, AGE_55_PLUS, ORDINARY_DAY, 0.017),
        (6, ENGAGED, AGE_35_44, date(2025, 1, 1), 0.028),  # price-rise window: x1.4
        (6, ENGAGED, AGE_35_44, date(2025, 2, 28), 0.028),
        (6, ENGAGED, AGE_35_44, date(2025, 3, 1), 0.02),
        (6, ENGAGED, AGE_35_44, date(2024, 12, 31), 0.02),
        (1, LOW, AGE_18_24, date(2025, 2, 1), 0.13104),  # 0.02 x 2 x 1.8 x 1.3 x 1.4
    ],
)
def test_monthly_cancel_probability_multiplies_base_by_each_effect(
    churn_rules, tenure_months, weekly, age, on, expected
):
    p = cancel_probability(
        churn_rules,
        annual=False,
        tenure_months=tenure_months,
        weekly_engagement=weekly,
        age_index=age,
        on=on,
    )
    assert p == pytest.approx(expected)


@pytest.mark.parametrize(
    "on, expected",
    [
        (ORDINARY_DAY, 0.09189),  # 1 - (1 - 0.4 x 0.02)^12
        (date(2025, 2, 10), 0.12642),  # 1 - (1 - 0.4 x 0.028)^12, renewal in the window
    ],
)
def test_annual_renewal_cancel_probability_is_yearly_version_of_reduced_monthly_rate(
    churn_rules, on, expected
):
    p = cancel_probability(
        churn_rules, annual=True, tenure_months=12, weekly_engagement=ENGAGED, age_index=AGE_35_44, on=on
    )
    assert p == pytest.approx(expected, abs=1e-5)


# --- engine (simulate_lifecycle) ---------------------------------------------
# C03 (opened 2021) and C04 (opened 2024) keep the run fast while covering the run-in.


@pytest.fixture(scope="module")
def small_cfg():
    cfg = load_config(CONFIG_PATH)
    return dataclasses.replace(cfg, clubs=cfg.clubs[2:])


@pytest.fixture(scope="module")
def small_joins(small_cfg):
    return generate_joins(small_cfg)


@pytest.fixture(scope="module")
def lifecycle(small_cfg, small_joins):
    return simulate_lifecycle(small_cfg, small_joins)


@pytest.fixture(scope="module")
def spells(lifecycle):
    """Memberships grouped per person, in start order."""
    by_person = {}
    for row in lifecycle.memberships.to_pylist():
        by_person.setdefault(row["person"], []).append(row)
    return {p: sorted(rows, key=lambda r: r["start_date"]) for p, rows in by_person.items()}


def test_every_join_starts_a_first_membership_on_its_join_date_and_plan(small_joins, spells):
    joins = small_joins.to_pylist()

    assert sorted(spells) == list(range(len(joins)))
    for person, join in enumerate(joins):
        first = spells[person][0]
        assert (first["start_date"], first["plan_id"]) == (join["join_date"], join["initial_plan_id"])


def test_each_person_has_a_baseline_engagement_level(small_joins, lifecycle):
    assert lifecycle.baseline_engagement.shape == (small_joins.num_rows,)
    assert (lifecycle.baseline_engagement > 0).all()


MONTHLY_PLANS = {"P01", "P02", "P04"}


def _rows(lifecycle, **where):
    return [
        r
        for r in lifecycle.memberships.to_pylist()
        if all((r[k] in v) if isinstance(v, set) else r[k] == v for k, v in where.items())
    ]


def test_monthly_voluntary_ends_follow_the_notice_rule(small_cfg, lifecycle):
    ended = _rows(lifecycle, end_reason="voluntary", plan_id=MONTHLY_PLANS)

    assert len(ended) > 100
    for r in ended:
        assert r["start_date"] <= r["cancel_requested_date"] <= small_cfg.period_end
        assert r["end_date"] == notice_end_date(r["start_date"], r["cancel_requested_date"])


def _is_term_end(start, end):
    return any(anniversary(start, 12 * k) - timedelta(days=1) == end for k in range(1, 12))


def test_annual_voluntary_ends_at_term_end_or_within_cooling_off(small_cfg, lifecycle):
    ended = _rows(lifecycle, end_reason="voluntary", plan_id="P03")
    at_term_end = [r for r in ended if _is_term_end(r["start_date"], r["end_date"])]
    cooling_off = [r for r in ended if not _is_term_end(r["start_date"], r["end_date"])]

    assert len(cooling_off) >= 5
    assert len(at_term_end) >= 20
    for r in cooling_off:
        assert r["end_date"] == r["cancel_requested_date"]
        assert 0 <= (r["cancel_requested_date"] - r["start_date"]).days < 14
    for r in at_term_end:
        assert 0 <= (r["end_date"] - r["cancel_requested_date"]).days < 90


def _is_later_billing_date(plan_id, start, day):
    """`day` is a billing date after the membership's first invoice."""
    step = 12 if plan_id == "P03" else 1
    return any(anniversary(start, step * n) == day for n in range(1, 140 // step))


def test_payment_failure_ends_the_day_before_a_later_billing_date(small_cfg, lifecycle):
    failed = _rows(lifecycle, end_reason="payment_failure")

    assert len(failed) > 20
    for r in failed:
        billing_date = r["end_date"] + timedelta(days=1)
        assert _is_later_billing_date(r["plan_id"], r["start_date"], billing_date)
        assert billing_date + timedelta(days=7) <= small_cfg.period_end  # third attempt seen


def test_payment_failure_during_notice_cuts_the_notice_short(lifecycle):
    failed_in_notice = [
        r for r in _rows(lifecycle, end_reason="payment_failure") if r["cancel_requested_date"]
    ]

    assert failed_in_notice, "expected some invoices issued during notice to fail"
    for r in failed_in_notice:
        assert r["cancel_requested_date"] <= r["end_date"]
        assert r["end_date"] < notice_end_date(r["start_date"], r["cancel_requested_date"])


def _plan_change_pairs(spells):
    """(old, new) membership pairs joined by a plan change."""
    return [
        (old, new)
        for rows in spells.values()
        for old, new in zip(rows, rows[1:])
        if old["end_reason"] == "plan_change"
    ]


def test_plan_change_starts_the_new_plan_on_the_next_billing_date(spells):
    pairs = _plan_change_pairs(spells)

    assert len(pairs) > 20
    for old, new in pairs:
        assert old["cancel_requested_date"] is None
        assert new["start_date"] == old["end_date"] + timedelta(days=1)
        assert _is_later_billing_date(old["plan_id"], old["start_date"], new["start_date"])
        assert new["plan_id"] != old["plan_id"]
        assert new["payment_method"] == old["payment_method"]


def test_every_plan_change_has_a_following_membership(spells):
    for rows in spells.values():
        assert rows[-1]["end_reason"] != "plan_change"


def test_annual_memberships_from_a_plan_change_have_no_cooling_off(spells):
    for _, new in _plan_change_pairs(spells):
        if new["plan_id"] == "P03" and new["end_reason"] == "voluntary":
            assert _is_term_end(new["start_date"], new["end_date"])


def test_rejoins_follow_a_departure_with_a_gap_and_start_on_an_open_day(small_cfg, spells):
    rejoins = [
        (prev, new)
        for rows in spells.values()
        for prev, new in zip(rows, rows[1:])
        if prev["end_reason"] != "plan_change"
    ]

    assert len(rejoins) > 10
    for prev, new in rejoins:
        assert prev["end_reason"] in {"voluntary", "payment_failure"}
        assert new["start_date"] > prev["end_date"]
        assert new["start_date"] <= small_cfg.period_end
        assert not is_closed(new["start_date"], small_cfg)


def test_a_first_membership_declines_from_its_join_date(spells):
    for rows in spells.values():
        assert rows[0]["decline_start"] == rows[0]["start_date"]


def test_a_plan_change_keeps_the_decline_start_of_the_membership_it_replaces(spells):
    pairs = _plan_change_pairs(spells)

    assert len(pairs) > 20
    for old, new in pairs:
        assert new["decline_start"] == old["decline_start"]
        assert new["decline_start"] < new["start_date"]


def test_a_rejoin_restarts_the_decline_on_its_own_start_date(spells):
    rejoins = [new for rows in spells.values() for prev, new in zip(rows, rows[1:]) if prev["end_reason"] != "plan_change"]

    assert len(rejoins) > 10
    for new in rejoins:
        assert new["decline_start"] == new["start_date"]


def test_memberships_never_overlap_and_only_the_last_can_be_open(spells):
    for rows in spells.values():
        for earlier, later in zip(rows, rows[1:]):
            assert earlier["end_date"] is not None
            assert earlier["end_date"] < later["start_date"]


def test_nothing_starts_or_is_requested_after_the_data_end(small_cfg, lifecycle):
    for r in lifecycle.memberships.to_pylist():
        assert r["start_date"] <= small_cfg.period_end
        if r["cancel_requested_date"]:
            assert r["cancel_requested_date"] <= small_cfg.period_end


@pytest.mark.parametrize(
    "reason, has_request, has_end",
    [
        ("voluntary", {True}, {True}),
        ("payment_failure", {True, False}, {True}),
        ("plan_change", {False}, {True}),
        (None, {False}, {False}),
    ],
)
def test_end_fields_are_consistent_with_the_end_reason(lifecycle, reason, has_request, has_end):
    rows = _rows(lifecycle, end_reason=reason)

    assert rows
    assert {r["cancel_requested_date"] is not None for r in rows} <= has_request
    assert {r["end_date"] is not None for r in rows} <= has_end


def test_same_seed_gives_identical_lifecycle(small_cfg, small_joins, lifecycle):
    again = simulate_lifecycle(small_cfg, small_joins)

    assert again.memberships.equals(lifecycle.memberships)
    assert np.array_equal(again.baseline_engagement, lifecycle.baseline_engagement)


# --- terminal failures whose third attempt falls after the data end (Task 5b prep) ----
# The engine still draws them, but the membership continues (§11a). The billing step needs
# the outcome, so the engine keeps the billing date in `unresolved_failure_date`.


@pytest.fixture(scope="module")
def always_failing(small_cfg, small_joins):
    """Every invoice after a membership's first fails all three attempts (terminal rate 1)."""
    rules = small_cfg.lifecycle
    methods = tuple(dataclasses.replace(m, first_attempt_failure=1.0) for m in rules.payment_methods)
    forced = dataclasses.replace(rules, payment_methods=methods, payment_recovery_rate=0.0)
    cfg = dataclasses.replace(small_cfg, lifecycle=forced)
    return cfg, simulate_lifecycle(cfg, small_joins)


def _second_billing_date(row):
    """The first invoice a membership can fail on terminally: its second billing date."""
    months = 12 if row["plan_id"] == "P03" else 1
    return anniversary(row["start_date"], months)


def test_terminal_failure_is_resolved_or_unresolved_by_the_day_7_attempt_against_the_data_end(always_failing):
    cfg, lifecycle = always_failing
    last_day = cfg.period_end

    for row in lifecycle.memberships.to_pylist():
        second = _second_billing_date(row)
        ended_before = (
            row["end_date"] is not None and row["end_date"] < second and row["end_reason"] != "payment_failure"
        )
        billed = second <= last_day and not ended_before
        unresolved = row["unresolved_failure_date"]

        if not billed:
            assert unresolved is None and row["end_reason"] != "payment_failure", row
        elif second + timedelta(days=7) <= last_day:  # third attempt on or before the data end
            assert row["end_reason"] == "payment_failure", row
            assert row["end_date"] == second - timedelta(days=1), row
            assert unresolved is None, row
        else:  # third attempt after the data end: membership goes on, outcome kept internally
            assert row["end_reason"] != "payment_failure", row
            assert unresolved == second, row


def test_the_cutoff_boundary_is_the_third_attempt_on_or_after_the_data_end(always_failing):
    cfg, lifecycle = always_failing
    rows = lifecycle.memberships.to_pylist()
    on_last_day = [r for r in rows if _second_billing_date(r) == date(2025, 12, 24)]  # +7 = 2025-12-31
    day_after = [r for r in rows if _second_billing_date(r) == date(2025, 12, 25)]  # +7 = 2026-01-01

    resolved = [r for r in on_last_day if r["end_reason"] == "payment_failure"]
    unresolved = [r for r in day_after if r["unresolved_failure_date"] == date(2025, 12, 25)]
    assert resolved and all(r["unresolved_failure_date"] is None for r in resolved)
    assert unresolved and all(r["end_reason"] != "payment_failure" for r in unresolved)
    assert cfg.period_end == date(2025, 12, 31)


def test_unresolved_failures_cover_monthly_annual_and_pending_cancellation_memberships(always_failing):
    _, lifecycle = always_failing
    unresolved = [r for r in lifecycle.memberships.to_pylist() if r["unresolved_failure_date"]]

    monthly = [r for r in unresolved if r["plan_id"] != "P03"]
    assert monthly
    assert [r for r in unresolved if r["plan_id"] == "P03"]
    pending = [r for r in monthly if r["cancel_requested_date"] is not None]
    assert pending
    for r in pending:  # the scheduled voluntary end is still shown, on or after the failing invoice
        assert r["end_reason"] == "voluntary"
        assert r["end_date"] >= r["unresolved_failure_date"]


def test_unresolved_failures_at_real_rates_satisfy_the_invariants(small_cfg, lifecycle):
    rows = [r for r in lifecycle.memberships.to_pylist() if r["unresolved_failure_date"]]

    for r in rows:
        day = r["unresolved_failure_date"]
        months = 12 if r["plan_id"] == "P03" else 1
        billing_dates = {anniversary(r["start_date"], months * n) for n in range(1, 40)}
        assert day in billing_dates  # a later invoice, never the first
        assert day <= small_cfg.period_end < day + timedelta(days=7)
        assert r["end_reason"] != "payment_failure"
        assert r["end_date"] is None or r["end_date"] >= day
