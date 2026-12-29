import dataclasses
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pytest

from fitflow_gen.billing import build_billing_tables
from fitflow_gen.config import load_config
from fitflow_gen.lifecycle import MEMBERSHIP_SCHEMA
from fitflow_gen.payments import build_payment_tables

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "generator.yaml"
PERIOD_START = date(2023, 1, 1)


@pytest.fixture(scope="module")
def cfg():
    """The project config with no first-attempt failures, so every invoice is a clean charge."""
    base = load_config(CONFIG_PATH)
    methods = tuple(dataclasses.replace(m, first_attempt_failure=0.0) for m in base.lifecycle.payment_methods)
    return dataclasses.replace(base, lifecycle=dataclasses.replace(base.lifecycle, payment_methods=methods))


def member(**overrides):
    """One simulated membership row (person 0, P01, card) unless overridden."""
    row = {
        "person": 0,
        "plan_id": "P01",
        "payment_method": "card",
        "start_date": date(2023, 1, 15),
        "cancel_requested_date": None,
        "end_date": None,
        "end_reason": None,
        "unresolved_failure_date": None,
    }
    return {**row, **overrides}


def paid(cfg, rows):
    history = pa.Table.from_pylist(rows, schema=MEMBERSHIP_SCHEMA)
    kept = [r for r in rows if r["end_date"] is None or r["end_date"] >= PERIOD_START]
    kept.sort(key=lambda r: (r["start_date"], r["person"]))
    output = pa.Table.from_pylist(
        [
            {
                "membership_id": f"MS{i:07d}",
                "member_id": f"M{r['person'] + 1:06d}",
                "person": r["person"],
                "start_date": r["start_date"],
                "payment_method": r["payment_method"],
            }
            for i, r in enumerate(kept, start=1)
        ]
    )
    billing = build_billing_tables(cfg, history, output)
    return billing, build_payment_tables(cfg, history, output, billing)


def attempts(result):
    """Each ledger row as (invoice_id, attempt, date, method, type, status, amount)."""
    return [
        (
            r["invoice_id"],
            r["attempt_number"],
            r["attempt_date"],
            r["payment_method"],
            r["payment_type"],
            r["status"],
            r["amount"],
        )
        for r in result.payment.to_pylist()
    ]


def test_invoice_with_no_failure_is_one_succeeded_charge_for_the_invoice_total(cfg):
    _, result = paid(
        cfg,
        [member(end_date=date(2023, 3, 14), end_reason="voluntary", cancel_requested_date=date(2023, 2, 10))],
    )

    assert attempts(result) == [
        ("INV0000001", 1, date(2023, 1, 15), "card", "charge", "succeeded", Decimal("88.90")),  # fee + month
        ("INV0000002", 1, date(2023, 2, 15), "card", "charge", "succeeded", Decimal("59.90")),
    ]
    assert all(r["invoice_line_id"] is None for r in result.payment.to_pylist())


def test_failing_invoice_of_a_payment_failure_ending_has_three_failed_attempts(cfg):
    billing, result = paid(cfg, [member(end_date=date(2023, 3, 14), end_reason="payment_failure")])

    # The membership's last paid period ends 2023-03-14, so the written-off invoice is 2023-03-15.
    assert [r["invoice_date"] for r in billing.invoice.to_pylist()][-1] == date(2023, 3, 15)
    assert attempts(result) == [
        ("INV0000001", 1, date(2023, 1, 15), "card", "charge", "succeeded", Decimal("88.90")),
        ("INV0000002", 1, date(2023, 2, 15), "card", "charge", "succeeded", Decimal("59.90")),
        ("INV0000003", 1, date(2023, 3, 15), "card", "charge", "failed", Decimal("0.00")),
        ("INV0000003", 2, date(2023, 3, 18), "card", "charge", "failed", Decimal("0.00")),
        ("INV0000003", 3, date(2023, 3, 22), "card", "charge", "failed", Decimal("0.00")),
    ]


def _unresolved(cfg, start):
    """A membership still running at the data end whose second invoice (start + 1 month) will fail."""
    second = date(start.year + (start.month == 12), start.month % 12 + 1, start.day)
    _, result = paid(cfg, [member(start_date=start, unresolved_failure_date=second)])
    return [a for a in attempts(result) if a[0] == "INV0000002"]


