"""Missing published check-outs (Task 6 S8b, business_rules.md §10, decisions D1-D3).

Every admitted original is selected with probability 0.02 by one fixed block drawn from
`default_rng([seed, 7, 2])` over the originals in (check_in_at, member_id) order. A duplicate
inherits its source's published check-out, NULL included. The true check-out is kept apart.
"""

import dataclasses
import math
import random
from datetime import timedelta
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pytest
from test_defects import admitted_table, at, close_of, eligible_rows, key, memberships, visit, WEDNESDAY

from fitflow_gen import visits
from fitflow_gen.config import load_config
from fitflow_gen.defects import (
    DUPLICATE_SCHEMA,
    MISSING_CHECKOUT_SHARE,
    STREAM_DEFECTS,
    SUBSTREAM_MISSING_CHECKOUTS,
    DuplicateScans,
    assign_missing_checkouts,
    generate_duplicate_scans,
    missing_checkout_within_bound,
)
from fitflow_gen.occupancy import true_hourly_occupancy
from fitflow_gen.visits import REALISED_SCHEMA

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "generator.yaml"
INTERNAL = ["true_check_out_at", "is_duplicate", "original_check_in_at", "offset_seconds"]


@pytest.fixture(scope="module")
def cfg():
    return load_config(CONFIG_PATH)


def scans_of(cfg, rows):
    return generate_duplicate_scans(cfg, memberships(rows), admitted_table(rows))


def originals_only(rows):
    """A DuplicateScans with no duplicates, built directly (fast for large samples)."""
    originals = admitted_table(sorted(rows, key=key))
    empty = pa.Table.from_pylist([], schema=DUPLICATE_SCHEMA)
    return DuplicateScans(originals, empty, len(rows), len(rows), 0.01)


@pytest.fixture(scope="module")
def sample(cfg):
    rows = eligible_rows(6000)
    scans = scans_of(cfg, rows)
    return rows, scans, assign_missing_checkouts(cfg, scans)


def originals_of(result):
    t = result.records
    return t.filter(pc.invert(t.column("is_duplicate")))


# --- selection ----------------------------------------------------------------------------------


def test_selection_follows_the_documented_stream_7_substream_2_block(cfg, sample):
    rows, _, result = sample
    ordered = sorted(rows, key=key)

    u = np.random.default_rng([cfg.seed, STREAM_DEFECTS, SUBSTREAM_MISSING_CHECKOUTS]).random(len(ordered))
    expected = {r["member_id"] for r, ui in zip(ordered, u) if ui < MISSING_CHECKOUT_SHARE}

    missing = {r["member_id"] for r in originals_of(result).to_pylist() if r["check_out_at"] is None}
    assert len(expected) > 50
    assert missing == expected
    assert (result.original_count, result.missing_count) == (6000, len(expected))


def test_the_share_and_substream_are_the_approved_ones():
    assert MISSING_CHECKOUT_SHARE == 0.02
    assert (STREAM_DEFECTS, SUBSTREAM_MISSING_CHECKOUTS) == (7, 2)


def test_identical_input_and_seed_reproduce_and_another_seed_differs(cfg, sample):
    rows, scans, result = sample

    assert assign_missing_checkouts(cfg, scans).records.equals(result.records)
    other = dataclasses.replace(cfg, seed=cfg.seed + 1)
    assert not assign_missing_checkouts(other, scans).records.equals(result.records)


def test_shuffled_input_rows_give_the_same_records(cfg, sample):
    _, scans, result = sample
    order_o = list(range(scans.originals.num_rows))
    order_d = list(range(scans.duplicates.num_rows))
    random.Random(3).shuffle(order_o)
    random.Random(4).shuffle(order_d)
    shuffled = dataclasses.replace(scans, originals=scans.originals.take(order_o), duplicates=scans.duplicates.take(order_d))

    assert assign_missing_checkouts(cfg, shuffled).records.equals(result.records)


def test_duplicates_do_not_influence_which_originals_are_selected(cfg, sample):
    rows, scans, result = sample
    without = dataclasses.replace(scans, duplicates=scans.duplicates.slice(0, 0))

    def missing(r):
        return [x["member_id"] for x in originals_of(r).to_pylist() if x["check_out_at"] is None]

    assert scans.duplicates.num_rows > 0
    assert missing(assign_missing_checkouts(cfg, without)) == missing(result)


def test_visits_capped_at_closing_are_in_the_population(cfg):
    close = close_of(cfg, "C01", WEDNESDAY)
    capped = visit(1, close - timedelta(hours=1), close)
    rows = [capped] + eligible_rows(99, first=100)

    result = assign_missing_checkouts(cfg, scans_of(cfg, rows), share=1.0)

    record = next(r for r in originals_of(result).to_pylist() if r["member_id"] == "M000001")
    assert record["check_out_at"] is None
    assert record["true_check_out_at"] == close
    assert result.missing_count == 100


