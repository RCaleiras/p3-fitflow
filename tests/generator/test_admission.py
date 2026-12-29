"""Deterministic visit admission (Task 6 S7, approved algorithm M1).

Per club, visits are taken in (check_in_at, member_id) order. A visit is admitted only if, in
every hour slot it overlaps, the already admitted overlap seconds plus its own stay strictly
below capacity x 3600. Otherwise it is rejected whole: no move, no shortening, no retry, no
other club. No random draws.
"""

import dataclasses
import random
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pyarrow as pa
import pytest
from test_visit_days import no_blocks, population

from fitflow_gen.admission import REJECTED_SCHEMA, admit_visits
from fitflow_gen.config import load_config
from fitflow_gen.occupancy import below_capacity, true_hourly_occupancy
from fitflow_gen.visits import REALISED_SCHEMA, realise_visits

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "generator.yaml"


@pytest.fixture(scope="module")
def cfg():
    return load_config(CONFIG_PATH)


def with_capacity(cfg, **capacities):
    clubs = tuple(
        dataclasses.replace(c, max_safe_occupancy=capacities.get(c.club_id, c.max_safe_occupancy)) for c in cfg.clubs
    )
    return dataclasses.replace(cfg, clubs=clubs)


def at(hh, mm=0, ss=0, day=14):
    return datetime(2025, 5, day, hh, mm, ss)


def v(member, club, check_in, check_out):
    return {
        "membership_id": f"MS{member:07d}",
        "member_id": f"M{member:06d}",
        "club_id": club,
        "check_in_at": check_in,
        "check_out_at": check_out,
    }


def table(rows):
    return pa.Table.from_pylist(rows)  # untyped on purpose: admission validates the values itself


def members_of(t):
    return [r["member_id"] for r in t.to_pylist()]


# --- the capacity boundary -----------------------------------------------------------------------


def test_visits_that_do_not_compete_are_all_admitted_in_the_approved_order(cfg):
    rows = [v(2, "C01", at(10), at(11)), v(1, "C01", at(9), at(10)), v(3, "C02", at(9), at(10))]

    result = admit_visits(cfg, table(rows))

    assert members_of(result.admitted) == ["M000001", "M000003", "M000002"]  # (check_in_at, member_id)
    assert result.rejected.num_rows == 0


def test_a_visit_that_would_make_occupancy_equal_capacity_is_rejected(cfg):
    small = with_capacity(cfg, C01=3)  # 3 x 3600 = 10,800 seconds per slot
    rows = [v(i, "C01", at(18), at(19)) for i in (1, 2, 3)]

    result = admit_visits(small, table(rows))

    assert members_of(result.admitted) == ["M000001", "M000002"]  # 7,200 s: two people on average
    assert members_of(result.rejected) == ["M000003"]  # 10,800 s would be exactly capacity


def test_a_visit_one_second_below_capacity_is_admitted_and_one_second_more_is_not(cfg):
    small = with_capacity(cfg, C01=3)
    two_full = [v(1, "C01", at(18), at(19)), v(2, "C01", at(18), at(19))]
    just_below = v(3, "C01", at(18, 0, 1), at(19))  # 3,599 s: total 10,799 < 10,800
    exactly = v(4, "C01", at(18), at(19))  # would be 3,600 s: total 10,800

    below = admit_visits(small, table(two_full + [just_below]))
    equal = admit_visits(small, table(two_full + [exactly]))

    assert members_of(below.admitted) == ["M000001", "M000002", "M000003"]
    assert members_of(equal.admitted) == ["M000001", "M000002"]
    assert members_of(equal.rejected) == ["M000004"]


def test_adjacent_visits_that_do_not_overlap_never_compete(cfg):
    small = with_capacity(cfg, C01=2)  # one full hour fits, a second in the same slot does not
    rows = [v(1, "C01", at(18), at(19)), v(2, "C01", at(19), at(20)), v(3, "C01", at(20), at(21))]

    result = admit_visits(small, table(rows))

    assert result.rejected.num_rows == 0


def test_a_visit_spanning_hours_is_rejected_whole_when_any_slot_is_full(cfg):
    small = with_capacity(cfg, C01=3)  # 10,800 seconds per slot
    rows = [
        v(1, "C01", at(18), at(20)),  # 18:00 slot 3,600; 19:00 slot 3,600
        v(2, "C01", at(18, 10), at(20)),  # 18:00 slot 6,600; 19:00 slot 7,200
        v(3, "C01", at(18, 20), at(20, 30)),  # 18:00 slot 9,000 is fine; 19:00 would be 10,800 = capacity
    ]

    result = admit_visits(small, table(rows))

    assert members_of(result.admitted) == ["M000001", "M000002"]
    assert members_of(result.rejected) == ["M000003"]
    rejected = result.rejected.to_pylist()[0]
    assert rejected["check_in_at"] == at(18, 20)  # not shortened, moved or retried
    assert rejected["check_out_at"] == at(20, 30)
    assert rejected["blocking_slot"] == at(19)
    assert (rejected["slot_load_seconds"], rejected["overlap_seconds"]) == (7200, 3600)


