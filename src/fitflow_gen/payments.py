"""The payment ledger: charges, failed attempts and refunds (business_rules.md §7).

Built from the invoices (Task 5a) and the membership history. One row per payment attempt
or money movement; there is no separate register.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

import numpy as np
import pyarrow as pa

from fitflow_gen.billing import BillingTables
from fitflow_gen.config import GeneratorConfig
from fitflow_gen.reference import MONEY

STREAM_PAYMENTS = 5  # streams 1-4 belong to acquisition, engagement and lifecycle
RETRY_OFFSETS = (0, 3, 7)  # first attempt on the invoice date, retries on day +3 and +7 (§7)
DAY_3_SHARE = 0.5  # a recovered failure succeeds on day +3 or day +7 with equal probability
WRITTEN_OFF = "written_off"  # three failed attempts that end the membership (§7)
UNRESOLVED = "unresolved"  # three failed attempts whose day +7 is after the data end (§11a)

PAYMENT_SCHEMA = pa.schema(
    [
        pa.field("payment_id", pa.string(), nullable=False),
        pa.field("invoice_id", pa.string(), nullable=False),
        pa.field("invoice_line_id", pa.string()),  # set only on refunds
        pa.field("attempt_number", pa.int32(), nullable=False),
        pa.field("attempt_date", pa.date32(), nullable=False),
        pa.field("payment_method", pa.string(), nullable=False),
        pa.field("payment_type", pa.string(), nullable=False),  # charge | refund
        pa.field("status", pa.string(), nullable=False),  # succeeded | failed
        pa.field("amount", MONEY, nullable=False),  # failed attempts carry 0, refunds are negative
    ]
)


BLOCKED_SCHEMA = pa.schema(
    [
        pa.field("membership_id", pa.string(), nullable=False),
        pa.field("invoice_id", pa.string(), nullable=False),
        pa.field("blocked_from", pa.date32(), nullable=False),  # first failed attempt
        pa.field("blocked_until", pa.date32(), nullable=False),  # last blocked day, inclusive
    ]
)


@dataclass(frozen=True)
class PaymentTables:
    payment: pa.Table
    # In-memory handoff to the attendance step; never written to data/raw. An interval with
    # blocked_until < blocked_from is empty: the membership had already ended (written off).
    blocked_intervals: pa.Table


def build_payment_tables(
    cfg: GeneratorConfig, history: pa.Table, output: pa.Table, billing: BillingTables
) -> PaymentTables:
    """`output` carries each kept membership's payment method; `billing` is the invoice tables."""
    method = {r["membership_id"]: r["payment_method"] for r in output.to_pylist()}
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for line in billing.invoice_line.to_pylist():
        totals[line["invoice_id"]] += line["amount"]
    exhausted = _exhausted_invoices(history, output, billing)
    refunds = _cooling_off_refunds(cfg, history, output, billing)
    end_of = _membership_end_dates(history, output)
    start_of = {r["membership_id"]: r["start_date"] for r in output.to_pylist()}
    blocked = []
    first_attempt_failure = {m.method: m.first_attempt_failure for m in cfg.lifecycle.payment_methods}
    recovery = cfg.lifecycle.payment_recovery_rate
    rng = np.random.default_rng([cfg.seed, STREAM_PAYMENTS])

    rows = []
    for invoice in billing.invoice.to_pylist():  # in invoice_id order
        invoice_id = invoice["invoice_id"]
        # Two draws for every invoice, used or not, so a draw depends only on the invoice's rank.
        fails_first, retry_draw = rng.random(2)
        invoice_date = invoice["invoice_date"]
        if invoice_id in exhausted:
            outcomes = [("failed", d, Decimal("0.00")) for d in _attempt_dates(invoice_date)]
        else:
            first = start_of[invoice["membership_id"]] == invoice_date
            p = first_attempt_failure[method[invoice["membership_id"]]]
            if fails_first < _recovered_failure_probability(p, recovery, first):
                outcomes = _recovered_outcomes(invoice_date, totals[invoice_id], retry_draw < DAY_3_SHARE)
            else:
                outcomes = [("succeeded", invoice_date, totals[invoice_id])]
        collected_on = next((d for status, d, _ in outcomes if status == "succeeded"), None)
        outcomes = [o for o in outcomes if o[1] <= cfg.period_end]  # nothing after the data end (§11a)
        for number, (status, day, amount) in enumerate(outcomes, start=1):
            rows.append(
                {
                    "payment_id": "",  # assigned once the ledger is ordered
                    "invoice_id": invoice_id,
                    "invoice_line_id": None,
                    "attempt_number": number,
                    "attempt_date": day,
                    "payment_method": method[invoice["membership_id"]],
                    "payment_type": "charge",
                    "status": status,
                    "amount": amount,
                }
            )
        if any(status == "failed" for status, _, _ in outcomes):
            blocked.append(
                _blocked_interval(invoice, outcomes, collected_on, exhausted.get(invoice_id), end_of, cfg)
            )
        if invoice_id in refunds:
            cancelled_on, line_id, refund_amount = refunds[invoice_id]
            # A refund never precedes the collection it reverses: the later of the two dates.
            refund_day = max(cancelled_on, collected_on) if collected_on else cancelled_on
            if refund_day > cfg.period_end:
                continue  # collection falls after the data end, so the refund is not output either
            rows.append(
                {
                    "payment_id": "",  # assigned once the ledger is ordered
                    "invoice_id": invoice_id,
                    "invoice_line_id": line_id,
                    "attempt_number": 1,
                    "attempt_date": refund_day,
                    "payment_method": method[invoice["membership_id"]],
                    "payment_type": "refund",
                    "status": "succeeded",
                    "amount": refund_amount,
                }
            )
    rows.sort(key=_ledger_order)
    ordered = [{**row, "payment_id": f"PAY{i:07d}"} for i, row in enumerate(rows, start=1)]
    return PaymentTables(
        payment=pa.Table.from_pylist(ordered, schema=PAYMENT_SCHEMA),
        blocked_intervals=pa.Table.from_pylist(blocked, schema=BLOCKED_SCHEMA),
    )