def test_a_share_of_zero_selects_nothing(cfg, sample):
    _, scans, _ = sample

    result = assign_missing_checkouts(cfg, scans, share=0.0)

    assert result.missing_count == 0
    assert result.records.column("check_out_at").null_count == 0


# --- true versus published check-out --------------------------------------------------------------


def test_duplicates_inherit_their_source_published_check_out_including_null(cfg, sample):
    _, scans, result = sample
    published = {(r["check_in_at"], r["member_id"]): r["check_out_at"] for r in originals_of(result).to_pylist()}
    dups = [r for r in result.records.to_pylist() if r["is_duplicate"]]

    assert len(dups) == scans.duplicates.num_rows > 0
    for d in dups:
        assert d["check_out_at"] == published[(d["original_check_in_at"], d["member_id"])]


def test_null_published_check_outs_belong_only_to_selected_originals_and_their_duplicates(cfg):
    rows = eligible_rows(3000)
    scans = scans_of(cfg, rows)

    result = assign_missing_checkouts(cfg, scans, share=0.5)

    records = result.records.to_pylist()
    missing_sources = {(r["check_in_at"], r["member_id"]) for r in records if not r["is_duplicate"] and r["check_out_at"] is None}
    some_dup_null = False
    for r in records:
        source = (r["original_check_in_at"], r["member_id"])
        assert (r["check_out_at"] is None) == (source in missing_sources)
        some_dup_null |= r["is_duplicate"] and r["check_out_at"] is None
    assert some_dup_null


def test_true_check_outs_are_non_null_and_equal_to_the_admitted_ones(cfg, sample):
    _, scans, result = sample
    t = result.records

    assert t.column("true_check_out_at").null_count == 0
    assert t.schema.field("true_check_out_at").nullable is False
    originals = originals_of(result)
    assert originals.column("true_check_out_at").equals(scans.originals.column("check_out_at"))


def test_dropping_duplicates_and_internal_fields_recovers_the_admitted_originals_exactly(cfg, sample):
    _, scans, result = sample
    physical = originals_of(result).drop_columns(["check_out_at", "is_duplicate", "original_check_in_at", "offset_seconds"])

    recovered = physical.rename_columns(
        ["check_out_at" if n == "true_check_out_at" else n for n in physical.column_names]
    ).cast(REALISED_SCHEMA)

    assert recovered.equals(scans.originals)


def test_duplicate_provenance_is_carried_from_s8(cfg, sample):
    _, scans, result = sample
    dups = sorted(
        ((r["check_in_at"], r["member_id"], r["original_check_in_at"], r["offset_seconds"], r["true_check_out_at"])
         for r in result.records.to_pylist() if r["is_duplicate"])
    )
    s8 = sorted(
        (r["check_in_at"], r["member_id"], r["original_check_in_at"], r["offset_seconds"], r["check_out_at"])
        for r in scans.duplicates.to_pylist()
    )

    assert dups == s8
    assert all(r["offset_seconds"] == 0 and r["original_check_in_at"] == r["check_in_at"]
               for r in originals_of(result).to_pylist())


def test_true_occupancy_is_unchanged_by_missing_check_outs_and_duplicates(cfg, sample):
    _, scans, result = sample
    physical = [
        {"club_id": r["club_id"], "check_in_at": r["check_in_at"], "check_out_at": r["true_check_out_at"]}
        for r in originals_of(result).to_pylist()
    ]

    assert true_hourly_occupancy(physical) == true_hourly_occupancy(scans.originals.to_pylist())


def test_records_are_sorted_and_carry_the_internal_schema(cfg, sample):
    _, _, result = sample
    rows = result.records.to_pylist()

    assert rows == sorted(rows, key=lambda r: (r["check_in_at"], r["member_id"], r["is_duplicate"]))
    assert result.records.column_names == [*REALISED_SCHEMA.names, *INTERNAL]
    assert result.records.schema.field("check_out_at").nullable is True


# --- empty and malformed input ----------------------------------------------------------------------


def test_empty_input_gives_an_empty_result(cfg):
    result = assign_missing_checkouts(cfg, originals_only([]))

    assert result.records.num_rows == 0
    assert (result.original_count, result.missing_count) == (0, 0)


def test_a_null_true_check_out_is_an_error(cfg):
    rows = eligible_rows(3)
    bad = pa.Table.from_pylist([{**rows[0], "check_out_at": None}, *rows[1:]])
    scans = DuplicateScans(bad, pa.Table.from_pylist([], schema=DUPLICATE_SCHEMA), 3, 3, 0.01)

    with pytest.raises(ValueError, match="true check-out"):
        assign_missing_checkouts(cfg, scans)


