"""Central configuration loaded from the .env file.

All static values live in `.env`; this module reads them once and exposes a
single `settings` object the rest of the project imports.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote_plus

from dotenv import load_dotenv

# Project root = the folder that contains this `config/` package's parent.
ROOT_DIR = Path(__file__).resolve().parent.parent

# Load .env from the project root (does nothing if the file is absent).
load_dotenv(ROOT_DIR / ".env")


def _get(key: str, default: str = "") -> str:
    return os.getenv(key, default).strip()


@dataclass(frozen=True)
class Settings:
    # --- Database ---
    db_dialect: str
    db_host: str
    db_port: str
    db_name: str
    db_user: str
    db_password: str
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
    city_review_file: str

    # --- Runtime ---
    batch_size: int
    log_level: str
    default_country: str

    @property
    def database_url(self) -> str:
        """Build a SQLAlchemy connection URL from the individual parts."""
        if self.db_dialect.startswith("sqlite"):
            # DB_NAME is a file path (relative to project root) for sqlite.
            db_path = (ROOT_DIR / self.db_name).resolve()
            db_path.parent.mkdir(parents=True, exist_ok=True)
            return f"sqlite:///{db_path}"

        user = quote_plus(self.db_user)
        password = quote_plus(self.db_password)
        auth = f"{user}:{password}@" if user else ""
        host = self.db_host
        port = f":{self.db_port}" if self.db_port else ""
        extra = f"?{self.db_extra_args}" if self.db_extra_args else ""
        return f"{self.db_dialect}://{auth}{host}{port}/{self.db_name}{extra}"


def _load() -> Settings:
    return Settings(
        db_dialect=_get("DB_DIALECT", "sqlite"),
        db_host=_get("DB_HOST"),
        db_port=_get("DB_PORT"),
        db_name=_get("DB_NAME", "data/warehouse.db"),
        db_user=_get("DB_USER"),
        db_password=_get("DB_PASSWORD"),
        db_extra_args=_get("DB_EXTRA_ARGS"),
        bronze_schema=_get("BRONZE_SCHEMA", "bronze"),
        silver_schema=_get("SILVER_SCHEMA", "silver"),
        address_bronze_table=_get("ADDRESS_BRONZE_TABLE", "raw_addresses"),
        address_silver_table=_get("ADDRESS_SILVER_TABLE", "clean_addresses"),
        fsa_city_map_table=_get("FSA_CITY_MAP_TABLE", "fsa_city_map"),
        pc_city_map_table=_get("PC_CITY_MAP_TABLE", "pc_city_map"),
        pc_point_map_table=_get("PC_POINT_MAP_TABLE", "pc_point_map"),
        fsa_point_map_table=_get("FSA_POINT_MAP_TABLE", "fsa_point_map"),
        city_review_file=_get("CITY_REVIEW_FILE", "data/review/fsa_city_review.csv"),
        batch_size=int(_get("BATCH_SIZE", "5000") or 5000),
        log_level=_get("LOG_LEVEL", "INFO"),
        default_country=_get("DEFAULT_COUNTRY", "CA"),
    )


# Import this everywhere: `from config import settings`
settings = _load()
