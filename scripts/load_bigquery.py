"""Load the verified FitFlow Parquet files into BigQuery (dataset fitflow_raw).

Before any cloud call the script checks every Parquet file against the sha256
recorded in docs/validation/g3_report.md and against the explicit BigQuery
schema defined here. ``--dry-run`` stops after those local checks.

Synthetic data only: FitFlow is a fictional gym chain.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq
from google.cloud import bigquery

REPO_ROOT = Path(__file__).resolve().parents[1]
PROJECT_ENV_VAR = "FITFLOW_GCP_PROJECT"
MANIFEST_TABLE = "_load_manifest"
VISIT_TABLE = "visit"
CHUNK_SIZE = 1 << 20
RAW_DESCRIPTION = (
    "Synthetic data (fictional gym chain FitFlow). Loaded unchanged from data/raw/{table}.parquet, "
    "verified against the sha256 in docs/validation/g3_report.md."
)
MANIFEST_DESCRIPTION = (
    "Synthetic data (fictional gym chain FitFlow). One row per loaded raw table: Parquet sha256, "
    "row count, git commit, generator config sha256 and load time."
)

# table -> (column, BigQuery type, nullable); mirrors the G3 Parquet schemas.
_TABLE_COLUMNS: dict[str, tuple[tuple[str, str, bool], ...]] = {
    "club": (
        ("club_id", "STRING", False),
        ("club_name", "STRING", False),
        ("club_format", "STRING", False),
        ("open_date", "DATE", False),
        ("max_safe_occupancy", "INT64", False),
    ),
    "plan": (
        ("plan_id", "STRING", False),
        ("plan_name", "STRING", False),
        ("billing_period", "STRING", False),
        ("access_scope", "STRING", False),
        ("off_peak_only", "BOOL", False),
        ("base_price", "NUMERIC", False),
    ),
    "plan_price": (
        ("plan_id", "STRING", False),
        ("valid_from", "DATE", False),
        ("valid_to", "DATE", True),
        ("list_price", "NUMERIC", False),
    ),
    "member": (
        ("member_id", "STRING", False),
        ("home_club_id", "STRING", False),
        ("age_band", "STRING", False),
        ("gender", "STRING", False),
        ("acquisition_channel", "STRING", False),
        ("first_join_date", "DATE", False),
    ),
    "membership": (
        ("membership_id", "STRING", False),
        ("member_id", "STRING", False),
        ("plan_id", "STRING", False),
        ("start_date", "DATE", False),
        ("cancel_requested_date", "DATE", True),
        ("end_date", "DATE", True),
        ("end_reason", "STRING", True),
    ),
    "invoice": (
        ("invoice_id", "STRING", False),
        ("member_id", "STRING", False),
        ("membership_id", "STRING", False),
        ("invoice_date", "DATE", False),
    ),
    "invoice_line": (
        ("invoice_line_id", "STRING", False),
        ("invoice_id", "STRING", False),
        ("product_type", "STRING", False),
        ("amount", "NUMERIC", False),
        ("period_start", "DATE", False),
        ("period_end", "DATE", False),
    ),
    "payment": (
        ("payment_id", "STRING", False),
        ("invoice_id", "STRING", False),
        ("invoice_line_id", "STRING", True),
        ("attempt_number", "INT64", False),
        ("attempt_date", "DATE", False),
        ("payment_method", "STRING", False),
        ("payment_type", "STRING", False),
        ("status", "STRING", False),
        ("amount", "NUMERIC", False),
    ),
    "visit": (
        ("visit_id", "STRING", False),
        ("member_id", "STRING", False),
        ("club_id", "STRING", False),
        ("check_in_at", "DATETIME", False),
        ("check_out_at", "DATETIME", True),
    ),
}
TABLES = tuple(_TABLE_COLUMNS)

_MANIFEST_SCHEMA = (
    bigquery.SchemaField("table_name", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("sha256", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("row_count", "INT64", mode="REQUIRED"),
    bigquery.SchemaField("git_commit", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("config_sha256", "STRING", mode="REQUIRED"),
    bigquery.SchemaField("loaded_at", "DATETIME", mode="REQUIRED"),
)

_SECTION_RE = re.compile(r"^##\s+Data inventory\s*$", re.MULTILINE)
_INVENTORY_ROW_RE = re.compile(r"^\|\s*`(\w+)`\s*\|\s*([\d,]+)\s*\|\s*`([0-9a-f]{64})`\s*\|\s*$")
_CONFIG_RE = re.compile(r"^-\s*Configuration:.*\(sha256 `([0-9a-f]{64})`\)", re.MULTILINE)


class LoadError(Exception):
    """A local verification or a post-load check failed."""


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def read_g3_inventory(report: Path) -> dict[str, tuple[int, str]]:
    """Parse table -> (rows, sha256) from the report's "Data inventory" table."""
    text = report.read_text(encoding="utf-8")
    section = _SECTION_RE.search(text)
    if section is None:
        raise LoadError(f"{report}: no '## Data inventory' section")
    inventory: dict[str, tuple[int, str]] = {}
    for line in text[section.end():].splitlines():
        if line.startswith("## "):
            break
        row = _INVENTORY_ROW_RE.match(line)
        if row:
            inventory[row.group(1)] = (int(row.group(2).replace(",", "")), row.group(3))
    if not inventory:
        raise LoadError(f"{report}: the Data inventory table has no rows")
    return inventory


