"""Validate a generated dataset from its published Parquet files (G3 evidence).

SYNTHETIC DATA: the files describe a fictional gym chain.

Reads the nine tables in --data and the configuration, and recomputes every acceptance
criterion from the published columns only: no internal generator field (true check-out,
duplicate flag, blocked intervals) is used. The occupancy calculation here is written
independently of `fitflow_gen.reference_occupancy`. A failed check is reported, never repaired.

Not checked here because they need internal fields (covered by the test suite instead):
payment-block days without visits, the duplicate bound on the eligible population, and that
duplicates inherit the check-out of their original.

Run: python scripts/validate_dataset.py [--config PATH] [--data DIR] [--report FILE]
Exit code 1 if any check fails.
"""

from __future__ import annotations

import argparse
import hashlib
import math
import sys
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pyarrow.parquet as pq

from fitflow_gen.config import GeneratorConfig, load_config
from fitflow_gen.dates import is_weekend_hours_day, month_end, months_between, opening_hours

TABLES = ("club", "plan", "plan_price", "member", "membership", "invoice", "invoice_line", "payment", "visit")
PRIMARY_KEY = {
    "club": "club_id",
    "plan": "plan_id",
    "member": "member_id",
    "membership": "membership_id",
    "invoice": "invoice_id",
    "invoice_line": "invoice_line_id",
    "payment": "payment_id",
    "visit": "visit_id",
}
FOREIGN_KEYS = (  # (table, column, parent table)
    ("plan_price", "plan_id", "plan"),
    ("member", "home_club_id", "club"),
    ("membership", "member_id", "member"),
    ("membership", "plan_id", "plan"),
    ("invoice", "member_id", "member"),
    ("invoice", "membership_id", "membership"),
    ("invoice_line", "invoice_id", "invoice"),
    ("payment", "invoice_id", "invoice"),
    ("payment", "invoice_line_id", "invoice_line"),
    ("visit", "member_id", "member"),
    ("visit", "club_id", "club"),
)
NULLABLE = {
    ("plan_price", "valid_to"),
    ("membership", "cancel_requested_date"),
    ("membership", "end_date"),
    ("membership", "end_reason"),
    ("payment", "invoice_line_id"),
    ("visit", "check_out_at"),
}
DEDUPE_WINDOW_SECONDS = 120
DUPLICATE_SHARE = 0.01
MISSING_SHARE = 0.02
BOUND_SDS = 4
FREQUENCY = (1.78, 1.82)
PEAK = (0.85, 0.95)
CHURN = (0.035, 0.045)
GRACE_DAYS = 30
LEAVING = {"voluntary", "payment_failure"}
HOUR = 3600


class Report:
    def __init__(self) -> None:
        self.rows: list[tuple[str, str, str, bool]] = []

    def check(self, name: str, expected: str, observed, passed: bool) -> None:
        self.rows.append((name, expected, str(observed), bool(passed)))

    @property
    def failed(self) -> list[str]:
        return [name for name, _e, _o, ok in self.rows if not ok]


def _seconds(t: time) -> int:
    return t.hour * HOUR + t.minute * 60 + t.second


def _second_of_day(moment: datetime) -> int:
    return moment.hour * HOUR + moment.minute * 60 + moment.second


def check_structure(report: Report, data: Path, tables: dict) -> None:
    files = sorted(p.stem for p in data.glob("*.parquet"))
    report.check("Nine Parquet files", ", ".join(sorted(TABLES)), ", ".join(files), files == sorted(TABLES))
    unlabelled = [
        name for name in TABLES if (pq.read_schema(data / f"{name}.parquet").metadata or {}).get(b"synthetic") != b"true"
    ]
    report.check("Every file is labelled synthetic", "none unlabelled", unlabelled or "none", not unlabelled)
    nulls = [
        f"{name}.{column}"
        for name, table in tables.items()
        for column in table.column_names
        if (name, column) not in NULLABLE and table.column(column).null_count
    ]
    report.check("No nulls outside the permitted columns", "none", nulls or "none", not nulls)
    repeated = [
        name for name, key in PRIMARY_KEY.items() if len(set(tables[name].column(key).to_pylist())) != tables[name].num_rows
    ]
    report.check("Primary keys are unique", "none repeated", repeated or "none", not repeated)
    orphans = []
    for name, column, parent in FOREIGN_KEYS:
        known = set(tables[parent].column(PRIMARY_KEY[parent]).to_pylist())
        missing = sum(v is not None and v not in known for v in tables[name].column(column).to_pylist())
        if missing:
            orphans.append(f"{name}.{column}: {missing}")
    report.check("Every foreign key has a parent row", "none orphaned", orphans or "none", not orphans)


