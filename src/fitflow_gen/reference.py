"""Reference (dimension source) tables: club, plan and plan_price.

These tables are fully determined by the config; they use no randomness.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal

import pyarrow as pa

from fitflow_gen.config import GeneratorConfig, Plan, PriceIncrease

MONEY = pa.decimal128(10, 2)
CENT = Decimal("0.01")

CLUB_SCHEMA = pa.schema(
    [
        pa.field("club_id", pa.string(), nullable=False),
        pa.field("club_name", pa.string(), nullable=False),
        pa.field("club_format", pa.string(), nullable=False),
        pa.field("open_date", pa.date32(), nullable=False),
        pa.field("max_safe_occupancy", pa.int32(), nullable=False),
    ]
)

PLAN_SCHEMA = pa.schema(
    [
        pa.field("plan_id", pa.string(), nullable=False),
        pa.field("plan_name", pa.string(), nullable=False),
        pa.field("billing_period", pa.string(), nullable=False),
        pa.field("access_scope", pa.string(), nullable=False),
        pa.field("off_peak_only", pa.bool_(), nullable=False),
        pa.field("base_price", MONEY, nullable=False),
    ]
)

# valid_from and valid_to are both inclusive; valid_to is null for the current price.
PLAN_PRICE_SCHEMA = pa.schema(
    [
        pa.field("plan_id", pa.string(), nullable=False),
        pa.field("valid_from", pa.date32(), nullable=False),
        pa.field("valid_to", pa.date32(), nullable=True),
        pa.field("list_price", MONEY, nullable=False),
    ]
)


def build_reference_tables(cfg: GeneratorConfig) -> dict[str, pa.Table]:
    return {
        "club": _club_table(cfg),
        "plan": _plan_table(cfg),
        "plan_price": _plan_price_table(cfg),
    }


def apply_increase(price: Decimal, increase: PriceIncrease) -> Decimal:
    """Raise a price by a percentage, rounded half-up to the increase's rounding step."""
    raised = price * (1 + increase.percent / 100)
    steps = (raised / increase.rounding).quantize(Decimal("1"), rounding=ROUND_HALF_UP)
    return (steps * increase.rounding).quantize(CENT)


def _club_table(cfg: GeneratorConfig) -> pa.Table:
    rows = [
        {
            "club_id": c.club_id,
            "club_name": c.name,
            "club_format": c.format,
            "open_date": c.open_date,
            "max_safe_occupancy": c.max_safe_occupancy,
        }
        for c in cfg.clubs
    ]
    return pa.Table.from_pylist(rows, schema=CLUB_SCHEMA)


def _plan_table(cfg: GeneratorConfig) -> pa.Table:
    rows = [
        {
            "plan_id": p.plan_id,
            "plan_name": p.name,
            "billing_period": p.billing_period,
            "access_scope": p.access_scope,
            "off_peak_only": p.off_peak_only,
            "base_price": p.base_price,
        }
        for p in cfg.plans
    ]
    return pa.Table.from_pylist(rows, schema=PLAN_SCHEMA)


def _plan_price_table(cfg: GeneratorConfig) -> pa.Table:
    rows = [row for plan in cfg.plans for row in _price_versions(plan, cfg)]
    return pa.Table.from_pylist(rows, schema=PLAN_PRICE_SCHEMA)


def _price_versions(plan: Plan, cfg: GeneratorConfig) -> list[dict]:
    starts = [cfg.period_start] + [i.effective_date for i in cfg.price_increases]
    prices = [plan.base_price]
    for increase in cfg.price_increases:
        prices.append(apply_increase(prices[-1], increase))

    ends = [s - timedelta(days=1) for s in starts[1:]] + [None]
    return [
        {"plan_id": plan.plan_id, "valid_from": s, "valid_to": e, "list_price": p}
        for s, e, p in zip(starts, ends, prices)
    ]
