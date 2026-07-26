"""Extract step for the address pipeline: pull raw addresses from bronze."""
from __future__ import annotations

import pandas as pd

from config import settings
from utils import Database


def extract_addresses(db: Database) -> pd.DataFrame:
    """Read the raw address table from the bronze layer.

    If the bronze table doesn't exist yet, return an empty frame with the
    expected columns so the pipeline can still run end-to-end.
    """
    try:
        return db.read_table(settings.address_bronze_table, schema=settings.bronze_schema)
    except Exception:  # table missing / first run
        return pd.DataFrame(
            columns=["id", "address_line1", "address_line2", "city", "province", "postal_code", "country"]
        )