def check_memberships(report: Report, cfg: GeneratorConfig, tables: dict) -> dict[str, list[dict]]:
    spells: dict[str, list[dict]] = defaultdict(list)
    for row in tables["membership"].to_pylist():
        spells[row["member_id"]].append(row)
    overlaps = inverted = 0
    for rows in spells.values():
        rows.sort(key=lambda r: r["start_date"])
        inverted += sum(r["end_date"] is not None and r["end_date"] < r["start_date"] for r in rows)
        overlaps += sum(a["end_date"] is None or a["end_date"] >= b["start_date"] for a, b in zip(rows, rows[1:]))
    report.check("No overlapping memberships for a member", "0", overlaps, overlaps == 0)
    report.check("No membership ends before it starts", "0", inverted, inverted == 0)
    ended = sum((r["end_date"] is None) != (r["end_reason"] is None) for rows in spells.values() for r in rows)
    report.check("end_date and end_reason are set together", "0 mismatches", ended, ended == 0)

    home = dict(zip(tables["member"].column("member_id").to_pylist(), tables["member"].column("home_club_id").to_pylist()))
    opened = {c.club_id: c.open_date for c in cfg.clubs}
    early = sum(rows[0]["start_date"] < opened[home[m]] for m, rows in spells.items())
    report.check("No membership starts before its home club opens", "0", early, early == 0)
    return spells


def check_billing(report: Report, tables: dict) -> None:
    membership = {r["membership_id"]: r for r in tables["membership"].to_pylist()}
    wrong_member = sum(membership[r["membership_id"]]["member_id"] != r["member_id"] for r in tables["invoice"].to_pylist())
    report.check("Invoice member matches its membership's member", "0 mismatches", wrong_member, wrong_member == 0)
    lines = tables["invoice_line"].to_pylist()
    invoiced = {r["invoice_id"] for r in lines}
    without_lines = tables["invoice"].num_rows - len(invoiced)
    report.check("Every invoice has at least one line", "0 without", without_lines, without_lines == 0)
    bad_lines = sum(r["period_end"] < r["period_start"] or r["amount"] < 0 for r in lines)
    report.check("Invoice lines have valid periods and non-negative amounts", "0", bad_lines, bad_lines == 0)

    billed: dict[str, object] = defaultdict(int)
    for r in lines:
        billed[r["invoice_id"]] += r["amount"]
    collected: dict[str, object] = defaultdict(int)
    bad_payments = 0
    attempts = Counter()
    for r in tables["payment"].to_pylist():
        if r["payment_type"] == "charge":
            attempts[r["invoice_id"]] += 1
            if r["status"] == "succeeded":
                collected[r["invoice_id"]] += r["amount"]
            bad_payments += r["status"] == "failed" and r["amount"] != 0
        else:
            bad_payments += r["amount"] >= 0 or r["invoice_line_id"] is None
    report.check("Failed attempts carry 0 and refunds are negative with a line", "0 violations", bad_payments, bad_payments == 0)
    over_attempts = sum(n > 3 for n in attempts.values())
    report.check("At most three charge attempts per invoice", "0 above", over_attempts, over_attempts == 0)
    mismatched = sum(amount != billed[invoice] for invoice, amount in collected.items())
    report.check("A collected invoice is collected for exactly its billed amount", "0 mismatches", mismatched, mismatched == 0)


