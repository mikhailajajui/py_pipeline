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
    # --- L7R = Burlington, ON: same FSA, three spellings of the addr3 ---
    {"id": 1, "addr1": "123  north Brant   Street", "addr2": "",
     "addr3": "Burlington", "region ": "Ontario", "pc": "L7R 3N2", "country": "Canada"},
    {"id": 2, "addr1": "45 King St", "addr2": "Apt 12",
     "addr3": "brulington", "region ": "ON", "pc": "l7r2m4", "country": "CAN"},
    {"id": 3, "addr1": "4-123 Brant St", "addr2": "",
     "addr3": "burlengton", "region ": "on", "pc": "L7R 2G6", "country": "Canada"},
    # null-token addr3 -> should be FILLED from FSA (Burlington)
    {"id": 4, "addr1": "88 Lakeshore Rd", "addr2": "",
     "addr3": "N/A", "region ": "-", "pc": "L7R 3N2", "country": ""},

    # --- M5V = Toronto, ON ---
    {"id": 5, "addr1": "290 Bremner Blvd", "addr2": "Suite 200",
     "addr3": "Toronto", "region ": "Ontario", "pc": "M5V 3L9", "country": "Canada"},
    # OCR postal code: 'MSV 2TG' -> 'M5V 2T6' (S->5 in digit pos, G->6 in digit pos)
    {"id": 6, "addr1": "301 Front St W", "addr2": "",
     "addr3": "Toronto", "region ": "ON", "pc": "MSV 2TG", "country": "Canada"},
    # region  mismatch: BC given, but M5V => ON  -> region _CORRECTED
    {"id": 7, "addr1": "1 Blue Jays Way", "addr2": "",
     "addr3": "Toronto", "region ": "BC", "pc": "M5V 1J1", "country": "Canada"},

    # --- H2X = Montréal, QC: French directional 'O' = Ouest = West (NOT zero) ---
    {"id": 8, "addr1": "100 Rue Sainte-Catherine O", "addr2": "",
     "addr3": "Montréal", "region ": "Québec", "pc": "H2X 1Y4", "country": "Canada"},

    # --- A0A = rural NL (2nd char 0): addr3 comes from the FULL postal code.
    #     Wrong addr3 'Placentia' should be overwritten to A0A 1A0's real addr3. ---
    {"id": 9, "addr1": "PO BOX 123", "addr2": "",
     "addr3": "Placentia", "region ": "NL", "pc": "A0A 1A0", "country": "Canada"},

    # --- N0B = rural ON: Rural Route; full PC N0B 1B0 resolves the addr3 ---
    {"id": 10, "addr1": "RR 2", "addr2": "",
     "addr3": "Ariss", "region ": "ON", "pc": "N0B 1B0", "country": "Canada"},

    # --- rural but full PC NOT in the map -> RURAL_PC_UNRESOLVED, is_valid False ---
    {"id": 11, "addr1": "12 Shore Rd", "addr2": "",
     "addr3": "Somewhere", "region ": "NL", "pc": "A0A 9Z9", "country": "Canada"},

    # --- unknown/garbage: missing street + bad PC -> flagged, is_valid False ---
    {"id": 12, "addr1": "", "addr2": "",
     "addr3": "Nowhere", "region ": "", "pc": "123456", "country": "Canada"},

    # --- MISSING_PC: no postal code at all -> is_valid False ---
    {"id": 13, "addr1": "10 Queen St", "addr2": "",
     "addr3": "Toronto", "region ": "ON", "pc": "", "country": "Canada"},

    # --- BAD_PC_FORMAT: wrong length/shape, not OCR-recoverable ---
    {"id": 14, "addr1": "22 Elgin St", "addr2": "",
     "addr3": "Ottawa", "region ": "ON", "pc": "K1A1A", "country": "Canada"},

    # --- BAD_LDU: FSA resolves (Burlington), but the LDU half is garbage ---
    {"id": 15, "addr1": "5 Guelph Line", "addr2": "",
     "addr3": "Burlington", "region ": "ON", "pc": "L7R Z9!", "country": "Canada"},

    # --- FSA_UNKNOWN: structurally valid PC, FSA absent from fsa_city_map
    #     (only bites once build_fsa_map has been run and loaded) ---
    {"id": 16, "addr1": "1 Nowhere Rd", "addr2": "",
     "addr3": "", "region ": "", "pc": "T9T 9T9", "country": "Canada"},

    # --- PC_RELOCATED: postal code typed inside the street field ---
    {"id": 17, "addr1": "123 Main St L7R 3N2", "addr2": "",
     "addr3": "Burlington", "region ": "ON", "pc": "", "country": "Canada"},

    # --- NO_CIVIC: street has no civic number ---
    {"id": 18, "addr1": "Front St W", "addr2": "",
     "addr3": "Toronto", "region ": "ON", "pc": "M5V 3L9", "country": "Canada"},

    # --- range civic: '123-125' is a range, not a unit -> preserved whole ---
    {"id": 19, "addr1": "123-125 Main St", "addr2": "",
     "addr3": "Toronto", "region ": "ON", "pc": "M5V 3L9", "country": "Canada"},

    # --- fractional/alpha civic: preserved as-is ---
    {"id": 20, "addr1": "123A Queen St", "addr2": "",
     "addr3": "Toronto", "region ": "ON", "pc": "M5V 3L9", "country": "Canada"},

    # --- GENERAL DELIVERY: non-street delivery_type, alongside PO BOX/RR ---
    {"id": 21, "addr1": "GENERAL DELIVERY", "addr2": "",
     "addr3": "Burlington", "region ": "ON", "pc": "L7R 3N2", "country": "Canada"},

    # --- NON_CA_COUNTRY: everything else looks Canadian, country doesn't ---
    {"id": 22, "addr1": "1 Main St", "addr2": "",
     "addr3": "Buffalo", "region ": "NY", "pc": "L7R 3N2", "country": "USA"},

    # --- SUSPECT_STREET: noise instead of an actual street ---
    {"id": 23, "addr1": "same as above", "addr2": "",
     "addr3": "Toronto", "region ": "ON", "pc": "M5V 3L9", "country": "Canada"},

    # --- borough vs municipality: Scarborough amalgamated into Toronto ---
    {"id": 24, "addr1": "100 Borough Dr", "addr2": "",
     "addr3": "Scarborough", "region ": "ON", "pc": "M1B 2W4", "country": "Canada"},

    # --- city abbreviation: 'St.' should canonicalize like the FSA map spells it ---
    {"id": 25, "addr1": "1 St Paul St", "addr2": "",
     "addr3": "St. Catharines", "region ": "ON", "pc": "L2R 7M3", "country": "Canada"},

    # --- extra tokens leaked into the city field ---
    {"id": 26, "addr1": "77 Plains Rd", "addr2": "",
     "addr3": "Burlington ON L7R", "region ": "ON", "pc": "L7R 3N2", "country": "Canada"},
]


def main() -> None:
    db = Database(settings.bronze_connection_string)
    df = pd.DataFrame(SAMPLE)
    db.write_table(df, settings.address_bronze_table, schema=settings.bronze_schema, if_exists="replace")
    log.info("Seeded %d rows into bronze.%s", len(df), settings.address_bronze_table)


if __name__ == "__main__":
    main()
