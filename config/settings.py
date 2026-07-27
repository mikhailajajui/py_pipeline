"""Central configuration loaded from the .env file.

All static values live in `.env`; this module reads them once and exposes a
single `settings` object the rest of the project imports.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# Project root = the folder that contains this `config/` package's parent.
ROOT_DIR = Path(__file__).resolve().parent.parent

# Load .env from the project root (does nothing if the file is absent).
load_dotenv(ROOT_DIR / ".env")


def _get(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


@dataclass(frozen=True)
class Settings:
    # --- Database (SQL Server via mssql-python) ---
    db_host: str
    db_port: str
    db_name: str
    db_user: str
    db_password: str
    # Extra semicolon-separated keywords appended as-is, e.g.
    # "TrustServerCertificate=yes".
    db_extra_args: str

    # --- Schemas ---
    bronze_schema: str
    silver_schema: str

    # --- Address pipeline tables ---
    address_bronze_table: str
    address_silver_table: str
    fsa_city_map_table: str
    pc_city_map_table: str
    pc_point_map_table: str
    fsa_point_map_table: str
    address_point_map_table: str
    on_address_point_map_table: str
    city_review_file: str

    # --- Runtime ---
    batch_size: int
    log_level: str
    default_country: str

    # Bronze can live in its own physical database (same server, same
    # credentials, different catalog). Empty = bronze shares `connection_string`.
    bronze_db_name: str = ""

    def _build_connection_string(self, db_name: str) -> str:
        server = f"{self.db_host},{self.db_port}" if self.db_port else self.db_host
        parts = [f"Server={server}", f"Database={db_name}"]
        if self.db_user:
            parts += [f"UID={self.db_user}", f"PWD={self.db_password}"]
        else:
            parts.append("Trusted_Connection=yes")
        if self.db_extra_args:
            parts.append(self.db_extra_args)
        return ";".join(parts) + ";"

    @property
    def connection_string(self) -> str:
        """mssql-python connection string for the main/silver database."""
        return self._build_connection_string(self.db_name)

    @property
    def bronze_connection_string(self) -> str:
        """Connection string for the bronze layer.

        Falls back to `connection_string` when `BRONZE_DB_NAME` is unset, so
        the default remains one database with bronze/silver as schemas.
        """
        if not self.bronze_db_name:
            return self.connection_string
        return self._build_connection_string(self.bronze_db_name)


def _load() -> Settings:
    return Settings(
        db_host=_get("DB_HOST", "localhost"),
        db_port=_get("DB_PORT"),
        db_name=_get("DB_NAME", "warehouse"),
        db_user=_get("DB_USER"),
        db_password=_get("DB_PASSWORD"),
        db_extra_args=_get("DB_EXTRA_ARGS"),
        bronze_schema=_get("BRONZE_SCHEMA", "bronze"),
        silver_schema=_get("SILVER_SCHEMA", "silver"),
        address_bronze_table=_get("ADDRESS_BRONZE_TABLE", "raw_addresses"),
        address_silver_table=_get("ADDRESS_SILVER_TABLE", "SL_clean_addresses"),
        fsa_city_map_table=_get("FSA_CITY_MAP_TABLE", "fsa_city_map"),
        pc_city_map_table=_get("PC_CITY_MAP_TABLE", "pc_city_map"),
        pc_point_map_table=_get("PC_POINT_MAP_TABLE", "pc_point_map"),
        fsa_point_map_table=_get("FSA_POINT_MAP_TABLE", "fsa_point_map"),
        address_point_map_table=_get("ADDRESS_POINT_MAP_TABLE", "address_point_map"),
        on_address_point_map_table=_get("ON_ADDRESS_POINT_MAP_TABLE", "on_address_point_map"),
        city_review_file=_get("CITY_REVIEW_FILE", "data/review/fsa_city_review.csv"),
        batch_size=int(_get("BATCH_SIZE", "5000") or 5000),
        log_level=_get("LOG_LEVEL", "INFO"),
        default_country=_get("DEFAULT_COUNTRY", "CA"),
        bronze_db_name=_get("BRONZE_DB_NAME"),
    )


# Import this everywhere: `from config import settings`
settings = _load()
