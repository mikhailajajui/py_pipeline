"""Write-path contract for `utils.database.Database`.

The pipeline targets SQL Server; SQLite is only the local default. The two
backends fail in different ways on the same code, so the dialect-specific
assertions here compile types against the mssql dialect rather than needing a
live server, and the round-trip tests use a temp SQLite file.

What these pin down (both were real failures):
  * bind-parameter limits — SQLite 32766, SQL Server 2100. `method="multi"`
    multiplies chunksize by the column count, so a wide table overflows.
  * text column types — pandas defaults every text column to TEXT, which SQL
    Server renders as the deprecated non-Unicode TEXT and mangles the accents
    this pipeline exists to preserve.
"""
import pandas as pd
import pytest
from sqlalchemy.dialects import mssql

from utils.database import MAX_BIND_PARAMS, Database

MSSQL_URL = "mssql+pyodbc://u:p@host/db?driver=ODBC+Driver+18+for+SQL+Server"
SQLITE_URL = "sqlite:///unused.db"

# The silver frame `load_addresses` writes, as of the geocode step.
SILVER_COLUMNS = [
    "id", "address_line1", "address_line2", "delivery_type", "city",
    "city_original", "province", "province_original", "postal_code", "fsa",
    "country", "quality_flags", "is_valid", "latitude", "longitude",
    "geo_source", "geo_radius_m",
]


def _compile(sqla_type):
    return sqla_type.compile(dialect=mssql.dialect())


# --- dialect detection ------------------------------------------------------

@pytest.mark.parametrize("url,expected", [
    (SQLITE_URL, "sqlite"),
    (MSSQL_URL, "mssql"),
    ("postgresql+psycopg2://u:p@h/db", "postgresql"),
])
def test_backend_strips_the_driver(url, expected):
    assert Database(url=url).backend == expected


# --- bind-parameter limits --------------------------------------------------

def test_sqlite_chunksize_stays_under_the_variable_limit():
    """5000 rows x 17 columns = 85000 parameters; SQLite allows 32766."""
    df = pd.DataFrame(columns=SILVER_COLUMNS)
    chunk = Database(url=SQLITE_URL)._chunksize(df)
    assert chunk * len(SILVER_COLUMNS) <= MAX_BIND_PARAMS["sqlite"]


def test_batch_size_wins_when_it_is_already_under_the_limit():
    """A narrow table must not be throttled below BATCH_SIZE."""
    from config import settings
    df = pd.DataFrame(columns=["a", "b"])
    assert Database(url=SQLITE_URL)._chunksize(df) == settings.batch_size


def test_mssql_uses_executemany_not_multi():
    """SQL Server's 2100-parameter cap would force ~120-row statements under
    `method="multi"`; executemany counts parameters per row instead."""
    db = Database(url=MSSQL_URL)
    assert db._insert_method() is None
    assert Database(url=SQLITE_URL)._insert_method() == "multi"


def test_mssql_chunksize_is_not_throttled_by_the_parameter_cap():
    from config import settings
    df = pd.DataFrame(columns=SILVER_COLUMNS)
    assert Database(url=MSSQL_URL)._chunksize(df) == settings.batch_size


def test_empty_frame_does_not_divide_by_zero():
    assert Database(url=SQLITE_URL)._chunksize(pd.DataFrame()) >= 1


# --- SQL Server column types ------------------------------------------------

def test_text_columns_become_nvarchar_on_mssql():
    """TEXT is non-Unicode on SQL Server: it would corrupt MONTRÉAL."""
    df = pd.DataFrame({"city": ["MONTRÉAL", "LA POCATIÈRE"]})
    overrides = Database(url=MSSQL_URL)._dtype_overrides(df)
    assert "NVARCHAR" in _compile(overrides["city"])
    assert "TEXT" not in _compile(overrides["city"])


def test_nvarchar_width_buckets_by_longest_value():
    df = pd.DataFrame({
        "short": ["abc"],
        "medium": ["x" * 300],
        "huge": ["y" * 5000],
    })
    overrides = Database(url=MSSQL_URL)._dtype_overrides(df)
    assert _compile(overrides["short"]) == "NVARCHAR(255)"
    assert _compile(overrides["medium"]) == "NVARCHAR(4000)"
    assert _compile(overrides["huge"]) == "NVARCHAR(max)"


def test_all_null_text_column_does_not_raise():
    """`.str.len().max()` returns pd.NA here, and `int(pd.NA or 0)` raises
    'boolean value of NA is ambiguous'."""
    df = pd.DataFrame({"address_line2": [None, None]})
    overrides = Database(url=MSSQL_URL)._dtype_overrides(df)
    assert _compile(overrides["address_line2"]) == "NVARCHAR(255)"


def test_numeric_columns_are_left_alone():
    df = pd.DataFrame({"latitude": [45.5], "is_valid": [True], "n": [3]})
    assert Database(url=MSSQL_URL)._dtype_overrides(df) is None


def test_no_overrides_on_sqlite():
    df = pd.DataFrame({"city": ["MONTRÉAL"]})
    assert Database(url=SQLITE_URL)._dtype_overrides(df) is None


# --- round trips ------------------------------------------------------------

def test_wide_frame_above_the_parameter_limit_round_trips(tmp_db):
    """The regression that broke the first real pipeline run: 3407 rows x 13
    columns overflowed SQLite's parameter limit and aborted the load."""
    n = 6000
    df = pd.DataFrame({c: [f"{c}{i}" for i in range(n)] for c in SILVER_COLUMNS})

    db = tmp_db
    assert db.write_table(df, "clean_addresses", schema=None) == n
    assert len(db.read_table("clean_addresses", schema=None)) == n


def test_accents_survive_a_round_trip(tmp_db):
    """Guards the SQLite side only — the SQL Server guarantee is the NVARCHAR
    type assertion above, which no SQLite test can stand in for."""
    cities = ["MONTRÉAL", "LA POCATIÈRE", "Ste-Émélie-de-l'Énergie", "QUÉBEC"]
    db = tmp_db
    db.write_table(pd.DataFrame({"city": cities}), "cities", schema=None)
    assert db.read_table("cities", schema=None)["city"].tolist() == cities
