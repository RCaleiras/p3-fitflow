import dataclasses
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

import pytest

from fitflow_gen.acquisition import generate_joins
from fitflow_gen.config import load_config
from fitflow_gen.dates import month_end, months_between
from fitflow_gen.lifecycle import (
    engagement_level,
    is_low_engagement,
    simulate_lifecycle,
    whole_months,
)
from fitflow_gen.members import build_member_tables

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "generator.yaml"
PERIOD_START = date(2023, 1, 1)


# --- run-in filter, IDs and output tables (business_rules.md §2, §11a) --------
# C03 (opened 2021) and C04 (opened 2024) keep the run fast while covering the run-in.


@pytest.fixture(scope="module")
def small_cfg():
    cfg = load_config(CONFIG_PATH)
    return dataclasses.replace(cfg, clubs=cfg.clubs[2:])


@pytest.fixture(scope="module")
def joins(small_cfg):
    return generate_joins(small_cfg)


@pytest.fixture(scope="module")
def lifecycle(small_cfg, joins):
    return simulate_lifecycle(small_cfg, joins)


@pytest.fixture(scope="module")
def tables(small_cfg, joins, lifecycle):
    return build_member_tables(small_cfg, joins, lifecycle)


def _still_relevant(row):
    return row["end_date"] is None or row["end_date"] >= PERIOD_START


def test_output_tables_have_the_approved_columns(tables):
    assert tables.member.column_names == [
        "member_id",
        "home_club_id",
        "age_band",
        "gender",
        "acquisition_channel",
        "first_join_date",
    ]
    assert tables.membership.column_names == [
        "membership_id",
        "member_id",
        "plan_id",
        "start_date",
        "cancel_requested_date",
        "end_date",
        "end_reason",
    ]


def test_only_memberships_active_on_or_after_period_start_are_kept(lifecycle, tables):
    expected = sum(_still_relevant(r) for r in lifecycle.memberships.to_pylist())

    assert tables.membership.num_rows == expected
    for r in tables.membership.to_pylist():
        assert _still_relevant(r)


def test_members_are_people_with_a_kept_membership_with_their_real_first_join(joins, lifecycle, tables):
    kept_people = sorted({r["person"] for r in lifecycle.memberships.to_pylist() if _still_relevant(r)})
    join_rows = joins.to_pylist()
    members = tables.member.to_pylist()

    assert len(members) == len(kept_people)
    for member, person in zip(members, kept_people):  # member IDs follow join order
        join = join_rows[person]
        assert member["home_club_id"] == join["club_id"]
        assert member["first_join_date"] == join["join_date"]
        assert (member["age_band"], member["gender"], member["acquisition_channel"]) == (
            join["age_band"],
            join["gender"],
            join["acquisition_channel"],
        )
    assert any(m["first_join_date"] < PERIOD_START for m in members)  # run-in members kept


def test_member_ids_are_sequential_in_first_join_order(tables):
    members = tables.member.to_pylist()

    assert [m["member_id"] for m in members] == [f"M{i:06d}" for i in range(1, len(members) + 1)]
    join_dates = [m["first_join_date"] for m in members]
    assert join_dates == sorted(join_dates)


def test_membership_ids_are_sequential_in_start_then_member_order(tables):
    rows = tables.membership.to_pylist()

    assert [r["membership_id"] for r in rows] == [f"MS{i:07d}" for i in range(1, len(rows) + 1)]
    keys = [(r["start_date"], r["member_id"]) for r in rows]
    assert keys == sorted(keys)


def test_every_membership_belongs_to_a_member_and_every_member_has_one(tables):
    member_ids = set(tables.member.column("member_id").to_pylist())
    used = set(tables.membership.column("member_id").to_pylist())

    assert used == member_ids


def test_end_dates_after_data_end_only_follow_a_cancellation_request(small_cfg, tables):
    for r in tables.membership.to_pylist():
        if r["end_date"] and r["end_date"] > small_cfg.period_end:
            assert r["cancel_requested_date"] <= small_cfg.period_end


