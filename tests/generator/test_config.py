import copy
from datetime import date, time
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from fitflow_gen.config import ConfigError, load_config, parse_config

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "generator.yaml"


@pytest.fixture
def raw_config():
    with CONFIG_PATH.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


def test_project_config_loads_with_approved_values():
    cfg = load_config(CONFIG_PATH)

    assert cfg.period_start == date(2023, 1, 1)
    assert cfg.period_end == date(2025, 12, 31)
    assert [c.club_id for c in cfg.clubs] == ["C01", "C02", "C03", "C04"]
    assert [c.max_safe_occupancy for c in cfg.clubs] == [220, 170, 150, 110]
    assert cfg.clubs[3].open_date == date(2024, 9, 1)
    assert {p.plan_id: p.base_price for p in cfg.plans} == {
        "P01": Decimal("59.90"),
        "P02": Decimal("39.90"),
        "P03": Decimal("599.00"),
        "P04": Decimal("69.90"),
    }


def test_config_is_immutable():
    cfg = load_config(CONFIG_PATH)

    with pytest.raises(AttributeError):
        cfg.seed = 1


@pytest.mark.parametrize(
    "mutate, expected_message",
    [
        (lambda c: c.pop("seed"), "seed"),
        (lambda c: c.update(seed=-1), "seed"),
        (lambda c: c["period"].update(end=date(2022, 1, 1)), "period.end"),
        (lambda c: c["clubs"][1].update(club_id="C01"), "duplicate club_id"),
        (lambda c: c["clubs"][0].update(max_safe_occupancy=0), "max_safe_occupancy"),
        (lambda c: c["clubs"][0].update(format="mega"), "format"),
        (lambda c: c["plans"][0].update(base_price="-1.00"), "base_price"),
        (lambda c: c["plans"][0].update(base_price="59.999"), "base_price"),
        (lambda c: c["plans"][1].update(plan_id="P01"), "duplicate plan_id"),
        (lambda c: c["plans"][0].update(billing_period="weekly"), "billing_period"),
        (lambda c: c["plans"][0].update(access_scope="anywhere"), "access_scope"),
        (lambda c: c["plans"][0].update(off_peak_only="false"), "off_peak_only"),
        (lambda c: c["plans"][0].update(base_price=59.9), "quoted string"),
        (lambda c: c["price_increases"][0].update(effective_date=date(2026, 6, 1)), "effective_date"),
        (lambda c: c["price_increases"][0].update(percent="-5"), "percent"),
        (lambda c: c["price_increases"][0].update(rounding="0"), "rounding"),
    ],
)
def test_invalid_config_fails_with_clear_message(raw_config, mutate, expected_message):
    bad = copy.deepcopy(raw_config)
    mutate(bad)

    with pytest.raises(ConfigError, match=expected_message):
        parse_config(bad)


# --- lifecycle rules (business_rules.md §5-§9, approved 2026-10-15) ----------


def test_lifecycle_rules_load_with_approved_values():
    rules = load_config(CONFIG_PATH).lifecycle

    assert 0 < rules.base_monthly_cancel_rate < 1
    assert (rules.early_tenure_months, rules.early_tenure_multiplier) == (3, 2.0)
    assert rules.annual_plan_multiplier == 0.4
    assert rules.low_engagement_multiplier == 1.8
    assert rules.age_multipliers == (1.3, 1.1, 1.0, 0.9, 0.85)
    assert rules.price_rise_window == (date(2025, 1, 1), date(2025, 2, 28))
    assert rules.price_rise_multiplier == 1.4

    e = rules.engagement
    assert (e.mean_weekly_visits, e.gamma_shape) == (1.8, 1.5)
    assert (e.monthly_decline, e.floor, e.low_visits_per_30_days) == (0.02, 0.7, 3)

    assert rules.annual_request_window_days == 90
    assert (rules.cooling_off_days, rules.cooling_off_rate) == (14, 0.03)

    assert [(m.method, m.share, m.first_attempt_failure) for m in rules.payment_methods] == [
        ("direct_debit", 0.55, 0.02),
        ("card", 0.30, 0.05),
        ("mb_way", 0.15, 0.03),
    ]
    assert rules.payment_recovery_rate == 0.5

    assert rules.plan_change_annual_rate == 0.05
    assert rules.plan_change_direction == (
        (0.0, 0.35, 0.35, 0.30),
        (0.70, 0.0, 0.15, 0.15),
        (0.60, 0.20, 0.0, 0.20),
        (0.80, 0.10, 0.10, 0.0),
    )

    r = rules.rejoin
    assert (r.probability, r.grace_days, r.within_grace_share) == (0.10, 30, 0.20)
    assert r.gap_median_months == 5


