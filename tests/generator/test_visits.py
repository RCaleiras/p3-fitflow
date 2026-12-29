"""Days on which a membership may visit (business_rules.md §7 blocked-interval contract, §9 access).

Accessible days = membership start..min(end, data end), within 2023-01-01..2025-12-31, minus
closed days, minus the union of the non-empty blocked intervals of that membership.
"""

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest

from fitflow_gen.config import load_config
from fitflow_gen.dates import is_closed
from fitflow_gen.payments import BLOCKED_SCHEMA
from fitflow_gen.visits import accessible_days

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "generator.yaml"


@pytest.fixture(scope="module")
def cfg():
    return load_config(CONFIG_PATH)


def memberships(*rows):
    """(membership_id, start_date, end_date) tuples; end_date None = still running."""
    return pa.table(
        {
            "membership_id": pa.array([r[0] for r in rows], pa.string()),
            "start_date": pa.array([r[1] for r in rows], pa.date32()),
            "end_date": pa.array([r[2] for r in rows], pa.date32()),
        }
    )


def blocked(*rows):
    """(membership_id, blocked_from, blocked_until) tuples, both ends inclusive."""
    return pa.Table.from_pylist(
        [
            {"membership_id": m, "invoice_id": f"INV{i:07d}", "blocked_from": f, "blocked_until": u}
            for i, (m, f, u) in enumerate(rows, start=1)
        ],
        schema=BLOCKED_SCHEMA,
    )


def days(first, last):
    return [first + timedelta(days=i) for i in range((last - first).days + 1)]


def accessible(cfg, membership_rows, interval_rows=()):
    result = accessible_days(cfg, memberships(*membership_rows), blocked(*interval_rows))
    return {m: d.tolist() for m, d in result.items()}


MARCH_2024 = ("MS1", date(2024, 3, 1), date(2024, 3, 31))  # no closed day in it


# --- the active period -------------------------------------------------------------------------


def test_start_and_end_days_are_both_accessible(cfg):
    assert accessible(cfg, [("MS1", date(2024, 3, 4), date(2024, 3, 10))]) == {
        "MS1": days(date(2024, 3, 4), date(2024, 3, 10))
    }


def test_a_running_membership_is_accessible_to_the_data_end(cfg):
    result = accessible(cfg, [("MS1", date(2025, 12, 20), None)])

    assert result["MS1"][-1] == date(2025, 12, 31)


def test_a_scheduled_end_after_the_data_end_is_clipped_to_the_data_end(cfg):
    result = accessible(cfg, [("MS1", date(2025, 12, 20), date(2026, 1, 20))])

    assert result["MS1"] == [d for d in days(date(2025, 12, 20), date(2025, 12, 31)) if d != date(2025, 12, 25)]


def test_a_membership_started_before_2023_is_accessible_only_from_the_period_start(cfg):
    result = accessible(cfg, [("MS1", date(2022, 6, 1), date(2023, 1, 5))])

    assert result["MS1"] == days(date(2023, 1, 2), date(2023, 1, 5))  # 1 January is closed


def test_closed_days_are_never_accessible(cfg):
    result = accessible(cfg, [("MS1", date(2023, 12, 20), date(2024, 5, 3))])

    assert date(2023, 12, 25) not in result["MS1"]
    assert date(2024, 1, 1) not in result["MS1"]
    assert date(2024, 5, 1) not in result["MS1"]
    assert date(2023, 12, 26) in result["MS1"]


def test_leap_day_is_an_ordinary_accessible_day(cfg):
    assert accessible(cfg, [("MS1", date(2024, 2, 28), date(2024, 3, 1))])["MS1"] == [
        date(2024, 2, 28),
        date(2024, 2, 29),
        date(2024, 3, 1),
    ]


def test_days_come_back_as_ascending_numpy_dates(cfg):
    result = accessible_days(cfg, memberships(MARCH_2024), blocked())

    assert result["MS1"].dtype == np.dtype("datetime64[D]")
    assert (np.diff(result["MS1"]) > np.timedelta64(0, "D")).all()


# --- blocked intervals -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "blocked_from, blocked_until, removed",
    [
        (date(2024, 3, 10), date(2024, 3, 12), days(date(2024, 3, 10), date(2024, 3, 12))),  # inside
        (date(2024, 2, 25), date(2024, 3, 2), days(date(2024, 3, 1), date(2024, 3, 2))),  # crosses the start
        (date(2024, 3, 30), date(2024, 4, 5), days(date(2024, 3, 30), date(2024, 3, 31))),  # crosses the end
        (date(2024, 2, 1), date(2024, 4, 30), days(date(2024, 3, 1), date(2024, 3, 31))),  # crosses both
        (date(2024, 5, 1), date(2024, 5, 7), []),  # entirely outside the membership
    ],
)
def test_a_blocked_interval_removes_only_the_days_it_shares_with_the_membership(
    cfg, blocked_from, blocked_until, removed
):
    result = accessible(cfg, [MARCH_2024], [("MS1", blocked_from, blocked_until)])

    assert result["MS1"] == [d for d in days(date(2024, 3, 1), date(2024, 3, 31)) if d not in removed]


