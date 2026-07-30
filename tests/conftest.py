"""Shared fixtures for the test suite."""
import pandas as pd
import pytest

from config import settings

# Dedicated scratch database on the same SQL Server instance/login as `.env`
# points at. Tables are dropped/recreated per test via `if_exists="replace"`,
# so tests don't leak into each other as long as they use distinct names.
TEST_CONNECTION_STRING = settings._build_connection_string("pytest_tmp")

# A minimal, valid-shaped bronze row, matching the real raw column names
# (addr1/addr2/addr3/"region "/pc) rather than the cleaned silver names.
# Tests override only the fields they are actually exercising, so the
# assertion reads as the thing under test.
BRONZE_DEFAULTS = {
    "id": 0,
    "addr1": "1 Main St",
    "addr2": "",
    "addr3": "",
    "region ": "",
    "pc": "",
    "country": "Canada",
}


@pytest.fixture
def make_row():
    """Factory for a single bronze row: `make_row(id=1, addr3="Toronto")`."""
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
def tmp_db():
    """A Database connected to the dedicated `pytest_tmp` SQL Server database.

    `utils.Database` is imported here rather than at module level so that the
    tests which never touch a database still collect on a machine without the
    `mssql-python` driver (no macOS wheel is published). Only the tests that
    request this fixture need it installed.
    """
    from utils import Database

    return Database(TEST_CONNECTION_STRING)
