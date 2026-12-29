import hashlib
from datetime import date
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from fitflow_gen.config import load_config
from fitflow_gen.reference import build_reference_tables
from fitflow_gen.writer import write_tables

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "generator.yaml"
MONEY = pa.decimal128(10, 2)


@pytest.fixture(scope="module")
def tables():
    return build_reference_tables(load_config(CONFIG_PATH))


def test_builds_exactly_the_reference_tables(tables):
    assert set(tables) == {"club", "plan", "plan_price"}


def test_club_table_has_one_row_per_club(tables):
    club = tables["club"].to_pylist()

    assert [r["club_id"] for r in club] == ["C01", "C02", "C03", "C04"]
    assert club[3] == {
        "club_id": "C04",
        "club_name": "FitFlow Margem Sul",
        "club_format": "compact",
        "open_date": date(2024, 9, 1),
        "max_safe_occupancy": 110,
    }


def test_plan_table_has_one_row_per_plan(tables):
    plan = tables["plan"].to_pylist()

    assert [r["plan_id"] for r in plan] == ["P01", "P02", "P03", "P04"]
    assert plan[1]["off_peak_only"] is True
    assert plan[3]["access_scope"] == "all_clubs"


def test_plan_price_matches_approved_prices(tables):
    rows = tables["plan_price"].to_pylist()
    prices = {(r["plan_id"], r["valid_from"]): r["list_price"] for r in rows}

    assert prices == {
        ("P01", date(2023, 1, 1)): Decimal("59.90"),
        ("P02", date(2023, 1, 1)): Decimal("39.90"),
        ("P03", date(2023, 1, 1)): Decimal("599.00"),
        ("P04", date(2023, 1, 1)): Decimal("69.90"),
        ("P01", date(2025, 1, 1)): Decimal("64.70"),
        ("P02", date(2025, 1, 1)): Decimal("43.10"),
        ("P03", date(2025, 1, 1)): Decimal("646.90"),
        ("P04", date(2025, 1, 1)): Decimal("75.50"),
    }


def test_plan_price_periods_are_contiguous_and_last_is_open(tables):
    rows = sorted(tables["plan_price"].to_pylist(), key=lambda r: (r["plan_id"], r["valid_from"]))

    for plan_id in {r["plan_id"] for r in rows}:
        versions = [r for r in rows if r["plan_id"] == plan_id]
        assert versions[0]["valid_to"] == date(2024, 12, 31)
        assert versions[-1]["valid_to"] is None


def test_money_columns_use_exact_decimals(tables):
    assert tables["plan"].schema.field("base_price").type == MONEY
    assert tables["plan_price"].schema.field("list_price").type == MONEY


def test_written_files_are_labelled_synthetic(tables, tmp_path):
    write_tables(tables, tmp_path)

    metadata = pq.read_schema(tmp_path / "club.parquet").metadata
    assert metadata[b"synthetic"] == b"true"


def test_same_config_produces_byte_identical_files(tmp_path):
    cfg = load_config(CONFIG_PATH)
    write_tables(build_reference_tables(cfg), tmp_path / "run1")
    write_tables(build_reference_tables(cfg), tmp_path / "run2")

    for name in ("club", "plan", "plan_price"):
        first = hashlib.sha256((tmp_path / "run1" / f"{name}.parquet").read_bytes()).hexdigest()
        second = hashlib.sha256((tmp_path / "run2" / f"{name}.parquet").read_bytes()).hexdigest()
        assert first == second, name
