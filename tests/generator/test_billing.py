from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pytest

from fitflow_gen.acquisition import generate_joins
from fitflow_gen.billing import build_billing_tables
from fitflow_gen.members import build_member_tables
from fitflow_gen.config import load_config
from fitflow_gen.lifecycle import MEMBERSHIP_SCHEMA, simulate_lifecycle

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "generator.yaml"
PERIOD_START = date(2023, 1, 1)


@pytest.fixture(scope="module")
def cfg():
    return load_config(CONFIG_PATH)


def member(**overrides):
    """One simulated membership row (person 0, P01, direct debit) unless overridden."""
    row = {
        "person": 0,
        "plan_id": "P01",
        "payment_method": "direct_debit",
        "start_date": date(2023, 1, 15),
        "cancel_requested_date": None,
        "end_date": None,
        "end_reason": None,
    }
    return {**row, **overrides}


def billed(cfg, rows):
    history = pa.Table.from_pylist(rows, schema=MEMBERSHIP_SCHEMA)
    output = _output_mapping(rows)
    return build_billing_tables(cfg, history, output)


def _output_mapping(rows):
    """Output memberships as the member step assigns them: kept if active on or after 2023."""
    kept = [r for r in rows if r["end_date"] is None or r["end_date"] >= PERIOD_START]
    kept.sort(key=lambda r: (r["start_date"], r["person"]))
    return pa.Table.from_pylist(
        [
            {
                "membership_id": f"MS{i:07d}",
                "member_id": f"M{r['person'] + 1:06d}",
                "person": r["person"],
                "start_date": r["start_date"],
            }
            for i, r in enumerate(kept, start=1)
        ]
    )


def invoices(result):
    """Each invoice as (date, [(product_type, amount, period_start, period_end), ...])."""
    lines_by_invoice = defaultdict(list)
    for line in result.invoice_line.to_pylist():
        lines_by_invoice[line["invoice_id"]].append(
            (line["product_type"], line["amount"], line["period_start"], line["period_end"])
        )
    return [
        (inv["invoice_date"], lines_by_invoice[inv["invoice_id"]])
        for inv in result.invoice.to_pylist()
    ]


def test_monthly_membership_is_invoiced_on_each_billing_date_for_its_period(cfg):
    result = billed(
        cfg,
        [member(end_date=date(2023, 3, 14), end_reason="voluntary", cancel_requested_date=date(2023, 2, 10))],
    )

    assert invoices(result) == [
        (
            date(2023, 1, 15),
            [
                ("joining_fee", Decimal("29.00"), date(2023, 1, 15), date(2023, 1, 15)),
                ("subscription", Decimal("59.90"), date(2023, 1, 15), date(2023, 2, 14)),
            ],
        ),
        (
            date(2023, 2, 15),
            [("subscription", Decimal("59.90"), date(2023, 2, 15), date(2023, 3, 14))],
        ),
    ]


def test_invoices_before_2023_are_left_out_unless_their_period_reaches_2023(cfg):
    result = billed(cfg, [member(start_date=date(2022, 6, 15))])

    assert [day for day, _ in invoices(result)][:2] == [date(2022, 12, 15), date(2023, 1, 15)]


def test_invoices_stop_at_the_data_end(cfg):
    result = billed(cfg, [member(start_date=date(2025, 11, 15))])

    assert [day for day, _ in invoices(result)] == [date(2025, 11, 15), date(2025, 12, 15)]


def test_payment_failure_ending_is_billed_on_the_day_after_the_backdated_end(cfg):
    result = billed(
        cfg,
        [member(end_date=date(2023, 3, 14), end_reason="payment_failure")],
    )

    assert [day for day, _ in invoices(result)] == [date(2023, 1, 15), date(2023, 2, 15), date(2023, 3, 15)]


