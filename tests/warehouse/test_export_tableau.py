"""The Tableau export checks every table before it writes, and identical data gives identical CSV files."""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import re
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from .conftest import require_or_skip_bigquery

require_or_skip_bigquery()

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT_PATH = REPO_ROOT / "scripts" / "export_tableau.py"
MARTS_DIR = REPO_ROOT / "warehouse" / "models" / "marts"
EXPORTED_AT = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def exporter():
    spec = importlib.util.spec_from_file_location("export_tableau", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Result(list):
    """A list of rows with the schema attribute of a BigQuery RowIterator."""

    def __init__(self, rows, columns):
        super().__init__(rows)
        self.schema = [SimpleNamespace(name=name) for name in columns]


class FakeClient:
    """Answers the two query shapes of export_all: count(*) and the ordered select."""

    def __init__(self, columns: dict[str, list[str]], rows: int = 2, counts: dict[str, int] | None = None):
        self.columns = columns
        self.rows = rows
        self.counts = counts or {}

    def query(self, sql: str, job_config=None):
        table = re.search(r"\.(\w+)`", sql).group(1)
        if "count(*)" in sql.lower():
            result = _Result([(self.counts.get(table, self.rows),)], ["row_count"])
        else:
            names = self.columns[table]
            result = _Result([tuple(f"{table}-{i}" for _ in names) for i in range(self.rows)], names)
        return SimpleNamespace(result=lambda: result)


def _snapshot(folder: Path) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


@pytest.fixture
def previous_export(tmp_path) -> Path:
    out_dir = tmp_path / "tableau"
    out_dir.mkdir()
    (out_dir / "mart_club_month_kpis.csv").write_text("previous export\n", encoding="utf-8")
    (out_dir / "manifest.csv").write_text("previous manifest\n", encoding="utf-8")
    return out_dir


def test_check_columns_accepts_the_exact_list(exporter):
    for table in exporter.TABLES:
        assert exporter.check_columns(table, list(exporter.EXPECTED_COLUMNS[table])) == []


def test_check_columns_names_missing_extra_and_reordered_columns(exporter):
    expected = exporter.EXPECTED_COLUMNS["dim_club"]

    missing = exporter.check_columns("dim_club", expected[1:])
    extra = exporter.check_columns("dim_club", [*expected, "surprise"])
    reordered = exporter.check_columns("dim_club", [expected[1], expected[0], *expected[2:]])

    assert len(missing) == 1 and "missing" in missing[0] and "club_id" in missing[0]
    assert len(extra) == 1 and "extra" in extra[0] and "surprise" in extra[0]
    assert len(reordered) == 1 and "order" in reordered[0]


def test_expected_columns_match_the_dbt_contracts(exporter):
    contracts = {
        model["name"]: [column["name"] for column in model["columns"]]
        for path in MARTS_DIR.rglob("_*.yml")
        for model in yaml.safe_load(path.read_text(encoding="utf-8")).get("models", [])
    }

    assert exporter.EXPECTED_COLUMNS == {table: contracts[table] for table in exporter.TABLES}


@pytest.mark.parametrize(
    ("value", "text"),
    [
        pytest.param(None, "", id="null_is_empty"),
        pytest.param(True, "true", id="true_is_lowercase"),
        pytest.param(False, "false", id="false_is_lowercase"),
        pytest.param(date(2025, 12, 31), "2025-12-31", id="date_is_iso"),
        pytest.param(datetime(2025, 12, 31, 19), "2025-12-31 19:00:00", id="datetime_has_a_space_and_seconds"),
        pytest.param(Decimal("796616.14"), "796616.14", id="decimal_keeps_exact_digits"),
        pytest.param(Decimal("1E+3"), "1000", id="decimal_has_no_exponent"),
        pytest.param(1234567, "1234567", id="int_is_plain"),
        pytest.param("C01", "C01", id="string_is_unchanged"),
    ],
)
def test_format_value(exporter, value, text):
    assert exporter.format_value(value) == text


def test_format_value_rejects_a_type_with_no_agreed_format(exporter):
    with pytest.raises(exporter.ExportError, match="float"):
        exporter.format_value(0.1)


def test_write_csv_quotes_commas_and_quotes(exporter, tmp_path):
    path = tmp_path / "clubs.csv"

    exporter.write_csv(path, ["club_name"], [('Club "A", Lisbon',)])

    with path.open(encoding="utf-8", newline="") as handle:
        assert list(csv.reader(handle)) == [["club_name"], ['Club "A", Lisbon']]


def test_write_csv_returns_the_row_count_and_writes_a_header(exporter, tmp_path):
    path = tmp_path / "clubs.csv"

    written = exporter.write_csv(path, ["club_id", "club_name"], [("C01", "Évora"), ("C02", None)])

    assert written == 2
    assert path.read_bytes() == "club_id,club_name\nC01,Évora\nC02,\n".encode("utf-8")


def test_manifest_has_sha256_rows_time_and_commit(exporter, tmp_path):
    path = tmp_path / "dim_club.csv"
    path.write_bytes(b"club_id\nC01\n")

    rows = exporter.manifest_rows({"dim_club": (path, 1)}, EXPORTED_AT, "abc123")

    assert rows == [
        {
            "table": "dim_club",
            "rows": "1",
            "sha256": hashlib.sha256(b"club_id\nC01\n").hexdigest(),
            "exported_at": "2026-01-02T03:04:05Z",
            "commit": "abc123",
        }
    ]


def test_same_rows_give_identical_bytes_and_sha256(exporter, tmp_path):
    rows = [("C01", date(2025, 1, 1), Decimal("10.50")), ("C02", date(2025, 1, 1), None)]
    paths = [tmp_path / "first.csv", tmp_path / "second.csv"]

    for path in paths:
        exporter.write_csv(path, ["club_id", "month_start", "mrr_amount"], rows)
    hashes = [exporter.manifest_rows({"t": (path, 2)}, EXPORTED_AT, "abc")[0]["sha256"] for path in paths]

    assert paths[0].read_bytes() == paths[1].read_bytes()
    assert hashes[0] == hashes[1]


def test_export_all_writes_every_table_and_the_manifest(exporter, previous_export):
    manifest = exporter.export_all(FakeClient(exporter.EXPECTED_COLUMNS), "p", "d", previous_export)

    files = _snapshot(previous_export)
    assert set(files) == {f"{table}.csv" for table in exporter.TABLES} | {"manifest.csv"}
    assert [row["table"] for row in manifest] == list(exporter.TABLES)
    assert all(hashlib.sha256(files[f"{row['table']}.csv"]).hexdigest() == row["sha256"] for row in manifest)
    assert files["manifest.csv"].decode("utf-8").splitlines()[0] == "table,rows,sha256,exported_at,commit"


def test_failed_check_leaves_previous_export_untouched(exporter, previous_export):
    second = exporter.TABLES[1]
    columns = {**exporter.EXPECTED_COLUMNS, second: exporter.EXPECTED_COLUMNS[second][1:]}
    before = _snapshot(previous_export)

    with pytest.raises(exporter.ExportError, match=second):
        exporter.export_all(FakeClient(columns), "p", "d", previous_export)

    assert _snapshot(previous_export) == before
    assert not (previous_export / ".staging").exists()


def test_row_count_mismatch_aborts(exporter, previous_export):
    table = exporter.TABLES[2]
    before = _snapshot(previous_export)

    with pytest.raises(exporter.ExportError, match=table):
        exporter.export_all(FakeClient(exporter.EXPECTED_COLUMNS, counts={table: 3}), "p", "d", previous_export)

    assert _snapshot(previous_export) == before


def test_failed_write_leaves_previous_export_untouched(exporter, previous_export, monkeypatch):
    before = _snapshot(previous_export)

    def fail(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(exporter, "manifest_rows", fail)
    with pytest.raises(OSError, match="disk full"):
        exporter.export_all(FakeClient(exporter.EXPECTED_COLUMNS), "p", "d", previous_export)

    assert _snapshot(previous_export) == before
    assert not (previous_export / ".staging").exists()


def test_failed_move_restores_the_previous_export(exporter, previous_export, monkeypatch):
    # The first file exists already and the second does not: one is restored, the other removed.
    before = _snapshot(previous_export)
    real_replace = exporter.os.replace
    moves = []

    def locked_on_third_move(source, target):
        moves.append(target)
        if len(moves) == 3:
            raise PermissionError("file is open in another program")
        real_replace(source, target)

    monkeypatch.setattr(exporter.os, "replace", locked_on_third_move)

    with pytest.raises(PermissionError):
        exporter.export_all(FakeClient(exporter.EXPECTED_COLUMNS), "p", "d", previous_export)

    assert _snapshot(previous_export) == before


def test_every_table_has_an_order_by_on_its_grain(exporter):
    assert exporter.ORDER_BY == {
        "mart_club_month_kpis": ["club_id", "month_start"],
        "mart_cohort_retention": ["cohort_label", "home_club_id", "cohort_age"],
        "mart_club_hour_utilisation": ["club_id", "slot_start"],
        "mart_churn_drivers": [
            "club_id", "month_start", "tenure_band", "plan_id", "attendance_band", "is_run_in",
        ],
        "dim_club": ["club_id"],
    }
    assert set(exporter.ORDER_BY) == set(exporter.TABLES)
    for table, grain in exporter.ORDER_BY.items():
        assert set(grain) <= set(exporter.EXPECTED_COLUMNS[table])


def test_export_query_orders_by_the_grain(exporter):
    assert exporter.export_query("p", "d", "mart_club_month_kpis") == (
        "select * from `p.d.mart_club_month_kpis` order by club_id, month_start"
    )


def test_main_without_a_project_fails_before_any_cloud_call(exporter, monkeypatch, capsys, tmp_path):
    monkeypatch.delenv("FITFLOW_GCP_PROJECT", raising=False)

    assert exporter.main(["--out", str(tmp_path / "out")]) == 1
    assert "FITFLOW_GCP_PROJECT" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_main_reports_a_failed_check_and_returns_1(exporter, monkeypatch, capsys, previous_export):
    client = FakeClient(exporter.EXPECTED_COLUMNS, counts={"dim_club": 9})
    monkeypatch.setattr(exporter.bigquery, "Client", lambda **_kwargs: client)

    assert exporter.main(["--project", "p", "--out", str(previous_export)]) == 1
    assert "dim_club" in capsys.readouterr().err


def test_no_project_id_is_hard_coded():
    text = SCRIPT_PATH.read_text(encoding="utf-8")

    assert "FITFLOW_GCP_PROJECT" in text
    assert re.search(r"project\s*=\s*[\"'][a-z]", text) is None
    assert re.search(r"`[a-z][a-z0-9-]{4,}\.", text) is None
