"""Generate the warehouse calendar seeds from config/generator.yaml.

The generator configuration is the single source of truth for public holidays,
closed days, opening hours and the off-peak window; the dbt calendar models read
these values from seeds instead of repeating them.

    PYTHONPATH=src python scripts/build_calendar_seeds.py            # write warehouse/seeds/*.csv
    PYTHONPATH=src python scripts/build_calendar_seeds.py --check    # exit 1 if a seed is stale
"""

from __future__ import annotations

import argparse
import csv
import io
import sys
from datetime import time
from pathlib import Path

from fitflow_gen.config import GeneratorConfig, load_config

DEFAULT_CONFIG = Path("config/generator.yaml")
DEFAULT_OUT_DIR = Path("warehouse/seeds")

SEED_COLUMNS: dict[str, tuple[str, ...]] = {
    "calendar_public_holidays": ("holiday_date",),
    "calendar_closed_days": ("month", "day"),
    "calendar_opening_hours": ("club_format", "day_type", "open_time", "close_time"),
    "calendar_off_peak_window": ("start_time", "end_time"),
}


def _clock(value: time) -> str:
    return value.strftime("%H:%M:%S")


def build_seed_rows(cfg: GeneratorConfig) -> dict[str, list[dict]]:
    """Seed name -> rows, each seed sorted so the output is deterministic."""
    opening_hours = []
    for club_format, hours in cfg.attendance.opening_hours.items():
        opening_hours.append(
            {
                "club_format": club_format,
                "day_type": "weekday",
                "open_time": _clock(hours.weekday_open),
                "close_time": _clock(hours.weekday_close),
            }
        )
        opening_hours.append(
            {
                "club_format": club_format,
                "day_type": "weekend",
                "open_time": _clock(hours.weekend_open),
                "close_time": _clock(hours.weekend_close),
            }
        )
    off_peak_start, off_peak_end = cfg.attendance.off_peak_weekday_window
    return {
        "calendar_public_holidays": [
            {"holiday_date": d.isoformat()} for d in sorted(cfg.attendance.public_holidays)
        ],
        "calendar_closed_days": [
            {"month": month, "day": day} for month, day in sorted(cfg.closed_days)
        ],
        "calendar_opening_hours": sorted(
            opening_hours, key=lambda r: (r["club_format"], r["day_type"])
        ),
        "calendar_off_peak_window": [
            {"start_time": _clock(off_peak_start), "end_time": _clock(off_peak_end)}
        ],
    }


def _render_csv(columns: tuple[str, ...], rows: list[dict]) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def main(config: Path, out_dir: Path, check: bool) -> int:
    seeds = build_seed_rows(load_config(config))
    stale = []
    for name, rows in seeds.items():
        path = out_dir / f"{name}.csv"
        content = _render_csv(SEED_COLUMNS[name], rows)
        if check:
            on_disk = path.read_bytes().decode("utf-8") if path.exists() else None
            if on_disk != content:
                stale.append(path)
        else:
            out_dir.mkdir(parents=True, exist_ok=True)
            with path.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(content)
    for path in stale:
        print(f"stale or missing seed: {path}", file=sys.stderr)
    return 1 if stale else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--check", action="store_true", help="fail if seeds differ from the config")
    args = parser.parse_args()
    sys.exit(main(args.config, args.out, args.check))
