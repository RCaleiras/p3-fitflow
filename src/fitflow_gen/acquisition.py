"""Member acquisition: who joins each club, when, and with which attributes.

Covers every join from each club's opening date to the end of the period
(business_rules.md §4, §5, §8). Joins before period.start form the run-in; the
lifecycle step later keeps only members still active when the period starts.

Each club draws from its own random stream, seeded by (seed, stream, club index),
so adding a club or another generator step never changes existing draws.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import numpy as np
import pyarrow as pa

from fitflow_gen.dates import month_end, months_between, open_days
from fitflow_gen.config import Club, GeneratorConfig

STREAM_CLUB_MIX = 1
STREAM_JOINS = 2
GENDERS = ("female", "male", "undisclosed")

JOIN_SCHEMA = pa.schema(
    [
        pa.field("club_id", pa.string(), nullable=False),
        pa.field("join_date", pa.date32(), nullable=False),
        pa.field("age_band", pa.string(), nullable=False),
        pa.field("gender", pa.string(), nullable=False),
        pa.field("acquisition_channel", pa.string(), nullable=False),
        pa.field("initial_plan_id", pa.string(), nullable=False),
    ]
)


@dataclass(frozen=True)
class ClubMix:
    """Attribute shares drawn once per club (fractions of all members)."""

    channel_shares: tuple[float, ...]  # aligned with cfg.channel_ranges
    female_share: float
    undisclosed_share: float

    @property
    def gender_shares(self) -> tuple[float, float, float]:
        male = 1 - self.female_share - self.undisclosed_share
        return (self.female_share, male, self.undisclosed_share)


def draw_club_mixes(cfg: GeneratorConfig) -> dict[str, ClubMix]:
    return {
        club.club_id: _draw_club_mix(cfg, np.random.default_rng([cfg.seed, STREAM_CLUB_MIX, i]))
        for i, club in enumerate(cfg.clubs)
    }


def generate_joins(cfg: GeneratorConfig) -> pa.Table:
    mixes = draw_club_mixes(cfg)
    rows = []
    for i, club in enumerate(cfg.clubs):
        rng = np.random.default_rng([cfg.seed, STREAM_JOINS, i])
        rows.extend(_club_joins(club, mixes[club.club_id], cfg, rng))
    rows.sort(key=lambda r: (r["join_date"], r["club_id"]))  # stable: keeps draw order per day
    return pa.Table.from_pylist(rows, schema=JOIN_SCHEMA)


def opening_boost(months_since_open: int, cfg: GeneratorConfig) -> float:
    """x multiplier in the opening month, falling evenly to x1 at month `opening_boost_months`."""
    rules = cfg.acquisition
    step = (rules.opening_boost_multiplier - 1) / max(rules.opening_boost_months - 1, 1)
    return max(1.0, rules.opening_boost_multiplier - step * months_since_open)


def _draw_club_mix(cfg: GeneratorConfig, rng: np.random.Generator) -> ClubMix:
    raw = [rng.uniform(r.low, r.high) for r in cfg.channel_ranges]
    channel_shares = tuple(float(s / sum(raw)) for s in raw)

    undisclosed = float(rng.uniform(cfg.gender.undisclosed_low, cfg.gender.undisclosed_high))
    female_of_rest = float(rng.uniform(cfg.gender.female_low, cfg.gender.female_high))
    return ClubMix(
        channel_shares=channel_shares,
        female_share=female_of_rest * (1 - undisclosed),
        undisclosed_share=undisclosed,
    )


def _club_joins(club: Club, mix: ClubMix, cfg: GeneratorConfig, rng: np.random.Generator) -> list[dict]:
    base_per_month = club.steady_state_members * cfg.acquisition.target_monthly_churn
    rows = []
    for k, month in enumerate(months_between(club.open_date, cfg.period_end)):
        days = _open_days_in_month(month, club.open_date, cfg)
        if not days:
            continue
        coverage = len(days) / month_end(month).day
        expected = (
            base_per_month
            * cfg.acquisition.seasonality[month.month - 1]
            * opening_boost(k, cfg)
            * coverage
        )
        count = int(rng.poisson(expected))
        rows.extend(_draw_members(club, mix, cfg, rng, days, count))
    return rows


def _open_days_in_month(month: date, open_date: date, cfg: GeneratorConfig) -> list[date]:
    last = min(month_end(month), cfg.period_end)
    return open_days(max(month, open_date), last, cfg)


def _draw_members(
    club: Club,
    mix: ClubMix,
    cfg: GeneratorConfig,
    rng: np.random.Generator,
    days: list[date],
    count: int,
) -> list[dict]:
    join_days = rng.integers(0, len(days), size=count)
    ages = rng.choice(len(cfg.age_bands), size=count, p=club.age_mix)
    genders = rng.choice(len(GENDERS), size=count, p=mix.gender_shares)
    channels = rng.choice(len(cfg.channel_ranges), size=count, p=mix.channel_shares)
    plans = rng.choice(len(cfg.plans), size=count, p=cfg.acquisition.plan_mix)
    return [
        {
            "club_id": club.club_id,
            "join_date": days[d],
            "age_band": cfg.age_bands[a],
            "gender": GENDERS[g],
            "acquisition_channel": cfg.channel_ranges[c].channel,
            "initial_plan_id": cfg.plans[p].plan_id,
        }
        for d, a, g, c, p in zip(join_days, ages, genders, channels, plans)
    ]
