"""Database access layer: read and write DataFrames against SQL Server.

Connection details come entirely from `.env` via `config.settings`. The
driver is `mssql-python` (Microsoft's DB-API 2.0 driver, built on DDBC rather
than the ODBC Driver Manager) — it has no SQLAlchemy dialect, so reads/writes
are hand-rolled here instead of going through `pandas.to_sql`/`read_sql`
(which only accept a SQLAlchemy connectable or a `sqlite3` connection; a raw
mssql-python connection fails pandas' generic DBAPI2 fallback, which assumes
SQLite-style introspection).
"""
from __future__ import annotations

from typing import Iterator, Optional, Sequence

import mssql_python
import pandas as pd

from config import settings
from utils.logger import get_logger

logger = get_logger(__name__)

# NVARCHAR buckets for SQL Server. Fixed buckets rather than the observed max
# so an `append` of longer values later doesn't overflow the column, and so the
# common case stays inside the 1700-byte index key limit.
NVARCHAR_BUCKETS = (255, 4000)


class Database:
    """Thin wrapper around an mssql-python connection for read/write of DataFrames."""

    def __init__(self, connection_string: Optional[str] = None) -> None:
        self.connection_string = connection_string or settings.connection_string
        self._conn = None

    @property
    def conn(self) -> "mssql_python.Connection":
        if self._conn is None:
            logger.info("Opening SQL Server connection")
            self._conn = mssql_python.connect(self.connection_string)
        return self._conn

    @staticmethod
    def _qualify(table: str, schema: Optional[str] = None) -> str:
        return f"{schema}.{table}" if schema else table

    # --- READ ---------------------------------------------------------------
    def read_table(self, table: str, schema: Optional[str] = None) -> pd.DataFrame:
        """Read an entire table into a DataFrame."""
        qualified = self._qualify(table, schema)
        logger.info("Reading table %s", qualified)
        return self.read_query(f"SELECT * FROM {qualified}")

    def read_query(self, sql: str, params: Optional[Sequence] = None) -> pd.DataFrame:
        """Read the result of an arbitrary SQL query into a DataFrame."""
        logger.info("Running read query")
        cursor = self.conn.cursor()
        try:
            cursor.execute(sql, *(params or ()))
            return cursor.arrow().to_pandas()
        finally:
            cursor.close()

    def read_batches(
        self, table: str, schema: Optional[str] = None, batch_size: Optional[int] = None
    ) -> Iterator[pd.DataFrame]:
        """Yield the table in chunks — useful for large bronze tables."""
        size = batch_size or settings.batch_size
        qualified = self._qualify(table, schema)
        cursor = self.conn.cursor()
        try:
            cursor.execute(f"SELECT * FROM {qualified}")
            while True:
                batch = cursor.arrow_batch(size)
                if batch is None or batch.num_rows == 0:
                    break
                yield batch.to_pandas()
        finally:
            cursor.close()

    # --- WRITE --------------------------------------------------------------
    def write_table(
        self,
        df: pd.DataFrame,
        table: str,
        schema: Optional[str] = None,
        if_exists: str = "replace",
    ) -> int:
        """Write a DataFrame to a table. Returns the number of rows written.

        `schema` must already exist — this does not issue `CREATE SCHEMA`.
        """
        qualified = self._qualify(table, schema)
        logger.info("Writing %d rows -> %s (%s)", len(df), qualified, if_exists)

        cursor = self.conn.cursor()
        try:
            if if_exists == "replace":
                cursor.execute(
                    f"IF OBJECT_ID(N'{qualified}', N'U') IS NOT NULL DROP TABLE {qualified}"
                )
                cursor.execute(self._create_table_sql(qualified, df))
            elif if_exists == "append":
                cursor.execute(
                    f"IF OBJECT_ID(N'{qualified}', N'U') IS NULL {self._create_table_sql(qualified, df)}"
                )
            else:
                raise ValueError(f"Unsupported if_exists: {if_exists!r}")
            self.conn.commit()

            if if_exists == "append":
                # bulkcopy inserts by ordinal position with no column-name
                # awareness at all, so a column-count OR column-order mismatch
                # against the table that was already there silently shifts
                # every value into the wrong field instead of erroring.
                existing = self._table_columns(cursor, qualified)
                if list(df.columns) != existing:
                    raise ValueError(
                        f"Cannot append to {qualified}: DataFrame columns {list(df.columns)} "
                        f"do not match the table's existing columns {existing} "
                        "(bulkcopy is positional, so a mismatch would silently corrupt data)"
                    )

            if not df.empty:
                cursor.bulkcopy(qualified, self._rows_for_bulkcopy(df), batch_size=settings.batch_size)
                self.conn.commit()
        finally:
            cursor.close()
        return len(df)

    def execute(self, sql: str, params: Optional[Sequence] = None) -> None:
        """Run a statement that returns no rows (DDL, DELETE, etc.)."""
        cursor = self.conn.cursor()
        try:
            cursor.execute(sql, *(params or ()))
            self.conn.commit()
        finally:
            cursor.close()

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    # --- schema helpers -------------------------------------------------------
    @staticmethod
    def _table_columns(cursor, qualified_table: str) -> list[str]:
        """Column names of an existing table, in physical order, no rows fetched."""
        cursor.execute(f"SELECT TOP 0 * FROM {qualified_table}")
        return [d[0] for d in cursor.description]

    @classmethod
    def _create_table_sql(cls, qualified_table: str, df: pd.DataFrame) -> str:
        columns_sql = ", ".join(f"[{col}] {cls._sql_type(df[col])}" for col in df.columns)
        return f"CREATE TABLE {qualified_table} ({columns_sql})"

    @staticmethod
    def _sql_type(series: pd.Series) -> str:
        """Map a DataFrame column to a SQL Server column type.

        Text columns get `NVARCHAR`, never the deprecated non-Unicode `TEXT` —
        this pipeline exists to preserve accents (`MONTRÉAL`, `LA POCATIÈRE`),
        which non-Unicode `TEXT` would mangle.
        """
        if _is_text_column(series):
            longest = series.astype("string").str.len().max()
            widest = int(longest) if pd.notna(longest) else 0
            length = next((b for b in NVARCHAR_BUCKETS if widest <= b), None)
            return f"NVARCHAR({length})" if length else "NVARCHAR(MAX)"
        if pd.api.types.is_bool_dtype(series):
            return "BIT"
        if pd.api.types.is_integer_dtype(series):
            return "BIGINT"
        if pd.api.types.is_float_dtype(series):
            return "FLOAT"
        if pd.api.types.is_datetime64_any_dtype(series):
            return "DATETIME2"
        return "NVARCHAR(MAX)"

    @staticmethod
    def _rows_for_bulkcopy(df: pd.DataFrame) -> list:
        """`bulkcopy` wants NULL, not NaN/NaT, and plain Python objects."""
        prepped = df.astype(object).where(pd.notna(df), None)
        return list(prepped.itertuples(index=False, name=None))


def _is_text_column(series: pd.Series) -> bool:
    """True for string-ish columns across pandas 2 (object) and 3 (str dtype)."""
    if pd.api.types.is_object_dtype(series):
        return True
    return pd.api.types.is_string_dtype(series) and not pd.api.types.is_numeric_dtype(series)
