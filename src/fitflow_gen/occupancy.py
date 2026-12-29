"""True hourly occupancy of the real visits (metric_definitions.md §9).

Occupancy of a club-hour is the seconds that visits overlap the slot [h:00, h+1:00), divided
by 3600: the average number of people present. Everything is counted in whole seconds so the
ceiling check (Σ overlap < capacity × 3600) has no rounding error. Pure functions, no RNG.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta

SECONDS_PER_HOUR = 3600
ONE_HOUR = timedelta(hours=1)


def overlap_seconds_by_hour(check_in: datetime, check_out: datetime) -> dict[datetime, int]:
    """Seconds the visit [check_in, check_out) overlaps each hour slot it touches."""
    _validate(check_in, check_out)
    overlaps = {}
    slot = check_in.replace(minute=0, second=0)
    while slot < check_out:
        seconds = (min(check_out, slot + ONE_HOUR) - max(check_in, slot)) // timedelta(seconds=1)
        overlaps[slot] = seconds
        slot += ONE_HOUR
    return overlaps


def true_hourly_occupancy(visits: Iterable[Mapping]) -> dict[tuple[str, datetime], int]:
    """(club_id, slot start) -> total overlap seconds of the visits, using true check-outs."""
    totals: dict[tuple[str, datetime], int] = defaultdict(int)
    for v in visits:
        for slot, seconds in overlap_seconds_by_hour(v["check_in_at"], v["check_out_at"]).items():
            totals[(v["club_id"], slot)] += seconds
    return dict(totals)


def below_capacity(overlap_seconds: int, capacity: int) -> bool:
    """The strict ceiling: a club-hour must stay under its maximum safe occupancy."""
    return overlap_seconds < capacity * SECONDS_PER_HOUR


def _validate(check_in: datetime, check_out: datetime | None) -> None:
    if check_out is None:
        raise ValueError("true occupancy needs the true check-out of every visit")
    if check_in.microsecond or check_out.microsecond:
        raise ValueError(f"visit times must be whole seconds: {check_in}, {check_out}")
    if check_out < check_in:
        raise ValueError(f"check-out {check_out} is before check-in {check_in}")
