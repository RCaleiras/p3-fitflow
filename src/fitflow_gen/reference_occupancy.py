"""dbt-style reference occupancy (Task 6 S8; G1 decision 1, D4; metric_definitions.md §8-§9).

A validation calculation of what the dbt models will compute from the published scan records.
It is separate from true physical occupancy (`occupancy.true_hourly_occupancy` on the admitted
originals and their true check-outs) and never feeds back into it, into admission or into the
generated visits. It reads only the published columns, so internal fields such as the true
check-out cannot leak in.

1. Deduplicate per (member_id, club_id): scans in (check_in_at, membership_id) order; a scan
   whose check-in is <= 120 s after the immediately preceding raw scan is dropped (SQL LAG over
   raw scans, not over kept ones); the first scan of a run is kept.
2. Per club, the median duration of its complete deduplicated visits (published check-out
   present) over the whole data period, as PERCENTILE_CONT(0.5), floored to whole seconds. A
   club with scans but no complete visit is a ValueError: there is no fallback median.
3. A missing published check-out is imputed as check-in + that club's median, capped at the
   club's closing time that day, and flagged `is_imputed`. A complete visit keeps its own.
4. Occupancy: hourly overlap in whole seconds with `overlap_seconds_by_hour` ([h:00, h+1:00)).

`capacity_breaches` lists the slots that fail the strict `below_capacity` rule. A breach is a
finding to report and investigate (G1: it blocks acceptance); it never changes admission or
the generator.
"""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

import pyarrow as pa

from fitflow_gen.config import GeneratorConfig
from fitflow_gen.dates import opening_hours
from fitflow_gen.occupancy import below_capacity, overlap_seconds_by_hour

DEDUPE_WINDOW_SECONDS = 120  # "within 2 minutes of the previous check-in" (metric_definitions.md §8)
PUBLISHED_SCAN_COLUMNS = ["membership_id", "member_id", "club_id", "check_in_at", "check_out_at"]

REFERENCE_VISIT_SCHEMA = pa.schema(
    [
        pa.field("membership_id", pa.string(), nullable=False),
        pa.field("member_id", pa.string(), nullable=False),
        pa.field("club_id", pa.string(), nullable=False),
        pa.field("check_in_at", pa.timestamp("s"), nullable=False),
        pa.field("check_out_at", pa.timestamp("s"), nullable=True),  # as published
        pa.field("reference_check_out_at", pa.timestamp("s"), nullable=False),
        pa.field("is_imputed", pa.bool_(), nullable=False),
    ]
)


@dataclass(frozen=True)
class ReferenceOccupancy:
    visits: pa.Table  # REFERENCE_VISIT_SCHEMA, deduplicated, sorted by (check_in_at, member_id)
    club_median_seconds: dict[str, int]
    occupancy: dict[tuple[str, datetime], int]  # (club_id, hour slot) -> overlap seconds


def reference_occupancy(cfg: GeneratorConfig, scans: pa.Table) -> ReferenceOccupancy:
    """The dbt-style reference from published scan records (extra columns are ignored)."""
    clubs = {c.club_id: c for c in cfg.clubs}
    for row in _published_rows(scans):
        _check_scan(cfg, row, clubs)
    kept = deduplicate_scans(scans)
    rows = kept.to_pylist()
    medians = club_median_seconds(kept)

    visits, occupancy = [], defaultdict(int)
    for row in rows:
        reference = row["check_out_at"]
        if reference is None:
            day = row["check_in_at"].date()
            close = datetime.combine(day, opening_hours(clubs[row["club_id"]], day, cfg)[1])
            reference = min(row["check_in_at"] + timedelta(seconds=medians[row["club_id"]]), close)
        visits.append({**row, "reference_check_out_at": reference, "is_imputed": row["check_out_at"] is None})
        for slot, seconds in overlap_seconds_by_hour(row["check_in_at"], reference).items():
            occupancy[(row["club_id"], slot)] += seconds
    visits.sort(key=lambda r: (r["check_in_at"], r["member_id"]))
    return ReferenceOccupancy(
        visits=pa.Table.from_pylist(visits, schema=REFERENCE_VISIT_SCHEMA),
        club_median_seconds=medians,
        occupancy=dict(occupancy),
    )