def test_unresolved_failure_with_third_attempt_on_the_data_end_keeps_all_three_failed_attempts(cfg):
    failed = _unresolved(cfg, date(2025, 11, 24))  # attempts 12-24, 12-27, 12-31

    assert failed == [
        ("INV0000002", 1, date(2025, 12, 24), "card", "charge", "failed", Decimal("0.00")),
        ("INV0000002", 2, date(2025, 12, 27), "card", "charge", "failed", Decimal("0.00")),
        ("INV0000002", 3, date(2025, 12, 31), "card", "charge", "failed", Decimal("0.00")),
    ]


def test_unresolved_failure_drops_the_third_attempt_when_it_falls_after_the_data_end(cfg):
    failed = _unresolved(cfg, date(2025, 11, 25))  # attempts 12-25, 12-28, 2026-01-01

    assert failed == [
        ("INV0000002", 1, date(2025, 12, 25), "card", "charge", "failed", Decimal("0.00")),
        ("INV0000002", 2, date(2025, 12, 28), "card", "charge", "failed", Decimal("0.00")),
    ]


def test_unresolved_failure_late_in_december_keeps_only_the_first_attempt(cfg):
    failed = _unresolved(cfg, date(2025, 11, 29))  # attempts 12-29, 2026-01-01, 2026-01-05

    assert failed == [("INV0000002", 1, date(2025, 12, 29), "card", "charge", "failed", Decimal("0.00"))]


def test_unresolved_failure_never_has_a_successful_attempt_and_leaves_earlier_invoices_paid(cfg):
    _, result = paid(cfg, [member(start_date=date(2025, 11, 25), unresolved_failure_date=date(2025, 12, 25))])

    by_invoice = {}
    for invoice_id, _, _, _, _, status, _ in attempts(result):
        by_invoice.setdefault(invoice_id, set()).add(status)
    assert by_invoice == {"INV0000001": {"succeeded"}, "INV0000002": {"failed"}}


# --- recovered failures (§7): first-attempt failures that a retry recovers --------------------


def _with_failure_rate(rate):
    base = load_config(CONFIG_PATH)
    methods = tuple(dataclasses.replace(m, first_attempt_failure=rate) for m in base.lifecycle.payment_methods)
    return dataclasses.replace(base, lifecycle=dataclasses.replace(base.lifecycle, payment_methods=methods))


@pytest.fixture(scope="module")
def always_failing_cfg():
    """Every first attempt fails. With recovery 0.5 the conditional rate q is 1, so every
    non-terminal invoice fails once and recovers."""
    return _with_failure_rate(1.0)


def _by_invoice(result):
    grouped = {}
    for row in attempts(result):
        grouped.setdefault(row[0], []).append(row)
    return grouped


def test_a_recovered_failure_is_failed_attempts_followed_by_one_success_on_day_3_or_7(always_failing_cfg):
    _, result = paid(always_failing_cfg, [member(end_date=date(2023, 6, 14), end_reason="voluntary",
                                                 cancel_requested_date=date(2023, 5, 10))])

    invoices = _by_invoice(result)
    assert len(invoices) == 5
    for rows in invoices.values():
        invoice_date = rows[0][2]
        statuses = [r[5] for r in rows]
        assert rows[0][1:3] == (1, invoice_date)
        assert statuses in (["failed", "succeeded"], ["failed", "failed", "succeeded"])
        assert [r[1] for r in rows] == list(range(1, len(rows) + 1))
        assert [(r[2] - invoice_date).days for r in rows] in ([0, 3], [0, 3, 7])
        assert all(r[6] == Decimal("0.00") for r in rows if r[5] == "failed")
        assert statuses.count("succeeded") == 1
    assert invoices["INV0000001"][-1][6] == Decimal("88.90")  # the success pays the whole invoice


def test_a_success_dated_after_the_data_end_is_not_fabricated(always_failing_cfg):
    # The 2025-12-29 invoice fails; its first possible success (day +3) is 2026-01-01.
    _, result = paid(always_failing_cfg, [member(start_date=date(2025, 11, 29))])

    assert _by_invoice(result)["INV0000002"] == [
        ("INV0000002", 1, date(2025, 12, 29), "card", "charge", "failed", Decimal("0.00")),
    ]