def read_g3_config_sha256(report: Path) -> str:
    match = _CONFIG_RE.search(report.read_text(encoding="utf-8"))
    if match is None:
        raise LoadError(f"{report}: no 'Configuration' line with a sha256")
    return match.group(1)


def verify_files(data_dir: Path, inventory: dict[str, tuple[int, str]]) -> dict[str, str]:
    """Return the computed hashes; raise naming every missing or changed table."""
    hashes: dict[str, str] = {}
    problems: list[str] = []
    for table, (_, expected) in inventory.items():
        path = data_dir / f"{table}.parquet"
        if not path.is_file():
            problems.append(f"{table}: file missing ({path})")
            continue
        hashes[table] = file_sha256(path)
        if hashes[table] != expected:
            problems.append(f"{table}: sha256 {hashes[table][:8]}… differs from G3 {expected[:8]}…")
    if problems:
        raise LoadError("Parquet files do not match the G3 inventory:\n  " + "\n  ".join(problems))
    return hashes


def bigquery_schema(table: str) -> list[bigquery.SchemaField]:
    if table not in _TABLE_COLUMNS:
        raise LoadError(f"{table}: no BigQuery schema defined (known: {', '.join(TABLES)})")
    return [
        bigquery.SchemaField(name, bq_type, mode="NULLABLE" if nullable else "REQUIRED")
        for name, bq_type, nullable in _TABLE_COLUMNS[table]
    ]


def _bigquery_type(arrow_type: pa.DataType) -> str:
    if pa.types.is_date32(arrow_type):
        return "DATE"
    if pa.types.is_decimal(arrow_type) and (arrow_type.precision, arrow_type.scale) == (10, 2):
        return "NUMERIC"
    if pa.types.is_timestamp(arrow_type) and arrow_type.tz is None:
        return "DATETIME"
    if pa.types.is_integer(arrow_type):
        return "INT64"
    if pa.types.is_boolean(arrow_type):
        return "BOOL"
    if pa.types.is_string(arrow_type):
        return "STRING"
    return f"unsupported ({arrow_type})"


def check_parquet_schema(path: Path, table: str) -> list[str]:
    """Return the differences between a Parquet file and bigquery_schema(table)."""
    actual = pq.read_schema(path)
    expected = bigquery_schema(table)
    if actual.names != [field.name for field in expected]:
        return [f"{table}: columns {actual.names} differ from {[f.name for f in expected]}"]
    problems = []
    for arrow_field, bq_field in zip(actual, expected):
        found = _bigquery_type(arrow_field.type)
        mode = "NULLABLE" if arrow_field.nullable else "REQUIRED"
        if found != bq_field.field_type or mode != bq_field.mode:
            problems.append(
                f"{table}.{arrow_field.name}: Parquet {arrow_field.type} {mode} "
                f"does not map to {bq_field.field_type} {bq_field.mode}"
            )
    return problems


def verify_schemas(data_dir: Path, tables: list[str]) -> None:
    problems = [p for t in tables for p in check_parquet_schema(data_dir / f"{t}.parquet", t)]
    if problems:
        raise LoadError("Parquet schemas do not match the BigQuery schemas:\n  " + "\n  ".join(problems))


