"""Membership lifecycle: how each joined member's memberships start, change and end.

Implements business_rules.md §6 (lifecycle), §7 (payment-failure endings) and
§8 (churn behaviour). Decisions are made at billing dates; there is no daily loop.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import date, timedelta

import numpy as np
import pyarrow as pa

from fitflow_gen.config import EngagementRules, GeneratorConfig, LifecycleRules, RejoinRules
from fitflow_gen.dates import anniversary, is_closed

STREAM_ENGAGEMENT = 3
STREAM_LIFECYCLE = 4
NOTICE_DAYS = 30
FINAL_RETRY_DAYS = 7  # payment attempts on day 0, +3 and +7 (§7)
DAYS_IN_WINDOW = 30  # "low engagement" looks at the last 30 days
DAYS_PER_WEEK = 7
MONTHS_PER_YEAR = 12
DAYS_PER_MONTH = 365.25 / MONTHS_PER_YEAR
LEAVING_REASONS = frozenset({"voluntary", "payment_failure"})


def notice_end_date(start: date, request: date) -> date:
    """Last day of the monthly billing period that contains `request` + 30 days."""
    if request < start:
        raise ValueError(f"cancellation request {request} is before membership start {start}")
    notice_end = request + timedelta(days=NOTICE_DAYS)
    n = 1
    while anniversary(start, n) <= notice_end:
        n += 1
    return anniversary(start, n) - timedelta(days=1)


def draw_baseline_engagement(rng: np.random.Generator, n: int, rules: EngagementRules) -> np.ndarray:
    """Starting expected visits per week for `n` members: gamma with the configured mean and shape."""
    return rng.gamma(rules.gamma_shape, rules.mean_weekly_visits / rules.gamma_shape, size=n)


def engagement_level(baseline: float, tenure_months: int, rules: EngagementRules) -> float:
    """Expected visits per week after `tenure_months`, declining linearly to a floor."""
    return baseline * max(rules.floor, 1 - rules.monthly_decline * tenure_months)


def is_low_engagement(weekly_visits: float, rules: EngagementRules) -> bool:
    """True when fewer than `low_visits_per_30_days` visits are expected in 30 days."""
    return weekly_visits * DAYS_IN_WINDOW < rules.low_visits_per_30_days * DAYS_PER_WEEK


def cancel_probability(
    rules: LifecycleRules,
    *,
    annual: bool,
    tenure_months: int,
    weekly_engagement: float,
    age_index: int,
    on: date,
) -> float:
    """Chance of a voluntary cancellation request (§8).

    Monthly plans: per billing period, with `on` the request date. Annual plan: once per
    term at renewal (`on`), as the yearly version of the reduced monthly rate.
    """
    monthly = rules.base_monthly_cancel_rate * rules.age_multipliers[age_index]
    if tenure_months < rules.early_tenure_months:
        monthly *= rules.early_tenure_multiplier
    if is_low_engagement(weekly_engagement, rules.engagement):
        monthly *= rules.low_engagement_multiplier
    window_start, window_end = rules.price_rise_window
    if window_start <= on <= window_end:
        monthly *= rules.price_rise_multiplier
    if not annual:
        return monthly
    return 1 - (1 - rules.annual_plan_multiplier * monthly) ** MONTHS_PER_YEAR


MEMBERSHIP_SCHEMA = pa.schema(
    [
        pa.field("person", pa.int64(), nullable=False),  # row index in the joins table
        pa.field("plan_id", pa.string(), nullable=False),
        pa.field("payment_method", pa.string(), nullable=False),
        pa.field("start_date", pa.date32(), nullable=False),
        pa.field("cancel_requested_date", pa.date32()),
        pa.field("end_date", pa.date32()),
        pa.field("end_reason", pa.string()),
        # Billing date of an invoice that fails all three attempts, where the day +7 attempt
        # falls after the data end. The membership goes on (§11a); billing needs the outcome.
        # Internal: never output.
        pa.field("unresolved_failure_date", pa.date32()),
        # Engagement declines from this date: the join or rejoin, kept across plan changes (§9).
        # Internal: recorded from the simulation without extra draws; never output.
        pa.field("decline_start", pa.date32(), nullable=False),
    ]
)


@dataclass(frozen=True)
class Lifecycle:
    memberships: pa.Table  # every membership from each club's opening to the data end
    baseline_engagement: np.ndarray  # starting expected visits per week, per person


@dataclass(frozen=True)
class _Person:
    index: int
    join_date: date
    age_index: int
    initial_plan_id: str
    baseline: float


def simulate_lifecycle(cfg: GeneratorConfig, joins: pa.Table) -> Lifecycle:
    rules = cfg.lifecycle
    club_ids = joins.column("club_id").to_pylist()
    join_dates = joins.column("join_date").to_pylist()
    age_bands = joins.column("age_band").to_pylist()
    plan_ids = joins.column("initial_plan_id").to_pylist()

    baseline = np.zeros(joins.num_rows)
    rows: list[dict] = []
    for i, club in enumerate(cfg.clubs):
        people = [p for p, c in enumerate(club_ids) if c == club.club_id]
        engagement_rng = np.random.default_rng([cfg.seed, STREAM_ENGAGEMENT, i])
        baseline[people] = draw_baseline_engagement(engagement_rng, len(people), rules.engagement)
        rng = np.random.default_rng([cfg.seed, STREAM_LIFECYCLE, i])
        for p in people:
            person = _Person(
                index=p,
                join_date=join_dates[p],
                age_index=cfg.age_bands.index(age_bands[p]),
                initial_plan_id=plan_ids[p],
                baseline=float(baseline[p]),
            )
            rows.extend(_person_memberships(person, cfg, rng))

    rows.sort(key=lambda r: (r["person"], r["start_date"]))
    return Lifecycle(
        memberships=pa.Table.from_pylist(rows, schema=MEMBERSHIP_SCHEMA),
        baseline_engagement=baseline,
    )


@dataclass(frozen=True)
class _Spell:
    """One membership being simulated, plus the relationship context it inherits."""

    plan_id: str
    payment_method: str
    start: date
    relationship_start: date  # churn tenure counts from here
    decline_start: date  # engagement decline counts from here
    cooling_off_eligible: bool  # annual memberships started by a join or rejoin (§6)


def _person_memberships(person: _Person, cfg: GeneratorConfig, rng: np.random.Generator) -> list[dict]:
    spell = _Spell(
        plan_id=person.initial_plan_id,
        payment_method=_draw_payment_method(cfg.lifecycle, rng),
        start=person.join_date,
        relationship_start=person.join_date,
        decline_start=person.join_date,
        cooling_off_eligible=True,
    )
    rows = []
    while spell is not None:
        row, next_spell = _simulate(person, spell, cfg, rng)
        rows.append(row)
        if next_spell is None and row["end_reason"] in LEAVING_REASONS:
            next_spell = _maybe_rejoin(spell, row["end_date"], cfg, rng)
        spell = next_spell
    return rows


def _maybe_rejoin(
    last: _Spell, left_on: date, cfg: GeneratorConfig, rng: np.random.Generator
) -> _Spell | None:
    """A former member may return after a gap, on a fresh plan and payment method (§6)."""
    rules = cfg.lifecycle.rejoin
    if rng.random() >= rules.probability:
        return None
    start = _next_open_day(left_on + timedelta(days=_draw_rejoin_gap(rules, rng)), cfg)
    if start > cfg.period_end:
        return None
    plans = cfg.plans
    continuous = (start - left_on).days <= rules.grace_days
    return _Spell(
        plan_id=plans[rng.choice(len(plans), p=cfg.acquisition.plan_mix)].plan_id,
        payment_method=_draw_payment_method(cfg.lifecycle, rng),
        start=start,
        relationship_start=last.relationship_start if continuous else start,
        decline_start=start,
        cooling_off_eligible=True,
    )


def _draw_rejoin_gap(rules: RejoinRules, rng: np.random.Generator) -> int:
    """Days from the end date to the rejoin: uniform within the grace period, else lognormal."""
    if rng.random() < rules.within_grace_share:
        return int(rng.integers(1, rules.grace_days + 1))
    median_days = rules.gap_median_months * DAYS_PER_MONTH
    while True:  # redraw until the gap is beyond the grace period
        gap = int(round(rng.lognormal(np.log(median_days), rules.gap_sigma)))
        if gap > rules.grace_days:
            return gap


def _next_open_day(day: date, cfg: GeneratorConfig) -> date:
    while is_closed(day, cfg):
        day += timedelta(days=1)
    return day


_Outcome = tuple[dict, "_Spell | None"]  # (membership row, next membership after a plan change)


def _simulate(
    person: _Person, spell: _Spell, cfg: GeneratorConfig, rng: np.random.Generator
) -> _Outcome:
    if _is_annual(spell.plan_id, cfg):
        return _simulate_annual(person, spell, cfg, rng)
    return _simulate_monthly(person, spell, cfg, rng)


def _is_annual(plan_id: str, cfg: GeneratorConfig) -> bool:
    return next(p for p in cfg.plans if p.plan_id == plan_id).billing_period == "annual"


def _simulate_annual(
    person: _Person, spell: _Spell, cfg: GeneratorConfig, rng: np.random.Generator
) -> _Outcome:
    """Cooling-off in the first term, then one cancellation decision per term (§6, §8)."""
    rules = cfg.lifecycle
    if spell.cooling_off_eligible and rng.random() < rules.cooling_off_rate:
        requested = spell.start + timedelta(days=int(rng.integers(rules.cooling_off_days)))
        if requested <= cfg.period_end:
            return _row(person, spell, requested, requested, "voluntary"), None

    unresolved: date | None = None
    k = 0
    while (term_start := anniversary(spell.start, MONTHS_PER_YEAR * k)) <= cfg.period_end:
        if k >= 1 and rng.random() < _terminal_failure_rate(spell, cfg):
            if _failure_is_final_by(term_start, cfg.period_end):
                return _row(person, spell, None, term_start - timedelta(days=1), "payment_failure"), None
            unresolved = term_start
            break
        if k >= 1 and rng.random() < cfg.lifecycle.plan_change_annual_rate:
            return _change_plan(person, spell, term_start, cfg, rng)
        renewal = anniversary(spell.start, MONTHS_PER_YEAR * (k + 1))
        p = cancel_probability(
            rules,
            annual=True,
            tenure_months=whole_months(spell.relationship_start, renewal),
            weekly_engagement=_engagement_on(person, spell, renewal, cfg),
            age_index=person.age_index,
            on=renewal,
        )
        if rng.random() < p:
            window = min(rules.annual_request_window_days, (renewal - term_start).days)
            requested = renewal - timedelta(days=int(rng.integers(1, window + 1)))
            if requested <= cfg.period_end:
                return _row(person, spell, requested, renewal - timedelta(days=1), "voluntary"), None
        k += 1
    return _row(person, spell, None, None, None, unresolved_failure=unresolved), None


def _simulate_monthly(
    person: _Person, spell: _Spell, cfg: GeneratorConfig, rng: np.random.Generator
) -> _Outcome:
    """Walk the billing periods of a monthly membership until it ends or the data ends.

    At each billing date: payment-failure ending first, then a plan change (only with no
    cancellation pending), then the cancellation draw for the new period. Invoices during a notice period can still fail (§6, §7).
    """
    pending: tuple[date, date] | None = None  # (request date, scheduled end)
    unresolved: date | None = None
    n = 0
    while (period_start := anniversary(spell.start, n)) <= cfg.period_end:
        if pending and period_start > pending[1]:
            break
        if n >= 1 and rng.random() < _terminal_failure_rate(spell, cfg):
            if _failure_is_final_by(period_start, cfg.period_end):
                requested = pending[0] if pending else None
                return _row(person, spell, requested, period_start - timedelta(days=1), "payment_failure"), None
            unresolved = period_start
            break
        if n >= 1 and pending is None and rng.random() < _monthly_plan_change_rate(cfg):
            return _change_plan(person, spell, period_start, cfg, rng)
        if pending is None:
            pending = _draw_monthly_cancellation(person, spell, n, period_start, cfg, rng)
        n += 1
    if pending:
        return _row(person, spell, pending[0], pending[1], "voluntary", unresolved_failure=unresolved), None
    return _row(person, spell, None, None, None, unresolved_failure=unresolved), None


def _monthly_plan_change_rate(cfg: GeneratorConfig) -> float:
    """Per-billing-date rate equivalent to the yearly plan-change rate."""
    return 1 - (1 - cfg.lifecycle.plan_change_annual_rate) ** (1 / MONTHS_PER_YEAR)


def _change_plan(
    person: _Person, spell: _Spell, billing_date: date, cfg: GeneratorConfig, rng: np.random.Generator
) -> _Outcome:
    """End this membership the day before `billing_date`; the new plan starts on it (§6)."""
    from_index = next(i for i, p in enumerate(cfg.plans) if p.plan_id == spell.plan_id)
    weights = cfg.lifecycle.plan_change_direction[from_index]
    new_plan = cfg.plans[rng.choice(len(cfg.plans), p=weights)].plan_id
    row = _row(person, spell, None, billing_date - timedelta(days=1), "plan_change")
    next_spell = dataclasses.replace(
        spell, plan_id=new_plan, start=billing_date, cooling_off_eligible=False
    )
    return row, next_spell


def _draw_monthly_cancellation(
    person: _Person,
    spell: _Spell,
    n: int,
    period_start: date,
    cfg: GeneratorConfig,
    rng: np.random.Generator,
) -> tuple[date, date] | None:
    period_days = (anniversary(spell.start, n + 1) - period_start).days
    requested = period_start + timedelta(days=int(rng.integers(period_days)))
    p = cancel_probability(
        cfg.lifecycle,
        annual=False,
        tenure_months=whole_months(spell.relationship_start, period_start),
        weekly_engagement=_engagement_on(person, spell, period_start, cfg),
        age_index=person.age_index,
        on=requested,
    )
    if rng.random() < p and requested <= cfg.period_end:
        return requested, notice_end_date(spell.start, requested)
    return None


def _terminal_failure_rate(spell: _Spell, cfg: GeneratorConfig) -> float:
    """Chance an invoice fails all three attempts (first attempt fails, no retry recovers)."""
    rules = cfg.lifecycle
    method = next(m for m in rules.payment_methods if m.method == spell.payment_method)
    return method.first_attempt_failure * (1 - rules.payment_recovery_rate)


def _failure_is_final_by(billing_date: date, data_end: date) -> bool:
    """The third attempt (day +7) has happened by the data end, so the ending is known."""
    return billing_date + timedelta(days=FINAL_RETRY_DAYS) <= data_end


def _engagement_on(person: _Person, spell: _Spell, day: date, cfg: GeneratorConfig) -> float:
    months = whole_months(spell.decline_start, day)
    return engagement_level(person.baseline, months, cfg.lifecycle.engagement)


def whole_months(start: date, day: date) -> int:
    """Completed whole months from `start` to `day`, using the anniversary-day calendar."""
    months = (day.year - start.year) * MONTHS_PER_YEAR + day.month - start.month
    return months - 1 if anniversary(start, months) > day else months


def _row(
    person: _Person,
    spell: _Spell,
    requested: date | None,
    end: date | None,
    reason: str | None,
    unresolved_failure: date | None = None,
) -> dict:
    return {
        "person": person.index,
        "plan_id": spell.plan_id,
        "payment_method": spell.payment_method,
        "start_date": spell.start,
        "cancel_requested_date": requested,
        "end_date": end,
        "end_reason": reason,
        "unresolved_failure_date": unresolved_failure,
        "decline_start": spell.decline_start,
    }


def _draw_payment_method(rules: LifecycleRules, rng: np.random.Generator) -> str:
    methods = rules.payment_methods
    return methods[rng.choice(len(methods), p=[m.share for m in methods])].method
