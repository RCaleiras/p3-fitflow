"""Member and membership output tables from the full lifecycle history.

Applies the run-in rule (business_rules.md §2): only people with a membership active on
or after period.start are kept, and only those memberships are output. IDs are assigned
after that filter (§11a). Payment method and engagement stay in an internal handoff table
for the billing and attendance steps; they are never written to the raw tables.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pyarrow as pa

from fitflow_gen.config import GeneratorConfig
from fitflow_gen.lifecycle import Lifecycle

MEMBER_SCHEMA = pa.schema(
    [
        pa.field("member_id", pa.string(), nullable=False),
        pa.field("home_club_id", pa.string(), nullable=False),
        pa.field("age_band", pa.string(), nullable=False),
        pa.field("gender", pa.string(), nullable=False),
        pa.field("acquisition_channel", pa.string(), nullable=False),
        pa.field("first_join_date", pa.date32(), nullable=False),
    ]
)

MEMBERSHIP_SCHEMA = pa.schema(
    [
        pa.field("membership_id", pa.string(), nullable=False),
        pa.field("member_id", pa.string(), nullable=False),
        pa.field("plan_id", pa.string(), nullable=False),
        pa.field("start_date", pa.date32(), nullable=False),
        pa.field("cancel_requested_date", pa.date32()),
        pa.field("end_date", pa.date32()),
        pa.field("end_reason", pa.string()),
    ]
)

INTERNAL_SCHEMA = pa.schema(
    [
        pa.field("membership_id", pa.string(), nullable=False),
        pa.field("member_id", pa.string(), nullable=False),
        pa.field("person", pa.int64(), nullable=False),  # keys the full lifecycle history for billing
        pa.field("start_date", pa.date32(), nullable=False),
        pa.field("payment_method", pa.string(), nullable=False),
        pa.field("baseline_engagement", pa.float64(), nullable=False),
        pa.field("decline_start", pa.date32(), nullable=False),  # engagement declines from here
    ]
)


@dataclass(frozen=True)
class MemberTables:
    member: pa.Table
    membership: pa.Table
    internal: pa.Table  # handoff to later steps; never written to data/raw


def build_member_tables(cfg: GeneratorConfig, joins: pa.Table, lifecycle: Lifecycle) -> MemberTables:
    kept = [r for r in lifecycle.memberships.to_pylist() if _active_on_or_after(r, cfg.period_start)]
    # Joins are already in (join_date, club, draw) order, so person order is member-ID order.
    people = sorted({r["person"] for r in kept})
    member_id = {person: f"M{i:06d}" for i, person in enumerate(people, start=1)}

    kept.sort(key=lambda r: (r["start_date"], member_id[r["person"]]))
    membership_ids = [f"MS{i:07d}" for i in range(1, len(kept) + 1)]

    join_rows = joins.to_pylist()
    members = [_member_row(member_id[p], join_rows[p]) for p in people]
    memberships = [
        {
            "membership_id": ms_id,
            "member_id": member_id[r["person"]],
            **{k: r[k] for k in ("plan_id", "start_date", "cancel_requested_date", "end_date", "end_reason")},
        }
        for ms_id, r in zip(membership_ids, kept)
    ]
    internal = [
        {
            "membership_id": ms_id,
            "member_id": member_id[r["person"]],
            "person": r["person"],
            "start_date": r["start_date"],
            "payment_method": r["payment_method"],
            "baseline_engagement": float(lifecycle.baseline_engagement[r["person"]]),
            "decline_start": r["decline_start"],
        }
        for ms_id, r in zip(membership_ids, kept)
    ]
    return MemberTables(
        member=pa.Table.from_pylist(members, schema=MEMBER_SCHEMA),
        membership=pa.Table.from_pylist(memberships, schema=MEMBERSHIP_SCHEMA),
        internal=pa.Table.from_pylist(internal, schema=INTERNAL_SCHEMA),
    )


def _active_on_or_after(row: dict, day: date) -> bool:
    return row["end_date"] is None or row["end_date"] >= day


def _member_row(member_id: str, join: dict) -> dict:
    return {
        "member_id": member_id,
        "home_club_id": join["club_id"],
        "age_band": join["age_band"],
        "gender": join["gender"],
        "acquisition_channel": join["acquisition_channel"],
        "first_join_date": join["join_date"],
    }
