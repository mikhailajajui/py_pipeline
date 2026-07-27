"""Address pipeline: bronze raw_addresses -> silver clean_addresses (Canada)."""
from __future__ import annotations

import pandas as pd

from config import settings
from pipelines.base import BasePipeline

from . import reference as ref
from .extract import extract_addresses
from .transform import clean_addresses
from .geocode import geocode_addresses
from .load import load_addresses


class AddressPipeline(BasePipeline):
    name = "address"

    def _schema(self) -> str | None:
        return settings.silver_schema

    def extract(self) -> pd.DataFrame:
        # Load both golden maps once; keep them for transform().
        self.fsa_city_map = ref.load_fsa_city_map(
            self.db, settings.fsa_city_map_table, self._schema()
        )
        self.pc_city_map = ref.load_pc_city_map(
            self.db, settings.pc_city_map_table, self._schema()
        )
        self.log.info("Loaded %d postal-code->city (primary) and %d FSA->city (fallback) mappings",
                      len(self.pc_city_map), len(self.fsa_city_map))

        # Geocoding maps — optional; the pipeline runs without them.
        self.pc_point_map = ref.load_pc_point_map(
            self.db, settings.pc_point_map_table, self._schema()
        )
        self.fsa_point_map = ref.load_fsa_point_map(
            self.db, settings.fsa_point_map_table, self._schema()
        )
        self.address_point_map = ref.load_address_point_map(
            self.db, settings.address_point_map_table, self._schema()
        )
        self.on_address_point_map = ref.load_on_address_point_map(
            self.db, settings.on_address_point_map_table, self._schema()
        )
        if self.pc_point_map or self.fsa_point_map:
            self.log.info("Loaded %d civic-address->point (most precise), "
                          "%d ON civic-address->point (Ontario supplement), "
                          "%d postal-code->point (primary) and %d FSA->point (fallback) mappings",
                          len(self.address_point_map), len(self.on_address_point_map),
                          len(self.pc_point_map), len(self.fsa_point_map))
        else:
            self.log.warning(
                "point maps are empty — run: python -m pipelines.address.build_point_map --load"
            )

        if not self.fsa_city_map:
            self.log.warning(
                "fsa_city_map is empty — run: python -m pipelines.address.build_fsa_map --load"
            )
        return extract_addresses(self.bronze_db)

    def transform(self, df: pd.DataFrame) -> pd.DataFrame:
        clean = clean_addresses(
            df, fsa_city_map=self.fsa_city_map, pc_city_map=self.pc_city_map,
            default_country=settings.default_country,
        )
        # Geocode the corrected postal code + street, not what the user typed.
        clean = geocode_addresses(
            clean, pc_point_map=self.pc_point_map, fsa_point_map=self.fsa_point_map,
            address_point_map=self.address_point_map,
            on_address_point_map=self.on_address_point_map,
        )
        if not clean.empty:
            located = int(clean["latitude"].notna().sum())
            self.log.info(
                "Geocoded %d of %d rows (%d exact address, %d ON exact address, "
                "%d exact postal code, %d FSA fallback)",
                located, len(clean),
                int((clean["geo_source"] == "ADDR").sum()),
                int((clean["geo_source"] == "ON_ADDR").sum()),
                int((clean["geo_source"] == "PC").sum()),
                int((clean["geo_source"] == "FSA").sum()))
        if "is_valid" in clean and not clean.empty:
            invalid = int((~clean["is_valid"]).sum())
            if invalid:
                self.log.warning("%d rows flagged with quality issues", invalid)
            unknown = int(clean["quality_flags"].str.contains("FSA_UNKNOWN").sum())
            if unknown:
                self.log.warning(
                    "%d rows have an FSA missing from fsa_city_map — re-run curation to resolve",
                    unknown,
                )
        return clean

    def load(self, df: pd.DataFrame) -> int:
        return load_addresses(self.db, df)