def test_a_rejected_visit_adds_no_load_for_later_visits(cfg):
    small = with_capacity(cfg, C01=2)
    rows = [
        v(1, "C01", at(18), at(19)),  # 3,600 in the 18:00 slot
        v(2, "C01", at(18, 30), at(20)),  # 18:00 slot: 3,600 + 1,800 = 5,400 fine; 19:00 slot 3,600 fine
        v(3, "C01", at(18, 45), at(19, 30)),  # 18:00: 5,400 + 900 = 6,300; 19:00: 3,600 + 1,800 = 5,400
        v(4, "C01", at(18, 50), at(19, 5)),  # 18:00: 6,300 + 600 = 6,900; 19:00: 5,400 + 300 = 5,700
        v(5, "C01", at(18, 55), at(19, 30)),  # 18:00: 6,900 + 300 = 7,200 -> rejected whole
        v(6, "C01", at(19, 40), at(20)),  # 19:00: 5,700 + 1,200 = 6,900 admitted; had v5 left load
        #                                   its 1,800 s would make this 8,700 and reject v6
    ]

    result = admit_visits(small, table(rows))

    assert members_of(result.rejected) == ["M000005"]
    assert "M000006" in members_of(result.admitted)


def test_the_approved_order_makes_the_lower_member_id_win_a_same_second_tie(cfg):
    small = with_capacity(cfg, C01=2)
    rows = [v(9, "C01", at(18), at(19)), v(4, "C01", at(18), at(19))]

    result = admit_visits(small, table(rows))

    assert members_of(result.admitted) == ["M000004"]
    assert members_of(result.rejected) == ["M000009"]


def test_the_earlier_check_in_is_served_first_whatever_the_member_id(cfg):
    small = with_capacity(cfg, C01=2)
    # Both fill the whole 18:00 slot (3,600 s each); the one that checks in 30 s earlier wins.
    rows = [v(1, "C01", at(17, 59, 30), at(19)), v(9, "C01", at(17, 59), at(19))]

    result = admit_visits(small, table(rows))

    assert members_of(result.admitted) == ["M000009"]
    assert members_of(result.rejected) == ["M000001"]


def test_clubs_are_evaluated_independently_with_their_own_capacity(cfg):
    small = with_capacity(cfg, C01=3, C02=2)
    rows = [v(i, club, at(18), at(19)) for club in ("C01", "C02") for i in range(1, 4)]
    rows = [{**r, "member_id": f"M{n:06d}", "membership_id": f"MS{n:07d}"} for n, r in enumerate(rows, start=1)]

    result = admit_visits(small, table(rows))
    admitted = result.admitted.to_pylist()

    assert sum(r["club_id"] == "C01" for r in admitted) == 2  # 7,200 < 10,800; a third would equal it
    assert sum(r["club_id"] == "C02" for r in admitted) == 1  # 3,600 < 7,200; a second would equal it


# --- determinism and traceability ---------------------------------------------------------------


def _crowd(n=600, seed=11):
    rng = random.Random(seed)  # the test's own randomness, not the generator's
    rows = []
    for i in range(1, n + 1):
        start = at(6) + timedelta(seconds=rng.randrange(0, 5 * 3600))
        rows.append(v(i, rng.choice(["C01", "C02"]), start, start + timedelta(seconds=rng.randrange(600, 7200))))
    return rows


def test_identical_inputs_and_shuffled_rows_give_identical_admitted_and_rejected_tables(cfg):
    small = with_capacity(cfg, C01=6, C02=4)
    rows = _crowd()
    shuffled = rows[:]
    random.Random(3).shuffle(shuffled)

    first = admit_visits(small, table(rows))

    assert first.admitted.equals(admit_visits(small, table(rows)).admitted)
    assert first.rejected.equals(admit_visits(small, table(rows)).rejected)
    assert first.admitted.equals(admit_visits(small, table(shuffled)).admitted)
    assert first.rejected.equals(admit_visits(small, table(shuffled)).rejected)
    assert first.rejected.num_rows > 50 and first.admitted.num_rows > 50


def test_admitted_and_rejected_partition_the_input_without_touching_any_time_or_club(cfg):
    small = with_capacity(cfg, C01=6, C02=4)
    rows = _crowd()

    result = admit_visits(small, table(rows))
    admitted = [{k: r[k] for k in rows[0]} for r in result.admitted.to_pylist()]
    rejected = [{k: r[k] for k in rows[0]} for r in result.rejected.to_pylist()]

    key = lambda r: r["member_id"]  # noqa: E731
    assert sorted(admitted + rejected, key=key) == sorted(rows, key=key)
    assert not {r["member_id"] for r in admitted} & {r["member_id"] for r in rejected}


def test_every_admitted_dataset_passes_the_true_occupancy_ceiling(cfg):
    small = with_capacity(cfg, C01=6, C02=4)
    capacity = {c.club_id: c.max_safe_occupancy for c in small.clubs}

    result = admit_visits(small, table(_crowd()))
    load = true_hourly_occupancy(result.admitted.to_pylist())

    assert load
    assert all(below_capacity(seconds, capacity[club]) for (club, _), seconds in load.items())


