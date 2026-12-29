"""The BigQuery client guard skips locally but fails in CI, so CI never skips the cloud-free tests silently."""

from __future__ import annotations

import sys

import pytest

from .conftest import require_or_skip_bigquery


@pytest.fixture
def bigquery_missing(monkeypatch):
    # A None entry in sys.modules makes `import google.cloud.bigquery` raise ImportError.
    monkeypatch.setitem(sys.modules, "google.cloud.bigquery", None)


def test_require_bigquery_turns_a_skip_into_a_failure(bigquery_missing, monkeypatch):
    monkeypatch.setenv("FITFLOW_REQUIRE_BIGQUERY", "1")
    with pytest.raises(ImportError):
        require_or_skip_bigquery()


def test_missing_bigquery_skips_when_not_required(bigquery_missing, monkeypatch):
    monkeypatch.delenv("FITFLOW_REQUIRE_BIGQUERY", raising=False)
    with pytest.raises(pytest.skip.Exception):
        require_or_skip_bigquery()


def test_installed_bigquery_is_returned(monkeypatch):
    pytest.importorskip("google.cloud.bigquery", reason="needs .venv-dbt (google-cloud-bigquery)")
    monkeypatch.setenv("FITFLOW_REQUIRE_BIGQUERY", "1")
    assert require_or_skip_bigquery().__name__ == "google.cloud.bigquery"