def deduplicate_scans(scans: pa.Table) -> pa.Table:
    """Published scans without duplicate scans, sorted by (check_in_at, member_id)."""
    rows = _published_rows(scans)
    rows.sort(key=lambda r: (r["member_id"], r["club_id"], r["check_in_at"], r["membership_id"]))
    kept, previous = [], None
    for row in rows:
        same_person_and_club = previous is not None and (previous["member_id"], previous["club_id"]) == (
            row["member_id"],
            row["club_id"],
        )
        gap = (row["check_in_at"] - previous["check_in_at"]).total_seconds() if same_person_and_club else None
        if gap is None or gap > DEDUPE_WINDOW_SECONDS:
            kept.append(row)
        previous = row  # LAG: compare with the previous raw scan, kept or not
    kept.sort(key=lambda r: (r["check_in_at"], r["member_id"]))
    return pa.Table.from_pylist(kept, schema=pa.schema(list(REFERENCE_VISIT_SCHEMA)[:5]))


def club_median_seconds(visits: pa.Table) -> dict[str, int]:
    """Floored PERCENTILE_CONT(0.5) duration of each club's complete visits (call after dedupe)."""
    durations: dict[str, list[int]] = defaultdict(list)
    clubs = set()
    for row in _published_rows(visits):
        clubs.add(row["club_id"])
        if row["check_out_at"] is not None:
            durations[row["club_id"]].append(int((row["check_out_at"] - row["check_in_at"]).total_seconds()))
    without = sorted(clubs - set(durations))
    if without:
        raise ValueError(f"no complete visit to take a median duration from at club(s) {without}")
    return {club: math.floor(percentile_cont_median(values)) for club, values in sorted(durations.items())}


def percentile_cont_median(values: list[int]) -> float:
    """PERCENTILE_CONT(0.5): the middle value, or the mean of the two middle values."""
    if not values:
        raise ValueError("median of no values")
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return float(ordered[middle])
    return (ordered[middle - 1] + ordered[middle]) / 2


def capacity_breaches(
    cfg: GeneratorConfig, occupancy: dict[tuple[str, datetime], int]
) -> list[tuple[str, datetime, int]]:
    """(club, slot, seconds) of every slot that is not below capacity, in (club, slot) order."""
    capacity = {c.club_id: c.max_safe_occupancy for c in cfg.clubs}
    return [
        (club, slot, seconds)
        for (club, slot), seconds in sorted(occupancy.items())
        if not below_capacity(seconds, capacity[club])
    ]


def _published_rows(table: pa.Table) -> list[dict]:
    absent = [c for c in PUBLISHED_SCAN_COLUMNS if c not in table.column_names]
    if absent:
        raise ValueError(f"scan records lack columns {absent}")
    return table.select(PUBLISHED_SCAN_COLUMNS).to_pylist()


def _check_scan(cfg: GeneratorConfig, row: dict, clubs: dict) -> None:
    day = row["check_in_at"].date()
    if row["club_id"] not in clubs:
        raise ValueError(f"scan of {row['member_id']} is at unknown club {row['club_id']}")
    if not cfg.period_start <= day <= cfg.period_end:
        raise ValueError(f"scan of {row['member_id']} on {day} is outside the data period")
    if opening_hours(clubs[row["club_id"]], day, cfg) is None:
        raise ValueError(f"scan of {row['member_id']} is at {row['club_id']}, which is closed on {day}")
    if row["check_out_at"] is not None and row["check_out_at"] < row["check_in_at"]:
        raise ValueError(f"scan of {row['member_id']} at {row['check_in_at']}: check-out is before check-in")