def test_every_rejection_is_justified_against_the_final_admitted_load(cfg):
    small = with_capacity(cfg, C01=6, C02=4)
    capacity = {c.club_id: c.max_safe_occupancy for c in small.clubs}

    result = admit_visits(small, table(_crowd()))
    final = true_hourly_occupancy(result.admitted.to_pylist())
    rows = result.rejected.to_pylist()

    assert rows
    for r in rows:
        slot = r["blocking_slot"]
        # Load only grows, so the slot that blocked the visit is still at least as full at the end.
        assert r["slot_load_seconds"] + r["overlap_seconds"] >= capacity[r["club_id"]] * 3600
        assert final.get((r["club_id"], slot), 0) >= r["slot_load_seconds"]
        assert final.get((r["club_id"], slot), 0) + r["overlap_seconds"] >= capacity[r["club_id"]] * 3600


def test_the_blocking_slot_is_the_earliest_slot_that_fails(cfg):
    small = with_capacity(cfg, C01=2)
    rows = [v(1, "C01", at(18), at(19)), v(2, "C01", at(19), at(20)), v(3, "C01", at(18), at(20))]

    result = admit_visits(small, table(rows))
    rejected = result.rejected.to_pylist()

    assert [r["member_id"] for r in rejected] == ["M000003"]
    assert rejected[0]["blocking_slot"] == at(18)
    assert rejected[0]["slot_load_seconds"] == 3600
    assert rejected[0]["overlap_seconds"] == 3600


def test_output_schemas_are_the_realised_schema_and_the_traceable_rejection_schema(cfg):
    result = admit_visits(cfg, table([v(1, "C01", at(9), at(10))]))

    assert result.admitted.schema == REALISED_SCHEMA
    assert result.rejected.schema == REJECTED_SCHEMA
    assert REJECTED_SCHEMA.names[: len(REALISED_SCHEMA)] == REALISED_SCHEMA.names
    assert admit_visits(cfg, table([])).admitted.schema == REALISED_SCHEMA


# --- validation: no silent drops -------------------------------------------------------------------


@pytest.mark.parametrize(
    "rows, message",
    [
        ([v(1, "C01", at(9), None)], "check-out"),
        ([v(1, "C01", at(10), at(9))], "before"),
        ([v(1, "C09", at(9), at(10))], "C09"),
        ([v(1, "C01", at(9), at(10)), v(1, "C01", at(9), at(11))], "duplicate"),
    ],
)
def test_invalid_visits_fail_loudly_instead_of_being_dropped(cfg, rows, message):
    with pytest.raises(ValueError, match=message):
        admit_visits(cfg, table(rows))


# --- no random draws -----------------------------------------------------------------------------


def test_admission_draws_nothing_from_any_generator(cfg, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("admission must not create or use a random generator")

    state = np.random.get_state()
    py_state = random.getstate()
    monkeypatch.setattr(np.random, "default_rng", forbidden)
    monkeypatch.setattr(np.random, "random", forbidden)
    monkeypatch.setattr(random, "random", forbidden)

    result = admit_visits(with_capacity(cfg, C01=6, C02=4), table(_crowd()))

    assert result.rejected.num_rows > 0
    monkeypatch.undo()
    assert random.getstate() == py_state
    assert all(np.array_equal(a, b) for a, b in zip(np.random.get_state()[1:2], state[1:2]))


# --- on real S6 output ----------------------------------------------------------------------------


def test_admission_of_realised_visits_keeps_the_ceiling_and_leaves_the_s6_output_unchanged(cfg):
    tables = population([{"person": p, "baseline": 6.0, "start": date(2024, 3, 1), "end": date(2024, 5, 31)} for p in range(300)])
    realised = realise_visits(cfg, tables, no_blocks())
    snapshot = realised.to_pylist()
    small = with_capacity(cfg, C01=12)

    result = admit_visits(small, realised)
    load = true_hourly_occupancy(result.admitted.to_pylist())

    assert realised.to_pylist() == snapshot  # the input table is untouched
    assert result.rejected.num_rows > 0 and result.admitted.num_rows > 0
    assert result.admitted.num_rows + result.rejected.num_rows == realised.num_rows
    assert all(below_capacity(seconds, 12) for seconds in load.values())
    assert max(load.values()) > 0.8 * 12 * 3600  # the crowd really pushed against the ceiling
    assert realise_visits(cfg, tables, no_blocks()).equals(realised)  # S6 itself is unaffected


def test_a_club_with_ample_capacity_rejects_nothing_from_real_visits(cfg):
    tables = population([{"person": p, "baseline": 3.0, "start": date(2024, 3, 1), "end": date(2024, 5, 31)} for p in range(60)])
    realised = realise_visits(cfg, tables, no_blocks())

    result = admit_visits(cfg, realised)

    assert result.rejected.num_rows == 0
    assert result.admitted.num_rows == realised.num_rows