def test_annual_membership_is_invoiced_for_each_term_at_the_term_price(cfg):
    result = billed(cfg, [member(plan_id="P03", start_date=date(2023, 3, 1))])

    assert invoices(result) == [
        (
            date(2023, 3, 1),
            [
                ("joining_fee", Decimal("29.00"), date(2023, 3, 1), date(2023, 3, 1)),
                ("subscription", Decimal("599.00"), date(2023, 3, 1), date(2024, 2, 29)),
            ],
        ),
        (date(2024, 3, 1), [("subscription", Decimal("599.00"), date(2024, 3, 1), date(2025, 2, 28))]),
        (date(2025, 3, 1), [("subscription", Decimal("646.90"), date(2025, 3, 1), date(2026, 2, 28))]),
    ]


def test_annual_membership_cancelled_at_term_end_gets_no_renewal_invoice(cfg):
    result = billed(
        cfg,
        [member(plan_id="P03", start_date=date(2023, 3, 1), end_date=date(2024, 2, 29), end_reason="voluntary")],
    )

    assert [day for day, _ in invoices(result)] == [date(2023, 3, 1)]


def test_existing_monthly_member_pays_the_new_price_from_an_invoice_30_days_after_the_rise(cfg):
    result = billed(
        cfg,
        [
            member(
                start_date=date(2024, 12, 31),
                end_date=date(2025, 2, 27),
                end_reason="voluntary",
                cancel_requested_date=date(2025, 1, 15),
            )
        ],
    )

    prices = [(day, lines[-1][1]) for day, lines in invoices(result)]
    assert prices == [(date(2024, 12, 31), Decimal("59.90")), (date(2025, 1, 31), Decimal("64.70"))]


def test_membership_started_after_the_rise_pays_the_new_price_at_once(cfg):
    result = billed(
        cfg,
        [
            member(
                start_date=date(2025, 1, 10),
                end_date=date(2025, 2, 9),
                end_reason="voluntary",
                cancel_requested_date=date(2025, 1, 10),
            )
        ],
    )

    assert invoices(result)[0][1][-1] == ("subscription", Decimal("64.70"), date(2025, 1, 10), date(2025, 2, 9))


def test_rejoin_pays_the_joining_fee_only_after_a_gap_of_more_than_90_days(cfg):
    def rejoin_fee(gap_start):
        result = billed(
            cfg,
            [
                member(end_date=date(2023, 3, 14), end_reason="voluntary", cancel_requested_date=date(2023, 2, 10)),
                member(start_date=gap_start),
            ],
        )
        first_rejoin_invoice = [lines for day, lines in invoices(result) if day == gap_start][0]
        return any(product == "joining_fee" for product, *_ in first_rejoin_invoice)

    assert rejoin_fee(date(2023, 6, 13)) is True  # 91 days after the end
    assert rejoin_fee(date(2023, 6, 12)) is False  # 90 days after the end


def _first_invoice_of(result, membership_id):
    invoice_ids = [r["invoice_id"] for r in result.invoice.to_pylist() if r["membership_id"] == membership_id]
    return [
        (line["product_type"], line["amount"], line["period_start"], line["period_end"])
        for line in result.invoice_line.to_pylist()
        if line["invoice_id"] == invoice_ids[0]
    ]


def test_plan_change_bills_the_new_membership_at_the_new_plans_price_with_no_joining_fee(cfg):
    result = billed(
        cfg,
        [
            member(end_date=date(2023, 3, 14), end_reason="plan_change"),
            member(plan_id="P02", start_date=date(2023, 3, 15)),
        ],
    )

    # MS0000002 is the new membership; the fee stays on the first membership's first invoice.
    assert _first_invoice_of(result, "MS0000002") == [
        ("subscription", Decimal("39.90"), date(2023, 3, 15), date(2023, 4, 14)),
    ]
    fees = [line for line in result.invoice_line.to_pylist() if line["product_type"] == "joining_fee"]
    assert len(fees) == 1


