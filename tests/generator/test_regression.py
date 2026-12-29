"""The original configuration reproduces the published baseline byte for byte (Task 6 criterion 8a).

`tests/fixtures/generator_baseline_4161fb5.yaml` is an exact copy of config/generator.yaml at
commit 4161fb5, frozen before Task 6 changed the config. It must never be edited or replaced
to accommodate later slices: if one of these tests fails, the generator's output for the old
rules has changed and that needs a decision, not a new hash.
"""

import dataclasses
import hashlib
import io
from collections.abc import Mapping
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from fitflow_gen.config import load_config
from fitflow_gen.pipeline import build_raw_tables
from fitflow_gen.reference import build_reference_tables
from fitflow_gen.writer import SYNTHETIC_METADATA, write_tables

ROOT = Path(__file__).resolve().parents[2]
BASELINE_CONFIG = ROOT / "tests" / "fixtures" / "generator_baseline_4161fb5.yaml"
CURRENT_CONFIG = ROOT / "config" / "generator.yaml"

BASELINE_CONFIG_SHA256 = "e874add5a4e84077f170cdc4b870cb1e9c5f85b4e4b4283185429c317cceba33"

BASELINE_SHA256 = {
    "club": "57f5a2a9b89203d405c34ae97277e0cdc265f1e422b708550437f4b963fbfa64",
    "invoice": "f6735a4b2c8b5515df1648ca13e7b7c660c070546a39845e31aaceb7adb70059",
    "invoice_line": "7dd0b0365b9ddae05615c6d2084d0d9d43713d6398391998f63141fd5a4487d8",
    "member": "44396597353ac3188a2378341b6c99f9667eeaadfbce394b583ec11b712cb74a",
    "membership": "0c2ebd66d8771eb32028e78e28e9b62cd1117afa3c7ea2cc57ed6bbe894ffb8b",
    "payment": "c0b0d3b055da114183345f3d9c792bbc39285bd3d4b1e09a004ecac281619702",
    "plan": "1092a3cb616cb9eb13834221770eedbca70621b6f7651a8a633db399e27d054a",
    "plan_price": "44badef6990e9e70e8cb1e4df8916ca5def48ccfffdb8ef3c183240dbe1078f4",
}


def _published_hashes(config_path, out_dir):
    written = write_tables(build_raw_tables(load_config(config_path)), out_dir)
    return {p.stem: hashlib.sha256(p.read_bytes()).hexdigest() for p in written}


def test_the_frozen_baseline_config_file_is_unchanged():
    assert hashlib.sha256(BASELINE_CONFIG.read_bytes()).hexdigest() == BASELINE_CONFIG_SHA256


def test_the_frozen_baseline_config_reproduces_the_eight_tables_byte_for_byte(tmp_path):
    # The baseline config has no attendance section, so it publishes no visit table at all.
    assert _published_hashes(BASELINE_CONFIG, tmp_path) == BASELINE_SHA256


# --- G2: what the calibrated configuration must and need not reproduce ---------------------------
#
# Calibration changes the member targets, so `member`, `membership`, `invoice`, `invoice_line` and
# `payment` are NOT pinned to the baseline hashes below (their new hashes are reported at G3).
# `club`, `plan` and `plan_price` do not depend on calibration and stay identical.

REFERENCE_TABLES = ("club", "plan", "plan_price")


def _parquet_sha256(table):
    """sha256 of the file `write_tables` would write, built in memory (no file is written)."""
    labelled = table.replace_schema_metadata({**(table.schema.metadata or {}), **SYNTHETIC_METADATA})
    buffer = io.BytesIO()
    pq.write_table(labelled, buffer, compression="zstd")
    return hashlib.sha256(buffer.getvalue()).hexdigest()


def test_the_reference_tables_of_the_current_config_match_the_frozen_baseline_hashes():
    tables = build_reference_tables(load_config(CURRENT_CONFIG))

    assert set(tables) == set(REFERENCE_TABLES)
    assert {name: _parquet_sha256(t) for name, t in tables.items()} == {n: BASELINE_SHA256[n] for n in REFERENCE_TABLES}


@pytest.mark.slow
def test_the_current_config_publishes_the_eight_original_tables_plus_visit_and_keeps_the_reference_hashes(tmp_path):
    # Runs the whole generator. Only the three reference tables are compared with the baseline.
    hashes = _published_hashes(CURRENT_CONFIG, tmp_path)

    assert set(hashes) == set(BASELINE_SHA256) | {"visit"}
    assert {name: hashes[name] for name in REFERENCE_TABLES} == {n: BASELINE_SHA256[n] for n in REFERENCE_TABLES}


# --- a visit-only change leaves the eight original tables untouched --------------------------------


def with_frequency_scale(cfg, scale):
    visit_days = dataclasses.replace(cfg.attendance.visit_days, frequency_scale=scale)
    return dataclasses.replace(cfg, attendance=dataclasses.replace(cfg.attendance, visit_days=visit_days))


def config_differences(a, b, path=""):
    """Dotted paths of every leaf setting that differs between two configs."""
    if dataclasses.is_dataclass(a) and dataclasses.is_dataclass(b):  # asdict cannot copy the frozen mappings
        a, b = ({f.name: getattr(x, f.name) for f in dataclasses.fields(x)} for x in (a, b))
    if isinstance(a, Mapping) and isinstance(b, Mapping):
        return [d for k in sorted(set(a) | set(b), key=str) for d in config_differences(a.get(k), b.get(k), f"{path}.{k}".strip("."))]
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)) and len(a) == len(b):
        return [d for i, (x, y) in enumerate(zip(a, b)) for d in config_differences(x, y, f"{path}.{i}")]
    return [] if a == b else [path]


def test_the_config_comparison_names_the_one_changed_visit_setting():
    cfg = load_config(CURRENT_CONFIG)

    assert config_differences(cfg, cfg) == []
    assert config_differences(cfg, with_frequency_scale(cfg, cfg.attendance.visit_days.frequency_scale * 1.2)) == [
        "attendance.visit_days.frequency_scale"
    ]
    assert config_differences(cfg, dataclasses.replace(cfg, seed=cfg.seed + 1)) == ["seed"]


@pytest.mark.slow
def test_changing_only_frequency_scale_leaves_the_eight_original_tables_byte_identical(tmp_path):
    # Runs the whole generator twice, into separate temporary directories (never data/raw).
    cfg = load_config(CURRENT_CONFIG)
    other = with_frequency_scale(cfg, cfg.attendance.visit_days.frequency_scale * 1.2)
    assert config_differences(cfg, other) == ["attendance.visit_days.frequency_scale"]

    def hashes(config, out_dir):
        written = write_tables(build_raw_tables(config), out_dir)
        return {p.stem: hashlib.sha256(p.read_bytes()).hexdigest() for p in written}

    first, second = hashes(cfg, tmp_path / "scale_a"), hashes(other, tmp_path / "scale_b")

    originals = ("club", "invoice", "invoice_line", "member", "membership", "payment", "plan", "plan_price")
    assert {n: first[n] for n in originals} == {n: second[n] for n in originals}
    assert first["visit"] != second["visit"]  # the setting did take effect