@pytest.mark.parametrize(
    "blocked_from, blocked_until",
    [
        (date(2024, 4, 1), date(2024, 3, 31)),  # written off: invoice the day after the end
        (date(2024, 3, 20), date(2024, 3, 10)),  # reversed dates inside the membership: not swapped
    ],
)
def test_an_empty_interval_blocks_nothing_and_is_never_swapped(cfg, blocked_from, blocked_until):
    result = accessible(cfg, [MARCH_2024], [("MS1", blocked_from, blocked_until)])

    assert result["MS1"] == days(date(2024, 3, 1), date(2024, 3, 31))


def test_overlapping_intervals_block_their_union(cfg):
    result = accessible(
        cfg,
        [MARCH_2024],
        [
            ("MS1", date(2024, 3, 10), date(2024, 3, 12)),
            ("MS1", date(2024, 3, 11), date(2024, 3, 15)),
            ("MS1", date(2024, 3, 20), date(2024, 3, 20)),
        ],
    )

    removed = days(date(2024, 3, 10), date(2024, 3, 15)) + [date(2024, 3, 20)]
    assert result["MS1"] == [d for d in days(date(2024, 3, 1), date(2024, 3, 31)) if d not in removed]


def test_a_cooling_off_membership_blocked_past_its_end_has_no_accessible_day(cfg):
    # Synthetic copy of the real case: cancelled within cooling-off, ends 11-17; its first
    # invoice recovered on day +7, so the blocked interval runs to 11-18, past the end.
    result = accessible(
        cfg,
        [("MS1", date(2024, 11, 12), date(2024, 11, 17))],
        [("MS1", date(2024, 11, 12), date(2024, 11, 18))],
    )

    assert result == {"MS1": []}


def test_an_unresolved_interval_blocks_through_the_data_end(cfg):
    result = accessible(
        cfg,
        [("MS1", date(2025, 6, 1), None)],
        [("MS1", date(2025, 12, 26), date(2025, 12, 31))],
    )

    assert result["MS1"][-1] == date(2025, 12, 24)  # 25 December is closed


def test_an_interval_starting_before_2023_is_clipped_to_the_period(cfg):
    result = accessible(
        cfg,
        [("MS1", date(2022, 11, 15), None)],
        [("MS1", date(2022, 12, 28), date(2023, 1, 3))],
    )

    assert result["MS1"][0] == date(2023, 1, 4)


def test_on_a_plan_change_access_passes_from_the_old_membership_to_the_new_one(cfg):
    # The old membership ends the day before the billing date; the new one starts on it. An
    # interval on the old membership never blocks the new one.
    result = accessible(
        cfg,
        [("MS1", date(2024, 1, 15), date(2024, 2, 14)), ("MS2", date(2024, 2, 15), date(2024, 3, 14))],
        [("MS1", date(2024, 2, 10), date(2024, 2, 16))],
    )

    assert result["MS1"][-1] == date(2024, 2, 9)
    assert result["MS2"] == days(date(2024, 2, 15), date(2024, 3, 14))
    assert not set(result["MS1"]) & set(result["MS2"])


def test_every_membership_gets_an_entry_even_with_no_accessible_day(cfg):
    result = accessible(cfg, [MARCH_2024, ("MS2", date(2022, 1, 1), date(2022, 12, 31))])

    assert set(result) == {"MS1", "MS2"}
    assert result["MS2"] == []


def test_a_blocked_interval_for_an_unknown_membership_is_an_error(cfg):
    with pytest.raises(ValueError, match="MS9"):
        accessible(cfg, [MARCH_2024], [("MS9", date(2024, 3, 10), date(2024, 3, 12))])


# --- the generated data ------------------------------------------------------------------------


@pytest.fixture(scope="module")
def generated(cfg):
    from fitflow_gen.pipeline import build_generated

    return build_generated(cfg)


@pytest.fixture(scope="module")
def generated_days(cfg, generated):
    return accessible_days(cfg, generated.raw_tables["membership"], generated.blocked_intervals)


def test_generated_accessible_days_respect_membership_period_closures_and_blocks(cfg, generated, generated_days):
    ms = {r["membership_id"]: r for r in generated.raw_tables["membership"].to_pylist()}
    blocks = {}
    for b in generated.blocked_intervals.to_pylist():
        blocks.setdefault(b["membership_id"], []).append((b["blocked_from"], b["blocked_until"]))

    assert set(generated_days) == set(ms)
    for membership_id, accessible_on in generated_days.items():
        row = ms[membership_id]
        last = min(row["end_date"] or cfg.period_end, cfg.period_end)
        for day in accessible_on.tolist():
            assert max(row["start_date"], cfg.period_start) <= day <= last, membership_id
            assert not is_closed(day, cfg), membership_id
            assert not any(f <= day <= u for f, u in blocks.get(membership_id, [])), membership_id
    assert sum(len(d) for d in generated_days.values()) > 1_000_000


def test_no_c04_member_has_an_accessible_day_before_the_club_opens(generated, generated_days):
    c04_members = {m["member_id"] for m in generated.raw_tables["member"].to_pylist() if m["home_club_id"] == "C04"}
    c04_memberships = [
        m["membership_id"] for m in generated.raw_tables["membership"].to_pylist() if m["member_id"] in c04_members
    ]

    assert c04_memberships
    assert min(generated_days[m].min() for m in c04_memberships if len(generated_days[m])) >= np.datetime64(
        "2024-09-01"
    )
