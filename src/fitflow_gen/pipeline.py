"""Run the generator steps in order and collect the raw tables to write.

Steps hand data to each other in memory (e.g. the internal membership handoff for
billing and attendance), so nothing beyond the raw tables is written to disk.
"""

from __future__ import annotations

from dataclasses import dataclass

import pyarrow as pa

from fitflow_gen.acquisition import generate_joins
from fitflow_gen.billing import build_billing_tables
from fitflow_gen.admission import admit_visits
from fitflow_gen.config import GeneratorConfig
from fitflow_gen.defects import ScanRecords, assign_missing_checkouts, generate_duplicate_scans
from fitflow_gen.lifecycle import simulate_lifecycle
from fitflow_gen.members import MemberTables, build_member_tables
from fitflow_gen.payments import build_payment_tables
from fitflow_gen.reference import build_reference_tables
from fitflow_gen.visit_table import build_visit_table
from fitflow_gen.visits import realise_visits


@dataclass(frozen=True)
class GeneratedData:
    raw_tables: dict[str, pa.Table]  # published to data/raw
    blocked_intervals: pa.Table  # in-memory handoff to the attendance step; never published


def build_generated(cfg: GeneratorConfig) -> GeneratedData:
    """Run every step in dependency order: joins, lifecycle, members, invoices, payments, visits."""
    joins = generate_joins(cfg)
    lifecycle = simulate_lifecycle(cfg, joins)
    members = build_member_tables(cfg, joins, lifecycle)
    billing = build_billing_tables(cfg, lifecycle.memberships, members.internal)
    payments = build_payment_tables(cfg, lifecycle.memberships, members.internal, billing)
    raw_tables = {
        **build_reference_tables(cfg),
        "member": members.member,
        "membership": members.membership,
        "invoice": billing.invoice,
        "invoice_line": billing.invoice_line,
        "payment": payments.payment,
    }
    if publishes_visits(cfg):
        raw_tables["visit"] = build_visit_table(
            build_scan_records(cfg, members, payments.blocked_intervals).records
        )
    return GeneratedData(raw_tables=raw_tables, blocked_intervals=payments.blocked_intervals)


def publishes_visits(cfg: GeneratorConfig) -> bool:
    """Visits need the attendance section; configurations written before it publish no visit table."""
    return cfg.attendance is not None


def build_scan_records(cfg: GeneratorConfig, members: MemberTables, blocked_intervals: pa.Table) -> ScanRecords:
    """Realised visits (S6), capacity admission (S7), duplicate scans (S8), missing check-outs (S8b).

    The missing-check-out share is the default 0.02. Any validation error propagates.
    """
    realised = realise_visits(cfg, members, blocked_intervals)
    admitted = admit_visits(cfg, realised).admitted
    scans = generate_duplicate_scans(cfg, members.membership, admitted)
    return assign_missing_checkouts(cfg, scans)


def build_raw_tables(cfg: GeneratorConfig) -> dict[str, pa.Table]:
    return build_generated(cfg).raw_tables
