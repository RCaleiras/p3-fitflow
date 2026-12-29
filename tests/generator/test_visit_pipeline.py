"""S9: the visit step inside the pipeline and the published visit.parquet (Task 6).

The pipeline runs realisation (S6), admission (S7), duplicates (S8) and missing check-outs
(S8b) in that order and publishes the scan records as `visit`. One spied build is shared by
the tests; the step itself is also called directly with the captured upstream tables.
"""

from pathlib import Path

import pyarrow.parquet as pq
import pytest

from fitflow_gen import pipeline, reference_occupancy
from fitflow_gen.config import load_config
from fitflow_gen.defects import MISSING_CHECKOUT_SHARE, missing_checkout_within_bound
from fitflow_gen.visit_table import VISIT_SCHEMA, build_visit_table
from fitflow_gen.writer import write_tables

CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "generator.yaml"
STEPS = ("realise_visits", "admit_visits", "generate_duplicate_scans", "assign_missing_checkouts")


@pytest.fixture(scope="module")
def cfg():
    return load_config(CONFIG_PATH)


@pytest.fixture(scope="module")
def spied(cfg):
    calls, results = [], {}

    def spy(name):
        real = getattr(pipeline, name)

        def wrapper(*args, **kwargs):
            result = real(*args, **kwargs)
            calls.append((name, args, kwargs))
            results[name] = result
            return result

        return wrapper

    def forbidden(*args, **kwargs):
        raise AssertionError("the reference occupancy is a separate validation and must not run in the pipeline")

    with pytest.MonkeyPatch.context() as patch:
        for name in STEPS:
            patch.setattr(pipeline, name, spy(name))
        patch.setattr(reference_occupancy, "reference_occupancy", forbidden)
        patch.setattr(reference_occupancy, "capacity_breaches", forbidden)
        generated = pipeline.build_generated(cfg)
    return generated, calls, results


def test_the_visit_steps_run_once_each_in_dependency_order(spied):
    _, calls, _ = spied

    assert [name for name, _, _ in calls] == list(STEPS)


def test_each_step_receives_the_previous_steps_output(spied):
    _, calls, results = spied
    args = {name: a for name, a, _ in calls}

    assert args["admit_visits"][1] is results["realise_visits"]
    assert args["generate_duplicate_scans"][2] is results["admit_visits"].admitted
    assert args["assign_missing_checkouts"][1] is results["generate_duplicate_scans"]


def test_the_production_path_uses_the_default_missing_checkout_share(spied):
    _, calls, _ = spied
    _, args, kwargs = next(c for c in calls if c[0] == "assign_missing_checkouts")

    assert len(args) == 2 and "share" not in kwargs  # cfg and scans only: share stays 0.02
    from fitflow_gen.defects import assign_missing_checkouts

    assert assign_missing_checkouts.__defaults__ == (MISSING_CHECKOUT_SHARE,)
    assert MISSING_CHECKOUT_SHARE == 0.02


def test_the_visit_table_is_built_from_the_scan_records_and_nothing_else(spied):
    generated, _, results = spied
    records = results["assign_missing_checkouts"]

    visit = generated.raw_tables["visit"]

    assert visit.equals(build_visit_table(records.records))
    assert visit.num_rows == records.original_count + results["generate_duplicate_scans"].duplicates.num_rows


def test_the_visit_table_has_the_published_schema_and_no_internal_fields(spied):
    visit = spied[0].raw_tables["visit"]

    assert visit.schema.equals(VISIT_SCHEMA)
    for internal in ("true_check_out_at", "is_duplicate", "original_check_in_at", "offset_seconds", "membership_id"):
        assert internal not in visit.column_names


def test_visit_ids_are_unique_sequential_and_follow_the_sort_order(spied):
    rows = spied[0].raw_tables["visit"].to_pylist()

    assert [r["visit_id"] for r in rows] == [f"VIS{i:08d}" for i in range(1, len(rows) + 1)]
    keys = [(r["check_in_at"], r["member_id"]) for r in rows]
    assert keys == sorted(keys) and len(set(keys)) == len(keys)