@pytest.mark.parametrize(
    "mutate, expected_message",
    [
        (lambda c: c["lifecycle"].update(base_monthly_cancel_rate=0), "base_monthly_cancel_rate"),
        (lambda c: c["lifecycle"]["churn_multipliers"].update(low_engagement=-1), "low_engagement"),
        (lambda c: c["lifecycle"]["churn_multipliers"]["age"].pop("55+"), "churn_multipliers.age"),
        (
            lambda c: c["lifecycle"]["churn_multipliers"]["price_rise_window"].update(
                end=date(2024, 12, 1)
            ),
            "price_rise_window",
        ),
        (lambda c: c["lifecycle"]["engagement"].update(floor=1.5), "engagement.floor"),
        (lambda c: c["lifecycle"]["payment_methods"]["card"].update(share=20), "payment_methods"),
        (
            lambda c: c["lifecycle"]["payment_methods"].update(cash={"share": 0, "first_attempt_failure": 0}),
            "payment_methods",
        ),
        (lambda c: c["lifecycle"]["plan_changes"]["direction"]["P01"].update(P01=0), "plan_changes.direction"),
        (lambda c: c["lifecycle"]["plan_changes"]["direction"]["P02"].update(P01=60), "plan_changes.direction"),
        (lambda c: c["lifecycle"]["rejoin"].update(probability=1.5), "rejoin.probability"),
    ],
)
def test_invalid_lifecycle_config_fails_with_clear_message(raw_config, mutate, expected_message):
    bad = copy.deepcopy(raw_config)
    mutate(bad)

    with pytest.raises(ConfigError, match=expected_message):
        parse_config(bad)


def test_billing_rules_load_with_approved_values():
    rules = load_config(CONFIG_PATH).billing

    assert rules.joining_fee == Decimal("29.00")
    assert rules.rejoin_fee_gap_days == 90


# --- check-in weights (Task 6 U9/D3/D6, approved 2026-10-17) ------------------


def _weights(raw):
    return raw["attendance"]["visit_realisation"]["check_in_weights"]


def test_check_in_weights_load_with_approved_values():
    weights = load_config(CONFIG_PATH).attendance.visit_realisation.check_in_weights

    assert weights.peak_bands == (
        (time(7), time(9)),
        (time(12), time(13)),
        (time(18), time(21)),
    )
    assert weights.peak_weight == 3
    assert (weights.morning_end, weights.evening_start) == (time(12), time(18))
    assert weights.age_multipliers["55+"].morning_or_off_peak == 1.4
    assert weights.age_multipliers["55+"].evening == 0.7
    assert weights.age_multipliers["18-24"].evening == 1.3


def test_age_bands_without_a_multiplier_weigh_one():
    weights = load_config(CONFIG_PATH).attendance.visit_realisation.check_in_weights

    assert set(weights.age_multipliers) == {"55+", "18-24"}
    assert weights.age_multipliers["18-24"].morning_or_off_peak == 1.0


def test_check_in_weights_are_immutable():
    weights = load_config(CONFIG_PATH).attendance.visit_realisation.check_in_weights

    with pytest.raises(AttributeError):
        weights.peak_weight = 1
    with pytest.raises(TypeError):
        weights.age_multipliers["55+"] = None