def _population(cfg, persons, template):
    """`persons` memberships, one payment method each in turn (direct_debit, card, mb_way)."""
    methods = ("direct_debit", "card", "mb_way")
    rows = [member(person=i, payment_method=methods[i % 3], **template) for i in range(persons)]
    billing, result = paid(cfg, rows)
    method = {r["invoice_id"]: r["payment_method"] for r in result.payment.to_pylist()}
    first_status = {}
    for row in attempts(result):
        if row[1] == 1:
            first_status[row[0]] = row[5]
    return billing, result, method, first_status


def _band(rate, n):
    return 3 * (rate * (1 - rate) / n) ** 0.5


def test_retry_day_is_split_evenly_between_day_3_and_day_7(always_failing_cfg):
    _, result, *_ = _population(always_failing_cfg, 300, {"start_date": date(2023, 2, 1)})
    successes = [r for r in result.payment.to_pylist() if r["status"] == "succeeded"]
    recovered_on_day_3 = sum(1 for r in successes if r["attempt_number"] == 2)

    assert abs(recovered_on_day_3 / len(successes) - 0.5) <= _band(0.5, len(successes))


def test_non_first_invoices_fail_and_recover_at_the_conditional_rate(cfg_real):
    billing, _, method, first_status = _population(cfg_real, 300, {"start_date": date(2023, 2, 1)})
    rules = cfg_real.lifecycle
    recovery = rules.payment_recovery_rate
    non_first = [i for i in billing.invoice.to_pylist() if i["invoice_date"] != date(2023, 2, 1)]

    for m in rules.payment_methods:
        p = m.first_attempt_failure
        expected = p * recovery / (1 - p * (1 - recovery))  # q = p·r / (1 − t), t = p·(1 − r)
        ids = [i["invoice_id"] for i in non_first if method[i["invoice_id"]] == m.method]
        observed = sum(first_status[i] == "failed" for i in ids) / len(ids)
        assert abs(observed - expected) <= _band(expected, len(ids)), (m.method, observed, expected)


def test_first_invoices_fail_at_the_first_attempt_rate_and_always_recover(cfg_real):
    # One-invoice memberships: every invoice is a first invoice.
    template = {"start_date": date(2023, 2, 1), "end_date": date(2023, 2, 28), "end_reason": "voluntary",
                "cancel_requested_date": date(2023, 2, 1)}
    _, result, method, first_status = _population(cfg_real, 3000, template)
    rules = cfg_real.lifecycle
    final = {}
    for row in attempts(result):
        final[row[0]] = row[5]  # the last attempt's status

    assert set(final.values()) == {"succeeded"}  # no first invoice is ever written off
    for m in rules.payment_methods:
        ids = [i for i, name in method.items() if name == m.method]
        observed = sum(first_status[i] == "failed" for i in ids) / len(ids)
        assert abs(observed - m.first_attempt_failure) <= _band(m.first_attempt_failure, len(ids)), m.method


@pytest.fixture(scope="module")
def cfg_real():
    """The project config with its approved failure and recovery rates."""
    return load_config(CONFIG_PATH)


# --- refunds (§7): full refund of the first annual term's subscription line in cooling-off ----


def _refunds(result):
    return [r for r in result.payment.to_pylist() if r["payment_type"] == "refund"]


def _cooling_off(**overrides):
    return member(
        plan_id="P03",
        start_date=date(2023, 3, 1),
        end_date=date(2023, 3, 10),
        cancel_requested_date=date(2023, 3, 10),
        end_reason="voluntary",
        **overrides,
    )


def test_cooling_off_cancellation_refunds_the_subscription_line_and_keeps_the_joining_fee(cfg):
    billing, result = paid(cfg, [_cooling_off()])

    lines = {l["invoice_line_id"]: l for l in billing.invoice_line.to_pylist()}
    assert [(l["product_type"], l["amount"]) for l in lines.values()] == [
        ("joining_fee", Decimal("29.00")),
        ("subscription", Decimal("599.00")),
    ]
    assert attempts(result) == [
        ("INV0000001", 1, date(2023, 3, 1), "card", "charge", "succeeded", Decimal("628.00")),
        ("INV0000001", 1, date(2023, 3, 10), "card", "refund", "succeeded", Decimal("-599.00")),
    ]
    (refund,) = _refunds(result)
    assert lines[refund["invoice_line_id"]]["product_type"] == "subscription"


