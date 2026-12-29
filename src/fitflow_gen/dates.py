"""Calendar helpers shared by every generator step (business_rules.md §3)."""

from __future__ import annotations

from datetime import date, time, timedelta

from fitflow_gen.config import AttendanceCalendar, Club, ConfigError, GeneratorConfig

SATURDAY = 5  # date.weekday(): Monday is 0


def is_closed(day: date, cfg: GeneratorConfig) -> bool:
    return (day.month, day.day) in cfg.closed_days


def open_days(start: date, end: date, cfg: GeneratorConfig) -> list[date]:
    """Days in [start, end] (inclusive) on which clubs are open."""
    days = (start + timedelta(days=i) for i in range((end - start).days + 1))
    return [d for d in days if not is_closed(d, cfg)]


def month_start(day: date) -> date:
    return day.replace(day=1)


def month_end(day: date) -> date:
    return add_months(day, 1) - timedelta(days=1)


def add_months(day: date, months: int) -> date:
    """First day of the month `months` after the month containing `day`."""
    total = day.year * 12 + day.month - 1 + months
    return date(total // 12, total % 12 + 1, 1)


def anniversary(start: date, months: int) -> date:
    """Billing date `months` after `start` on the same day, or the month's last day if it has none."""
    first = add_months(start, months)
    return first.replace(day=min(start.day, month_end(first).day))


def months_between(start: date, end: date) -> list[date]:
    """First day of every month from the month of `start` to the month of `end`."""
    months = []
    current = month_start(start)
    while current <= end:
        months.append(current)
        current = add_months(current, 1)
    return months


def is_public_holiday(day: date, cfg: GeneratorConfig) -> bool:
    """A listed national holiday (no municipal holidays, no Carnival)."""
    return day in attendance_calendar(cfg).public_holidays


def is_weekend_hours_day(day: date, cfg: GeneratorConfig) -> bool:
    """Saturday, Sunday or a national holiday: the days that use weekend opening hours (§3)."""
    return day.weekday() >= SATURDAY or is_public_holiday(day, cfg)


def opening_hours(club: Club, day: date, cfg: GeneratorConfig) -> tuple[time, time] | None:
    """(open, close) of `club` on `day`, or None when the club is closed or not yet open."""
    hours = attendance_calendar(cfg).opening_hours[club.format]
    if day < club.open_date or is_closed(day, cfg):
        return None
    if is_weekend_hours_day(day, cfg):
        return hours.weekend_open, hours.weekend_close
    return hours.weekday_open, hours.weekday_close


def attendance_calendar(cfg: GeneratorConfig) -> AttendanceCalendar:
    if cfg.attendance is None:
        raise ConfigError("the config has no attendance section (opening hours and holidays)")
    return cfg.attendance