@pytest.mark.parametrize(
    "key", ["peak_bands", "peak_weight", "morning_end", "evening_start", "age_multipliers"]
)
def test_a_missing_check_in_weights_field_is_rejected_with_its_path(raw_config, key):
    _weights(raw_config).pop(key)

    with pytest.raises(ConfigError, match=key):
        parse_config(raw_config)


def test_a_missing_check_in_weights_section_is_rejected(raw_config):
    raw_config["attendance"]["visit_realisation"].pop("check_in_weights")

    with pytest.raises(ConfigError, match="check_in_weights"):
        parse_config(raw_config)


@pytest.mark.parametrize(
    "mutate, expected_message",
    [
        (lambda w: w.update(peak_bands="07:00-09:00"), "check_in_weights.peak_bands"),
        (lambda w: w.update(peak_bands=[]), "check_in_weights.peak_bands"),
        (lambda w: w.update(peak_bands=[["07:00", "09:00"], ["08:00", "10:00"]]), "overlap"),
        (lambda w: w.update(peak_bands=[["12:00", "13:00"], ["07:00", "13:00"]]), "overlap"),
        (lambda w: w.update(peak_bands=[["09:00", "07:00"]]), "check_in_weights.peak_bands"),
        (lambda w: w.update(peak_bands=[["07:00", "09:30"]]), "on the hour"),
        (lambda w: w.update(peak_bands=[["07:00"]]), "check_in_weights.peak_bands"),
        (lambda w: w.update(peak_weight=0), "check_in_weights.peak_weight"),
        (lambda w: w.update(peak_weight=-3), "check_in_weights.peak_weight"),
        (lambda w: w.update(peak_weight=True), "check_in_weights.peak_weight"),
        (lambda w: w.update(peak_weight="3"), "check_in_weights.peak_weight"),
        (lambda w: w.update(peak_weight=float("inf")), "check_in_weights.peak_weight"),
        (lambda w: w.update(peak_weight=float("nan")), "check_in_weights.peak_weight"),
        (lambda w: w.update(morning_end="12:30"), "check_in_weights.morning_end"),
        (lambda w: w.update(evening_start="evening"), "check_in_weights.evening_start"),
        (lambda w: w.update(morning_end="19:00"), "morning_end"),
        (lambda w: w["age_multipliers"].update({"65+": {"evening": 0.5}}), r"age_multipliers.65\+"),
        (lambda w: w.update(age_multipliers=[]), "check_in_weights.age_multipliers"),
        (lambda w: w["age_multipliers"].update({"55+": 1.4}), r"age_multipliers.55\+"),
        (lambda w: w["age_multipliers"]["55+"].update(night=2), "night"),
        (lambda w: w["age_multipliers"]["55+"].update(evening=0), r"age_multipliers.55\+.evening"),
        (lambda w: w["age_multipliers"]["55+"].update(evening=-1), r"age_multipliers.55\+.evening"),
        (lambda w: w["age_multipliers"]["55+"].update(evening=False), r"age_multipliers.55\+.evening"),
        (lambda w: w["age_multipliers"]["18-24"].update(evening="1.3"), "age_multipliers.18-24.evening"),
        (lambda w: w["age_multipliers"]["18-24"].update(morning_or_off_peak=float("inf")), "age_multipliers.18-24.morning_or_off_peak"),
    ],
)
def test_invalid_check_in_weights_fail_with_clear_message(raw_config, mutate, expected_message):
    mutate(_weights(raw_config))

    with pytest.raises(ConfigError, match=expected_message):
        parse_config(raw_config)


def test_adjacent_peak_bands_are_allowed(raw_config):
    _weights(raw_config)["peak_bands"] = [["07:00", "09:00"], ["09:00", "10:00"]]

    parse_config(raw_config)


def test_morning_end_may_equal_evening_start(raw_config):
    _weights(raw_config).update(morning_end="15:00", evening_start="15:00")

    parse_config(raw_config)
