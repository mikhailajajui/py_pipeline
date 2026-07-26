"""Database access layer: read and write DataFrames against any SQLAlchemy DB.

Connection details come entirely from `.env` via `config.settings`, so the
same code works for SQLite (default), PostgreSQL, SQL Server, MySQL, etc.
"""
from __future__ import annotations

from typing import Iterator, Optional

import pandas as pd
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from config import settings
from utils.logger import get_logger

logger = get_logger(__name__)

# Bind parameters allowed in ONE statement, per backend. `method="multi"` folds
# chunksize * n_columns parameters into a single INSERT, so these set the real
# ceiling on chunksize. SQL Server's 2100 is by far the tightest.
MAX_BIND_PARAMS = {
    "sqlite": 32766,      # SQLITE_MAX_VARIABLE_NUMBER (999 before SQLite 3.32)
    "mssql": 2100,        # hard server limit, and it counts every parameter
    "postgresql": 65535,  # int16 parameter count in the wire protocol
    "mysql": 65535,
}
DEFAULT_MAX_BIND_PARAMS = 2000

# NVARCHAR buckets for SQL Server. Fixed buckets rather than the observed max
# so an `append` of longer values later doesn't overflow the column, and so the
# common case stays inside the 1700-byte index key limit.
NVARCHAR_BUCKETS = (255, 4000)


class Database:
    """Thin wrapper around a SQLAlchemy engine for read/write of DataFrames."""

    def __init__(self, url: Optional[str] = None) -> None:
        self.url = url or settings.database_url
        self._engine: Optional[Engine] = None

    @property
    def engine(self) -> Engine:
        if self._engine is None:
            logger.info("Opening database engine (%s)", self.url.split("://")[0])
            kwargs = {}
            if self.url.startswith("mssql+pyodbc"):
                # Turns pyodbc's row-at-a-time executemany into a parameter-array
                # bulk insert. Without it, loading the ~840k-row reference maps
                # means ~840k round trips.
                kwargs["fast_executemany"] = True
            self._engine = create_engine(self.url, future=True, **kwargs)
        return self._engine

    @property
    def backend(self) -> str:
        """Dialect name only: 'sqlite', 'mssql', 'postgresql', ..."""
        return self.url.split("://")[0].split("+")[0]

    def _supports_schema(self) -> bool:
        # SQLite has no real schemas; skip the schema argument for it.
        return not self.url.startswith("sqlite")

    # --- READ ---------------------------------------------------------------
    def read_table(self, table: str, schema: Optional[str] = None) -> pd.DataFrame:
        """Read an entire table into a DataFrame."""
        schema = schema if self._supports_schema() else None
        logger.info("Reading table %s.%s", schema or "", table)
        return pd.read_sql_table(table, self.engine, schema=schema)

    def read_query(self, sql: str, params: Optional[dict] = None) -> pd.DataFrame:
        """Read the result of an arbitrary SQL query into a DataFrame."""
        logger.info("Running read query")
        return pd.read_sql_query(text(sql), self.engine, params=params)

    def read_batches(
        self, table: str, schema: Optional[str] = None, batch_size: Optional[int] = None
    ) -> Iterator[pd.DataFrame]:
        """Yield the table in chunks — useful for large bronze tables."""
        schema = schema if self._supports_schema() else None
        size = batch_size or settings.batch_size
        qualified = f"{schema}.{table}" if schema else table
        for chunk in pd.read_sql(f"SELECT * FROM {qualified}", self.engine, chunksize=size):
            yield chunk

    # --- WRITE --------------------------------------------------------------
    def write_table(
        self,
        df: pd.DataFrame,
        table: str,
        schema: Optional[str] = None,
        if_exists: str = "replace",
    ) -> int:
        """Write a DataFrame to a table. Returns the number of rows written."""
        schema = schema if self._supports_schema() else None
        logger.info("Writing %d rows -> %s.%s (%s)", len(df), schema or "", table, if_exists)
        df.to_sql(
            table,
            self.engine,
            schema=schema,
            if_exists=if_exists,
            index=False,
            chunksize=self._chunksize(df),
            method=self._insert_method(),
            dtype=self._dtype_overrides(df),
        )
        return len(df)

    def _insert_method(self) -> Optional[str]:
        """How pandas should build the INSERT.

        `"multi"` packs many rows into one statement — good everywhere except
        SQL Server, whose 2100-parameter cap would force ~160-row statements.
        There, plain executemany plus `fast_executemany` is both faster and
        immune to the cap, since parameters are counted per row, not per batch.
        """
        return None if self.backend == "mssql" else "multi"

    def _chunksize(self, df: pd.DataFrame) -> int:
        """Rows per INSERT, capped so one statement stays under the backend's
        bind-parameter limit.

        With `method="multi"` pandas sends chunksize * n_columns parameters in a
        single statement, so BATCH_SIZE alone overflows on wide tables — SQLite
        raises "too many SQL variables", SQL Server "too many parameters".
        """
        size = settings.batch_size
        if self._insert_method() != "multi":
            return size
        limit = MAX_BIND_PARAMS.get(self.backend, DEFAULT_MAX_BIND_PARAMS)
        n_cols = max(len(df.columns), 1)
        return min(size, max(limit // n_cols, 1))

    def _dtype_overrides(self, df: pd.DataFrame) -> Optional[dict]:
        """Column types to force on write. SQL Server only.

        Left alone, pandas types every text column as TEXT, which SQL Server
        renders as the deprecated non-Unicode TEXT: it mangles the accents this
        pipeline exists to preserve (MONTRÉAL, LA POCATIÈRE) and cannot be
        indexed. NVARCHAR keeps them intact.
        """
        if self.backend != "mssql":
            return None
        from sqlalchemy.dialects.mssql import NVARCHAR

        overrides = {}
        for col in df.columns:
            if not _is_text_column(df[col]):
                continue
            longest = df[col].astype("string").str.len().max()
            widest = int(longest) if pd.notna(longest) else 0
            length = next((b for b in NVARCHAR_BUCKETS if widest <= b), None)
            overrides[col] = NVARCHAR(length) if length else NVARCHAR("max")
        return overrides or None

    def execute(self, sql: str, params: Optional[dict] = None) -> None:
        """Run a statement that returns no rows (DDL, DELETE, etc.)."""
        with self.engine.begin() as conn:
            conn.execute(text(sql), params or {})


def _is_text_column(series: pd.Series) -> bool:
    """True for string-ish columns across pandas 2 (object) and 3 (str dtype)."""
    if pd.api.types.is_object_dtype(series):
        return True
    return pd.api.types.is_string_dtype(series) and not pd.api.types.is_numeric_dtype(series)
