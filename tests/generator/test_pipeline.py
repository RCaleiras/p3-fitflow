from collections import defaultdict
from datetime import timedelta
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from fitflow_gen.config import load_config
from fitflow_gen.pipeline import build_raw_tables
from fitflow_gen.writer import write_tables

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "generator.yaml"


@pytest.fixture(scope="module")
def cfg():
    return load_config(CONFIG_PATH)


def test_raw_output_has_reference_member_billing_and_visit_tables_only(cfg):
    assert sorted(build_raw_tables(cfg)) == [
        "club",
        "invoice",
        "invoice_line",
        "member",
        "membership",
        "payment",
        "plan",
        "plan_price",
        "visit",
    ]


def test_same_seed_writes_byte_identical_parquet(cfg, tmp_path):
    first = write_tables(build_raw_tables(cfg), tmp_path / "first")
    second = write_tables(build_raw_tables(cfg), tmp_path / "second")

    assert [p.name for p in first] == [p.name for p in second]
    for a, b in zip(first, second):
        assert a.read_bytes() == b.read_bytes(), a.name


def test_no_published_table_exposes_the_internal_unresolved_failure_date(cfg):
    for name, table in build_raw_tables(cfg).items():
        assert "unresolved_failure_date" not in table.column_names, name


def test_no_published_table_exposes_the_internal_decline_start(cfg, tmp_path):
    for path in write_tables(build_raw_tables(cfg), tmp_path):
        assert "decline_start" not in pq.read_table(path).column_names, path.name


# --- Task 5b slice 8: payments wired in, blocked intervals kept in memory ----------------------


@pytest.fixture(scope="module")
def generated(cfg):
    from fitflow_gen import pipeline

    return pipeline.build_generated(cfg)


@pytest.fixture(scope="module")
def raw(generated):
    return generated.raw_tables


def test_blocked_intervals_are_available_in_memory_and_absent_from_every_published_file(generated, tmp_path):
    intervals = generated.blocked_intervals

    assert intervals.schema.names == ["membership_id", "invoice_id", "blocked_from", "blocked_until"]
    assert intervals.num_rows > 0
    assert "blocked_intervals" not in generated.raw_tables
    for path in write_tables(generated.raw_tables, tmp_path):
        columns = pq.read_table(path).column_names
        assert not [c for c in columns if c.startswith("blocked")], path.name


def test_two_builds_give_identical_payments_and_blocked_intervals(cfg, generated):
    from fitflow_gen import pipeline

    again = pipeline.build_generated(cfg)

    assert again.raw_tables["payment"].equals(generated.raw_tables["payment"])
    assert again.blocked_intervals.equals(generated.blocked_intervals)


def test_pipeline_payments_equal_the_directly_built_ledger(cfg, generated):
    from fitflow_gen.acquisition import generate_joins
    from fitflow_gen.billing import build_billing_tables
    from fitflow_gen.lifecycle import simulate_lifecycle
    from fitflow_gen.members import build_member_tables
    from fitflow_gen.payments import build_payment_tables

    joins = generate_joins(cfg)
    lifecycle = simulate_lifecycle(cfg, joins)
    members = build_member_tables(cfg, joins, lifecycle)
    billing = build_billing_tables(cfg, lifecycle.memberships, members.internal)
    direct = build_payment_tables(cfg, lifecycle.memberships, members.internal, billing)

    assert generated.raw_tables["payment"].equals(direct.payment)
    assert generated.blocked_intervals.equals(direct.blocked_intervals)
    assert generated.raw_tables["invoice"].equals(billing.invoice)


def _attempts_by_invoice(raw):
    grouped = defaultdict(list)
    for row in raw["payment"].to_pylist():
        grouped[row["invoice_id"]].append(row)
    return grouped


def _charge_outcomes(rows):
    charges = [r for r in rows if r["payment_type"] == "charge"]
    failed = [r for r in charges if r["status"] == "failed"]
    return failed, [r for r in charges if r["status"] == "succeeded"]


def test_written_off_invoices_match_payment_failure_endings_one_to_one(raw):
    written_off = set()
    for invoice_id, rows in _attempts_by_invoice(raw).items():
        failed, succeeded = _charge_outcomes(rows)
        if len(failed) == 3 and not succeeded:
            written_off.add(invoice_id)
    memberships = {m["membership_id"]: m for m in raw["membership"].to_pylist()}
    expected = {
        inv["invoice_id"]
        for inv in raw["invoice"].to_pylist()
        if memberships[inv["membership_id"]]["end_reason"] == "payment_failure"
        and memberships[inv["membership_id"]]["end_date"] + timedelta(days=1) == inv["invoice_date"]
    }

    assert written_off == expected
    assert len(written_off) > 1000


