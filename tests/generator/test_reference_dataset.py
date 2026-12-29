"""Reference-dataset check scaffolding (S10 Step 2; G1 decision 1, D4).

The check composes the generation steps in memory on the release config and runs the
independent reference occupancy over the published scan records. It adds nothing to
`build_generated`, the visit schema or the reference occupancy, and writes no data.

`compose_reference_check` is the pure part: it summarises an admission and a reference result,
and is tested here on synthetic input. `test_the_reference_dataset_is_admitted_without_rejections_or_breaches`
runs the whole generator (many minutes), so it carries the `slow` marker. Select it explicitly with
`-m slow`; it is not part of the Step 2 verification and no result from it is claimed.
"""

import configparser
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pytest

from fitflow_gen.config import GeneratorConfig, load_config
from fitflow_gen.reference_occupancy import ReferenceOccupancy, capacity_breaches

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "generator.yaml"
SECONDS_PER_HOUR = 3600


@dataclass(frozen=True)
class ReferenceCheck:
    rejected_visits: int
    breaches: list[tuple[str, datetime, int]]  # (club, hour slot, seconds): not strictly below capacity
    peak_share: dict[str, float]  # club -> highest hourly reference occupancy / (capacity x 3600)


def compose_reference_check(cfg: GeneratorConfig, rejected_visits: int, reference: ReferenceOccupancy) -> ReferenceCheck:
    capacity = {c.club_id: c.max_safe_occupancy for c in cfg.clubs}
    peak: dict[str, float] = {club: 0.0 for club in capacity}
    for (club, _slot), seconds in reference.occupancy.items():
        peak[club] = max(peak[club], seconds / (capacity[club] * SECONDS_PER_HOUR))
    return ReferenceCheck(rejected_visits, capacity_breaches(cfg, reference.occupancy), peak)


def reference(occupancy: dict[tuple[str, datetime], int]) -> ReferenceOccupancy:
    return ReferenceOccupancy(visits=None, club_median_seconds={}, occupancy=occupancy)  # type: ignore[arg-type]


@pytest.fixture(scope="module")
def cfg():
    return load_config(CONFIG_PATH)


def test_the_slow_marker_is_registered():
    parser = configparser.ConfigParser()
    parser.read(ROOT / "pytest.ini")

    assert any(line.split(":")[0].strip() == "slow" for line in parser["pytest"]["markers"].splitlines())


def test_the_full_population_check_is_marked_slow():
    marks = getattr(test_the_reference_dataset_is_admitted_without_rejections_or_breaches, "pytestmark", [])

    assert [m.name for m in marks] == ["slow"]


def test_the_summary_reports_the_peak_share_per_club_and_no_breach_below_capacity(cfg):
    slot, other = datetime(2025, 5, 14, 18), datetime(2025, 5, 14, 19)
    check = compose_reference_check(cfg, 0, reference({("C01", slot): 110 * 3600, ("C01", other): 3599 * 55, ("C02", slot): 0}))

    assert check.breaches == [] and check.rejected_visits == 0
    assert check.peak_share["C01"] == pytest.approx(0.5) and check.peak_share["C02"] == 0 and check.peak_share["C04"] == 0


def test_a_slot_at_exactly_capacity_is_a_breach_and_just_below_is_not(cfg):
    slot = datetime(2025, 5, 14, 18)
    capacity = {c.club_id: c.max_safe_occupancy for c in cfg.clubs}

    at_capacity = compose_reference_check(cfg, 0, reference({("C03", slot): capacity["C03"] * 3600}))
    just_below = compose_reference_check(cfg, 0, reference({("C03", slot): capacity["C03"] * 3600 - 1}))

    assert at_capacity.breaches == [("C03", slot, capacity["C03"] * 3600)]
    assert just_below.breaches == []


def test_rejections_are_carried_through_unchanged(cfg):
    assert compose_reference_check(cfg, 7, reference({})).rejected_visits == 7


@dataclass(frozen=True)
class Composition:
    admission: object  # Admission: admitted and rejected visits
    scans: object  # DuplicateScans
    records: object  # ScanRecords


@pytest.fixture(scope="module")
def composition(cfg):
    """The generation steps composed in memory on the release config. Runs the whole generator."""
    from fitflow_gen.acquisition import generate_joins
    from fitflow_gen.admission import admit_visits
    from fitflow_gen.billing import build_billing_tables
    from fitflow_gen.defects import assign_missing_checkouts, generate_duplicate_scans
    from fitflow_gen.lifecycle import simulate_lifecycle
    from fitflow_gen.members import build_member_tables
    from fitflow_gen.payments import build_payment_tables
    from fitflow_gen.visits import realise_visits

    joins = generate_joins(cfg)
    lifecycle = simulate_lifecycle(cfg, joins)
    members = build_member_tables(cfg, joins, lifecycle)
    billing = build_billing_tables(cfg, lifecycle.memberships, members.internal)
    blocked = build_payment_tables(cfg, lifecycle.memberships, members.internal, billing).blocked_intervals
    admission = admit_visits(cfg, realise_visits(cfg, members, blocked))
    scans = generate_duplicate_scans(cfg, members.membership, admission.admitted)
    return Composition(admission, scans, assign_missing_checkouts(cfg, scans))


@pytest.mark.slow
def test_the_reference_dataset_is_admitted_without_rejections_or_breaches(cfg, composition):
    from fitflow_gen.reference_occupancy import PUBLISHED_SCAN_COLUMNS, reference_occupancy

    check = compose_reference_check(
        cfg,
        composition.admission.rejected.num_rows,
        reference_occupancy(cfg, composition.records.records.select(PUBLISHED_SCAN_COLUMNS)),
    )

    print({club: round(share, 4) for club, share in check.peak_share.items()})
    assert check.rejected_visits == 0
    assert check.breaches == []


@pytest.mark.slow
def test_the_realised_duplicate_count_is_within_the_approved_bound(composition):
    from test_duplicate_bound import duplicates_within_bound

    scans = composition.scans

    assert scans.duplicates.num_rows > 0
    assert duplicates_within_bound(scans.admitted_count, scans.eligible_count, scans.duplicates.num_rows)
