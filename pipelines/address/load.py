"""Load step for the address pipeline: write clean addresses to silver."""
from __future__ import annotations

import pandas as pd

from config import settings
from utils import Database


def load_addresses(db: Database, df: pd.DataFrame) -> int:
    """Write the cleaned address DataFrame to the silver layer."""
    return db.write_table(
        df,
        table=settings.address_silver_table,
        schema=settings.silver_schema,
        if_exists="replace",
    )
