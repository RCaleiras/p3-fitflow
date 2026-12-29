"""The Parquet loader verifies the G3 hashes and schemas before any cloud call."""

from __future__ import annotations

import importlib.util
import os
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from .conftest import require_or_skip_bigquery

require_or_skip_bigquery()

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "load_bigquery.py"
MINI_REPORT = Path(__file__).parent / "fixtures" / "mini_g3_report.md"
REAL_RAW_DIR = Path(os.environ.get("FITFLOW_DATA_RAW", REPO_ROOT / "data" / "raw"))
REAL_REPORT = REPO_ROOT / "docs" / "validation" / "g3_report.md"


@pytest.fixture(scope="module")
def loader():
    spec = importlib.util.spec_from_file_location("load_bigquery", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _club_table(occupancy_type: pa.DataType = pa.int32()) -> pa.Table:
    schema = pa.schema(
        [
            pa.field("club_id", pa.string(), nullable=False),
            pa.field("club_name", pa.string(), nullable=False),
            pa.field("club_format", pa.string(), nullable=False),
            pa.field("open_date", pa.date32(), nullable=False),
            pa.field("max_safe_occupancy", occupancy_type, nullable=False),
        ]
    )
    occupancy = [80, 120] if occupancy_type == pa.int32() else ["80", "120"]
    return pa.table(
        {
            "club_id": ["C1", "C2"],
            "club_name": ["North", "South"],
            "club_format": ["compact", "standard"],
            "open_date": pa.array([date(2023, 1, 2)] * 2, pa.date32()),
            "max_safe_occupancy": pa.array(occupancy, occupancy_type),
        },
        schema=schema,
    )


def _plan_price_table() -> pa.Table:
    schema = pa.schema(
        [
            pa.field("plan_id", pa.string(), nullable=False),
            pa.field("valid_from", pa.date32(), nullable=False),
            pa.field("valid_to", pa.date32(), nullable=True),
            pa.field("list_price", pa.decimal128(10, 2), nullable=False),
        ]
    )
    return pa.table(
        {
            "plan_id": ["P1", "P1"],
            "valid_from": pa.array([date(2023, 1, 1), date(2024, 1, 1)], pa.date32()),
            "valid_to": pa.array([date(2023, 12, 31), None], pa.date32()),
            "list_price": pa.array([Decimal("19.90"), Decimal("21.90")], pa.decimal128(10, 2)),
        },
        schema=schema,
    )


def _write_report(path: Path, loader, data_dir: Path, tables: list[str]) -> None:
    lines = [
        "- Configuration: `config/generator.yaml` (sha256 `" + "d" * 64 + "`), seed `1`",
        "",
        "## Data inventory",
        "",
        "| Table | Rows | sha256 of the Parquet file |",
        "|---|---|---|",
    ]
    for name in tables:
        parquet = data_dir / f"{name}.parquet"
        rows = pq.read_metadata(parquet).num_rows
        lines.append(f"| `{name}` | {rows:,} | `{loader.file_sha256(parquet)}` |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.fixture
def mini_raw(tmp_path, loader):
    data_dir = tmp_path / "raw"
    data_dir.mkdir()
    pq.write_table(_club_table(), data_dir / "club.parquet")
    pq.write_table(_plan_price_table(), data_dir / "plan_price.parquet")
    report = tmp_path / "report.md"
    _write_report(report, loader, data_dir, ["club", "plan_price"])
    return data_dir, report


def _run(loader, data_dir: Path, report: Path, *extra: str) -> int:
    return loader.main([*extra, "--data", str(data_dir), "--report", str(report)])


def test_inventory_is_parsed_from_the_report(loader):
    inventory = loader.read_g3_inventory(MINI_REPORT)

    assert inventory == {
        "club": (4, "a" * 64),
        "plan_price": (2, "b" * 64),
        "visit": (3_404_318, "c" * 64),
    }
    assert loader.read_g3_config_sha256(MINI_REPORT) == "0123456789abcdef" * 4


def test_the_real_report_lists_nine_tables(loader):
    inventory = loader.read_g3_inventory(REAL_REPORT)

    assert len(inventory) == 9
    assert inventory["visit"][0] == 3_404_318
    assert len(loader.read_g3_config_sha256(REAL_REPORT)) == 64


def test_verify_files_returns_the_computed_hashes(loader, mini_raw):
    data_dir, report = mini_raw
    inventory = loader.read_g3_inventory(report)

    hashes = loader.verify_files(data_dir, inventory)

    assert hashes == {name: digest for name, (_, digest) in inventory.items()}


def test_verify_files_names_every_changed_or_missing_table(loader, mini_raw):
    data_dir, report = mini_raw
    inventory = loader.read_g3_inventory(report)
    club = data_dir / "club.parquet"
    club.write_bytes(club.read_bytes() + b"\0")
    (data_dir / "plan_price.parquet").unlink()

    with pytest.raises(loader.LoadError) as error:
        loader.verify_files(data_dir, inventory)

    assert "club" in str(error.value)
    assert "plan_price" in str(error.value)


def test_a_changed_file_aborts_before_any_load(loader, mini_raw, monkeypatch, capsys):
    data_dir, report = mini_raw
    club = data_dir / "club.parquet"
    club.write_bytes(club.read_bytes() + b"\0")
    client_class = mock.Mock()
    monkeypatch.setattr(loader.bigquery, "Client", client_class)

    exit_code = _run(loader, data_dir, report, "--project", "any-project")

    assert exit_code != 0
    assert "club" in capsys.readouterr().err
    client_class.assert_not_called()


def test_a_schema_mismatch_aborts_before_any_load(loader, tmp_path, monkeypatch, capsys):
    data_dir = tmp_path / "raw"
    data_dir.mkdir()
    pq.write_table(_club_table(pa.string()), data_dir / "club.parquet")
    report = tmp_path / "report.md"
    _write_report(report, loader, data_dir, ["club"])
    client_class = mock.Mock()
    monkeypatch.setattr(loader.bigquery, "Client", client_class)

    exit_code = _run(loader, data_dir, report, "--project", "any-project")

    assert exit_code != 0
    assert "max_safe_occupancy" in capsys.readouterr().err
    client_class.assert_not_called()


def test_dry_run_passes_on_matching_fixture_files(loader, mini_raw, monkeypatch):
    data_dir, report = mini_raw
    client_class = mock.Mock()
    monkeypatch.setattr(loader.bigquery, "Client", client_class)

    assert _run(loader, data_dir, report, "--dry-run") == 0
    client_class.assert_not_called()


def test_without_a_project_a_real_run_fails_clearly(loader, mini_raw, monkeypatch, capsys):
    data_dir, report = mini_raw
    monkeypatch.delenv("FITFLOW_GCP_PROJECT", raising=False)

    assert _run(loader, data_dir, report) != 0
    assert "FITFLOW_GCP_PROJECT" in capsys.readouterr().err


def test_visit_timestamps_are_datetime(loader):
    fields = {f.name: f for f in loader.bigquery_schema("visit")}

    assert fields["check_in_at"].field_type == "DATETIME"
    assert fields["check_in_at"].mode == "REQUIRED"
    assert fields["check_out_at"].field_type == "DATETIME"
    assert fields["check_out_at"].mode == "NULLABLE"


def test_amounts_are_numeric_and_dates_are_date(loader):
    fields = {f.name: f for f in loader.bigquery_schema("invoice_line")}

    assert fields["amount"].field_type == "NUMERIC"
    assert fields["period_start"].field_type == "DATE"


def test_exactly_the_documented_columns_are_nullable(loader):
    nullable = {
        (table, field.name)
        for table in loader.TABLES
        for field in loader.bigquery_schema(table)
        if field.mode == "NULLABLE"
    }

    assert nullable == {
        ("plan_price", "valid_to"),
        ("membership", "cancel_requested_date"),
        ("membership", "end_date"),
        ("membership", "end_reason"),
        ("payment", "invoice_line_id"),
        ("visit", "check_out_at"),
    }


def test_manifest_records_the_computed_hashes(loader):
    computed = {"club": "1" * 64, "plan": "2" * 64}
    row_counts = {"club": 4, "plan": 4}
    loaded_at = datetime(2026, 1, 2, 3, 4, 5)

    rows = loader.manifest_rows(computed, row_counts, "abc123", "e" * 64, loaded_at)

    common = {
        "row_count": 4,
        "git_commit": "abc123",
        "config_sha256": "e" * 64,
        "loaded_at": "2026-01-02T03:04:05",
    }
    assert rows == [
        {"table_name": "club", "sha256": "1" * 64, **common},
        {"table_name": "plan", "sha256": "2" * 64, **common},
    ]


def test_dry_run_verifies_the_real_data_raw(loader):
    if not REAL_RAW_DIR.is_dir():
        pytest.skip(f"{REAL_RAW_DIR} is absent (git-ignored; not available in CI)")

    assert _run(loader, REAL_RAW_DIR, REAL_REPORT, "--dry-run") == 0


# --- cloud path, exercised only through a fake client (never the network) ---

_ARROW_TYPES = {
    "STRING": (pa.string(), "x"),
    "DATE": (pa.date32(), date(2024, 1, 1)),
    "INT64": (pa.int32(), 1),
    "BOOL": (pa.bool_(), True),
    "NUMERIC": (pa.decimal128(10, 2), Decimal("1.00")),
    "DATETIME": (pa.timestamp("ms"), datetime(2024, 1, 1, 8, 0, 0)),
}


@pytest.fixture
def full_raw(tmp_path, loader):
    """One-row Parquet files for all nine tables, shaped from the loader's own mapping."""
    data_dir = tmp_path / "full_raw"
    data_dir.mkdir()
    for table, columns in loader._TABLE_COLUMNS.items():
        fields, arrays = [], {}
        for name, bq_type, nullable in columns:
            arrow_type, value = _ARROW_TYPES[bq_type]
            fields.append(pa.field(name, arrow_type, nullable=nullable))
            arrays[name] = pa.array([None if nullable else value], arrow_type)
        pq.write_table(pa.table(arrays, schema=pa.schema(fields)), data_dir / f"{table}.parquet")
    report = tmp_path / "full_report.md"
    _write_report(report, loader, data_dir, list(loader.TABLES))
    return data_dir, report


class FakeClient:
    """Records every call; row counts and the visit range are tunable per test."""

    def __init__(self, row_offset: int = 0, visit_shift: timedelta = timedelta(0)):
        self.row_offset = row_offset
        self.visit_shift = visit_shift
        self.file_loads: list[tuple[str, object]] = []
        self.json_loads: list[tuple[str, list[dict], object]] = []
        self.updates: list[tuple[str, dict, str, tuple[str, ...]]] = []
        self._tables: dict[str, SimpleNamespace] = {}

    def load_table_from_file(self, handle, table_id, job_config):
        self.file_loads.append((table_id, job_config))
        return mock.Mock()

    def load_table_from_json(self, rows, table_id, job_config):
        self.json_loads.append((table_id, rows, job_config))
        return mock.Mock()

    def get_table(self, table_id):
        num_rows = 0 if table_id.endswith("_load_manifest") else 1 + self.row_offset
        return self._tables.setdefault(
            table_id, SimpleNamespace(table_id=table_id, num_rows=num_rows, labels={}, description=None)
        )

    def update_table(self, table, fields):
        self.updates.append((table.table_id, dict(table.labels), table.description, tuple(fields)))

    def query(self, sql):
        check_in = datetime(2024, 1, 1, 8, 0, 0)
        row = SimpleNamespace(lo=check_in + self.visit_shift, hi=check_in + self.visit_shift)
        return mock.Mock(result=lambda: [row])


@pytest.fixture
def cloud(loader, monkeypatch):
    def install(**kwargs) -> FakeClient:
        fake = FakeClient(**kwargs)
        monkeypatch.setattr(loader.bigquery, "Client", lambda **_: fake)
        monkeypatch.setattr(loader, "_git_commit", lambda: "f" * 40)
        return fake

    return install


def _load(loader, raw) -> int:
    data_dir, report = raw
    return _run(loader, data_dir, report, "--project", "any-project")


def test_success_path_loads_every_table_with_the_explicit_schema(loader, full_raw, cloud):
    fake = cloud()

    assert _load(loader, full_raw) == 0

    assert [table_id for table_id, _ in fake.file_loads] == [
        f"any-project.fitflow_raw.{t}" for t in loader.TABLES
    ]
    for table_id, config in fake.file_loads:
        table = table_id.rsplit(".", 1)[1]
        assert config.source_format == loader.bigquery.SourceFormat.PARQUET
        assert config.write_disposition == loader.bigquery.WriteDisposition.WRITE_TRUNCATE
        assert config.schema == loader.bigquery_schema(table)


def test_every_table_gets_the_synthetic_label_and_a_description(loader, full_raw, cloud):
    fake = cloud()

    assert _load(loader, full_raw) == 0

    annotated = {table_id: (labels, description, fields) for table_id, labels, description, fields in fake.updates}
    assert set(annotated) == {f"any-project.fitflow_raw.{t}" for t in [*loader.TABLES, "_load_manifest"]}
    for table_id, (labels, description, fields) in annotated.items():
        assert labels == {"synthetic": "true"}
        assert "Synthetic" in description
        assert set(fields) == {"labels", "description"}
        if not table_id.endswith("_load_manifest"):
            table = table_id.rsplit(".", 1)[1]
            assert f"{table}.parquet" in description
            assert "g3_report.md" in description


def test_the_manifest_receives_nine_rows_with_the_computed_hashes(loader, full_raw, cloud):
    data_dir, _ = full_raw
    fake = cloud()

    assert _load(loader, full_raw) == 0

    [(table_id, rows, config)] = fake.json_loads
    assert table_id == "any-project.fitflow_raw._load_manifest"
    assert config.write_disposition == loader.bigquery.WriteDisposition.WRITE_TRUNCATE
    assert len(rows) == 9
    assert {r["table_name"]: r["sha256"] for r in rows} == {
        t: loader.file_sha256(data_dir / f"{t}.parquet") for t in loader.TABLES
    }
    assert {r["git_commit"] for r in rows} == {"f" * 40}
    assert {r["config_sha256"] for r in rows} == {"d" * 64}
    assert {r["row_count"] for r in rows} == {1}


def test_a_row_count_off_by_one_fails_and_writes_no_manifest(loader, full_raw, cloud, capsys):
    fake = cloud(row_offset=1)

    assert _load(loader, full_raw) != 0

    assert "rows" in capsys.readouterr().err
    assert fake.json_loads == []


def test_a_visit_range_shifted_by_one_second_fails(loader, full_raw, cloud, capsys):
    fake = cloud(visit_shift=timedelta(seconds=1))

    assert _load(loader, full_raw) != 0

    assert "check_in_at range" in capsys.readouterr().err
    assert fake.json_loads == []