def test_no_attempt_or_refund_is_dated_after_the_data_end(cfg, raw):
    assert max(r["attempt_date"] for r in raw["payment"].to_pylist()) <= cfg.period_end


def test_every_invoice_is_collected_written_off_or_provisional_from_payments_alone(cfg, raw):
    totals = defaultdict(int)
    for line in raw["invoice_line"].to_pylist():
        totals[line["invoice_id"]] += line["amount"]
    dates = {i["invoice_id"]: i["invoice_date"] for i in raw["invoice"].to_pylist()}
    grouped = _attempts_by_invoice(raw)
    counts = {"collected": 0, "written_off": 0, "provisional": 0}

    for invoice_id, total in totals.items():
        failed, succeeded = _charge_outcomes(grouped[invoice_id])
        if succeeded:
            counts["collected"] += 1
            assert [s["amount"] for s in succeeded] == [total], invoice_id  # pays the invoice to the cent
        elif len(failed) == 3:
            counts["written_off"] += 1
        else:  # retries still pending at the data end: billed, unpaid, not yet recognised
            counts["provisional"] += 1
            assert dates[invoice_id] + timedelta(days=7) > cfg.period_end, invoice_id
        assert all(f["amount"] == 0 for f in failed)
    assert sum(counts.values()) == len(totals)
    assert counts["provisional"] > 0


def test_refunds_net_their_subscription_line_to_zero_and_never_touch_the_joining_fee(raw):
    lines = {l["invoice_line_id"]: l for l in raw["invoice_line"].to_pylist()}
    refunds = [r for r in raw["payment"].to_pylist() if r["payment_type"] == "refund"]

    assert refunds
    for refund in refunds:
        line = lines[refund["invoice_line_id"]]
        assert line["product_type"] == "subscription"
        assert line["invoice_id"] == refund["invoice_id"]
        assert line["amount"] + refund["amount"] == 0


def _three_se(rate, n):
    return 3 * (rate * (1 - rate) / n) ** 0.5


def test_first_attempt_failure_and_recovery_rates_are_within_three_standard_errors(cfg, raw):
    rules = cfg.lifecycle
    start = {m["membership_id"]: m["start_date"] for m in raw["membership"].to_pylist()}
    invoices = {i["invoice_id"]: i for i in raw["invoice"].to_pylist()}
    stats = defaultdict(lambda: defaultdict(int))

    for invoice_id, rows in _attempts_by_invoice(raw).items():
        charges = sorted((r for r in rows if r["payment_type"] == "charge"), key=lambda r: r["attempt_number"])
        inv = invoices[invoice_id]
        first = start[inv["membership_id"]] == inv["invoice_date"]
        failed, succeeded = _charge_outcomes(rows)
        s = stats[charges[0]["payment_method"]]
        s["invoices"] += 1
        if charges[0]["status"] == "failed":
            s["failed_first"] += 1
            resolved = bool(succeeded) or len(failed) == 3
            if resolved and not first:
                s["later_resolved"] += 1
                s["later_recovered"] += bool(succeeded)
            if first and len(failed) == 3:
                s["first_invoice_written_off"] += 1

    print()
    for m in rules.payment_methods:
        s = stats[m.method]
        n, failed = s["invoices"], s["failed_first"]
        rate, band = failed / n, _three_se(m.first_attempt_failure, n)
        r_n, r_rate = s["later_resolved"], s["later_recovered"] / s["later_resolved"]
        r_band = _three_se(rules.payment_recovery_rate, r_n)
        print(
            f"{m.method:13} first-attempt failure {rate:.4f} ({failed}/{n}) target "
            f"{m.first_attempt_failure:.4f} ±{band:.4f} | recovery {r_rate:.3f} "
            f"({s['later_recovered']}/{r_n}) target {rules.payment_recovery_rate:.2f} ±{r_band:.3f}"
        )
        assert abs(rate - m.first_attempt_failure) <= band, m.method
        assert abs(r_rate - rules.payment_recovery_rate) <= r_band, m.method
        assert s["first_invoice_written_off"] == 0, m.method  # first-invoice failures always recover
