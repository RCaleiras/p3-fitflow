"""Calibrate lifecycle.base_monthly_cancel_rate (business_rules.md §8, Task 4b).

Bisects the base rate until the average month-end active members of the established
clubs (C01-C03) over the period equals the sum of their steady_state_members. Prints
the rate; copy it into config/generator.yaml by hand.

Run: python scripts/calibrate_churn.py [--config PATH]
"""

from __future__ import annotations

import argparse
import dataclasses
import logging
from collections import Counter
from pathlib import Path

from fitflow_gen.acquisition import generate_joins
from fitflow_gen.config import GeneratorConfig, load_config
from fitflow_gen.dates import month_end, months_between
from fitflow_gen.lifecycle import simulate_lifecycle

ESTABLISHED = ("C01", "C02", "C03")
LOW, HIGH = 0.005, 0.08
ITERATIONS = 14  # interval width (HIGH - LOW) / 2**14 < 0.00001

log = logging.getLogger("calibrate_churn")


def average_active(cfg: GeneratorConfig, joins) -> float:
    """Average month-end active members of the established clubs over the period."""
    club_of = joins.column("club_id").to_pylist()
    rows = simulate_lifecycle(cfg, joins).memberships.to_pylist()
    months = [month_end(m) for m in months_between(cfg.period_start, cfg.period_end)]
    total = Counter()
    for r in rows:
        if club_of[r["person"]] not in ESTABLISHED:
            continue
        for day in months:
            if r["start_date"] <= day and (r["end_date"] is None or r["end_date"] >= day):
                total[day] += 1
    return sum(total.values()) / len(months)


def calibrate(cfg: GeneratorConfig) -> float:
    joins = generate_joins(cfg)  # joins do not depend on the churn rate
    target = sum(c.steady_state_members for c in cfg.clubs if c.club_id in ESTABLISHED)
    low, high = LOW, HIGH
    for _ in range(ITERATIONS):
        rate = (low + high) / 2
        trial = dataclasses.replace(
            cfg, lifecycle=dataclasses.replace(cfg.lifecycle, base_monthly_cancel_rate=rate)
        )
        active = average_active(trial, joins)
        log.info("base rate %.5f -> average active %.0f (target %d)", rate, active, target)
        # A higher churn rate means fewer active members.
        low, high = (rate, high) if active > target else (low, rate)
    return round((low + high) / 2, 4)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path("config/generator.yaml"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    log.info("calibrated base_monthly_cancel_rate: %.4f", calibrate(load_config(args.config)))


if __name__ == "__main__":
    main()
