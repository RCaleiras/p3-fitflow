"""The warehouse calendar seeds are generated from config/generator.yaml."""

from __future__ import annotations

import importlib.util
from datetime import date
from pathlib import Path

import pytest

from fitflow_gen.config import load_config

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = REPO_ROOT / "config" / "generator.yaml"
SCRIPT_PATH = REPO_ROOT / "scripts" / "build_calendar_seeds.py"
SEEDS_DIR = REPO_ROOT / "warehouse" / "seeds"


@pytest.fixture(scope="module")
def builder():
    spec = importlib.util.spec_from_file_location("build_calendar_seeds", SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def cfg():
    return load_config(CONFIG_PATH)


@pytest.fixture(scope="module")
def rows(builder, cfg):
    return builder.build_seed_rows(cfg)


def test_holidays_match_the_config(rows, cfg):
    dates = {date.fromisoformat(r["holiday_date"]) for r in rows["calendar_public_holidays"]}
    assert dates == set(cfg.attendance.public_holidays)
    assert date(2023, 4, 7) in dates
    assert date(2024, 3, 29) in dates


def test_closed_days_are_jan1_may1_dec25(rows):
    closed = {(r["month"], r["day"]) for r in rows["calendar_closed_days"]}
    assert closed == {(1, 1), (5, 1), (12, 25)}


def test_opening_hours_cover_three_formats_and_two_day_types(rows):
    hours = rows["calendar_opening_hours"]
    assert len(hours) == 6
    assert {r["day_type"] for r in hours} == {"weekday", "weekend"}
    assert len({r["club_format"] for r in hours}) == 3
    compact_weekday = next(
        r for r in hours if r["club_format"] == "compact" and r["day_type"] == "weekday"
    )
    assert compact_weekday["open_time"] == "06:00:00"
    assert compact_weekday["close_time"] == "22:00:00"


def test_committed_seeds_match_the_config(builder):
    assert builder.main(CONFIG_PATH, SEEDS_DIR, check=True) == 0


def test_check_fails_when_a_seed_is_stale_or_missing(builder, tmp_path):
    builder.main(CONFIG_PATH, tmp_path, check=False)
    assert builder.main(CONFIG_PATH, tmp_path, check=True) == 0

    altered = tmp_path / "calendar_closed_days.csv"
    altered.write_text(altered.read_text(encoding="utf-8") + "6,6" + chr(10), encoding="utf-8")
    assert builder.main(CONFIG_PATH, tmp_path, check=True) == 1

    altered.unlink()
    assert builder.main(CONFIG_PATH, tmp_path, check=True) == 1