def test_internal_handoff_carries_payment_method_and_engagement_per_membership(tables):
    internal = tables.internal

    assert internal.column_names == [
        "membership_id",
        "member_id",
        "person",
        "start_date",
        "payment_method",
        "baseline_engagement",
        "decline_start",
    ]
    assert internal.column("membership_id").to_pylist() == tables.membership.column("membership_id").to_pylist()
    assert set(internal.column("payment_method").to_pylist()) == {"direct_debit", "card", "mb_way"}


def test_internal_handoff_carries_each_memberships_decline_start_from_the_lifecycle(lifecycle, tables):
    history = {(r["person"], r["start_date"]): r["decline_start"] for r in lifecycle.memberships.to_pylist()}

    for r in tables.internal.to_pylist():
        assert r["decline_start"] == history[(r["person"], r["start_date"])]
        assert r["decline_start"] <= r["start_date"]


# --- acceptance checks on the full config (Task 4 round, Q18) -----------------
# Churn follows docs/metric_definitions.md §4: member level, 30-day grace, eligible =
# active on the last day of the previous month. This is a test oracle, not the model.

GRACE_DAYS = 30
LEAVING = {"voluntary", "payment_failure"}
ESTABLISHED_CLUBS = ("C01", "C02", "C03")
STEADY_TOLERANCE = 0.10


def configured_target(cfg, club_id):
    """The club's steady_state_members from the loaded config: the targets are never hard-coded here."""
    return next(c.steady_state_members for c in cfg.clubs if c.club_id == club_id)


@pytest.fixture(scope="module")
def full_cfg():
    return load_config(CONFIG_PATH)


@pytest.fixture(scope="module")
def full_tables(full_cfg):
    joins = generate_joins(full_cfg)
    return build_member_tables(full_cfg, joins, simulate_lifecycle(full_cfg, joins))


@pytest.fixture(scope="module")
def histories(full_tables):
    """Per member: attributes, baseline engagement and memberships in start order."""
    baseline = dict(
        zip(
            full_tables.internal.column("member_id").to_pylist(),
            full_tables.internal.column("baseline_engagement").to_pylist(),
        )
    )
    spells = defaultdict(list)
    for r in full_tables.membership.to_pylist():
        spells[r["member_id"]].append(r)
    return [
        {**m, "baseline": baseline[m["member_id"]], "spells": sorted(spells[m["member_id"]], key=lambda r: r["start_date"])}
        for m in full_tables.member.to_pylist()
    ]


def _active_on(spell, day):
    return spell["start_date"] <= day and (spell["end_date"] is None or spell["end_date"] >= day)


def _chain_from(spells, i):
    """Spell where the contract starting at spells[i] ends, following back-to-back plan changes."""
    while spells[i]["end_reason"] == "plan_change":
        i += 1
    return i


def _starts(spells, i):
    """(relationship start, engagement-decline start) for the spell at index i."""
    relationship = decline = spells[0]["start_date"]
    for prev, cur in zip(spells, spells[1 : i + 1]):
        if prev["end_reason"] != "plan_change":
            decline = cur["start_date"]
            if (cur["start_date"] - prev["end_date"]).days > GRACE_DAYS:
                relationship = cur["start_date"]
    return relationship, decline


@pytest.fixture(scope="module")
def eligible(full_cfg, histories):
    """One record per (member, month) the member is eligible for churn, with its outcome."""
    rules = full_cfg.lifecycle.engagement
    months = months_between(date(2023, 1, 1), date(2025, 11, 30))  # December 2025 is provisional
    records = []
    for h in histories:
        spells = h["spells"]
        for month in months:
            prev_end = month - timedelta(days=1)
            current = next((i for i, s in enumerate(spells) if _active_on(s, prev_end)), None)
            if current is None:
                continue
            last = _chain_from(spells, current)
            end = spells[last]["end_date"]
            churned = (
                spells[last]["end_reason"] in LEAVING
                and month <= end <= month_end(month)
                and not (
                    last + 1 < len(spells)
                    and (spells[last + 1]["start_date"] - end).days <= GRACE_DAYS
                )
            )
            relationship, decline = _starts(spells, current)
            level = engagement_level(h["baseline"], whole_months(decline, prev_end), rules)
            records.append(
                {
                    "month": month,
                    "club": h["home_club_id"],
                    "age_band": h["age_band"],
                    "annual": spells[current]["plan_id"] == "P03",
                    "early": whole_months(relationship, prev_end) < 3,
                    "low": is_low_engagement(level, rules),
                    "churned": churned,
                    "reason": spells[last]["end_reason"] if churned else None,
                }
            )
    return records


