"""Write-path contract for `utils.database.Database` (SQL Server via mssql-python).

`_sql_type`/`_create_table_sql` are pure functions (no connection needed) so
the type-mapping tests run without hitting a server. The round-trip tests use
the `tmp_db` fixture, a dedicated `pytest_tmp` database on the same SQL Server
instance `.env` points at (see conftest.py) — there is no local-file fallback
since this driver has no SQLite equivalent.
"""
import pandas as pd
import pytest

from utils.database import Database

# The silver frame `load_addresses` writes, as of the geocode step. The SL_
# prefix lives on the table name (settings.address_silver_table), not columns.
SILVER_COLUMNS = [
    "customer_id", "address_id", "street", "civic_number", "street_name",
    "unit", "delivery_type", "city", "city_original", "region",
    "region_original", "postal_code", "fsa", "country", "quality_flags",
    "is_valid", "latitude", "longitude", "geo_source", "geo_radius_m",
]


# --- SQL type mapping --------------------------------------------------------

def test_text_columns_become_nvarchar():
    """TEXT is non-Unicode on SQL Server: it would corrupt MONTRÉAL."""
    df = pd.DataFrame({"city": ["MONTRÉAL", "LA POCATIÈRE"]})
    assert Database._sql_type(df["city"]) == "NVARCHAR(255)"


def test_nvarchar_width_buckets_by_longest_value():
    assert Database._sql_type(pd.Series(["abc"])) == "NVARCHAR(255)"
    assert Database._sql_type(pd.Series(["x" * 300])) == "NVARCHAR(4000)"
    assert Database._sql_type(pd.Series(["y" * 5000])) == "NVARCHAR(MAX)"


def test_all_null_text_column_does_not_raise():
    """`.str.len().max()` returns pd.NA here, and `int(pd.NA or 0)` raises
    'boolean value of NA is ambiguous'."""
    s = pd.Series([None, None], dtype=object)
    assert Database._sql_type(s) == "NVARCHAR(255)"


def test_numeric_bool_and_datetime_columns():
    assert Database._sql_type(pd.Series([45.5])) == "FLOAT"
    assert Database._sql_type(pd.Series([True, False])) == "BIT"
    assert Database._sql_type(pd.Series([1, 2, 3])) == "BIGINT"
    assert Database._sql_type(pd.to_datetime(pd.Series(["2024-01-01"]))) == "DATETIME2"


def test_create_table_sql_quotes_every_column():
    df = pd.DataFrame({"city": ["Toronto"], "n": [1]})
    sql = Database._create_table_sql("bronze.t", df)
    assert sql == "CREATE TABLE bronze.t ([city] NVARCHAR(255), [n] BIGINT)"


# --- round trips (live SQL Server) -------------------------------------------

def test_wide_frame_round_trips(tmp_db):
    """The regression that broke the first real pipeline run: a wide frame
    must survive a full write/read cycle without column loss or reordering."""
    n = 500
    df = pd.DataFrame({c: [f"{c}{i}" for i in range(n)] for c in SILVER_COLUMNS})

    assert tmp_db.write_table(df, "wide_frame_test", schema="dbo") == n
    out = tmp_db.read_table("wide_frame_test", schema="dbo")
    assert len(out) == n
    assert list(out.columns) == SILVER_COLUMNS


def test_accents_survive_a_round_trip(tmp_db):
    cities = ["MONTRÉAL", "LA POCATIÈRE", "Ste-Émélie-de-l'Énergie", "QUÉBEC"]
    tmp_db.write_table(pd.DataFrame({"city": cities}), "accents_test", schema="dbo")
    assert tmp_db.read_table("accents_test", schema="dbo")["city"].tolist() == cities


def test_nulls_round_trip_as_none(tmp_db):
    df = pd.DataFrame({"city": ["Toronto", None], "score": [1.5, None]})
    tmp_db.write_table(df, "nulls_test", schema="dbo")
    out = tmp_db.read_table("nulls_test", schema="dbo")
    assert out["city"][0] == "Toronto"
    assert pd.isna(out["city"][1])
    assert pd.isna(out["score"][1])


def test_replace_drops_and_recreates(tmp_db):
    tmp_db.write_table(pd.DataFrame({"a": [1, 2, 3]}), "replace_test", schema="dbo")
    tmp_db.write_table(pd.DataFrame({"a": [9]}), "replace_test", schema="dbo", if_exists="replace")
    out = tmp_db.read_table("replace_test", schema="dbo")
    assert out["a"].tolist() == [9]


def test_append_adds_rows_without_dropping_existing(tmp_db):
    tmp_db.write_table(pd.DataFrame({"a": [1]}), "append_test", schema="dbo", if_exists="replace")
    tmp_db.write_table(pd.DataFrame({"a": [2]}), "append_test", schema="dbo", if_exists="append")
    out = tmp_db.read_table("append_test", schema="dbo")
    assert sorted(out["a"].tolist()) == [1, 2]


def test_append_with_extra_column_raises_instead_of_corrupting(tmp_db):
    """Regression: bulkcopy is positional, so appending a wider/reordered frame
    onto an existing table used to silently shift every value into the wrong
    column instead of failing."""
    tmp_db.write_table(pd.DataFrame({"a": [1], "b": [2]}), "mismatch_test", schema="dbo",
                       if_exists="replace")
    with pytest.raises(ValueError, match="do not match"):
        tmp_db.write_table(pd.DataFrame({"a": [9], "extra": [0], "b": [8]}), "mismatch_test",
                           schema="dbo", if_exists="append")
    out = tmp_db.read_table("mismatch_test", schema="dbo")
    assert out["a"].tolist() == [1]  # original row untouched


def test_append_with_matching_columns_still_works(tmp_db):
    tmp_db.write_table(pd.DataFrame({"a": [1], "b": [2]}), "match_test", schema="dbo",
                       if_exists="replace")
    tmp_db.write_table(pd.DataFrame({"a": [9], "b": [8]}), "match_test", schema="dbo",
                       if_exists="append")
    out = tmp_db.read_table("match_test", schema="dbo")
    assert sorted(out["a"].tolist()) == [1, 9]


def test_read_batches_yields_all_rows_in_chunks(tmp_db):
    n = 25
    tmp_db.write_table(pd.DataFrame({"a": list(range(n))}), "batches_test", schema="dbo")
    chunks = list(tmp_db.read_batches("batches_test", schema="dbo", batch_size=10))
    assert [len(c) for c in chunks] == [10, 10, 5]
    assert sorted(pd.concat(chunks)["a"].tolist()) == list(range(n))