def _blocked_interval(
    invoice: dict,
    outcomes: list[tuple[str, date, Decimal]],
    collected_on: date | None,
    outcome: str | None,
    end_of: dict[str, date],
    cfg: GeneratorConfig,
) -> dict:
    """Days the membership's access is blocked because of this invoice (§7).

    From the first failed attempt. A recovered invoice stops the day before the retry that
    collects it; a written-off invoice ends on the membership's end date (before it starts, so
    empty: access had already ended); an unresolved one, or a recovery after the data end,
    lasts to the data end because no collection is published within the period.
    """
    first_failed = next(d for status, d, _ in outcomes if status == "failed")
    if outcome == WRITTEN_OFF:
        until = end_of[invoice["membership_id"]]
    elif outcome == UNRESOLVED or collected_on is None or collected_on > cfg.period_end:
        until = cfg.period_end
    else:
        until = collected_on - timedelta(days=1)
    return {
        "membership_id": invoice["membership_id"],
        "invoice_id": invoice["invoice_id"],
        "blocked_from": first_failed,
        "blocked_until": until,
    }


def _membership_end_dates(history: pa.Table, output: pa.Table) -> dict[str, date]:
    membership_id = {(r["person"], r["start_date"]): r["membership_id"] for r in output.to_pylist()}
    return {
        membership_id[(r["person"], r["start_date"])]: r["end_date"]
        for r in history.to_pylist()
        if (r["person"], r["start_date"]) in membership_id and r["end_date"] is not None
    }


def _ledger_order(row: dict) -> tuple:
    """(attempt date, invoice, payment type, attempt number), as approved in Task 5b.

    "charge" sorts before "refund", so a refund always follows the charges of its invoice that
    fall on the same day, including the retry that collects what it reverses."""
    return (row["attempt_date"], row["invoice_id"], row["payment_type"], row["attempt_number"])


