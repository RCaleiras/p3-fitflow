"""Export the dashboard marts from BigQuery to checked CSV files for Tableau Public.

Every table is read and checked (exact column list, row count equal to COUNT(*))
before any file is written. The files are written to a staging folder and then
moved into place; if a move fails, the previous files are put back. Rows are
ordered by the grain of each table: identical data gives identical files.

Synthetic data only: FitFlow is a fictional gym chain.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import os
import shutil
import subprocess
import sys
from collections.abc import Iterable, Sequence
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

from google.api_core.exceptions import GoogleAPIError
from google.auth.exceptions import GoogleAuthError
from google.cloud import bigquery

REPO_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ENV_VAR = "FITFLOW_GCP_PROJECT"
LOCATION = "EU"
MAXIMUM_BYTES_BILLED = 10_000_000_000
STAGING_DIR = ".staging"
MANIFEST_FILE = "manifest.csv"
MANIFEST_COLUMNS = ["table", "rows", "sha256", "exported_at", "commit"]

TABLES: tuple[str, ...] = (
    "mart_club_month_kpis",
    "mart_cohort_retention",
    "mart_club_hour_utilisation",
    "mart_churn_drivers",
    "dim_club",
)

# The dbt contract of each model, in contract order.
EXPECTED_COLUMNS: dict[str, list[str]] = {
    "mart_club_month_kpis": [
        "club_id",
        "month_start",
        "active_members_month_end",
        "new_members",
        "reactivations",
        "unclassified_starts",
        "cancellation_requests",
        "eligible_members",
        "churned_members",
        "churned_voluntary",
        "churned_payment_failure",
        "churned_t12m",
        "eligible_avg_t12m",
        "is_churn_provisional",
        "mrr_amount",
        "recognised_revenue",
        "billed_revenue",
        "collected_revenue",
        "invoices_issued",
        "first_attempt_failures",
        "recovered_invoices",
        "provisional_failed_invoices",
        "written_off_amount",
        "home_club_visits",
        "home_club_active_member_days",
        "visited_club_visits",
        "visited_club_overlap_seconds",
        "visited_club_capacity_seconds",
    ],
    "mart_cohort_retention": [
        "cohort_label",
        "cohort_month",
        "cohort_age",
        "home_club_id",
        "cohort_size",
        "retained_members",
        "is_provisional",
        "is_pre_2023_bucket",
    ],
    "mart_club_hour_utilisation": [
        "club_id",
        "slot_start",
        "slot_date",
        "slot_hour",
        "month_start",
        "iso_weekday",
        "overlap_seconds",
        "capacity_seconds",
        "visits_started",
    ],
    "mart_churn_drivers": [
        "club_id",
        "month_start",
        "tenure_band",
        "plan_id",
        "attendance_band",
        "is_run_in",
        "eligible_members",
        "churned_members",
        "churned_voluntary",
        "churned_payment_failure",
        "is_churn_provisional",
    ],
    "dim_club": [
        "club_id",
        "club_name",
        "club_format",
        "open_date",
        "max_safe_occupancy",
        "capacity_seconds_per_hour",
    ],
}

# The grain key of each table: a total order, so the row order never changes between runs.
ORDER_BY: dict[str, list[str]] = {
    "mart_club_month_kpis": ["club_id", "month_start"],
    "mart_cohort_retention": ["cohort_label", "home_club_id", "cohort_age"],
    "mart_club_hour_utilisation": ["club_id", "slot_start"],
    "mart_churn_drivers": ["club_id", "month_start", "tenure_band", "plan_id", "attendance_band", "is_run_in"],
    "dim_club": ["club_id"],
}


class ExportError(Exception):
    """A table failed a check, or a value has no agreed CSV format."""


def check_columns(table: str, actual: list[str]) -> list[str]:
    """Return the differences between a table's columns and EXPECTED_COLUMNS, order included."""
    expected = EXPECTED_COLUMNS[table]
    missing = [name for name in expected if name not in actual]
    extra = [name for name in actual if name not in expected]
    problems = []
    if missing:
        problems.append(f"{table}: missing columns {missing}")
    if extra:
        problems.append(f"{table}: extra columns {extra}")
    if not problems and actual != expected:
        problems.append(f"{table}: column order {actual} differs from {expected}")
    return problems


def format_value(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):  # before int: bool is a subclass of int
        return "true" if value else "false"
    if isinstance(value, datetime):  # before date: datetime is a subclass of date
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (int, str)):
        return str(value)
    raise ExportError(f"no CSV format agreed for type {type(value).__name__}")


