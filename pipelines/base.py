"""Abstract ETL pipeline: the bronze -> silver contract every pipeline follows."""
from __future__ import annotations

from abc import ABC, abstractmethod

import pandas as pd

from utils import Database, get_logger


class BasePipeline(ABC):
    """Extract -> Transform -> Load skeleton shared by all silver pipelines."""

    name: str = "base"

    def __init__(self, db: Database | None = None) -> None:
        self.db = db or Database()
        self.log = get_logger(f"pipeline.{self.name}")

    @abstractmethod
    def extract(self) -> pd.DataFrame:
        """Read raw rows from the bronze layer."""

    @abstractmethod
    def transform(self, df: pd.DataFrame) -> pd.DataFrame:
        """Clean / standardize the data."""

    @abstractmethod
    def load(self, df: pd.DataFrame) -> int:
        """Write cleaned rows to the silver layer. Returns rows written."""

    def run(self) -> int:
        self.log.info("=== %s pipeline: start ===", self.name)
        raw = self.extract()
        self.log.info("Extracted %d rows", len(raw))

        clean = self.transform(raw)
        self.log.info("Transformed -> %d rows", len(clean))

        written = self.load(clean)
        self.log.info("=== %s pipeline: done (%d rows to silver) ===", self.name, written)
        return written