def _rate(records, **where):
    rows = [r for r in records if all(r[k] == v for k, v in where.items())]
    return sum(r["churned"] for r in rows) / len(rows)


def _month_end_active(histories, club, months):
    return [
        sum(any(_active_on(s, month_end(m)) for s in h["spells"]) for h in histories if h["home_club_id"] == club)
        for m in months
    ]


def test_member_targets_follow_the_configured_steady_state_members(full_cfg):
    targets = [configured_target(full_cfg, c) for c in ("C01", "C02", "C03", "C04")]
    assert targets == [c.steady_state_members for c in full_cfg.clubs]  # read from the config, never hard-coded
    scaled = dataclasses.replace(
        full_cfg,
        clubs=tuple(dataclasses.replace(c, steady_state_members=c.steady_state_members * 3) for c in full_cfg.clubs),
    )
    assert [configured_target(scaled, c) for c in ("C01", "C02", "C03", "C04")] == [t * 3 for t in targets]


@pytest.mark.parametrize("club", ESTABLISHED_CLUBS)
def test_established_clubs_hold_steady_state_membership(full_cfg, histories, club):
    active = _month_end_active(histories, club, months_between(date(2023, 1, 1), date(2025, 12, 1)))

    assert sum(active) / len(active) == pytest.approx(configured_target(full_cfg, club), rel=STEADY_TOLERANCE)


# A young club's members are all in early tenure (churn x2), so C04 levels off about 10%
# under its target during 2025 (approved 2026-10-15).
C04_TOLERANCE = 0.15


def test_c04_reaches_steady_state_about_a_year_after_opening(full_cfg, histories):
    active = _month_end_active(histories, "C04", months_between(date(2025, 7, 1), date(2025, 12, 1)))

    assert sum(active) / len(active) == pytest.approx(configured_target(full_cfg, "C04"), rel=C04_TOLERANCE)


def test_chain_monthly_churn_is_within_approved_range(eligible):
    assert 0.035 <= _rate(eligible) <= 0.045


@pytest.mark.parametrize(
    "higher, lower",
    [
        ({"early": True}, {"early": False}),
        ({"annual": False}, {"annual": True}),
        ({"low": True}, {"low": False}),
        ({"age_band": "18-24"}, {"age_band": "55+"}),
    ],
    ids=["early-tenure", "monthly-vs-annual", "low-engagement", "young-vs-55plus"],
)
def test_designed_churn_effects_are_present(eligible, higher, lower):
    assert _rate(eligible, **higher) > _rate(eligible, **lower)


def test_price_rise_lifts_january_february_churn_year_on_year(eligible):
    def jan_feb(year):
        rows = [r for r in eligible if r["month"].year == year and r["month"].month <= 2]
        return sum(r["churned"] for r in rows) / len(rows)

    assert jan_feb(2025) > jan_feb(2024)


def test_payment_failures_are_20_to_35_percent_of_churn(eligible):
    reasons = Counter(r["reason"] for r in eligible if r["churned"])

    assert 0.20 <= reasons["payment_failure"] / sum(reasons.values()) <= 0.35


def test_plan_changes_are_about_5_percent_of_members_a_year(full_cfg, histories):
    months = months_between(date(2023, 1, 1), date(2025, 12, 1))
    average_active = sum(
        sum(_month_end_active(histories, c.club_id, months)) for c in full_cfg.clubs
    ) / len(months)
    changes = sum(
        s["end_reason"] == "plan_change" and s["end_date"] <= date(2025, 12, 31)
        for h in histories
        for s in h["spells"]
    )

    assert changes / 3 / average_active == pytest.approx(0.05, abs=0.015)


def test_full_run_integrity(full_tables, histories):
    for h in histories:
        spells = h["spells"]
        assert spells, h["member_id"]
        for earlier, later in zip(spells, spells[1:]):
            assert earlier["end_date"] < later["start_date"]
            if earlier["end_reason"] == "plan_change":
                assert later["start_date"] == earlier["end_date"] + timedelta(days=1)
    for r in full_tables.membership.to_pylist():
        assert r["end_date"] is None or r["end_date"] >= date(2023, 1, 1)
