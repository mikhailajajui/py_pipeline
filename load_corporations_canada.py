"""Load a sample of real Corporations Canada registered-office addresses into bronze.

Source: Corporations Canada / ISED "Federal Corporations" open dataset (Open
Government Licence - Canada), the same corpus the README's `data/bronze/*.csv`
samples were built from. Each row is a real registered corporation, keyed by
its **corporation number** (-> bronze `id` / silver `customer_id`), with a
registered-office address typed by hand at incorporation -- genuine defects
(typos, doubled spaces, ALL CAPS), not synthetic ones.

Expects the four English bulk CSVs already downloaded into
data/bronze/corporations_canada/ (see README "Bronze data samples" for the
download links):
  corporations-active-cbca-en.csv
  corporations-active-non-cbca-en.csv
  corporations-inactive-or-dissolved-cbca-en.csv
  corporations-inactive-or-dissolved-non-cbca-en.csv

    python load_corporations_canada.py                 # 2,000 rows/file, replaces bronze
    python load_corporations_canada.py --limit 20000    # bigger sample
    python load_corporations_canada.py --append         # keep existing bronze rows
                                                         # (e.g. seed_bronze.py's edge cases)
    python load_corporations_canada.py --all            # every row (~1.55M, slow)

Caveat (see README): the registry validates country/province/postal_code at
entry, so this corpus has almost no country/province/postal-code garbage --
those defect classes only exist in seed_bronze.py's hand-written rows. Run
both if you want the full edge-case spread alongside realistic volume.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

from config import settings
from config.settings import ROOT_DIR
from utils import Database, get_logger

log = get_logger("load_corporations_canada")

SOURCE_DIR = ROOT_DIR / "data" / "bronze" / "corporations_canada"
SOURCE_FILES = [
    "corporations-active-cbca-en.csv",
    "corporations-active-non-cbca-en.csv",
    "corporations-inactive-or-dissolved-cbca-en.csv",
    "corporations-inactive-or-dissolved-non-cbca-en.csv",
]

# Bronze column <- source CSV column (bronze's own "region " keeps its trailing
# space -- a real quirk of the original export, preserved by transform.py too).
# This must be exactly the bronze table's column set AND order: `write_table`'s
# append path bulk-copies by ordinal position with no column-name awareness,
# so any extra/reordered column here would silently shift values into the
# wrong field instead of erroring (see docs -- this bit us once already).
COLUMN_MAP = {
    "Corporation number": "id",
    "Street": "addr1",
    "Street 2": "addr2",
    "City/town": "addr3",
    "Province/territory": "region ",
    "Postal code": "pc",
    "Country": "country",
}
BRONZE_COLUMNS = ["id", "addr1", "addr2", "addr3", "region ", "pc", "country"]

USECOLS = list(COLUMN_MAP)


def _load_one(path: Path, limit: int | None) -> pd.DataFrame:
    df = pd.read_csv(path, usecols=USECOLS, dtype=str, keep_default_na=False)
    if limit is not None and len(df) > limit:
        df = df.sample(n=limit, random_state=0)
    df = df.rename(columns=COLUMN_MAP)[BRONZE_COLUMNS]
    # Corporation numbers are always digits; keep `id` an int so it lines up
    # with seed_bronze.py's int ids if the two sources ever share a table.
    df["id"] = pd.to_numeric(df["id"], errors="coerce").astype("Int64")
    return df


def load(limit: int | None) -> pd.DataFrame:
    frames = []
    for name in SOURCE_FILES:
        path = SOURCE_DIR / name
        if not path.exists():
            log.warning("Missing %s -- skipping (see README for the download links)", path)
            continue
        frame = _load_one(path, limit)
        log.info("Loaded %d rows from %s", len(frame), name)
        frames.append(frame)
    if not frames:
        raise FileNotFoundError(f"No source CSVs found in {SOURCE_DIR}")
    return pd.concat(frames, ignore_index=True)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Load a sample of real Corporations Canada addresses into bronze."
    )
    parser.add_argument("--limit", type=int, default=2000,
                        help="rows per source file (default 2000); ignored with --all")
    parser.add_argument("--all", action="store_true",
                        help="load every row from every file (~1.55M rows, slow)")
    parser.add_argument("--append", action="store_true",
                        help="append to bronze instead of replacing it")
    args = parser.parse_args()

    df = load(None if args.all else args.limit)

    db = Database(settings.bronze_connection_string)
    if_exists = "append" if args.append else "replace"
    db.write_table(df, settings.address_bronze_table, schema=settings.bronze_schema, if_exists=if_exists)
    log.info("Loaded %d rows into bronze.%s (%s)", len(df), settings.address_bronze_table, if_exists)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
