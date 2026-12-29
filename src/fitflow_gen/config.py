"""Load and validate config/generator.yaml into immutable, typed settings.

Validation fails fast with a ConfigError naming the offending field, so a bad
assumption never silently reaches the generated data.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from types import MappingProxyType
from typing import Any

import yaml

CLUB_FORMATS = frozenset({"flagship", "standard", "compact"})
BILLING_PERIODS = frozenset({"monthly", "annual"})
ACCESS_SCOPES = frozenset({"home_club", "all_clubs"})
CENT = Decimal("0.01")
PAYMENT_METHODS = ("direct_debit", "card", "mb_way")


class ConfigError(ValueError):
    """Raised when the generator configuration breaks a documented rule."""


@dataclass(frozen=True)
class Club:
    club_id: str
    name: str
    format: str
    open_date: date
    max_safe_occupancy: int
    steady_state_members: int
    age_mix: tuple[float, ...]  # fractions, aligned with GeneratorConfig.age_bands


@dataclass(frozen=True)
class ShareRange:
    channel: str
    low: float  # fraction
    high: float


@dataclass(frozen=True)
class GenderRules:
    undisclosed_low: float  # fraction of all members
    undisclosed_high: float
    female_low: float  # fraction of members who disclosed gender
    female_high: float


@dataclass(frozen=True)
class AcquisitionRules:
    target_monthly_churn: float
    seasonality: tuple[float, ...]  # 12 multipliers, January first
    plan_mix: tuple[float, ...]  # fractions, aligned with GeneratorConfig.plans
    opening_boost_multiplier: float
    opening_boost_months: int


@dataclass(frozen=True)
class Plan:
    plan_id: str
    name: str
    billing_period: str
    access_scope: str
    off_peak_only: bool
    base_price: Decimal


@dataclass(frozen=True)
class PriceIncrease:
    effective_date: date
    percent: Decimal
    rounding: Decimal


@dataclass(frozen=True)
class EngagementRules:
    mean_weekly_visits: float
    gamma_shape: float
    monthly_decline: float  # fraction of the starting level lost per month of tenure
    floor: float  # fraction of the starting level never declined below
    low_visits_per_30_days: float


@dataclass(frozen=True)
class PaymentMethod:
    method: str
    share: float  # fraction of memberships
    first_attempt_failure: float


@dataclass(frozen=True)
class RejoinRules:
    probability: float
    grace_days: int
    within_grace_share: float
    gap_median_months: float
    gap_sigma: float


@dataclass(frozen=True)
class LifecycleRules:
    base_monthly_cancel_rate: float
    early_tenure_months: int
    early_tenure_multiplier: float
    annual_plan_multiplier: float
    low_engagement_multiplier: float
    age_multipliers: tuple[float, ...]  # aligned with GeneratorConfig.age_bands
    price_rise_window: tuple[date, date]  # inclusive
    price_rise_multiplier: float
    engagement: EngagementRules
    annual_request_window_days: int
    cooling_off_days: int
    cooling_off_rate: float
    payment_methods: tuple[PaymentMethod, ...]
    payment_recovery_rate: float
    plan_change_annual_rate: float
    plan_change_direction: tuple[tuple[float, ...], ...]  # [from][to], aligned with plans
    rejoin: RejoinRules


@dataclass(frozen=True)
class BillingRules:
    joining_fee: Decimal  # §4: never refundable, never charged on a plan change
    rejoin_fee_gap_days: int  # a rejoin pays the fee only if the gap is more than this


@dataclass(frozen=True)
class OpeningHours:
    """Open and close on the hour, for weekdays and for weekend days (holidays included)."""

    weekday_open: time
    weekday_close: time
    weekend_open: time
    weekend_close: time


@dataclass(frozen=True)
class VisitDayRules:
    weekend_weight: float  # Saturday/Sunday relative to a weekday, before normalisation
    seasonality: tuple[float, ...]  # 12 multipliers, January first
    frequency_scale: float  # visits-only scaling of the engagement level (A4)


@dataclass(frozen=True)
class AgeMultipliers:
    """Check-in weight multipliers for one age band; a part left out of the config weighs 1."""

    morning_or_off_peak: float = 1.0  # opening to morning_end, and the off-peak hours
    evening: float = 1.0  # evening_start to closing


@dataclass(frozen=True)
class CheckInWeights:
    peak_bands: tuple[tuple[time, time], ...]  # [start, end) bands, in order, none overlapping
    peak_weight: float  # weight of an hour inside a peak band; every other hour weighs 1
    morning_end: time
    evening_start: time
    age_multipliers: Mapping[str, AgeMultipliers]  # by age band; a band left out weighs 1


@dataclass(frozen=True)
class VisitRealisationRules:
    duration_median_minutes: float  # lognormal median of a visit's duration
    duration_sigma: float  # lognormal shape (sigma of the log)
    premium_other_club_share: float  # share of Premium visits made at another club
    check_in_weights: CheckInWeights


@dataclass(frozen=True)
class AttendanceCalendar:
    opening_hours: Mapping[str, OpeningHours]  # by club format
    off_peak_weekday_window: tuple[time, time]  # [start, end) on weekdays; weekends are all off-peak
    public_holidays: frozenset[date]  # national holidays that use weekend hours (§3)
    visit_days: VisitDayRules
    visit_realisation: VisitRealisationRules


@dataclass(frozen=True)
class GeneratorConfig:
    seed: int
    period_start: date
    period_end: date
    currency: str
    closed_days: tuple[tuple[int, int], ...]  # (month, day)
    age_bands: tuple[str, ...]
    clubs: tuple[Club, ...]
    plans: tuple[Plan, ...]
    price_increases: tuple[PriceIncrease, ...]
    channel_ranges: tuple[ShareRange, ...]
    gender: GenderRules
    acquisition: AcquisitionRules
    lifecycle: LifecycleRules
    billing: BillingRules
    # Absent in configurations written before the attendance step (Task 6).
    attendance: AttendanceCalendar | None = None


def load_config(path: Path) -> GeneratorConfig:
    with Path(path).open(encoding="utf-8") as f:
        return parse_config(yaml.safe_load(f))


def parse_config(raw: dict[str, Any]) -> GeneratorConfig:
    seed = _require(raw, "seed")
    if not isinstance(seed, int) or isinstance(seed, bool) or seed < 0:
        raise ConfigError(f"seed must be a non-negative integer, got {seed!r}")

    period = _require(raw, "period")
    start = _as_date(_require(period, "start"), "period.start")
    end = _as_date(_require(period, "end"), "period.end")
    if end <= start:
        raise ConfigError(f"period.end ({end}) must be after period.start ({start})")

    age_bands = tuple(str(b) for b in _require(raw, "age_bands"))
    clubs = tuple(_parse_club(c, age_bands) for c in _require(raw, "clubs"))
    _check_unique([c.club_id for c in clubs], "club_id")

    plans = tuple(_parse_plan(p) for p in _require(raw, "plans"))
    _check_unique([p.plan_id for p in plans], "plan_id")

    increases = tuple(
        _parse_price_increase(i, start, end) for i in raw.get("price_increases", [])
    )

    closed_days = tuple(_parse_month_day(d) for d in _require(raw, "closed_days"))
    return GeneratorConfig(
        seed=seed,
        period_start=start,
        period_end=end,
        currency=str(_require(raw, "currency")),
        closed_days=closed_days,
        age_bands=age_bands,
        clubs=clubs,
        plans=plans,
        price_increases=tuple(sorted(increases, key=lambda i: i.effective_date)),
        channel_ranges=_parse_channel_ranges(_require(raw, "channel_ranges")),
        gender=_parse_gender(_require(raw, "gender")),
        acquisition=_parse_acquisition(_require(raw, "acquisition"), plans),
        lifecycle=_parse_lifecycle(_require(raw, "lifecycle"), age_bands, plans),
        billing=_parse_billing(_require(raw, "billing")),
        attendance=_parse_attendance(raw.get("attendance"), start, end, closed_days, age_bands),
    )


def _parse_attendance(
    raw: Any,
    start: date,
    end: date,
    closed_days: tuple[tuple[int, int], ...],
    age_bands: tuple[str, ...],
) -> AttendanceCalendar | None:
    if raw is None:
        return None
    hours_raw = _require(raw, "opening_hours")
    if not isinstance(hours_raw, dict) or set(map(str, hours_raw)) != set(CLUB_FORMATS):
        raise ConfigError(f"attendance.opening_hours must have exactly these keys: {sorted(CLUB_FORMATS)}")
    hours = {
        fmt: _parse_opening_hours(hours_raw[fmt], f"attendance.opening_hours.{fmt}")
        for fmt in sorted(CLUB_FORMATS)
    }
    window = _parse_time_range(
        _require(raw, "off_peak_weekday_window"), "attendance.off_peak_weekday_window"
    )
    for fmt, h in hours.items():
        if not (h.weekday_open <= window[0] and window[1] <= h.weekday_close):
            raise ConfigError(
                f"attendance.off_peak_weekday_window must be within the weekday hours of {fmt}"
            )
    holidays = _parse_holidays(_require(raw, "public_holidays"), start, end)
    for month, day in closed_days:
        for year in range(start.year, end.year + 1):
            closure = _date_or_none(year, month, day)
            if closure and start <= closure <= end and closure not in holidays:
                raise ConfigError(
                    f"closed_days entry {month:02d}-{day:02d} must be listed in "
                    f"attendance.public_holidays for {year}"
                )
    return AttendanceCalendar(
        opening_hours=MappingProxyType(hours),
        off_peak_weekday_window=window,
        public_holidays=holidays,
        visit_days=_parse_visit_days(_require(raw, "visit_days")),
        visit_realisation=_parse_visit_realisation(_require(raw, "visit_realisation"), age_bands),
    )


def _parse_visit_realisation(raw: Any, age_bands: tuple[str, ...]) -> VisitRealisationRules:
    owner = "attendance.visit_realisation"
    return VisitRealisationRules(
        duration_median_minutes=_multiplier(raw, "duration_median_minutes", owner),
        duration_sigma=_multiplier(raw, "duration_sigma", owner),
        premium_other_club_share=_fraction(raw, "premium_other_club_share", owner),
        check_in_weights=_parse_check_in_weights(
            _require(raw, "check_in_weights"), age_bands, f"{owner}.check_in_weights"
        ),
    )


def _parse_check_in_weights(raw: Any, age_bands: tuple[str, ...], owner: str) -> CheckInWeights:
    if not isinstance(raw, dict):
        raise ConfigError(f"{owner} must be a mapping")
    morning_end = _parse_hour(_require(raw, "morning_end"), f"{owner}.morning_end")
    evening_start = _parse_hour(_require(raw, "evening_start"), f"{owner}.evening_start")
    if morning_end > evening_start:
        raise ConfigError(
            f"{owner}: morning_end {morning_end:%H:%M} must not be after evening_start {evening_start:%H:%M}"
        )
    return CheckInWeights(
        peak_bands=_parse_peak_bands(_require(raw, "peak_bands"), f"{owner}.peak_bands"),
        peak_weight=_finite_multiplier(raw, "peak_weight", owner),
        morning_end=morning_end,
        evening_start=evening_start,
        age_multipliers=_parse_age_multipliers(
            _require(raw, "age_multipliers"), age_bands, f"{owner}.age_multipliers"
        ),
    )


def _parse_peak_bands(raw: Any, field: str) -> tuple[tuple[time, time], ...]:
    if not isinstance(raw, list) or not raw:
        raise ConfigError(f"{field} must be a non-empty list of [start, end] HH:MM pairs")
    bands = tuple(sorted(_parse_time_range(band, f"{field}[{i}]") for i, band in enumerate(raw)))
    for earlier, later in zip(bands, bands[1:]):
        if later[0] < earlier[1]:
            raise ConfigError(
                f"{field} bands overlap: {earlier[0]:%H:%M}-{earlier[1]:%H:%M} "
                f"and {later[0]:%H:%M}-{later[1]:%H:%M}"
            )
    return bands


def _parse_age_multipliers(
    raw: Any, age_bands: tuple[str, ...], field: str
) -> Mapping[str, AgeMultipliers]:
    if not isinstance(raw, dict):
        raise ConfigError(f"{field} must map age bands to multipliers")
    parsed = {}
    for band, parts in raw.items():
        band_field = f"{field}.{band}"
        if str(band) not in age_bands:
            raise ConfigError(f"{band_field}: not one of the age bands {list(age_bands)}")
        if not isinstance(parts, dict):
            raise ConfigError(f"{band_field} must map morning_or_off_peak and/or evening to multipliers")
        unknown = sorted(set(map(str, parts)) - {"morning_or_off_peak", "evening"})
        if unknown:
            raise ConfigError(f"{band_field}: unknown multiplier {unknown[0]!r}")
        parsed[str(band)] = AgeMultipliers(
            **{key: _finite_multiplier(parts, key, band_field) for key in parts}
        )
    return MappingProxyType(parsed)


def _parse_visit_days(raw: Any) -> VisitDayRules:
    season = _require(raw, "seasonality")
    if not isinstance(season, dict) or set(season) != set(range(1, 13)):
        raise ConfigError("attendance.visit_days.seasonality must have exactly the months 1-12")
    return VisitDayRules(
        weekend_weight=_multiplier(raw, "weekend_weight", "attendance.visit_days"),
        seasonality=tuple(
            _multiplier({m: season[m]}, m, "attendance.visit_days.seasonality") for m in range(1, 13)
        ),
        frequency_scale=_multiplier(raw, "frequency_scale", "attendance.visit_days"),
    )


def _parse_opening_hours(raw: Any, field: str) -> OpeningHours:
    weekday = _parse_time_range(_require(raw, "weekday"), f"{field}.weekday")
    weekend = _parse_time_range(_require(raw, "weekend"), f"{field}.weekend")
    return OpeningHours(weekday[0], weekday[1], weekend[0], weekend[1])


def _parse_time_range(raw: Any, field: str) -> tuple[time, time]:
    """[open, close] as "HH:MM" strings on the hour, open before close."""
    if not isinstance(raw, list) or len(raw) != 2:
        raise ConfigError(f"{field} must be [open, close] as HH:MM strings")
    opens, closes = (_parse_hour(v, field) for v in raw)
    if not opens < closes:
        raise ConfigError(f"{field}: open {raw[0]} must be before close {raw[1]}")
    return opens, closes


def _parse_hour(value: Any, field: str) -> time:
    text = str(value)
    if not (len(text) == 5 and text[2] == ":" and text[:2].isdigit() and text[3:].isdigit()):
        raise ConfigError(f"{field}: times must be HH:MM, got {value!r}")
    hour, minute = int(text[:2]), int(text[3:])
    if hour > 23 or minute > 59:
        raise ConfigError(f"{field}: times must be HH:MM, got {value!r}")
    if minute != 0:
        raise ConfigError(f"{field}: times must be on the hour, got {value!r}")
    return time(hour)


def _parse_holidays(raw: Any, start: date, end: date) -> frozenset[date]:
    if not isinstance(raw, list) or not raw:
        raise ConfigError("attendance.public_holidays must be a non-empty list of dates")
    days = [_as_date(v, "attendance.public_holidays") for v in raw]
    _check_unique([d.isoformat() for d in days], "attendance.public_holidays date")
    outside = sorted(d for d in days if not start <= d <= end)
    if outside:
        raise ConfigError(f"attendance.public_holidays outside the period: {outside[0]}")
    return frozenset(days)


def _date_or_none(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _parse_lifecycle(
    raw: dict[str, Any], age_bands: tuple[str, ...], plans: tuple[Plan, ...]
) -> LifecycleRules:
    multipliers = _require(raw, "churn_multipliers")
    early = _require(multipliers, "early_tenure")
    window = _require(multipliers, "price_rise_window")
    window_start = _as_date(_require(window, "start"), "price_rise_window.start")
    window_end = _as_date(_require(window, "end"), "price_rise_window.end")
    if window_end < window_start:
        raise ConfigError("price_rise_window.end must not be before price_rise_window.start")

    age = _require(multipliers, "age")
    if not isinstance(age, dict) or set(map(str, age)) != set(age_bands):
        raise ConfigError(f"churn_multipliers.age must have exactly these keys: {list(age_bands)}")

    cancellation = _require(raw, "cancellation")
    plan_changes = _require(raw, "plan_changes")
    return LifecycleRules(
        base_monthly_cancel_rate=_fraction(raw, "base_monthly_cancel_rate", "lifecycle"),
        early_tenure_months=_positive_int(early, "months", "early_tenure"),
        early_tenure_multiplier=_multiplier(early, "multiplier", "early_tenure"),
        annual_plan_multiplier=_multiplier(multipliers, "annual_plan", "churn_multipliers"),
        low_engagement_multiplier=_multiplier(multipliers, "low_engagement", "churn_multipliers"),
        age_multipliers=tuple(
            _multiplier({b: age[b]}, b, "churn_multipliers.age") for b in age_bands
        ),
        price_rise_window=(window_start, window_end),
        price_rise_multiplier=_multiplier(window, "multiplier", "price_rise_window"),
        engagement=_parse_engagement(_require(raw, "engagement")),
        annual_request_window_days=_positive_int(
            cancellation, "annual_request_window_days", "cancellation"
        ),
        cooling_off_days=_positive_int(cancellation, "cooling_off_days", "cancellation"),
        cooling_off_rate=_fraction(cancellation, "cooling_off_rate", "cancellation"),
        payment_methods=_parse_payment_methods(_require(raw, "payment_methods")),
        payment_recovery_rate=_fraction(raw, "payment_recovery_rate", "lifecycle"),
        plan_change_annual_rate=_fraction(plan_changes, "annual_rate", "plan_changes"),
        plan_change_direction=_parse_direction(_require(plan_changes, "direction"), plans),
        rejoin=_parse_rejoin(_require(raw, "rejoin")),
    )


def _parse_billing(raw: dict[str, Any]) -> BillingRules:
    fee = _as_decimal(_require(raw, "joining_fee"), "billing.joining_fee")
    if fee <= 0 or fee != fee.quantize(CENT):
        raise ConfigError("billing.joining_fee must be positive with at most 2 decimals")
    return BillingRules(
        joining_fee=fee,
        rejoin_fee_gap_days=_positive_int(raw, "rejoin_fee_gap_days", "billing"),
    )


def _parse_engagement(raw: dict[str, Any]) -> EngagementRules:
    floor = _require(raw, "floor")
    if not isinstance(floor, (int, float)) or not 0 < floor <= 1:
        raise ConfigError("engagement.floor must be in (0, 1]")
    return EngagementRules(
        mean_weekly_visits=_multiplier(raw, "mean_weekly_visits", "engagement"),
        gamma_shape=_multiplier(raw, "gamma_shape", "engagement"),
        monthly_decline=_fraction(raw, "monthly_decline", "engagement"),
        floor=float(floor),
        low_visits_per_30_days=_multiplier(raw, "low_visits_per_30_days", "engagement"),
    )


def _parse_payment_methods(raw: Any) -> tuple[PaymentMethod, ...]:
    if not isinstance(raw, dict) or set(raw) != set(PAYMENT_METHODS):
        raise ConfigError(f"payment_methods must have exactly these keys: {list(PAYMENT_METHODS)}")
    shares = _parse_mix(
        {m: _require(raw[m], "share") for m in PAYMENT_METHODS}, PAYMENT_METHODS, "payment_methods"
    )
    return tuple(
        PaymentMethod(
            method=m,
            share=share,
            first_attempt_failure=_fraction(raw[m], "first_attempt_failure", f"payment_methods.{m}"),
        )
        for m, share in zip(PAYMENT_METHODS, shares)
    )


def _parse_direction(raw: Any, plans: tuple[Plan, ...]) -> tuple[tuple[float, ...], ...]:
    plan_ids = tuple(p.plan_id for p in plans)
    if not isinstance(raw, dict) or set(raw) != set(plan_ids):
        raise ConfigError(f"plan_changes.direction must have a row for each plan: {list(plan_ids)}")
    matrix = []
    for from_id in plan_ids:
        others = tuple(p for p in plan_ids if p != from_id)
        row = _parse_mix(raw[from_id], others, f"plan_changes.direction.{from_id}")
        to_share = dict(zip(others, row))
        matrix.append(tuple(to_share.get(to_id, 0.0) for to_id in plan_ids))
    return tuple(matrix)


def _parse_rejoin(raw: dict[str, Any]) -> RejoinRules:
    return RejoinRules(
        probability=_fraction(raw, "probability", "rejoin"),
        grace_days=_positive_int(raw, "grace_days", "rejoin"),
        within_grace_share=_fraction(raw, "within_grace_share", "rejoin"),
        gap_median_months=_multiplier(raw, "gap_median_months", "rejoin"),
        gap_sigma=_multiplier(raw, "gap_sigma", "rejoin"),
    )


def _fraction(raw: dict[str, Any], key: str, owner: str) -> float:
    """A rate strictly between 0 and 1."""
    value = _require(raw, key)
    if not isinstance(value, (int, float)) or isinstance(value, bool) or not 0 < value < 1:
        raise ConfigError(f"{owner}.{key} must be between 0 and 1, got {value!r}")
    return float(value)


def _multiplier(raw: dict[str, Any], key: str, owner: str) -> float:
    value = _require(raw, key)
    if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
        raise ConfigError(f"{owner}.{key} must be a positive number, got {value!r}")
    return float(value)


def _finite_multiplier(raw: dict[str, Any], key: str, owner: str) -> float:
    value = _multiplier(raw, key, owner)
    if not math.isfinite(value):
        raise ConfigError(f"{owner}.{key} must be a finite number, got {value!r}")
    return value


def _parse_club(raw: dict[str, Any], age_bands: tuple[str, ...]) -> Club:
    club_id = str(_require(raw, "club_id"))
    club_format = _require(raw, "format")
    if club_format not in CLUB_FORMATS:
        raise ConfigError(f"club {club_id}: format must be one of {sorted(CLUB_FORMATS)}")
    return Club(
        club_id=club_id,
        name=str(_require(raw, "name")),
        format=club_format,
        open_date=_as_date(_require(raw, "open_date"), f"club {club_id}: open_date"),
        max_safe_occupancy=_positive_int(raw, "max_safe_occupancy", f"club {club_id}"),
        steady_state_members=_positive_int(raw, "steady_state_members", f"club {club_id}"),
        age_mix=_parse_mix(_require(raw, "age_mix"), age_bands, f"club {club_id}: age_mix"),
    )


def _parse_channel_ranges(raw: dict[str, Any]) -> tuple[ShareRange, ...]:
    if not isinstance(raw, dict) or not raw:
        raise ConfigError("channel_ranges must map each channel to [low, high]")
    ranges = []
    for channel, bounds in raw.items():
        low, high = _parse_range(bounds, f"channel_ranges.{channel}")
        ranges.append(ShareRange(channel=str(channel), low=low, high=high))
    if sum(r.low for r in ranges) > 1 or sum(r.high for r in ranges) < 1:
        raise ConfigError("channel_ranges cannot produce shares that add up to 100%")
    return tuple(ranges)


def _parse_gender(raw: dict[str, Any]) -> GenderRules:
    undisclosed_low, undisclosed_high = _parse_range(
        _require(raw, "undisclosed"), "gender.undisclosed"
    )
    female_low, female_high = _parse_range(
        _require(raw, "female_of_remainder"), "gender.female_of_remainder"
    )
    return GenderRules(undisclosed_low, undisclosed_high, female_low, female_high)


def _parse_acquisition(raw: dict[str, Any], plans: tuple[Plan, ...]) -> AcquisitionRules:
    churn = _require(raw, "target_monthly_churn")
    if not isinstance(churn, (int, float)) or not 0 < churn < 1:
        raise ConfigError("acquisition.target_monthly_churn must be between 0 and 1")

    seasonality = _require(raw, "seasonality")
    if not isinstance(seasonality, dict) or any(m not in range(1, 13) for m in seasonality):
        raise ConfigError("acquisition.seasonality keys must be month numbers 1-12")
    if any(not isinstance(v, (int, float)) or v <= 0 for v in seasonality.values()):
        raise ConfigError("acquisition.seasonality multipliers must be positive")

    boost = _require(raw, "opening_boost")
    multiplier = _require(boost, "first_month_multiplier")
    months = _require(boost, "months")
    if not isinstance(multiplier, (int, float)) or multiplier < 1:
        raise ConfigError("acquisition.opening_boost.first_month_multiplier must be >= 1")
    if not isinstance(months, int) or months < 1:
        raise ConfigError("acquisition.opening_boost.months must be a positive integer")

    plan_ids = tuple(p.plan_id for p in plans)
    return AcquisitionRules(
        target_monthly_churn=float(churn),
        seasonality=tuple(float(seasonality.get(m, 1.0)) for m in range(1, 13)),
        plan_mix=_parse_mix(_require(raw, "plan_mix"), plan_ids, "acquisition.plan_mix"),
        opening_boost_multiplier=float(multiplier),
        opening_boost_months=months,
    )


def _parse_mix(raw: Any, keys: tuple[str, ...], field: str) -> tuple[float, ...]:
    """Percent mix with exactly `keys`, summing to 100 -> fractions in `keys` order."""
    if not isinstance(raw, dict) or set(map(str, raw)) != set(keys):
        raise ConfigError(f"{field} must have exactly these keys: {list(keys)}")
    values = {str(k): v for k, v in raw.items()}
    if any(not isinstance(v, (int, float)) or v < 0 for v in values.values()):
        raise ConfigError(f"{field} values must be non-negative numbers")
    if abs(sum(values.values()) - 100) > 1e-9:
        raise ConfigError(f"{field} must sum to 100, got {sum(values.values())}")
    return tuple(values[k] / 100 for k in keys)


def _parse_range(raw: Any, field: str) -> tuple[float, float]:
    """[low, high] in percent -> fractions, with 0 <= low <= high <= 100."""
    if not isinstance(raw, list) or len(raw) != 2:
        raise ConfigError(f"{field} must be [low, high] in percent")
    low, high = raw
    if not all(isinstance(v, (int, float)) for v in raw) or not 0 <= low <= high <= 100:
        raise ConfigError(f"{field} must satisfy 0 <= low <= high <= 100, got {raw}")
    return low / 100, high / 100


def _parse_month_day(raw: Any) -> tuple[int, int]:
    try:
        month, day = (int(part) for part in str(raw).split("-"))
        date(2024, month, day)  # leap year, so 02-29 is accepted
    except ValueError as exc:
        raise ConfigError(f"closed_days entries must be MM-DD, got {raw!r}") from exc
    return month, day


def _positive_int(raw: dict[str, Any], key: str, owner: str) -> int:
    value = _require(raw, key)
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ConfigError(f"{owner}: {key} must be a positive integer")
    return value


def _parse_plan(raw: dict[str, Any]) -> Plan:
    plan_id = str(_require(raw, "plan_id"))
    billing_period = _require(raw, "billing_period")
    if billing_period not in BILLING_PERIODS:
        raise ConfigError(f"plan {plan_id}: billing_period must be one of {sorted(BILLING_PERIODS)}")
    access_scope = _require(raw, "access_scope")
    if access_scope not in ACCESS_SCOPES:
        raise ConfigError(f"plan {plan_id}: access_scope must be one of {sorted(ACCESS_SCOPES)}")
    price = _as_decimal(_require(raw, "base_price"), f"plan {plan_id}: base_price")
    if price <= 0 or price != price.quantize(CENT):
        raise ConfigError(f"plan {plan_id}: base_price must be positive with at most 2 decimals")
    off_peak_only = _require(raw, "off_peak_only")
    if not isinstance(off_peak_only, bool):
        raise ConfigError(f"plan {plan_id}: off_peak_only must be true or false")
    return Plan(
        plan_id=plan_id,
        name=str(_require(raw, "name")),
        billing_period=billing_period,
        access_scope=access_scope,
        off_peak_only=off_peak_only,
        base_price=price,
    )


def _parse_price_increase(raw: dict[str, Any], start: date, end: date) -> PriceIncrease:
    effective = _as_date(_require(raw, "effective_date"), "price_increases.effective_date")
    if not start < effective <= end:
        raise ConfigError(f"price_increases.effective_date {effective} must fall inside the period")
    percent = _as_decimal(_require(raw, "percent"), "price_increases.percent")
    if percent <= 0:
        raise ConfigError("price_increases.percent must be positive")
    rounding = _as_decimal(_require(raw, "rounding"), "price_increases.rounding")
    if rounding <= 0:
        raise ConfigError("price_increases.rounding must be positive")
    return PriceIncrease(effective_date=effective, percent=percent, rounding=rounding)


def _require(raw: dict[str, Any], key: str) -> Any:
    if not isinstance(raw, dict) or key not in raw:
        raise ConfigError(f"missing required field: {key}")
    return raw[key]


def _check_unique(ids: list[str], name: str) -> None:
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise ConfigError(f"duplicate {name}: {duplicates}")


def _as_date(value: Any, field: str) -> date:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise ConfigError(f"{field} must be an ISO date (YYYY-MM-DD), got {value!r}") from exc


def _as_decimal(value: Any, field: str) -> Decimal:
    # Strings only: YAML floats (e.g. 59.9) would already have lost exact cents.
    if not isinstance(value, str):
        raise ConfigError(f"{field} must be a quoted string (e.g. \"59.90\"), got {value!r}")
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise ConfigError(f"{field} is not a valid number: {value!r}") from exc
