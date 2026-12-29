"""Shared helpers for the warehouse tests."""

from __future__ import annotations

import importlib
import os
from types import ModuleType

import pytest

REQUIRE_BIGQUERY_ENV = "FITFLOW_REQUIRE_BIGQUERY"


def require_or_skip_bigquery() -> ModuleType:
    """Return google.cloud.bigquery; skip when it is missing, unless FITFLOW_REQUIRE_BIGQUERY=1 (set in CI)."""
    try:
        return importlib.import_module("google.cloud.bigquery")
    except ImportError:
        if os.environ.get(REQUIRE_BIGQUERY_ENV) == "1":
            raise
        pytest.skip("needs .venv-dbt (google-cloud-bigquery)", allow_module_level=True)