def manifest_rows(
    hashes: dict[str, str],
    row_counts: dict[str, int],
    commit: str,
    config_sha256: str,
    loaded_at: datetime,
) -> list[dict]:
    return [
        {
            "table_name": table,
            "sha256": digest,
            "row_count": row_counts[table],
            "git_commit": commit,
            "config_sha256": config_sha256,
            "loaded_at": loaded_at.replace(tzinfo=None).isoformat(),
        }
        for table, digest in hashes.items()
    ]


def _annotate(client, table, description: str) -> None:
    """Give a loaded table the synthetic label and a description."""
    table.labels = {"synthetic": "true"}
    table.description = description
    client.update_table(table, ["labels", "description"])


def _load_table(client, path: Path, table_id: str, table: str, expected_rows: int) -> None:
    job_config = bigquery.LoadJobConfig(
        source_format=bigquery.SourceFormat.PARQUET,
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
        schema=bigquery_schema(table),
    )
    with path.open("rb") as handle:
        client.load_table_from_file(handle, table_id, job_config=job_config).result()
    loaded = client.get_table(table_id)
    if loaded.num_rows != expected_rows:
        raise LoadError(f"{table}: BigQuery has {loaded.num_rows} rows, G3 says {expected_rows}")
    _annotate(client, loaded, RAW_DESCRIPTION.format(table=table))


def _check_visit_range(client, path: Path, table_id: str) -> None:
    stats = pc.min_max(pq.read_table(path, columns=["check_in_at"]).column("check_in_at"))
    expected = (stats["min"].as_py(), stats["max"].as_py())
    row = next(iter(client.query(
        f"SELECT MIN(check_in_at) AS lo, MAX(check_in_at) AS hi FROM `{table_id}`"
    ).result()))
    if (row.lo, row.hi) != expected:
        raise LoadError(f"visit: check_in_at range {(row.lo, row.hi)} differs from Parquet {expected}")


def _load_manifest(client, dataset_ref: str, rows: list[dict]) -> None:
    job_config = bigquery.LoadJobConfig(
        write_disposition=bigquery.WriteDisposition.WRITE_TRUNCATE,
        schema=list(_MANIFEST_SCHEMA),
    )
    table_id = f"{dataset_ref}.{MANIFEST_TABLE}"
    client.load_table_from_json(rows, table_id, job_config=job_config).result()
    _annotate(client, client.get_table(table_id), MANIFEST_DESCRIPTION)


def _git_commit() -> str:
    result = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project", default=os.environ.get(PROJECT_ENV_VAR))
    parser.add_argument("--dataset", default="fitflow_raw")
    parser.add_argument("--location", default="EU")
    parser.add_argument("--data", type=Path, default=REPO_ROOT / "data" / "raw")
    parser.add_argument("--report", type=Path, default=REPO_ROOT / "docs" / "validation" / "g3_report.md")
    parser.add_argument("--dry-run", action="store_true", help="verify hashes and schemas only; no cloud call")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv)
    if not args.dry_run and not args.project:
        print(f"error: pass --project or set {PROJECT_ENV_VAR} (or use --dry-run)", file=sys.stderr)
        return 2
    try:
        inventory = read_g3_inventory(args.report)
        hashes = verify_files(args.data, inventory)
        verify_schemas(args.data, list(inventory))
        if args.dry_run:
            print(f"dry run OK: {len(hashes)} Parquet files match the G3 hashes and BigQuery schemas")
            return 0
        config_sha256 = read_g3_config_sha256(args.report)
        client = bigquery.Client(project=args.project, location=args.location)
        dataset_ref = f"{args.project}.{args.dataset}"
        for table, (rows, _) in inventory.items():
            _load_table(client, args.data / f"{table}.parquet", f"{dataset_ref}.{table}", table, rows)
            if table == VISIT_TABLE:
                _check_visit_range(client, args.data / f"{table}.parquet", f"{dataset_ref}.{table}")
            print(f"loaded {table}: {rows:,} rows")
        row_counts = {table: rows for table, (rows, _) in inventory.items()}
        manifest = manifest_rows(hashes, row_counts, _git_commit(), config_sha256, datetime.now(timezone.utc))
        _load_manifest(client, dataset_ref, manifest)
    except LoadError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    print(f"manifest written: {len(manifest)} rows")
    return 0


if __name__ == "__main__":
    sys.exit(main())