@pytest.mark.parametrize(
    "end_day, refunded",
    [(14, True), (15, False)],  # start 2023-03-01: end on day 13 is eligible, day 14 is not
)
def test_the_cooling_off_window_is_the_first_14_days(cfg, end_day, refunded):
    end = date(2023, 3, end_day)
    _, result = paid(
        cfg,
        [member(plan_id="P03", start_date=date(2023, 3, 1), end_date=end, cancel_requested_date=end,
                end_reason="voluntary")],
    )

    assert bool(_refunds(result)) is refunded


@pytest.mark.parametrize(
    "row",
    [
        # monthly plan: no refunds exist
        {"plan_id": "P01", "end_date": date(2023, 3, 10), "cancel_requested_date": date(2023, 3, 10)},
        # annual cancelled at the end of its term: renewal rule, no refund
        {"plan_id": "P03", "end_date": date(2024, 2, 29), "cancel_requested_date": date(2023, 12, 20)},
        # a payment failure is not a cancellation
        {"plan_id": "P03", "end_date": date(2023, 3, 10), "end_reason": "payment_failure"},
    ],
)
def test_other_endings_are_never_refunded(cfg, row):
    row = {"end_reason": "voluntary", "start_date": date(2023, 3, 1), **row}
    _, result = paid(cfg, [member(**row)])

    assert _refunds(result) == []


def test_a_rejoin_cooling_off_refunds_only_the_rejoins_subscription_line(cfg):
    billing, result = paid(
        cfg,
        [
            member(end_date=date(2023, 3, 14), end_reason="voluntary", cancel_requested_date=date(2023, 2, 10)),
            member(plan_id="P03", start_date=date(2023, 9, 1), end_date=date(2023, 9, 4),
                   cancel_requested_date=date(2023, 9, 4), end_reason="voluntary"),
        ],
    )

    (refund,) = _refunds(result)
    rejoin_invoice = [i for i in billing.invoice.to_pylist() if i["invoice_date"] == date(2023, 9, 1)][0]
    rejoin_lines = {l["invoice_line_id"]: l for l in billing.invoice_line.to_pylist()
                    if l["invoice_id"] == rejoin_invoice["invoice_id"]}
    assert refund["invoice_id"] == rejoin_invoice["invoice_id"]
    assert [l["product_type"] for l in rejoin_lines.values()] == ["joining_fee", "subscription"]  # fee charged
    assert rejoin_lines[refund["invoice_line_id"]]["product_type"] == "subscription"
    assert refund["amount"] == -rejoin_lines[refund["invoice_line_id"]]["amount"]


# --- a refund never precedes the collection it reverses (Task 5b, approved option C) -----------


def _cooling_off_in(cfg, *, cancelled_on, start=date(2023, 3, 1)):
    billing, result = paid(
        cfg,
        [member(plan_id="P03", start_date=start, end_date=cancelled_on, cancel_requested_date=cancelled_on,
                end_reason="voluntary")],
    )
    charges = [r for r in result.payment.to_pylist() if r["payment_type"] == "charge"]
    return billing, result, charges


def test_refund_is_dated_on_the_collection_day_when_the_charge_succeeds_after_the_cancellation(
    always_failing_cfg,
):
    # Cancelled the day after the start; the first attempt fails, so collection is on day +3 or +7.
    billing, result, charges = _cooling_off_in(always_failing_cfg, cancelled_on=date(2023, 3, 2))

    collected = [c for c in charges if c["status"] == "succeeded"]
    (refund,) = _refunds(result)
    assert len(collected) == 1 and collected[0]["attempt_date"] > date(2023, 3, 2)
    assert refund["attempt_date"] == collected[0]["attempt_date"]
    subscription = [l for l in billing.invoice_line.to_pylist() if l["product_type"] == "subscription"][0]
    assert refund["invoice_line_id"] == subscription["invoice_line_id"]
    assert refund["amount"] == -subscription["amount"] == Decimal("-599.00")
    assert collected[0]["amount"] == Decimal("628.00")  # the joining fee was collected and is kept


def test_refund_stays_on_the_cancellation_date_when_collection_came_first(always_failing_cfg):
    # Cancelled on day 10; every recovery (day +3 or +7) is already collected.
    _, result, charges = _cooling_off_in(always_failing_cfg, cancelled_on=date(2023, 3, 11))

    (refund,) = _refunds(result)
    collected = [c for c in charges if c["status"] == "succeeded"][0]["attempt_date"]
    assert collected < date(2023, 3, 11)
    assert refund["attempt_date"] == date(2023, 3, 11)


