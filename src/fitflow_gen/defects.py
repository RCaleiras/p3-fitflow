"""Synthetic duplicate scans (Task 6 S8; business_rules.md §10, metric_definitions.md §8).

A duplicate is a second scan of an admitted original visit: same member, membership, club and
true check-out, with a check-in 1-120 seconds after the original. Rejected visits and duplicates
are never sources. The target is an expected 1% of all admitted originals (not exactly 1%).

    N_all      admitted original visits
    N_eligible originals whose check_in + 120 s is strictly earlier than the earliest of the
               plan-access window end (off-peak plan on a weekday that is not a holiday: the end of
               the configured off-peak window), the club's
               closing time that day, and the original's true check-out
    p          0.01 x N_all / N_eligible   (ValueError if N_eligible == 0 < N_all, or p > 1)

Eligibility is decided on the true check-out, before any missing-check-out defect, so a later
defect cannot change who is eligible. The input's `check_out_at` is that true check-out (S7's
admitted table); any other column, such as a later published check-out, is ignored, and a null
`check_out_at` is an error rather than a silent outcome.

A duplicate is a scan record of an already admitted physical visit, not another visit. It is
never passed through admission (S7) and never counts towards true occupancy (S1): occupancy is
computed from `originals`, and dropping the `is_duplicate` rows of `combined()` recovers exactly
that table. Nothing is clamped or moved: an ineligible original is simply never selected.

Missing published check-outs (S8b) are assigned afterwards, from sub-stream [seed, 7, 2]; see
`assign_missing_checkouts`.

RNG stream 7 (defects), independent of streams 1-6. Duplicates use the sub-stream
`np.random.default_rng([seed, 7, 1])`, created once. The eligible originals are put in
(check_in_at, member_id) order, whatever the input order, and then exactly two blocks are drawn:

1. `rng.random(N_eligible)`: original i is selected when its uniform is below p.
2. `rng.integers(1, 121, N_eligible)`: the offset in seconds of original i (1..120 inclusive),
   used only if it is selected.

Both blocks always have N_eligible values, so p, the other originals' selection outcomes and
ineligible visits never shift another original's draws. Missing check-outs will use another
sub-stream of stream 7 and so cannot disturb these draws either.

Provenance stays internal: `duplicates` carries `original_check_in_at` (with `member_id`, the
key of its source) and `offset_seconds`; `combined()` flags each row with `is_duplicate`.
Duplicates are scan artefacts: they are not re-admitted against capacity and are not part of the
true occupancy. Nothing here is published.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

import numpy as np
import pyarrow as pa

from fitflow_gen.config import GeneratorConfig
from fitflow_gen.dates import is_weekend_hours_day, opening_hours
from fitflow_gen.visits import REALISED_SCHEMA, off_peak_window_seconds

STREAM_DEFECTS = 7
SUBSTREAM_DUPLICATES = 1
DUPLICATE_SHARE = 0.01  # expected duplicates as a share of all admitted original visits (G1)
MAX_OFFSET_SECONDS = 120  # "second scan within 2 minutes" (business_rules.md §10)

DUPLICATE_SCHEMA = pa.schema(
    [
        *REALISED_SCHEMA,
        pa.field("original_check_in_at", pa.timestamp("s"), nullable=False),  # with member_id: the source
        pa.field("offset_seconds", pa.int64(), nullable=False),
    ]
)


@dataclass(frozen=True)
class DuplicateScans:
    originals: pa.Table  # the admitted input, REALISED_SCHEMA, sorted by (check_in_at, member_id)
    duplicates: pa.Table  # DUPLICATE_SCHEMA, sorted by (check_in_at, member_id)
    admitted_count: int  # N_all
    eligible_count: int  # N_eligible
    probability: float  # p

    def combined(self) -> pa.Table:
        """Originals and duplicates, sorted by (check_in_at, member_id), flagged `is_duplicate`."""
        flagged = [(self.originals.to_pylist(), False), (self.duplicates.to_pylist(), True)]
        rows = [
            {**{k: r[k] for k in REALISED_SCHEMA.names}, "is_duplicate": is_duplicate}
            for source, is_duplicate in flagged
            for r in source
        ]
        rows.sort(key=lambda r: (r["check_in_at"], r["member_id"], r["is_duplicate"]))
        schema = REALISED_SCHEMA.append(pa.field("is_duplicate", pa.bool_(), nullable=False))
        return pa.Table.from_pylist(rows, schema=schema)


def generate_duplicate_scans(
    cfg: GeneratorConfig, memberships: pa.Table, admitted: pa.Table
) -> DuplicateScans:
    """Duplicate scans of the eligible admitted visits. `memberships` needs membership_id, plan_id.

    `admitted` is the admitted output of S7 (REALISED_SCHEMA, true check-outs). A repeated
    (check_in_at, member_id), a visit at a club that is closed that day or an unknown club or
    membership raises ValueError.
    """
    rows = admitted.to_pylist()
    rows.sort(key=lambda r: (r["check_in_at"], r["member_id"]))
    _check_unique(rows)
    plan_of = {m["membership_id"]: m["plan_id"] for m in memberships.to_pylist()}
    off_peak = {p.plan_id for p in cfg.plans if p.off_peak_only}
    off_peak_end = off_peak_window_seconds(cfg)[1]
    clubs = {c.club_id: c for c in cfg.clubs}

    eligible = [r for r in rows if _is_eligible(cfg, r, clubs, plan_of, off_peak, off_peak_end)]
    originals = pa.Table.from_pylist(rows, schema=REALISED_SCHEMA)
    if not rows:
        return DuplicateScans(originals, pa.Table.from_pylist([], schema=DUPLICATE_SCHEMA), 0, 0, 0.0)
    if not eligible:
        raise ValueError(f"none of the {len(rows)} admitted visits is eligible for a duplicate scan")
    probability = DUPLICATE_SHARE * len(rows) / len(eligible)
    if probability > 1:
        raise ValueError(
            f"duplicate probability {probability:.4g} exceeds 1: {len(eligible)} eligible of {len(rows)} admitted"
        )

    rng = np.random.default_rng([cfg.seed, STREAM_DEFECTS, SUBSTREAM_DUPLICATES])
    selection = rng.random(len(eligible))
    offsets = rng.integers(1, MAX_OFFSET_SECONDS + 1, size=len(eligible))
    duplicates = [
        {
            **{k: row[k] for k in REALISED_SCHEMA.names},
            "check_in_at": row["check_in_at"] + timedelta(seconds=int(offset)),
            "original_check_in_at": row["check_in_at"],
            "offset_seconds": int(offset),
        }
        for row, u, offset in zip(eligible, selection, offsets)
        if u < probability
    ]
    duplicates.sort(key=lambda r: (r["check_in_at"], r["member_id"]))
    return DuplicateScans(
        originals=originals,
        duplicates=pa.Table.from_pylist(duplicates, schema=DUPLICATE_SCHEMA),
        admitted_count=len(rows),
        eligible_count=len(eligible),
        probability=probability,
    )


def _is_eligible(cfg, row, clubs, plan_of, off_peak, off_peak_end) -> bool:
    """check_in + 120 s strictly before the plan window end, closing time and true check-out."""
    if row["club_id"] not in clubs:
        raise ValueError(f"visit of {row['member_id']} is at unknown club {row['club_id']}")
    if row["membership_id"] not in plan_of:
        raise ValueError(f"visit of {row['member_id']} has unknown membership {row['membership_id']}")
    check_in, day = row["check_in_at"], row["check_in_at"].date()
    hours = opening_hours(clubs[row["club_id"]], day, cfg)
    if hours is None:
        raise ValueError(f"visit of {row['member_id']} is at {row['club_id']}, which is closed on {day}")
    if row["check_out_at"] is None:
        raise ValueError(f"visit of {row['member_id']} has no true check-out; S8 needs the true one")
    limit = min(row["check_out_at"], datetime.combine(day, hours[1]))
    if plan_of[row["membership_id"]] in off_peak and not is_weekend_hours_day(day, cfg):
        limit = min(limit, _at_second(day, off_peak_end))
    return check_in + timedelta(seconds=MAX_OFFSET_SECONDS) < limit


def _at_second(day: date, seconds: int) -> datetime:
    return datetime.combine(day, time()) + timedelta(seconds=seconds)


def _check_unique(rows: list[dict]) -> None:
    seen = set()
    for row in rows:
        key = (row["check_in_at"], row["member_id"])
        if key in seen:
            raise ValueError(f"duplicate visit key (check_in_at, member_id) = {key}")
        seen.add(key)


# --- missing published check-outs (S8b; decisions D1-D3) --------------------------------------------
#
# Population: every admitted original physical visit, including those whose true check-out was
# capped at closing (D1). Each is selected independently with probability 0.02 (D2): the count
# is Binomial, never forced. Stream 7, sub-stream 2: `np.random.default_rng([seed, 7, 2])`,
# created once; the originals are put in (check_in_at, member_id) order and exactly one block
# `rng.random(N)` is drawn, original i losing its published check-out when u_i < 0.02. There are
# no other draws, none for duplicates and no redraws, so S6 (stream 6) and S8 ([seed, 7, 1])
# are untouched. A duplicate inherits its source's published check-out, NULL included (Q11).
# The true check-out is kept, non-null, in `true_check_out_at`; a null or inverted true check-out
# is a ValueError. A missing *published* check-out is a valid outcome, never an input error.

SUBSTREAM_MISSING_CHECKOUTS = 2
MISSING_CHECKOUT_SHARE = 0.02  # expected share of admitted originals without a published check-out
MISSING_CHECKOUT_BOUND_SDS = 4  # acceptance: |M - N p| <= 4 sqrt(N p (1 - p)) (D3)

# Internal only. S9 publishes the first five columns (check_out_at nullable) and drops the rest.
SCAN_RECORD_SCHEMA = pa.schema(
    [
        *(f.with_nullable(True) if f.name == "check_out_at" else f for f in REALISED_SCHEMA),
        pa.field("true_check_out_at", pa.timestamp("s"), nullable=False),
        pa.field("is_duplicate", pa.bool_(), nullable=False),
        pa.field("original_check_in_at", pa.timestamp("s"), nullable=False),  # equals check_in_at for an original
        pa.field("offset_seconds", pa.int64(), nullable=False),  # 0 for an original
    ]
)


@dataclass(frozen=True)
class ScanRecords:
    records: pa.Table  # SCAN_RECORD_SCHEMA, sorted by (check_in_at, member_id, is_duplicate)
    original_count: int  # N
    missing_count: int  # M: originals without a published check-out


def assign_missing_checkouts(
    cfg: GeneratorConfig, scans: DuplicateScans, share: float = MISSING_CHECKOUT_SHARE
) -> ScanRecords:
    """Scan records with published check-outs: NULL for the selected originals and their duplicates.

    `share` is the approved 0.02; tests may pass another value in [0, 1] to force outcomes.
    """
    if not 0 <= share <= 1:
        raise ValueError(f"missing check-out share {share} is outside [0, 1]")
    originals = _rows(scans.originals, REALISED_SCHEMA.names, "originals")
    duplicates = _rows(scans.duplicates, DUPLICATE_SCHEMA.names, "duplicates")
    originals.sort(key=lambda r: (r["check_in_at"], r["member_id"]))
    _check_unique(originals)
    for row in originals:
        _check_true_check_out(row)

    rng = np.random.default_rng([cfg.seed, STREAM_DEFECTS, SUBSTREAM_MISSING_CHECKOUTS])
    missing = rng.random(len(originals)) < share
    published = {}
    records = []
    for row, is_missing in zip(originals, missing):
        check_out = None if is_missing else row["check_out_at"]
        published[(row["check_in_at"], row["member_id"])] = check_out
        records.append(_record(row, check_out, row["check_in_at"], 0, False))
    for row in duplicates:
        source = (row["original_check_in_at"], row["member_id"])
        if source not in published:
            raise ValueError(f"duplicate scan of {row['member_id']} at {row['check_in_at']} has no source original")
        records.append(_record(row, published[source], row["original_check_in_at"], row["offset_seconds"], True))
    records.sort(key=lambda r: (r["check_in_at"], r["member_id"], r["is_duplicate"]))
    return ScanRecords(
        records=pa.Table.from_pylist(records, schema=SCAN_RECORD_SCHEMA),
        original_count=len(originals),
        missing_count=int(missing.sum()),
    )


def missing_checkout_within_bound(n: int, m: int, p: float = MISSING_CHECKOUT_SHARE) -> bool:
    """D3: |M - N p| <= 4 sqrt(N p (1 - p)), unrounded. N = 0 passes only with M = 0."""
    if n < 0 or not 0 <= m <= n:
        raise ValueError(f"invalid counts: {m} missing of {n} originals")
    return abs(m - n * p) <= MISSING_CHECKOUT_BOUND_SDS * math.sqrt(n * p * (1 - p))


def _rows(table: pa.Table, required: list[str], name: str) -> list[dict]:
    absent = [c for c in required if c not in table.column_names]
    if absent:
        raise ValueError(f"{name} lack columns {absent}")
    return table.select(required).to_pylist()


def _check_true_check_out(row: dict) -> None:
    if row["check_out_at"] is None:
        raise ValueError(f"visit of {row['member_id']} at {row['check_in_at']} has no true check-out")
    if row["check_out_at"] < row["check_in_at"]:
        raise ValueError(f"visit of {row['member_id']}: true check-out is before check-in")


def _record(row: dict, check_out, source_check_in, offset: int, is_duplicate: bool) -> dict:
    return {
        **{k: row[k] for k in REALISED_SCHEMA.names},
        "check_out_at": check_out,
        "true_check_out_at": row["check_out_at"],
        "is_duplicate": is_duplicate,
        "original_check_in_at": source_check_in,
        "offset_seconds": offset,
    }