def _cooling_off_refunds(
    cfg: GeneratorConfig, history: pa.Table, output: pa.Table, billing: BillingTables
) -> dict[str, tuple[date, str, Decimal]]:
    """Invoice -> (refund date, refunded line, negative amount) for cooling-off cancellations.

    An annual membership cancelled voluntarily within the cooling-off days of its start gets the
    first term's `subscription` line back on the cancellation date; the joining fee is kept (§7).
    Only that cooling-off ending can fall this early: a term-end cancellation ends 364 days in.
    """
    annual = {p.plan_id for p in cfg.plans if p.billing_period == "annual"}
    membership_id = {(r["person"], r["start_date"]): r["membership_id"] for r in output.to_pylist()}
    cancelled: dict[str, tuple[date, date]] = {}  # membership -> (start, cancellation date)
    for r in history.to_pylist():
        key = (r["person"], r["start_date"])
        within_window = (
            r["end_date"] is not None
            and (r["end_date"] - r["start_date"]).days < cfg.lifecycle.cooling_off_days
        )
        if key in membership_id and r["plan_id"] in annual and r["end_reason"] == "voluntary" and within_window:
            cancelled[membership_id[key]] = (r["start_date"], r["end_date"])

    subscription_line = {
        line["invoice_id"]: line
        for line in billing.invoice_line.to_pylist()
        if line["product_type"] == "subscription"
    }
    refunds = {}
    for inv in billing.invoice.to_pylist():
        window = cancelled.get(inv["membership_id"])
        if window and inv["invoice_date"] == window[0] and window[1] <= cfg.period_end:
            line = subscription_line[inv["invoice_id"]]
            refunds[inv["invoice_id"]] = (window[1], line["invoice_line_id"], -line["amount"])
    return refunds


def _recovered_failure_probability(p: float, recovery: float, first_invoice: bool) -> float:
    """Chance an invoice that is not terminal fails its first attempt and recovers on a retry.

    The lifecycle already drew the terminal failures at t = p·(1 − r) on every invoice after a
    membership's first. Among the rest the recovered share is q = p·r / (1 − t), so the overall
    first-attempt failure rate stays p. A first invoice can never be terminal (§6, E1), so every
    failure on it recovers and the rate is p itself.
    """
    if first_invoice:
        return p
    terminal = p * (1 - recovery)
    return p * recovery / (1 - terminal) if terminal < 1 else 0.0


def _recovered_outcomes(invoice_date: date, total: Decimal, on_day_3: bool) -> list[tuple[str, date, Decimal]]:
    """Failed attempts up to the retry that succeeds, which pays the whole invoice."""
    failed = Decimal("0.00")
    dates = _attempt_dates(invoice_date)
    if on_day_3:
        return [("failed", dates[0], failed), ("succeeded", dates[1], total)]
    return [("failed", dates[0], failed), ("failed", dates[1], failed), ("succeeded", dates[2], total)]


def _attempt_dates(invoice_date: date) -> list[date]:
    """Day +0, +3 and +7 (§7)."""
    return [invoice_date + timedelta(days=offset) for offset in RETRY_OFFSETS]


def _exhausted_invoices(history: pa.Table, output: pa.Table, billing: BillingTables) -> dict[str, str]:
    """Invoice -> WRITTEN_OFF or UNRESOLVED for invoices whose attempts all fail, from the
    engine's own outcomes.

    Two kinds, both identified by the membership history and never by counting failed rows:
    the day after a `payment_failure` membership's backdated end (written off, §7), and the
    billing date in `unresolved_failure_date` (the day +7 attempt is after the data end, so the
    membership goes on and nothing is written off).
    """
    membership_id = {(r["person"], r["start_date"]): r["membership_id"] for r in output.to_pylist()}
    failing: dict[str, tuple[date, str]] = {}
    for r in history.to_pylist():
        key = (r["person"], r["start_date"])
        if key not in membership_id:
            continue
        if r["end_reason"] == "payment_failure":
            failing[membership_id[key]] = (r["end_date"] + timedelta(days=1), WRITTEN_OFF)
        elif r["unresolved_failure_date"] is not None:
            failing[membership_id[key]] = (r["unresolved_failure_date"], UNRESOLVED)
    return {
        inv["invoice_id"]: failing[inv["membership_id"]][1]
        for inv in billing.invoice.to_pylist()
        if failing.get(inv["membership_id"], (None,))[0] == inv["invoice_date"]
    }