def test_no_refund_is_output_when_collection_would_fall_after_the_data_end(always_failing_cfg):
    # Annual term started 2025-12-29, cancelled 2025-12-30; the charge fails and its retries
    # fall on 2026-01-01 or later, so neither collection nor the refund is output.
    _, result, charges = _cooling_off_in(
        always_failing_cfg, cancelled_on=date(2025, 12, 30), start=date(2025, 12, 29)
    )

    assert _refunds(result) == []
    assert [(c["attempt_date"], c["status"]) for c in charges] == [(date(2025, 12, 29), "failed")]


# --- schema and deterministic IDs (Task 5b, slice 6) -------------------------------------------

DOCS_PATH = Path(__file__).resolve().parents[2] / "docs" / "business_rules.md"


def test_payment_columns_and_types_are_the_approved_ones(cfg):
    _, result = paid(cfg, [member(end_date=date(2023, 3, 14), end_reason="voluntary",
                                  cancel_requested_date=date(2023, 2, 10))])

    schema = result.payment.schema
    assert schema.names == [
        "payment_id",
        "invoice_id",
        "invoice_line_id",
        "attempt_number",
        "attempt_date",
        "payment_method",
        "payment_type",
        "status",
        "amount",
    ]
    assert [str(t) for t in schema.types] == [
        "string", "string", "string", "int32", "date32[day]", "string", "string", "string", "decimal128(10, 2)",
    ]
    assert [f.nullable for f in schema] == [False, False, True, False, False, False, False, False, False]


def test_payment_columns_match_the_documented_contract(cfg):
    documented = [
        line for line in DOCS_PATH.read_text(encoding="utf-8").splitlines() if line.startswith("- `payment`:")
    ][0]
    columns = documented.split(":", 1)[1].split(".")[0].replace("`", "").split(", ")
    _, result = paid(cfg, [member()])

    assert result.payment.column_names == [c.strip() for c in columns]


@pytest.fixture(scope="module")
def mixed_ledger(always_failing_cfg):
    """Many memberships whose retries and refunds interleave across invoice IDs and dates."""
    rows = []
    for i in range(12):
        day = date(2023, 1, 10 + i)
        rows.append(member(person=i, start_date=day))  # monthly, running
        if i % 3 == 0:  # annual cooling-off, cancelled between the start and day +9
            rows.append(member(person=100 + i, plan_id="P03", start_date=day, end_date=date(2023, 1, 11 + i + i % 9),
                               cancel_requested_date=date(2023, 1, 11 + i + i % 9), end_reason="voluntary"))
        if i % 4 == 0:  # a payment-failure ending: its failing invoice has three failed attempts
            rows.append(member(person=200 + i, start_date=day, end_date=date(2023, 3, 9 + i),
                               end_reason="payment_failure"))
    return paid(always_failing_cfg, rows)


def test_ids_are_unique_contiguous_and_follow_the_ledger_order(mixed_ledger):
    _, result = mixed_ledger
    rows = result.payment.to_pylist()

    assert [r["payment_id"] for r in rows] == [f"PAY{i:07d}" for i in range(1, len(rows) + 1)]
    # The slice 6 key (date, invoice, attempt) was revised in slice 7 to put charges before refunds.
    order = [(r["attempt_date"], r["invoice_id"], r["payment_type"], r["attempt_number"]) for r in rows]
    assert order == sorted(order)
    assert any(r["payment_type"] == "refund" for r in rows)
    assert any(r["status"] == "failed" for r in rows)


def test_a_same_day_refund_follows_the_charge_it_ties_with(cfg):
    # Cancelled on the start day: the first charge and the refund share date, invoice and attempt 1.
    billing, result = paid(
        cfg,
        [member(plan_id="P03", start_date=date(2023, 3, 1), end_date=date(2023, 3, 1),
                cancel_requested_date=date(2023, 3, 1), end_reason="voluntary")],
    )

    rows = result.payment.to_pylist()
    assert [(r["payment_id"], r["payment_type"]) for r in rows] == [("PAY0000001", "charge"), ("PAY0000002", "refund")]
    refund = rows[1]
    assert refund["invoice_id"] == "INV0000001" and refund["invoice_line_id"] is not None


