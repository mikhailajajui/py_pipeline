"""Shared fixtures for the test suite."""
import pandas as pd
import pytest

from utils import Database

# A minimal, valid-shaped bronze row. Tests override only the fields they are
# actually exercising, so the assertion reads as the thing under test.
BRONZE_DEFAULTS = {
    "id": 0,
    "address_line1": "1 Main St",
    "address_line2": "",
    "city": "",
    "province": "",
    "postal_code": "",
    "country": "Canada",
}


@pytest.fixture
def make_row():
    """Factory for a single bronze row: `make_row(id=1, city="Toronto")`."""
    def _make(**overrides):
        return {**BRONZE_DEFAULTS, **overrides}
    return _make


@pytest.fixture
def make_frame(make_row):
    """Factory for a bronze DataFrame: `make_frame({"id": 1}, {"id": 2})`."""
    def _make(*rows):
        return pd.DataFrame([make_row(**r) for r in rows])
    return _make


@pytest.fixture
def tmp_db(tmp_path):
    """A throwaway SQLite database, one file per test."""
    return Database(url=f"sqlite:///{tmp_path/'test.db'}")
