import copy
from collections import Counter
from datetime import date
from pathlib import Path

import pytest
import yaml

from fitflow_gen.acquisition import draw_club_mixes, generate_joins
from fitflow_gen.dates import is_closed
from fitflow_gen.config import ConfigError, load_config, parse_config

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "generator.yaml"
MIX_TOLERANCE = 0.03
SUMMER = {6, 7, 8}


@pytest.fixture(scope="module")
def cfg():
    return load_config(CONFIG_PATH)


@pytest.fixture(scope="module")
def joins(cfg):
    return generate_joins(cfg).to_pylist()


@pytest.fixture
def raw_config():
    with CONFIG_PATH.open(encoding="utf-8") as f:
        return yaml.safe_load(f)


# --- config validation -------------------------------------------------------


@pytest.mark.parametrize(
    "mutate, expected_message",
    [
        (lambda c: c["clubs"][0]["age_mix"].update({"18-24": 50}), "age_mix"),
        (lambda c: c["clubs"][0]["age_mix"].pop("55+"), "age_mix"),
        (lambda c: c["clubs"][0].update(steady_state_members=-5), "steady_state_members"),
        (lambda c: c["channel_ranges"].update(online=[50, 40]), "channel_ranges"),
        (lambda c: c["gender"].update(undisclosed=[2, 120]), "gender"),
        (lambda c: c["acquisition"]["plan_mix"].update(P01=90), "plan_mix"),
        (lambda c: c["acquisition"]["plan_mix"].update(P99=0), "plan_mix"),
        (lambda c: c["acquisition"].update(target_monthly_churn=1.5), "target_monthly_churn"),
        (lambda c: c["acquisition"]["seasonality"].update({13: 1.0}), "seasonality"),
        (lambda c: c["acquisition"]["opening_boost"].update(months=0), "opening_boost"),
    ],
)
def test_invalid_acquisition_config_fails_with_clear_message(raw_config, mutate, expected_message):
    bad = copy.deepcopy(raw_config)
    mutate(bad)

    with pytest.raises(ConfigError, match=expected_message):
        parse_config(bad)


def test_approved_opening_dates(cfg):
    assert [c.open_date for c in cfg.clubs] == [
        date(2018, 4, 1),
        date(2019, 9, 1),
        date(2021, 10, 1),
        date(2024, 9, 1),
    ]


# --- join dates ----------------------------------------------------------------


def test_no_join_before_opening_after_period_or_on_closed_day(cfg, joins):
    opening = {c.club_id: c.open_date for c in cfg.clubs}

    for j in joins:
        assert opening[j["club_id"]] <= j["join_date"] <= cfg.period_end
        assert not is_closed(j["join_date"], cfg)


def test_joins_are_sorted_by_date(joins):
    dates = [j["join_date"] for j in joins]
    assert dates == sorted(dates)


def test_january_vs_summer_joins_follow_seasonality(cfg, joins):
    # Mature months only (after the opening boost), all clubs pooled.
    boost_end = {c.club_id: _add_months(c.open_date, cfg.acquisition.opening_boost_months) for c in cfg.clubs}
    mature = [j for j in joins if j["join_date"] >= boost_end[j["club_id"]]]
    per_month = Counter((j["join_date"].year, j["join_date"].month) for j in mature)

    january = [n for (y, m), n in per_month.items() if m == 1]
    summer = [n for (y, m), n in per_month.items() if m in SUMMER]
    ratio = (sum(january) / len(january)) / (sum(summer) / len(summer))

    assert ratio == pytest.approx(1.6 / 0.7, rel=0.15)


def test_opening_boost_raises_early_joins_for_new_club(joins):
    c04 = Counter((j["join_date"].year, j["join_date"].month) for j in joins if j["club_id"] == "C04")
    first_three = c04[(2024, 9)] + c04[(2024, 10)] + c04[(2024, 11)]
    months_13_to_15 = c04[(2025, 9)] + c04[(2025, 10)] + c04[(2025, 11)]

    assert first_three > 2 * months_13_to_15


# --- attribute mixes -------------------------------------------------------------


def test_age_mix_matches_each_club_profile(cfg, joins):
    for club in cfg.clubs:
        bands = Counter(j["age_band"] for j in joins if j["club_id"] == club.club_id)
        total = sum(bands.values())
        for band, expected in zip(cfg.age_bands, club.age_mix):
            assert bands[band] / total == pytest.approx(expected, abs=MIX_TOLERANCE), (club.club_id, band)


def test_drawn_channel_and_gender_shares_respect_ranges(cfg):
    mixes = draw_club_mixes(cfg)

    for club_id, mix in mixes.items():
        assert sum(mix.channel_shares) == pytest.approx(1.0)
        for rng_rule, share in zip(cfg.channel_ranges, mix.channel_shares):
            # Normalising to 100% can move a share about 1 point outside its range.
            assert rng_rule.low - 0.01 <= share <= rng_rule.high + 0.01, (club_id, rng_rule.channel)
        assert cfg.gender.undisclosed_low <= mix.undisclosed_share <= cfg.gender.undisclosed_high
        assert 0.40 <= mix.female_share <= 0.60
        assert 0.40 <= 1 - mix.female_share - mix.undisclosed_share <= 0.60


def test_clubs_get_different_channel_mixes(cfg):
    shares = {mix.channel_shares for mix in draw_club_mixes(cfg).values()}
    assert len(shares) == len(cfg.clubs)


def test_plan_mix_matches_config(cfg, joins):
    plans = Counter(j["initial_plan_id"] for j in joins)
    total = sum(plans.values())
    for plan, expected in zip(cfg.plans, cfg.acquisition.plan_mix):
        assert plans[plan.plan_id] / total == pytest.approx(expected, abs=MIX_TOLERANCE), plan.plan_id


# --- reproducibility --------------------------------------------------------------


def test_same_seed_gives_identical_joins(cfg, joins):
    assert generate_joins(cfg).to_pylist() == joins


def test_different_seed_gives_different_joins(raw_config, joins):
    other = copy.deepcopy(raw_config)
    other["seed"] = raw_config["seed"] + 1

    assert generate_joins(parse_config(other)).to_pylist() != joins


def _add_months(d: date, months: int) -> date:
    total = d.year * 12 + d.month - 1 + months
    return date(total // 12, total % 12 + 1, 1)
