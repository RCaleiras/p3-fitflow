"""Invoices and invoice lines from the membership history (business_rules.md §4, §6, §7).

Every billing date gets an invoice, whatever its later payment outcome; payments,
failures and refunds are a later step (Task 5b).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

import pyarrow as pa

from fitflow_gen.config import GeneratorConfig, Plan
from fitflow_gen.dates import anniversary
from fitflow_gen.lifecycle import NOTICE_DAYS
from fitflow_gen.reference import MONEY, apply_increase

MONTHS_PER_YEAR = 12

INVOICE_SCHEMA = pa.schema(
    [
        pa.field("invoice_id", pa.string(), nullable=False),
        pa.field("member_id", pa.string(), nullable=False),
        pa.field("membership_id", pa.string(), nullable=False),
        pa.field("invoice_date", pa.date32(), nullable=False),
    ]
)

INVOICE_LINE_SCHEMA = pa.schema(
    [
        pa.field("invoice_line_id", pa.string(), nullable=False),
        pa.field("invoice_id", pa.string(), nullable=False),
        pa.field("product_type", pa.string(), nullable=False),
        pa.field("amount", MONEY, nullable=False),
        pa.field("period_start", pa.date32(), nullable=False),
        pa.field("period_end", pa.date32(), nullable=False),
    ]
)


@dataclass(frozen=True)
class BillingTables:
    invoice: pa.Table
    invoice_line: pa.Table


@dataclass(frozen=True)
class _Line:
    product_type: str
    amount: Decimal
    period_start: date
    period_end: date


@dataclass(frozen=True)
class _Bill:
    membership_id: str
    member_id: str
    invoice_date: date
    lines: tuple[_Line, ...]


def build_billing_tables(cfg: GeneratorConfig, history: pa.Table, output: pa.Table) -> BillingTables:
    """`history` is every simulated membership; `output` maps the kept ones to their IDs."""
    ids = {
        (r["person"], r["start_date"]): (r["membership_id"], r["member_id"])
        for r in output.to_pylist()
    }
    bills: list[_Bill] = []
    for person_rows in _rows_by_person(history):
        for i, row in enumerate(person_rows):
            key = (row["person"], row["start_date"])
            if key in ids:
                fee = _joining_fee_applies(row, person_rows[:i], cfg)
                bills.extend(_bills_for(row, *ids[key], joining_fee=fee, cfg=cfg))
    bills.sort(key=lambda b: (b.invoice_date, b.membership_id))
    return _tables(bills)


def _rows_by_person(history: pa.Table) -> list[list[dict]]:
    """Each person's full membership history, oldest first (including pre-2023 memberships)."""
    by_person: dict[int, list[dict]] = defaultdict(list)
    for row in sorted(history.to_pylist(), key=lambda r: (r["person"], r["start_date"])):
        by_person[row["person"]].append(row)
    return list(by_person.values())


def _joining_fee_applies(row: dict, earlier: list[dict], cfg: GeneratorConfig) -> bool:
    """First membership, or a rejoin after a gap of more than the configured days (§4).

    A plan change starts the day after the previous membership ends, so it never pays.
    """
    if not earlier:
        return True
    gap = (row["start_date"] - earlier[-1]["end_date"]).days
    return gap > cfg.billing.rejoin_fee_gap_days


def _bills_for(
    row: dict, membership_id: str, member_id: str, *, joining_fee: bool, cfg: GeneratorConfig
) -> list[_Bill]:
    plan = next(p for p in cfg.plans if p.plan_id == row["plan_id"])
    step = MONTHS_PER_YEAR if plan.billing_period == "annual" else 1
    bills = []
    for n, billing_date in enumerate(_billing_dates(row, step, cfg)):
        period_end = anniversary(row["start_date"], step * (n + 1)) - timedelta(days=1)
        if period_end < cfg.period_start:
            continue  # the period ends before 2023: no output (§2, Task 5 Q1 option A)
        lines = []
        if n == 0 and joining_fee and row["start_date"] >= cfg.period_start:
            lines.append(_Line("joining_fee", cfg.billing.joining_fee, row["start_date"], row["start_date"]))
        price = _price(plan, row["start_date"], billing_date, cfg)
        lines.append(_Line("subscription", price, billing_date, period_end))
        bills.append(_Bill(membership_id, member_id, billing_date, tuple(lines)))
    return bills


def _billing_dates(row: dict, step: int, cfg: GeneratorConfig) -> list[date]:
    """Anniversary billing dates up to the membership end (inclusive) and the data end.

    A payment-failure ending is backdated, so its failing invoice falls the day after the end.
    """
    end = row["end_date"]
    if end is None:
        limit = cfg.period_end
    else:
        limit = end + timedelta(days=1) if row["end_reason"] == "payment_failure" else end
    limit = min(limit, cfg.period_end)
    dates = []
    n = 0
    while (day := anniversary(row["start_date"], step * n)) <= limit:
        dates.append(day)
        n += 1
    return dates


def _price(plan: Plan, start: date, billing_date: date, cfg: GeneratorConfig) -> Decimal:
    """List price on this invoice (§4): a membership started on or after a price rise pays it
    at once; an earlier one pays it from the first invoice after the notice period (monthly)
    or at the first renewal on or after the rise (annual)."""
    notice = timedelta(days=0 if plan.billing_period == "annual" else NOTICE_DAYS)
    price = plan.base_price
    for increase in cfg.price_increases:
        applies = start >= increase.effective_date or billing_date >= increase.effective_date + notice
        if not applies:
            break
        price = apply_increase(price, increase)
    return price


def _tables(bills: list[_Bill]) -> BillingTables:
    invoice_rows, line_rows = [], []
    for i, bill in enumerate(bills, start=1):
        invoice_id = f"INV{i:07d}"
        invoice_rows.append(
            {
                "invoice_id": invoice_id,
                "member_id": bill.member_id,
                "membership_id": bill.membership_id,
                "invoice_date": bill.invoice_date,
            }
        )
        for line in bill.lines:
            line_rows.append(
                {
                    "invoice_line_id": f"INL{len(line_rows) + 1:07d}",
                    "invoice_id": invoice_id,
                    "product_type": line.product_type,
                    "amount": line.amount,
                    "period_start": line.period_start,
                    "period_end": line.period_end,
                }
            )
    return BillingTables(
        invoice=pa.Table.from_pylist(invoice_rows, schema=INVOICE_SCHEMA),
        invoice_line=pa.Table.from_pylist(line_rows, schema=INVOICE_LINE_SCHEMA),
    )