def test_the_same_inputs_give_byte_identical_payment_files(cfg, tmp_path):
    from fitflow_gen.writer import write_tables

    rows = [member(plan_id="P03", start_date=date(2023, 3, 1), end_date=date(2023, 3, 1),
                   cancel_requested_date=date(2023, 3, 1), end_reason="voluntary"), member(person=1)]
    forced = _with_failure_rate(0.5)
    first = write_tables({"payment": paid(forced, rows)[1].payment}, tmp_path / "a")
    second = write_tables({"payment": paid(forced, rows)[1].payment}, tmp_path / "b")

    assert first[0].read_bytes() == second[0].read_bytes()


# --- slice 7 first step: charge rows sort before refund rows on the same date and invoice ------


def test_ledger_key_puts_charges_before_refunds_then_attempt_number(mixed_ledger):
    _, result = mixed_ledger
    rows = result.payment.to_pylist()

    order = [(r["attempt_date"], r["invoice_id"], r["payment_type"], r["attempt_number"]) for r in rows]
    assert order == sorted(order)
    assert [r["payment_id"] for r in rows] == [f"PAY{i:07d}" for i in range(1, len(rows) + 1)]


def test_a_refund_never_sorts_before_the_charge_that_collects_on_its_day(always_failing_cfg):
    # Twelve cooling-off cancellations on day +1: each first charge fails, so collection falls on
    # day +3 (attempt 2) or day +7 (attempt 3), and the refund is dated on that same day.
    rows = [
        member(person=i, plan_id="P03", start_date=date(2023, 3, 1), end_date=date(2023, 3, 2),
               cancel_requested_date=date(2023, 3, 2), end_reason="voluntary")
        for i in range(12)
    ]
    _, result = paid(always_failing_cfg, rows)

    ledger = result.payment.to_pylist()
    refunds = [r for r in ledger if r["payment_type"] == "refund"]
    assert len(refunds) == 12
    collecting_attempts = set()
    for refund in refunds:
        collecting = [r for r in ledger if r["invoice_id"] == refund["invoice_id"]
                      and r["payment_type"] == "charge" and r["status"] == "succeeded"][0]
        collecting_attempts.add(collecting["attempt_number"])
        assert collecting["attempt_date"] == refund["attempt_date"]  # same day
        assert collecting["payment_id"] < refund["payment_id"], collecting["attempt_number"]
    assert collecting_attempts == {2, 3}  # both collection days are covered


def test_same_day_attempt_1_charge_sorts_before_the_refund(cfg):
    _, result = paid(
        cfg,
        [member(plan_id="P03", start_date=date(2023, 3, 1), end_date=date(2023, 3, 1),
                cancel_requested_date=date(2023, 3, 1), end_reason="voluntary")],
    )

    assert [(r["payment_type"], r["attempt_number"]) for r in result.payment.to_pylist()] == [
        ("charge", 1),
        ("refund", 1),
    ]


# --- slice 7: blocked intervals, in memory only ------------------------------------------------


def intervals(result):
    return [
        (r["membership_id"], r["invoice_id"], r["blocked_from"], r["blocked_until"])
        for r in result.blocked_intervals.to_pylist()
    ]


def test_blocked_interval_schema_is_the_approved_one(cfg):
    _, result = paid(cfg, [member()])

    schema = result.blocked_intervals.schema
    assert schema.names == ["membership_id", "invoice_id", "blocked_from", "blocked_until"]
    assert [str(t) for t in schema.types] == ["string", "string", "date32[day]", "date32[day]"]
    assert [f.nullable for f in schema] == [False, False, False, False]


def test_clean_charges_and_refunds_alone_have_no_blocked_interval(cfg):
    _, result = paid(cfg, [_cooling_off(), member(person=1, start_date=date(2023, 4, 1))])

    assert _refunds(result)
    assert result.blocked_intervals.num_rows == 0