def deduplicate(visits: list[dict]) -> tuple[list[dict], list[int]]:
    """Kept visits and the offsets (seconds) of the dropped scans: SQL LAG over raw scans per member and club."""
    visits = sorted(visits, key=lambda r: (r["member_id"], r["club_id"], r["check_in_at"]))
    kept, offsets, previous = [], [], None
    for row in visits:
        same = previous is not None and previous["member_id"] == row["member_id"] and previous["club_id"] == row["club_id"]
        gap = (row["check_in_at"] - previous["check_in_at"]).total_seconds() if same else None
        if gap is None or gap > DEDUPE_WINDOW_SECONDS:
            kept.append(row)
        else:
            offsets.append(int(gap))
            if row["check_out_at"] != previous["check_out_at"]:
                offsets.append(-1)  # marker: a dropped scan whose check-out differs from the scan before it
        previous = row
    return kept, offsets


def check_visit_rules(report: Report, cfg: GeneratorConfig, tables: dict, spells: dict, originals: list[dict]) -> None:
    clubs = {c.club_id: c for c in cfg.clubs}
    home = dict(zip(tables["member"].column("member_id").to_pylist(), tables["member"].column("home_club_id").to_pylist()))
    plans = {r["plan_id"]: r for r in tables["plan"].to_pylist()}
    window = tuple(_seconds(t) for t in cfg.attendance.off_peak_weekday_window)
    no_contract = closed = outside = wrong_club = off_peak = inverted = 0
    for v in originals:
        day = v["check_in_at"].date()
        spell = next(
            (s for s in spells[v["member_id"]] if s["start_date"] <= day and (s["end_date"] is None or s["end_date"] >= day)),
            None,
        )
        if spell is None:
            no_contract += 1
            continue
        hours = opening_hours(clubs[v["club_id"]], day, cfg)
        if hours is None:
            closed += 1
            continue
        start, end = _seconds(hours[0]), _seconds(hours[1])
        second = _second_of_day(v["check_in_at"])
        out = v["check_out_at"]
        outside += not start <= second < end or (out is not None and (out.date() != day or _second_of_day(out) > end))
        inverted += out is not None and out < v["check_in_at"]
        plan = plans[spell["plan_id"]]
        wrong_club += v["club_id"] != home[v["member_id"]] and plan["access_scope"] != "all_clubs"
        if plan["off_peak_only"] and not is_weekend_hours_day(day, cfg):
            off_peak += not window[0] <= second < window[1]
    report.check("Visits fall inside an active membership", "0 outside", no_contract, no_contract == 0)
    report.check("No visit on a closed day or before the club opened (C04: 2024-09-01)", "0", closed, closed == 0)
    report.check("Check-in and check-out are inside opening hours", "0 outside", outside, outside == 0)
    report.check("No check-out before its check-in", "0", inverted, inverted == 0)
    report.check("Only Premium (all_clubs) members visit another club", "0 violations", wrong_club, wrong_club == 0)
    report.check("Off-peak plans check in inside the off-peak window on weekdays", "0 violations", off_peak, off_peak == 0)


