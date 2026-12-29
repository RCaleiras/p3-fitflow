"""Attendance (business_rules.md §9): which days each membership may visit, and the visits.

`accessible_days` implements the blocked-interval contract of §7 (Task 5b): every interval is
intersected with its membership's active days, and an empty interval (blocked_until <
blocked_from, a written-off invoice) blocks nothing.

RNG stream 6 draw contract (`candidate_visit_days`, `realise_visits`). For each person:

1. One generator is created, exactly once: `np.random.default_rng([seed, 6, person])`.
2. `rng.random(len(period))`: one daily uniform per calendar day of the data period (1,096
   for 2023-2025), whatever the person's memberships, blocks or closures are.
3. `rng.random((len(period), 3))` as one row-major block, one row per calendar day of the
   period. A visit on period day d uses row d in the column order (club switch, club pick,
   check-in).
4. `rng.standard_normal(len(period))` as a separate block drawn after the whole uniform block
   (it is not interleaved with the per-day uniforms): a visit on period day d uses normal d for
   its duration.

The per-visit draws are indexed by day, not by visit order (Q-5, `S10-Q5-STREAM6-V2` in
docs/decisions.md): a visit keeps its club, times and duration when other days gain or lose
visits, for example under a different `frequency_scale`. A person has at most one visit per
day because their memberships never overlap, so no row is used twice. The number of draws per
person is fixed (1,096 + 1,096 x 3 + 1,096 for 2023-2025).
5. All three uniforms of every visit are consumed regardless of plan, switch outcome or
   whether another club is open. The club pick is used only for a Premium visit whose switch
   uniform is below the configured share and only when another club is open that day.
6. Capping a check-out at closing and every other rule consume no further draw. There is no
   redraw of any value.

`candidate_visit_days` performs step 2 only and returns the candidate days. Determinism holds
for a fixed population ordering, configuration (including the order of `cfg.clubs`, which
indexes the club pick) and seed. `person` is the positional row index of the joins table, so
changing or reordering the joins re-keys the streams.

Later slices must not consume stream 6 or change steps 1-6: admission control (S7) makes no
draws, and defects (S8) use the independent stream 7.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, time, timedelta
from typing import NamedTuple

import numpy as np
import pyarrow as pa

from fitflow_gen.config import AgeMultipliers, CheckInWeights, GeneratorConfig
from fitflow_gen.dates import attendance_calendar, is_closed, is_weekend_hours_day, opening_hours
from fitflow_gen.members import MemberTables

STREAM_VISITS = 6  # streams 1-5 belong to acquisition, engagement, lifecycle and payments
DAYS_PER_WEEK = 7
WEEKEND_FIRST_WEEKDAY = 5  # Monday is 0
SECONDS_PER_HOUR = 3600

CANDIDATE_SCHEMA = pa.schema(
    [
        pa.field("membership_id", pa.string(), nullable=False),
        pa.field("member_id", pa.string(), nullable=False),
        pa.field("club_id", pa.string(), nullable=False),  # the home club
        pa.field("visit_date", pa.date32(), nullable=False),
    ]
)

# Internal handoff to admission control (S7). True check-out only: defects come later (stream 7).
REALISED_SCHEMA = pa.schema(
    [
        pa.field("membership_id", pa.string(), nullable=False),
        pa.field("member_id", pa.string(), nullable=False),
        pa.field("club_id", pa.string(), nullable=False),  # the club visited
        pa.field("check_in_at", pa.timestamp("s"), nullable=False),
        pa.field("check_out_at", pa.timestamp("s"), nullable=False),
    ]
)


def accessible_days(
    cfg: GeneratorConfig, memberships: pa.Table, blocked_intervals: pa.Table
) -> dict[str, np.ndarray]:
    """membership_id -> ascending datetime64[D] days on which the membership may visit.

    A day is accessible when it is within start..min(end, data end) and the data period, the
    clubs are open, and no non-empty blocked interval of that membership covers it.
    `memberships` needs membership_id, start_date and end_date (null while running).
    """
    period = np.arange(cfg.period_start, cfg.period_end + timedelta(days=1), dtype="datetime64[D]")
    is_open = np.array([not is_closed(d, cfg) for d in period.tolist()])
    blocks = _blocks_by_membership(blocked_intervals, set(memberships.column("membership_id").to_pylist()))

    result = {}
    for row in memberships.select(["membership_id", "start_date", "end_date"]).to_pylist():
        first = _index(max(row["start_date"], cfg.period_start), cfg)
        last = _index(min(row["end_date"] or cfg.period_end, cfg.period_end), cfg)
        allowed = np.zeros(len(period), dtype=bool)
        if first <= last:
            allowed[first : last + 1] = is_open[first : last + 1]
        for blocked_from, blocked_until in blocks.get(row["membership_id"], []):
            lo = max(_index(blocked_from, cfg), first)
            hi = min(_index(blocked_until, cfg), last)
            if lo <= hi:  # empty, or outside the active days: blocks nothing
                allowed[lo : hi + 1] = False
        result[row["membership_id"]] = period[allowed]
    return result


def active_member_days(cfg: GeneratorConfig, memberships: pa.Table) -> int:
    """Calendar days on which a membership is active within the data period.

    The denominator of the approved frequency metric. Counts start..min(end, data end), both
    ends inclusive, clipped to the period; blocked days, closure days and days before a club
    opens all stay in. Never confuse it with the accessible days of `accessible_days`.
    """
    total = 0
    for row in memberships.select(["start_date", "end_date"]).to_pylist():
        first = max(row["start_date"], cfg.period_start)
        last = min(row["end_date"] or cfg.period_end, cfg.period_end)
        total += max(0, (last - first).days + 1)
    return total


def weekly_visit_frequency(visit_count: int, active_days: int) -> float:
    """Visits per member-week: visits / (active member-days / 7)."""
    if active_days <= 0:
        raise ValueError("active member-days must be positive")
    return visit_count / (active_days / DAYS_PER_WEEK)


def _blocks_by_membership(intervals: pa.Table, known: set[str]) -> dict[str, list[tuple[date, date]]]:
    blocks: dict[str, list[tuple[date, date]]] = {}
    for b in intervals.to_pylist():
        if b["membership_id"] not in known:
            raise ValueError(f"blocked interval {b['invoice_id']} refers to unknown membership {b['membership_id']}")
        blocks.setdefault(b["membership_id"], []).append((b["blocked_from"], b["blocked_until"]))
    return blocks


def _index(day: date, cfg: GeneratorConfig) -> int:
    """Position of `day` in the data period (may fall outside 0..len-1)."""
    return (day - cfg.period_start).days


# --- the probability of a visit on a day --------------------------------------------------------


def daily_visit_probability(
    cfg: GeneratorConfig, baseline: float, decline_start: date, days: np.ndarray
) -> np.ndarray:
    """Chance of a real visit on each of `days`: min(1, s x f / 7 x day weight x seasonality).

    f is the engagement level after the whole months since `decline_start` (§9). Weekdays
    weigh 1 and Saturday/Sunday `weekend_weight`, rescaled so a week still sums to 7 visits
    per f. A national holiday weighs like a weekend day (U9).
    """
    rules = attendance_calendar(cfg).visit_days
    engagement = cfg.lifecycle.engagement
    tenure = _whole_months_since(decline_start, days)
    weekly = baseline * np.maximum(engagement.floor, 1 - engagement.monthly_decline * tenure)
    weekend_days = DAYS_PER_WEEK - WEEKEND_FIRST_WEEKDAY
    normaliser = DAYS_PER_WEEK / (WEEKEND_FIRST_WEEKDAY + weekend_days * rules.weekend_weight)
    weekend = np.fromiter((is_weekend_hours_day(d, cfg) for d in days.tolist()), dtype=bool, count=len(days))
    weight = np.where(weekend, rules.weekend_weight, 1.0) * normaliser
    month = days.astype("datetime64[M]").astype("int64") % 12
    season = np.asarray(rules.seasonality)[month]
    return np.minimum(1.0, rules.frequency_scale * weekly / DAYS_PER_WEEK * weight * season)


def _whole_months_since(start: date, days: np.ndarray) -> np.ndarray:
    """Vectorised `lifecycle.whole_months`: completed months on the anniversary-day calendar."""
    month_starts = days.astype("datetime64[M]")
    first_of_month = month_starts.astype("datetime64[D]")
    day_of_month = (days - first_of_month).astype("int64") + 1
    next_month = (month_starts + np.timedelta64(1, "M")).astype("datetime64[D]")
    days_in_month = (next_month - first_of_month).astype("int64")
    month_index = month_starts.astype("int64") + 1970 * 12  # months since year 0
    months = month_index - (start.year * 12 + start.month - 1)
    anniversary_day = np.minimum(start.day, days_in_month)
    return months - (anniversary_day > day_of_month)


# --- candidate days and visits, one generator per person ------------------------------------------


@dataclass(frozen=True)
class _Context:
    """Everything per-person generation needs, shared by every person."""

    cfg: GeneratorConfig
    period: np.ndarray  # datetime64[D], one per calendar day of the data period
    accessible: dict[str, np.ndarray]
    home_club: dict[str, str]  # member_id -> home club_id
    age_band: dict[str, str]  # member_id -> age band registered at joining (A2: no ageing)
    plan_of: dict[str, str]  # membership_id -> plan_id
    club_ids: tuple[str, ...]
    club_index: dict[str, int]
    open_seconds: np.ndarray  # [club, day] opening time in seconds after midnight
    close_seconds: np.ndarray  # [club, day] closing time; equals open when the club is closed
    weekend: np.ndarray  # [day] Saturday, Sunday or a national holiday (dates.is_weekend_hours_day)


def _context(cfg: GeneratorConfig, members: MemberTables, blocked_intervals: pa.Table) -> _Context:
    attendance_calendar(cfg)  # fail early on a config without attendance rules
    period = np.arange(cfg.period_start, cfg.period_end + timedelta(days=1), dtype="datetime64[D]")
    day_list = period.tolist()
    member_rows = members.member.to_pylist()
    opens = np.zeros((len(cfg.clubs), len(period)), dtype="int64")
    closes = np.zeros_like(opens)
    for i, club in enumerate(cfg.clubs):
        for j, day in enumerate(day_list):
            hours = opening_hours(club, day, cfg)
            if hours is not None:
                opens[i, j], closes[i, j] = _seconds(hours[0]), _seconds(hours[1])
    return _Context(
        cfg=cfg,
        period=period,
        accessible=accessible_days(cfg, members.membership, blocked_intervals),
        home_club={r["member_id"]: r["home_club_id"] for r in member_rows},
        age_band={r["member_id"]: r["age_band"] for r in member_rows},
        plan_of={r["membership_id"]: r["plan_id"] for r in members.membership.to_pylist()},
        club_ids=tuple(c.club_id for c in cfg.clubs),
        club_index={c.club_id: i for i, c in enumerate(cfg.clubs)},
        open_seconds=opens,
        close_seconds=closes,
        weekend=np.array([is_weekend_hours_day(d, cfg) for d in day_list], dtype=bool),
    )


def _seconds(t: time) -> int:
    return t.hour * SECONDS_PER_HOUR + t.minute * 60 + t.second


def _people(members: MemberTables) -> dict[int, list[dict]]:
    by_person: dict[int, list[dict]] = defaultdict(list)
    for row in members.internal.to_pylist():
        by_person[row["person"]].append(row)
    return {p: sorted(rows, key=lambda r: r["start_date"]) for p, rows in sorted(by_person.items())}


def _person_rng(cfg: GeneratorConfig, person: int) -> np.random.Generator:
    return np.random.default_rng([cfg.seed, STREAM_VISITS, person])


def _candidates(ctx: _Context, rng: np.random.Generator, rows: list[dict]) -> list[tuple[dict, np.ndarray]]:
    """(membership row, day positions) per membership, consuming one uniform per period day.

    The uniforms are drawn first and in full, so a person's days never depend on which of
    their days are accessible. The same `rng` then continues into the visit draws.
    """
    uniforms = rng.random(len(ctx.period))
    found = []
    for row in rows:
        club = ctx.club_index[ctx.home_club[row["member_id"]]]
        days = ctx.accessible[row["membership_id"]]
        position = np.searchsorted(ctx.period, days)
        is_open = ctx.close_seconds[club, position] > ctx.open_seconds[club, position]
        days, position = days[is_open], position[is_open]
        p = daily_visit_probability(ctx.cfg, row["baseline_engagement"], row["decline_start"], days)
        found.append((row, position[uniforms[position] < p]))
    return found


def candidate_visit_days(
    cfg: GeneratorConfig, members: MemberTables, blocked_intervals: pa.Table
) -> pa.Table:
    """Days on which each member may make a real visit, before times, clubs and admission.

    Per person, stream 6 seeded [seed, 6, person] gives one uniform per calendar day of the
    period, drawn whatever the person's memberships are. A day is a candidate when it is
    accessible (§7 blocked intervals, closures), the home club is open, and its uniform is
    below the day's probability. No make-up visits: an inaccessible day is simply lost.
    """
    ctx = _context(cfg, members, blocked_intervals)
    rows = []
    for person, memberships in _people(members).items():
        for row, positions in _candidates(ctx, _person_rng(cfg, person), memberships):
            club = ctx.home_club[row["member_id"]]
            rows += [
                {
                    "membership_id": row["membership_id"],
                    "member_id": row["member_id"],
                    "club_id": club,
                    "visit_date": ctx.period[i].item(),
                }
                for i in positions
            ]
    rows.sort(key=lambda r: (r["member_id"], r["visit_date"]))
    return pa.Table.from_pylist(rows, schema=CANDIDATE_SCHEMA)


def realise_visits(
    cfg: GeneratorConfig, members: MemberTables, blocked_intervals: pa.Table
) -> pa.Table:
    """A true check-in, true check-out and visited club for every candidate day (Q4-Q7, Q10).

    Each person's single generator, seeded [seed, 6, person], draws the daily uniforms and
    then continues: a (club switch, club pick, check-in) uniform triple per period day, then one
    standard normal per period day for the duration. A visit uses the triple and the normal of
    its own day. The check-in uniform of that triple picks the second by inverse CDF over the
    allowed window, weighted by peak band and the member's age band (`check_in_segments`);
    segments are cached per call for each age band, window and day type.
    The result is internal: nothing is published and defects (stream 7) are not applied.
    """
    ctx = _context(cfg, members, blocked_intervals)
    rules = attendance_calendar(cfg).visit_realisation
    off_peak_plans = {p.plan_id for p in cfg.plans if p.off_peak_only}
    off_peak_window = off_peak_window_seconds(cfg)
    weights = rules.check_in_weights
    segments: dict[tuple[str, int, int, bool], tuple[Segment, ...]] = {}
    premium_plans = {p.plan_id for p in cfg.plans if p.access_scope == "all_clubs"}
    log_median = np.log(rules.duration_median_minutes * 60)
    out = []
    for person, memberships in _people(members).items():
        rng = _person_rng(cfg, person)
        found = _candidates(ctx, rng, memberships)
        visits = sorted(((int(i), row) for row, positions in found for i in positions), key=lambda v: v[0])
        triples = rng.random((len(ctx.period), 3))
        normals = rng.standard_normal(len(ctx.period))
        for position, row in visits:
            (switch, pick, when), z = triples[position], normals[position]
            home = ctx.club_index[ctx.home_club[row["member_id"]]]
            plan = ctx.plan_of[row["membership_id"]]
            club = home
            if plan in premium_plans and switch < rules.premium_other_club_share:
                club = _other_club(ctx, home, position, pick)
            start, end = _check_in_window(ctx, club, position, plan in off_peak_plans, off_peak_window)
            key = (ctx.age_band[row["member_id"]], start, end, bool(ctx.weekend[position]))
            if key not in segments:
                segments[key] = check_in_segments(weights, key[0], (start, end), off_peak_window, key[3])
            check_in = pick_check_in(segments[key], when)
            duration = max(1, round(float(np.exp(log_median + rules.duration_sigma * z))))
            check_out = min(check_in + duration, int(ctx.close_seconds[club, position]))
            midnight = ctx.period[position].astype("datetime64[s]")
            out.append(
                {
                    "membership_id": row["membership_id"],
                    "member_id": row["member_id"],
                    "club_id": ctx.club_ids[club],
                    "check_in_at": (midnight + np.timedelta64(check_in, "s")).item(),
                    "check_out_at": (midnight + np.timedelta64(check_out, "s")).item(),
                }
            )
    out.sort(key=lambda r: (r["check_in_at"], r["member_id"]))
    return pa.Table.from_pylist(out, schema=REALISED_SCHEMA)


def _other_club(ctx: _Context, home: int, position: int, pick: float) -> int:
    """Uniform choice among the other clubs open that day; stays home if there is none."""
    others = [
        i
        for i in range(len(ctx.club_ids))
        if i != home and ctx.close_seconds[i, position] > ctx.open_seconds[i, position]
    ]
    return others[int(pick * len(others))] if others else home


def off_peak_window_seconds(cfg: GeneratorConfig) -> tuple[int, int]:
    """attendance.off_peak_weekday_window as [start, end) seconds after midnight."""
    start, end = attendance_calendar(cfg).off_peak_weekday_window
    return _seconds(start), _seconds(end)


def _check_in_window(
    ctx: _Context, club: int, position: int, off_peak_only: bool, off_peak_window: tuple[int, int]
) -> tuple[int, int]:
    """[start, end) seconds after midnight in which the plan allows a check-in at `club`."""
    start, end = int(ctx.open_seconds[club, position]), int(ctx.close_seconds[club, position])
    if off_peak_only and not ctx.weekend[position]:
        start, end = max(start, off_peak_window[0]), min(end, off_peak_window[1])
    if end <= start:
        raise ValueError(f"no check-in window at {ctx.club_ids[club]} on {ctx.period[position]}")
    return start, end


# --- the check-in weight of an hour (D3, D6): pure functions used by realise_visits ---------------


class Segment(NamedTuple):
    """[start, end) seconds after midnight with one constant check-in weight."""

    start: int
    end: int
    weight: float


def check_in_segments(
    weights: CheckInWeights,
    age_band: str,
    window: tuple[int, int],
    off_peak_window: tuple[int, int],
    weekend_hours_day: bool,
) -> tuple[Segment, ...]:
    """Split the check-in `window` [start, end) into pieces of constant weight w = peak x age.

    peak is `peak_weight` inside a peak band, else 1. age comes from the member's age band (a band
    left out of the config weighs 1): from `evening_start` on it is `evening` (this takes
    precedence); before `morning_end`, or inside `off_peak_window`, it is `morning_or_off_peak`,
    applied once to that union; otherwise 1. The off-peak window only counts on a weekday: a
    weekend or holiday (`weekend_hours_day`) has no off-peak hours. A band is age_band as fixed
    when the member joined (A2): members are not aged during the data period.
    """
    start, end = window
    if end <= start:
        raise ValueError(f"empty check-in window [{start}, {end})")
    multipliers = weights.age_multipliers.get(age_band, AgeMultipliers())
    peaks = [(_seconds(lo), _seconds(hi)) for lo, hi in weights.peak_bands]
    morning_end, evening_start = _seconds(weights.morning_end), _seconds(weights.evening_start)
    off_peak = [] if weekend_hours_day else [off_peak_window]
    edges = [edge for band in peaks + off_peak for edge in band] + [morning_end, evening_start]
    cuts = sorted({start, end} | {edge for edge in edges if start < edge < end})
    segments = []
    for first, last in zip(cuts, cuts[1:]):  # every edge is a cut, so the weight is constant inside
        peak = weights.peak_weight if any(lo <= first < hi for lo, hi in peaks) else 1.0
        if first >= evening_start:
            age = multipliers.evening
        elif first < morning_end or any(lo <= first < hi for lo, hi in off_peak):
            age = multipliers.morning_or_off_peak
        else:
            age = 1.0
        segments.append(Segment(first, last, peak * age))
    return tuple(segments)


def pick_check_in(segments: Sequence[Segment], when: float) -> int:
    """The whole second in [start, end) at which the weighted CDF of `segments` reaches `when`.

    `when` is the existing uniform in [0, 1). With every weight 1 this is
    start + int(when x (end - start)). The result is capped at the last second of its segment.
    """
    if not segments:
        raise ValueError("no check-in segments")
    if not 0 <= when < 1:
        raise ValueError(f"the uniform must be in [0, 1), got {when!r}")
    cumulative, total = [], 0.0
    for segment in segments:
        total += segment.weight * (segment.end - segment.start)
        cumulative.append(total)
    target = when * total
    index = min(bisect_right(cumulative, target), len(segments) - 1)
    segment = segments[index]
    before = cumulative[index - 1] if index else 0.0
    second = segment.start + int((target - before) / segment.weight)
    return min(max(second, segment.start), segment.end - 1)