def write_csv(path: Path, columns: list[str], rows: Iterable[Sequence[object]]) -> int:
    """Write a UTF-8 CSV with a header and \\n line endings; return the number of data rows."""
    count = 0
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(columns)
        for row in rows:
            writer.writerow([format_value(value) for value in row])
            count += 1
    return count


def manifest_rows(
    written: dict[str, tuple[Path, int]], exported_at: datetime, commit: str
) -> list[dict[str, str]]:
    return [
        {
            "table": table,
            "rows": str(row_count),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "exported_at": exported_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "commit": commit,
        }
        for table, (path, row_count) in written.items()
    ]


def export_query(project: str, dataset: str, table: str) -> str:
    return f"select * from `{project}.{dataset}.{table}` order by {', '.join(ORDER_BY[table])}"


def _run_query(client, sql: str):
    job_config = bigquery.QueryJobConfig(maximum_bytes_billed=MAXIMUM_BYTES_BILLED)
    return client.query(sql, job_config=job_config).result()


def _read_checked(client, project: str, dataset: str) -> dict[str, list[tuple]]:
    """Read every table; raise naming every failed check before anything is written."""
    data: dict[str, list[tuple]] = {}
    problems: list[str] = []
    for table in TABLES:
        result = _run_query(client, export_query(project, dataset, table))
        column_problems = check_columns(table, [field.name for field in result.schema])
        if column_problems:
            problems.extend(column_problems)
            continue
        rows = [tuple(row) for row in result]
        count_sql = f"select count(*) as row_count from `{project}.{dataset}.{table}`"
        expected_rows = next(iter(_run_query(client, count_sql)))[0]
        if len(rows) != expected_rows:
            problems.append(f"{table}: read {len(rows)} rows, COUNT(*) says {expected_rows}")
        data[table] = rows
    if problems:
        raise ExportError("nothing was written, the marts failed the checks:\n  " + "\n  ".join(problems))
    return data


def _git_commit() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def _move_into_place(staging: Path, out_dir: Path, names: Sequence[str]) -> None:
    """Move the staged files to out_dir; if one move fails, put the previous files back."""
    backup = staging / "previous"
    backup.mkdir()
    existing = [name for name in names if (out_dir / name).exists()]
    for name in existing:
        shutil.copy2(out_dir / name, backup / name)
    moved = []
    try:
        for name in names:
            os.replace(staging / name, out_dir / name)
            moved.append(name)
    except OSError:
        for name in moved:
            if name in existing:
                os.replace(backup / name, out_dir / name)
            else:
                (out_dir / name).unlink()
        raise


def export_all(client, project: str, dataset: str, out_dir: Path) -> list[dict[str, str]]:
    """Export every table in TABLES to out_dir and return the manifest rows."""
    data = _read_checked(client, project, dataset)
    commit = _git_commit()
    staging = out_dir / STAGING_DIR
    shutil.rmtree(staging, ignore_errors=True)  # left by an interrupted run
    staging.mkdir(parents=True)
    try:
        written = {}
        for table, rows in data.items():
            path = staging / f"{table}.csv"
            written[table] = (path, write_csv(path, EXPECTED_COLUMNS[table], rows))
        manifest = manifest_rows(written, datetime.now(timezone.utc), commit)
        write_csv(
            staging / MANIFEST_FILE, MANIFEST_COLUMNS, [[row[name] for name in MANIFEST_COLUMNS] for row in manifest]
        )
        # The manifest moves last: its hashes describe the files only once they are all in place.
        _move_into_place(staging, out_dir, [*(f"{table}.csv" for table in written), MANIFEST_FILE])
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return manifest


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", default=os.environ.get(PROJECT_ENV_VAR))
    parser.add_argument("--dataset", default="fitflow_marts")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "exports" / "tableau")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if not args.project:
        print(f"error: pass --project or set {PROJECT_ENV_VAR}", file=sys.stderr)
        return 1
    try:
        client = bigquery.Client(project=args.project, location=LOCATION)
        manifest = export_all(client, args.project, args.dataset, args.out)
    except (ExportError, GoogleAPIError, GoogleAuthError, OSError, subprocess.CalledProcessError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    for row in manifest:
        print(f"exported {row['table']}: {int(row['rows']):,} rows")
    print(f"manifest written: {args.out / MANIFEST_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