def test_missing_check_outs_are_null_in_the_table_and_within_the_acceptance_bound(spied):
    generated, _, results = spied
    records = results["assign_missing_checkouts"]
    visit = generated.raw_tables["visit"]
    duplicates_of_missing = sum(
        1 for r in records.records.to_pylist() if r["is_duplicate"] and r["check_out_at"] is None
    )

    assert visit.column("check_out_at").null_count == records.missing_count + duplicates_of_missing
    assert records.missing_count > 0
    assert missing_checkout_within_bound(records.original_count, records.missing_count)


def test_a_published_check_out_is_never_the_true_one_for_a_missing_scan(spied):
    _, _, results = spied
    originals = results["assign_missing_checkouts"].records.to_pylist()
    published_null = [r for r in originals if r["check_out_at"] is None]

    assert published_null and all(r["true_check_out_at"] is not None for r in published_null)
    assert all(r["check_out_at"] is None for r in published_null)


def test_pipeline_visit_rows_reach_parquet_with_the_same_values_and_nullability(spied, tmp_path):
    paths = write_tables(spied[0].raw_tables, tmp_path)

    visit_path = next(p for p in paths if p.stem == "visit")
    on_disk = pq.read_table(visit_path)
    # Parquet has no second-resolution timestamp: pyarrow stores timestamp[s] as timestamp[ms], values unchanged.
    assert on_disk.cast(VISIT_SCHEMA).equals(spied[0].raw_tables["visit"])
    assert on_disk.column_names == VISIT_SCHEMA.names
    assert [f.nullable for f in on_disk.schema] == [f.nullable for f in VISIT_SCHEMA]


def test_the_other_eight_tables_are_still_published(spied):
    assert sorted(spied[0].raw_tables) == [
        "club", "invoice", "invoice_line", "member", "membership", "payment", "plan", "plan_price", "visit",
    ]


def test_the_reference_occupancy_never_ran_in_the_build(spied):
    # `forbidden` replaced both entry points for the whole build; reaching here means neither ran.
    assert not hasattr(pipeline, "reference_occupancy") and not hasattr(pipeline, "capacity_breaches")


# --- the step itself, with the captured upstream tables ------------------------------------------


def test_a_config_without_an_attendance_section_publishes_no_visit_table(cfg):
    import dataclasses

    bare = dataclasses.replace(cfg, attendance=None)

    assert pipeline.publishes_visits(bare) is False
    assert pipeline.publishes_visits(cfg) is True


def test_invalid_admitted_input_fails_loudly(cfg, spied, monkeypatch):
    _, calls, results = spied
    members, blocked = calls[0][1][1], calls[0][1][2]
    realised = results["realise_visits"]
    monkeypatch.setattr(pipeline, "realise_visits", lambda *_: realised.take([0, 0]))  # repeated key

    with pytest.raises(ValueError, match="duplicate visit key"):
        pipeline.build_scan_records(cfg, members, blocked)


def test_a_failure_in_a_later_step_is_not_swallowed(cfg, spied, monkeypatch):
    _, calls, _ = spied
    members, blocked = calls[0][1][1], calls[0][1][2]

    def boom(*_args, **_kwargs):
        raise ValueError("S8b rejected its input")

    monkeypatch.setattr(pipeline, "assign_missing_checkouts", boom)

    with pytest.raises(ValueError, match="S8b rejected"):
        pipeline.build_scan_records(cfg, members, blocked)


def test_the_step_is_deterministic_for_the_same_inputs(cfg, spied):
    _, calls, results = spied
    members, blocked = calls[0][1][1], calls[0][1][2]

    again = pipeline.build_scan_records(cfg, members, blocked)

    assert again.records.equals(results["assign_missing_checkouts"].records)
