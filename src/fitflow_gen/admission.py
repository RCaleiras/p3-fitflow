"""Deterministic admission of realised visits (Task 6 S7; approved algorithm M1).

Capacity is the club's maximum safe occupancy on the hourly-average meaning of
metric_definitions.md §9: in every hour slot the overlap seconds of the admitted visits must
stay strictly below capacity x 3600, counted in whole seconds (`occupancy.below_capacity`).

Per club, visits are taken in (check_in_at, member_id) order. A visit is admitted only if
every hour slot it overlaps would still be below capacity after adding its overlap; otherwise
it is rejected whole: it is not moved, shortened, retried or sent to another club. Load only
ever grows and every admission checks all of its slots, so each slot's final total equals the
total after the last admission that touched it, which was below capacity. The step makes no
random draw and its result does not depend on the order of the input rows. A rejected visit
uses up its member-day (no make-up visit) and is returned with the slot that blocked it.

Defects (duplicates, missing check-outs) are applied after admission, in a later slice.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

import pyarrow as pa

from fitflow_gen.config import GeneratorConfig
from fitflow_gen.occupancy import below_capacity, overlap_seconds_by_hour
from fitflow_gen.visits import REALISED_SCHEMA

REJECTED_SCHEMA = pa.schema(
    [
        *REALISED_SCHEMA,
        pa.field("blocking_slot", pa.timestamp("s"), nullable=False),  # earliest slot that failed
        pa.field("slot_load_seconds", pa.int64(), nullable=False),  # admitted overlap already there
        pa.field("overlap_seconds", pa.int64(), nullable=False),  # this visit's overlap with it
    ]
)


@dataclass(frozen=True)
class Admission:
    admitted: pa.Table  # REALISED_SCHEMA, sorted by (check_in_at, member_id)
    rejected: pa.Table  # REJECTED_SCHEMA, in the same order


def admit_visits(cfg: GeneratorConfig, visits: pa.Table) -> Admission:
    """Admit visits per club in (check_in_at, member_id) order while every slot stays below capacity.

    `visits` needs membership_id, member_id, club_id, check_in_at and check_out_at (the true
    check-out). A missing or inverted check-out, an unknown club or a repeated
    (check_in_at, member_id) key raises ValueError: nothing is dropped silently.
    """
    capacity = {c.club_id: c.max_safe_occupancy for c in cfg.clubs}
    rows = visits.to_pylist()
    _check_keys(rows)
    rows.sort(key=lambda r: (r["check_in_at"], r["member_id"]))

    load: dict[tuple[str, datetime], int] = defaultdict(int)
    admitted, rejected = [], []
    for row in rows:
        club = row["club_id"]
        if club not in capacity:
            raise ValueError(f"visit of {row['member_id']} is at unknown club {club}")
        overlaps = overlap_seconds_by_hour(row["check_in_at"], row["check_out_at"])
        blocked = next(
            (
                (slot, load[(club, slot)], seconds)
                for slot, seconds in overlaps.items()
                if not below_capacity(load[(club, slot)] + seconds, capacity[club])
            ),
            None,
        )
        if blocked is None:
            for slot, seconds in overlaps.items():
                load[(club, slot)] += seconds
            admitted.append({k: row[k] for k in REALISED_SCHEMA.names})
        else:
            slot, in_slot, seconds = blocked
            rejected.append(
                {
                    **{k: row[k] for k in REALISED_SCHEMA.names},
                    "blocking_slot": slot,
                    "slot_load_seconds": in_slot,
                    "overlap_seconds": seconds,
                }
            )
    return Admission(
        admitted=pa.Table.from_pylist(admitted, schema=REALISED_SCHEMA),
        rejected=pa.Table.from_pylist(rejected, schema=REJECTED_SCHEMA),
    )


def _check_keys(rows: list[dict]) -> None:
    seen = set()
    for row in rows:
        key = (row["check_in_at"], row["member_id"])
        if key in seen:
            raise ValueError(f"duplicate visit key (check_in_at, member_id) = {key}")
        seen.add(key)