def test_plan_change_after_a_price_rise_pays_the_new_list_price_at_once(cfg):
    result = billed(
        cfg,
        [
            member(start_date=date(2024, 6, 15), end_date=date(2025, 1, 14), end_reason="plan_change"),
            member(plan_id="P02", start_date=date(2025, 1, 15)),
        ],
    )

    assert _first_invoice_of(result, "MS0000002") == [
        ("subscription", Decimal("43.10"), date(2025, 1, 15), date(2025, 2, 14)),
    ]


def test_invoice_and_line_ids_are_sequential_and_linked(cfg):
    result = billed(cfg, [member(end_date=date(2023, 3, 14), end_reason="voluntary", cancel_requested_date=date(2023, 2, 10))])

    invoice_ids = result.invoice.column("invoice_id").to_pylist()
    line_invoice_ids = result.invoice_line.column("invoice_id").to_pylist()
    assert invoice_ids == ["INV0000001", "INV0000002"]
    assert result.invoice_line.column("invoice_line_id").to_pylist() == [
        "INL0000001",
        "INL0000002",
        "INL0000003",
    ]
    assert set(line_invoice_ids) <= set(invoice_ids)


# --- acceptance checks on the full config (Task 5 round 2, Q12) ----------------

@pytest.fixture(scope="module")
def full_run(cfg):
    joins = generate_joins(cfg)
    lifecycle = simulate_lifecycle(cfg, joins)
    members = build_member_tables(cfg, joins, lifecycle)
    return members, build_billing_tables(cfg, lifecycle.memberships, members.internal)


def test_every_invoice_has_one_subscription_line_and_at_most_one_joining_fee(full_run):
    _, billing = full_run
    kinds = defaultdict(list)
    for line in billing.invoice_line.to_pylist():
        kinds[line["invoice_id"]].append(line["product_type"])

    for invoice_id in billing.invoice.column("invoice_id").to_pylist():
        assert sorted(kinds[invoice_id]) in (["subscription"], ["joining_fee", "subscription"]), invoice_id


def test_no_invoice_is_dated_after_the_data_end(cfg, full_run):
    _, billing = full_run

    assert max(billing.invoice.column("invoice_date").to_pylist()) <= cfg.period_end


def test_subscription_periods_cover_every_membership_day_from_2023(cfg, full_run):
    members, billing = full_run
    periods = defaultdict(list)
    for inv, line in _subscription_lines(billing):
        periods[inv["membership_id"]].append((line["period_start"], line["period_end"]))

    for m in members.membership.to_pylist():
        spans = sorted(periods[m["membership_id"]])
        active_from = max(m["start_date"], cfg.period_start)
        active_to = min(m["end_date"] or cfg.period_end, cfg.period_end)
        assert spans[0][0] <= active_from, m["membership_id"]
        assert spans[-1][1] >= active_to, m["membership_id"]
        for (_, prev_end), (next_start, _) in zip(spans, spans[1:]):
            assert next_start == prev_end + timedelta(days=1), m["membership_id"]


def _subscription_lines(billing):
    invoices_by_id = {r["invoice_id"]: r for r in billing.invoice.to_pylist()}
    for line in billing.invoice_line.to_pylist():
        if line["product_type"] == "subscription":
            yield invoices_by_id[line["invoice_id"]], line


def test_joining_fee_is_dated_on_the_membership_start(full_run):
    members, billing = full_run
    starts = {m["membership_id"]: m["start_date"] for m in members.membership.to_pylist()}
    for inv, line in ((inv, line) for inv, line in _all_lines(billing) if line["product_type"] == "joining_fee"):
        assert inv["invoice_date"] == starts[inv["membership_id"]]
        assert line["period_start"] == line["period_end"] == inv["invoice_date"]


def _all_lines(billing):
    invoices_by_id = {r["invoice_id"]: r for r in billing.invoice.to_pylist()}
    for line in billing.invoice_line.to_pylist():
        yield invoices_by_id[line["invoice_id"]], line