def test_a_recovered_invoice_is_blocked_from_the_first_failure_to_the_day_before_the_success(always_failing_cfg):
    rows = [member(person=i, start_date=date(2023, 2, 1), end_date=date(2023, 2, 28), end_reason="voluntary",
                   cancel_requested_date=date(2023, 2, 1)) for i in range(40)]
    _, result = paid(always_failing_cfg, rows)

    ledger = result.payment.to_pylist()
    blocked = intervals(result)
    assert len(blocked) == 40  # one per invoice with a failed attempt
    lengths = set()
    for membership_id, invoice_id, start, until in blocked:
        charges = [r for r in ledger if r["invoice_id"] == invoice_id and r["payment_type"] == "charge"]
        success = [r["attempt_date"] for r in charges if r["status"] == "succeeded"][0]
        assert start == min(r["attempt_date"] for r in charges if r["status"] == "failed")
        assert until == success - timedelta(days=1)  # the retry day itself is not blocked
        lengths.add((until - start).days + 1)
    assert lengths == {3, 7}  # recovered on day +3 or day +7


@pytest.mark.parametrize("failing_billing_date", [date(2025, 12, 24), date(2025, 12, 25), date(2025, 12, 29)])
def test_an_unresolved_failure_is_blocked_until_the_data_end(cfg, failing_billing_date):
    # Third attempt on 2025-12-31 (12-24), on 2026-01-01 (12-25), or well after (12-29).
    start = date(failing_billing_date.year, failing_billing_date.month - 1, failing_billing_date.day)
    _, result = paid(cfg, [member(start_date=start, unresolved_failure_date=failing_billing_date)])

    assert intervals(result) == [("MS0000001", "INV0000002", failing_billing_date, date(2025, 12, 31))]


def test_a_recovery_dated_after_the_data_end_is_blocked_until_the_data_end(always_failing_cfg):
    # Each 2025-12-26 invoice fails; its success is on 2025-12-29 (day +3) or 2026-01-02 (day +7).
    rows = [member(person=i, start_date=date(2025, 11, 26)) for i in range(40)]
    _, result = paid(always_failing_cfg, rows)

    ledger = result.payment.to_pylist()
    second = [t for t in intervals(result) if t[2] == date(2025, 12, 26)]
    assert len(second) == 40
    dropped = 0
    for _, invoice_id, _, until in second:
        success = [r["attempt_date"] for r in ledger if r["invoice_id"] == invoice_id and r["status"] == "succeeded"]
        if success:
            assert until == success[0] - timedelta(days=1) == date(2025, 12, 28)
        else:
            assert until == date(2025, 12, 31)  # no collection is published within the period
            dropped += 1
    assert 0 < dropped < 40  # both outcomes occur


def test_a_written_off_invoice_ends_on_the_membership_end_which_precedes_its_start(cfg):
    _, result = paid(cfg, [member(end_date=date(2023, 3, 14), end_reason="payment_failure")])

    # The failing invoice is dated the day after the backdated end: an empty interval (until < from).
    assert intervals(result) == [("MS0000001", "INV0000003", date(2023, 3, 15), date(2023, 3, 14))]


def test_written_off_and_unresolved_are_told_apart_by_outcome_not_by_missing_success(cfg):
    _, result = paid(
        cfg,
        [
            member(person=0, start_date=date(2023, 1, 15), end_date=date(2023, 2, 14), end_reason="payment_failure"),
            member(person=1, start_date=date(2025, 11, 25), unresolved_failure_date=date(2025, 12, 25)),
        ],
    )

    by_membership = {t[0]: t for t in intervals(result)}
    written_off = by_membership["MS0000001"]
    unresolved = by_membership["MS0000002"]
    assert written_off[3] == date(2023, 2, 14) < written_off[2]  # membership end_date
    assert unresolved[3] == date(2025, 12, 31)
    # Both have failed attempts and no success, yet they end differently.
    for _, invoice_id, _, _ in (written_off, unresolved):
        statuses = {r["status"] for r in result.payment.to_pylist() if r["invoice_id"] == invoice_id}
        assert statuses == {"failed"}


def test_blocked_intervals_are_not_part_of_the_published_payment_output(cfg, tmp_path):
    from fitflow_gen.writer import write_tables

    _, result = paid(cfg, [member(end_date=date(2023, 3, 14), end_reason="payment_failure")])
    (path,) = write_tables({"payment": result.payment}, tmp_path)

    import pyarrow.parquet as pq

    published = pq.read_table(path).column_names
    assert not {"blocked_from", "blocked_until"} & set(published)
    assert result.payment.column_names == published
    assert [f.name for f in dataclasses.fields(result)] == ["payment", "blocked_intervals"]