def reference_occupancy(cfg: GeneratorConfig, originals: list[dict]) -> tuple[dict, dict, int]:
    """(club, hour slot) -> overlap seconds, the club medians and the number of imputed check-outs."""
    clubs = {c.club_id: c for c in cfg.clubs}
    durations: dict[str, list[int]] = defaultdict(list)
    for v in originals:
        if v["check_out_at"] is not None:
            durations[v["club_id"]].append(int((v["check_out_at"] - v["check_in_at"]).total_seconds()))
    medians = {}
    for club, values in durations.items():
        values.sort()
        n = len(values)
        medians[club] = math.floor((values[(n - 1) // 2] + values[n // 2]) / 2)  # PERCENTILE_CONT(0.5), floored
    occupancy: dict[tuple[str, datetime], int] = defaultdict(int)
    imputed = 0
    for v in originals:
        start, end = v["check_in_at"], v["check_out_at"]
        if end is None:
            imputed += 1
            close = datetime.combine(start.date(), opening_hours(clubs[v["club_id"]], start.date(), cfg)[1])
            end = min(start + timedelta(seconds=medians[v["club_id"]]), close)
        slot = start.replace(minute=0, second=0)
        while slot < end:
            upper = slot + timedelta(hours=1)
            occupancy[(v["club_id"], slot)] += int((min(end, upper) - max(start, slot)).total_seconds())
            slot = upper
    return occupancy, medians, imputed


def check_attendance(report: Report, cfg: GeneratorConfig, tables: dict, spells: dict) -> dict:
    raw = tables["visit"].to_pylist()
    originals, offsets = deduplicate(raw)
    duplicates = [o for o in offsets if o >= 0]
    n = len(originals)

    active_days = 0
    for rows in spells.values():
        for r in rows:
            first = max(r["start_date"], cfg.period_start)
            last = min(r["end_date"] or cfg.period_end, cfg.period_end)
            active_days += max(0, (last - first).days + 1)
    frequency = n / (active_days / 7)
    report.check(
        "Weekly frequency (deduplicated visits / active member-days x 7)",
        f"{FREQUENCY[0]} to {FREQUENCY[1]} inclusive",
        f"{frequency:.4f} ({n:,} visits, {active_days:,} member-days)",
        FREQUENCY[0] <= frequency <= FREQUENCY[1],
    )

    check_visit_rules(report, cfg, tables, spells, originals)

    share = len(duplicates) / n
    bound = BOUND_SDS * math.sqrt(n * DUPLICATE_SHARE * (1 - DUPLICATE_SHARE))
    report.check(
        "Duplicate scans (dropped by the 120 s rule), about 1% of original visits",
        f"|count - {n * DUPLICATE_SHARE:,.0f}| <= {bound:,.0f} (4 sd; the test suite applies the exact eligible-population bound)",
        f"{len(duplicates):,} ({share:.4%})",
        abs(len(duplicates) - n * DUPLICATE_SHARE) <= bound,
    )
    low, high = (min(duplicates), max(duplicates)) if duplicates else (0, 0)
    report.check("Duplicate offsets", "1 to 120 seconds", f"{low} to {high}", 1 <= low and high <= DEDUPE_WINDOW_SECONDS)
    differing = offsets.count(-1)
    report.check("A duplicate carries the check-out of its original", "0 differing", differing, differing == 0)

    missing = sum(v["check_out_at"] is None for v in originals)
    bound = BOUND_SDS * math.sqrt(n * MISSING_SHARE * (1 - MISSING_SHARE))
    report.check(
        "Missing check-outs among original visits, probability 2%",
        f"|count - {n * MISSING_SHARE:,.0f}| <= {bound:,.0f} (4 sd)",
        f"{missing:,} ({missing / n:.4%})",
        abs(missing - n * MISSING_SHARE) <= bound,
    )

    occupancy, medians, imputed = reference_occupancy(cfg, originals)
    report.check("Imputed check-outs equal the missing ones", f"{missing:,}", f"{imputed:,}", imputed == missing)
    capacity = {c.club_id: c.max_safe_occupancy for c in cfg.clubs}
    breaches = sum(seconds >= capacity[club] * HOUR for (club, _slot), seconds in occupancy.items())
    report.check("Reference occupancy hours at or above capacity", "0", breaches, breaches == 0)
    peaks = {}
    for club in capacity:
        slot, seconds = max(((s, sec) for (c, s), sec in occupancy.items() if c == club), key=lambda item: item[1])
        peak = seconds / (capacity[club] * HOUR)
        peaks[club] = peak
        report.check(
            f"Reference peak occupancy {club}",
            f"{PEAK[0]:.0%} to {PEAK[1]:.0%} inclusive",
            f"{peak:.2%} at {slot:%Y-%m-%d %H:%M} (median duration {medians[club]} s)",
            PEAK[0] <= peak <= PEAK[1],
        )
    return {"raw": len(raw), "originals": n, "duplicates": len(duplicates), "missing": missing}


def _active(spell: dict, day: date) -> bool:
    return spell["start_date"] <= day and (spell["end_date"] is None or spell["end_date"] >= day)


def check_members(report: Report, cfg: GeneratorConfig, tables: dict, spells: dict) -> None:
    home = dict(zip(tables["member"].column("member_id").to_pylist(), tables["member"].column("home_club_id").to_pylist()))
    for club in cfg.clubs:
        young = club.open_date > cfg.period_start
        months = months_between(date(2025, 7, 1), date(2025, 12, 1)) if young else months_between(cfg.period_start, cfg.period_end)
        tolerance = 0.15 if young else 0.10
        mine = [rows for member, rows in spells.items() if home[member] == club.club_id]
        average = sum(sum(any(_active(s, month_end(m)) for s in rows) for rows in mine) for m in months) / len(months)
        ratio = average / club.steady_state_members
        report.check(
            f"Active members {club.club_id} (month-end average, {'Jul-Dec 2025' if young else '2023-2025'})",
            f"{club.steady_state_members} +/- {tolerance:.0%}",
            f"{average:,.1f} (ratio {ratio:.4f})",
            abs(ratio - 1) <= tolerance,
        )
    eligible = churned = 0
    for rows in spells.values():
        for month in months_between(cfg.period_start, date(2025, 11, 30)):  # December 2025 is provisional
            previous_end = month - timedelta(days=1)
            current = next((i for i, s in enumerate(rows) if _active(s, previous_end)), None)
            if current is None:
                continue
            last = current
            while rows[last]["end_reason"] == "plan_change":
                last += 1
            end = rows[last]["end_date"]
            eligible += 1
            churned += bool(
                rows[last]["end_reason"] in LEAVING
                and month <= end <= month_end(month)
                and not (last + 1 < len(rows) and (rows[last + 1]["start_date"] - end).days <= GRACE_DAYS)
            )
    rate = churned / eligible
    report.check(
        "Chain monthly churn (member level, 30-day grace, Jan 2023 to Nov 2025)",
        f"{CHURN[0]:.1%} to {CHURN[1]:.1%}",
        f"{rate:.4%} ({churned:,} of {eligible:,} member-months)",
        CHURN[0] <= rate <= CHURN[1],
    )


def render(report: Report, cfg_path: Path, data: Path, cfg: GeneratorConfig, tables: dict, visits: dict) -> str:
    lines = [
        "# FitFlow dataset validation report",
        "",
        "> **Synthetic data.** FitFlow is a fictional gym chain. Produced by `scripts/validate_dataset.py`",
        "> from the published Parquet files only; rerun it to reproduce every number below.",
        "",
        f"- Configuration: `{cfg_path.as_posix()}` (sha256 `{hashlib.sha256(cfg_path.read_bytes()).hexdigest()}`), seed `{cfg.seed}`",
        f"- Result: **{'PASS' if not report.failed else 'FAIL'}** ({len(report.rows) - len(report.failed)} of {len(report.rows)} checks passed)",
        "",
        "## Checks",
        "",
        "| Check | Expected | Observed | Result |",
        "|---|---|---|---|",
    ]
    lines += [f"| {name} | {expected} | {observed} | {'PASS' if ok else '**FAIL**'} |" for name, expected, observed, ok in report.rows]
    lines += [
        "",
        "## Visit counts",
        "",
        f"Published scans {visits['raw']:,}; original visits after deduplication {visits['originals']:,}; "
        f"duplicate scans {visits['duplicates']:,}; original visits without a check-out {visits['missing']:,}.",
        "",
        "## Data inventory",
        "",
        "| Table | Rows | sha256 of the Parquet file |",
        "|---|---|---|",
    ]
    lines += [
        f"| `{name}` | {tables[name].num_rows:,} | `{hashlib.sha256((data / f'{name}.parquet').read_bytes()).hexdigest()}` |"
        for name in TABLES
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("config/generator.yaml"))
    parser.add_argument("--data", type=Path, default=Path("data/raw"))
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()

    cfg = load_config(args.config)
    absent = [name for name in TABLES if not (args.data / f"{name}.parquet").exists()]
    if absent:
        print(f"missing tables in {args.data}: {absent}", file=sys.stderr)
        return 1
    tables = {name: pq.read_table(args.data / f"{name}.parquet") for name in TABLES}
    report = Report()
    check_structure(report, args.data, tables)
    spells = check_memberships(report, cfg, tables)
    check_billing(report, tables)
    check_members(report, cfg, tables, spells)
    visits = check_attendance(report, cfg, tables, spells)
    text = render(report, args.config, args.data, cfg, tables, visits)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text, encoding="utf-8", newline="\n")
    print(text)
    return 1 if report.failed else 0


if __name__ == "__main__":
    sys.exit(main())
