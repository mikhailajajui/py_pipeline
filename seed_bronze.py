"""Seed messy Canadian sample rows into bronze for a demo run.

    python seed_bronze.py
    python -m pipelines.address.curate_cities --build   # then edit the CSV
    python -m pipelines.address.curate_cities --load
    python main.py address

Each row is annotated with the edge case it exercises.
"""
from __future__ import annotations

import pandas as pd

from config import settings
from utils import Database, get_logger

log = get_logger("seed")

SAMPLE = [
    # --- L7R = Burlington, ON: same FSA, three spellings of the city ---
    {"id": 1, "address_line1": "123  north Brant   Street", "address_line2": "",
     "city": "Burlington", "province": "Ontario", "postal_code": "L7R 3N2", "country": "Canada"},
    {"id": 2, "address_line1": "45 King St", "address_line2": "Apt 12",
     "city": "brulington", "province": "ON", "postal_code": "l7r2m4", "country": "CAN"},
    {"id": 3, "address_line1": "4-123 Brant St", "address_line2": "",
     "city": "burlengton", "province": "on", "postal_code": "L7R 2G6", "country": "Canada"},
    # null-token city -> should be FILLED from FSA (Burlington)
    {"id": 4, "address_line1": "88 Lakeshore Rd", "address_line2": "",
     "city": "N/A", "province": "-", "postal_code": "L7R 3N2", "country": ""},

    # --- M5V = Toronto, ON ---
    {"id": 5, "address_line1": "290 Bremner Blvd", "address_line2": "Suite 200",
     "city": "Toronto", "province": "Ontario", "postal_code": "M5V 3L9", "country": "Canada"},
    # OCR postal code: 'MSV 2TG' -> 'M5V 2T6' (S->5 in digit pos, G->6 in digit pos)
    {"id": 6, "address_line1": "301 Front St W", "address_line2": "",
     "city": "Toronto", "province": "ON", "postal_code": "MSV 2TG", "country": "Canada"},
    # province mismatch: BC given, but M5V => ON  -> PROVINCE_CORRECTED
    {"id": 7, "address_line1": "1 Blue Jays Way", "address_line2": "",
     "city": "Toronto", "province": "BC", "postal_code": "M5V 1J1", "country": "Canada"},

    # --- H2X = Montréal, QC: French directional 'O' = Ouest = West (NOT zero) ---
    {"id": 8, "address_line1": "100 Rue Sainte-Catherine O", "address_line2": "",
     "city": "Montréal", "province": "Québec", "postal_code": "H2X 1Y4", "country": "Canada"},

    # --- A0A = rural NL (2nd char 0): city comes from the FULL postal code.
    #     Wrong city 'Placentia' should be overwritten to A0A 1A0's real city. ---
    {"id": 9, "address_line1": "PO BOX 123", "address_line2": "",
     "city": "Placentia", "province": "NL", "postal_code": "A0A 1A0", "country": "Canada"},

    # --- N0B = rural ON: Rural Route; full PC N0B 1B0 resolves the city ---
    {"id": 10, "address_line1": "RR 2", "address_line2": "",
     "city": "Ariss", "province": "ON", "postal_code": "N0B 1B0", "country": "Canada"},

    # --- rural but full PC NOT in the map -> RURAL_PC_UNRESOLVED, is_valid False ---
    {"id": 11, "address_line1": "12 Shore Rd", "address_line2": "",
     "city": "Somewhere", "province": "NL", "postal_code": "A0A 9Z9", "country": "Canada"},

    # --- unknown/garbage: missing street + bad PC -> flagged, is_valid False ---
    {"id": 12, "address_line1": "", "address_line2": "",
     "city": "Nowhere", "province": "", "postal_code": "123456", "country": "Canada"},
]


def main() -> None:
    db = Database()
    df = pd.DataFrame(SAMPLE)
    db.write_table(df, settings.address_bronze_table, schema=settings.bronze_schema, if_exists="replace")
    log.info("Seeded %d rows into bronze.%s", len(df), settings.address_bronze_table)


if __name__ == "__main__":
    main()