def test_an_inverted_true_check_out_is_an_error(cfg):
    rows = [visit(1, at(11), at(10))] + eligible_rows(3, first=10)

    with pytest.raises(ValueError, match="before"):
        assign_missing_checkouts(cfg, originals_only(rows))


def test_a_missing_column_is_an_error(cfg):
    scans = originals_only(eligible_rows(3))
    broken = dataclasses.replace(scans, originals=scans.originals.drop_columns(["club_id"]))

    with pytest.raises(ValueError, match="club_id"):
        assign_missing_checkouts(cfg, broken)


def test_a_repeated_original_key_is_an_error(cfg):
    rows = eligible_rows(3)
    scans = originals_only(rows)
    doubled = dataclasses.replace(scans, originals=pa.concat_tables([scans.originals, scans.originals.slice(0, 1)]))

    with pytest.raises(ValueError, match="duplicate visit key"):
        assign_missing_checkouts(cfg, doubled)


def test_a_duplicate_without_its_source_original_is_an_error(cfg, sample):
    _, scans, _ = sample
    first = scans.duplicates.slice(0, 1).to_pylist()[0]
    orphan = dataclasses.replace(
        scans,
        originals=scans.originals.filter(
            pc.invert(
                pc.and_(
                    pc.equal(scans.originals.column("member_id"), first["member_id"]),
                    pc.equal(scans.originals.column("check_in_at"), pa.scalar(first["original_check_in_at"], pa.timestamp("s"))),
                )
            )
        ),
    )

    with pytest.raises(ValueError, match="source"):
        assign_missing_checkouts(cfg, orphan)


# --- the acceptance bound (D3) -------------------------------------------------------------------------


def test_bound_at_round_numbers_includes_both_edges_and_excludes_the_next_count():
    # N = 10,000: N p = 200, sd = sqrt(196) = 14, bound = 56.
    assert missing_checkout_within_bound(10_000, 256)
    assert not missing_checkout_within_bound(10_000, 257)
    assert missing_checkout_within_bound(10_000, 144)
    assert not missing_checkout_within_bound(10_000, 143)


def test_bound_is_evaluated_without_rounding():
    # N = 1,234: N p = 24.68, 4 sd = 19.6719; the edges are 5.0081 and 44.3519.
    assert 4 * math.sqrt(1234 * 0.02 * 0.98) == pytest.approx(19.6719, abs=1e-4)
    assert not missing_checkout_within_bound(1234, 5)  # would pass if N p or the bound were rounded
    assert missing_checkout_within_bound(1234, 6)
    assert missing_checkout_within_bound(1234, 44)
    assert not missing_checkout_within_bound(1234, 45)


def test_bound_for_an_empty_population_passes_with_no_missing_check_out():
    assert missing_checkout_within_bound(0, 0)  # M = 1 with N = 0 is an invalid count, below


@pytest.mark.parametrize("n, m", [(0, 1), (10, 11), (10, -1), (-1, 0)])
def test_invalid_counts_are_errors(n, m):
    with pytest.raises(ValueError):
        missing_checkout_within_bound(n, m)


def test_realised_share_on_a_large_sample_is_within_the_approved_bound(cfg):
    rows = [
        visit(i, at(6) + timedelta(seconds=i), at(7) + timedelta(seconds=i)) for i in range(50_000)
    ]

    result = assign_missing_checkouts(cfg, originals_only(rows))

    assert result.original_count == 50_000
    assert missing_checkout_within_bound(result.original_count, result.missing_count)
    assert result.missing_count == result.records.column("check_out_at").null_count


# --- isolation ----------------------------------------------------------------------------------------


def test_s8b_uses_neither_stream_6_nor_the_global_random_state(cfg, monkeypatch, sample):
    _, scans, result = sample
    before = np.random.get_state()[1].copy()

    def boom(*args, **kwargs):
        raise AssertionError("stream 6 must not be used by S8b")

    monkeypatch.setattr(visits, "_person_rng", boom)

    assert assign_missing_checkouts(cfg, scans).records.equals(result.records)
    assert (np.random.get_state()[1] == before).all()


def test_s8_output_is_unchanged_by_running_s8b(cfg, sample):
    rows, scans, _ = sample

    again = scans_of(cfg, rows)

    assert again.duplicates.equals(scans.duplicates)
    assert again.originals.equals(scans.originals)


def test_the_reference_occupancy_is_not_wired_into_publication():
    # S9 wires S8b into the pipeline; the dbt-style reference stays a separate validation.
    import fitflow_gen.pipeline as pipeline
    import fitflow_gen.writer as writer

    for module in (pipeline, writer):
        source = Path(module.__file__).read_text(encoding="utf-8")
        assert "reference_occupancy" not in source
    assert "missing_checkout" not in Path(writer.__file__).read_text(encoding="utf-8")
