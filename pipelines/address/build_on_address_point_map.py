"""Build the Ontario civic-address geocode map from the ODA CSV -- a smaller,
Ontario-only supplement to `build_address_point_map.py`'s OpenAddresses-based
`address_point_map`.

`data/ODA_ON_v1.csv` (Ontario address points, ~691 MB / 4.0M rows) carries
`street_no`/`street`/`city` on (almost) every row, but only ~4% of rows have a
`postal_code` (vs ~99.9% for the OpenAddresses countrywide dump
`build_address_point_map.py` reads) -- so it cannot key a lookup by postal
code the way `address_point_map` does. Instead this fills the same "exact
civic address" role keyed by (city, civic_number, street) instead of
(postal_code, civic_number, street):

  on_address_point_map : (city, civic_number, street_key) -> centroid. Same
                          role as `address_point_map` (most precise geocode
                          tier available), but Ontario-only and keyed by the
                          *cleaned* city rather than postal code, since ODA
                          can't supply one for most rows.

This is a supplement, not a replacement: it only ever adds a tier for rows
whose cleaned city falls in this map -- `address_point_map` (and the PC/FSA
tiers) still cover every other province, and still apply to Ontario rows this
map misses.

Usage:
    python -m pipelines.address.build_on_address_point_map                 # -> reference CSV
    python -m pipelines.address.build_on_address_point_map --load          # also load DB table
    python -m pipelines.address.build_on_address_point_map --limit 500000  # quick sample
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import math
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from config import settings
from config.settings import ROOT_DIR
from utils import Database, get_logger

from . import reference as ref

log = get_logger("build_on_address_point_map")

DEFAULT_SOURCE = ROOT_DIR / "data" / "ODA_ON_v1.csv"
REF_DIR = ROOT_DIR / "data" / "reference"
ON_ADDRESS_POINT_CSV = REF_DIR / "oda_on_address_point.csv"

# Same sanity box as build_point_map.py / build_address_point_map.py.
LAT_RANGE = (41.0, 84.0)
LON_RANGE = (-142.0, -52.0)

M_PER_DEG_LAT = 111_320.0

# Accumulator layout: [n, sum_lat, sum_lon, min_lat, max_lat, min_lon, max_lon]
_N, _SLAT, _SLON, _MINLAT, _MAXLAT, _MINLON, _MAXLON = range(7)


def _accumulate(acc: dict[str, list], key: str, lat: float, lon: float) -> None:
    a = acc.get(key)
    if a is None:
        acc[key] = [1, lat, lon, lat, lat, lon, lon]
        return
    a[_N] += 1
    a[_SLAT] += lat
    a[_SLON] += lon
    if lat < a[_MINLAT]:
        a[_MINLAT] = lat
    elif lat > a[_MAXLAT]:
        a[_MAXLAT] = lat
    if lon < a[_MINLON]:
        a[_MINLON] = lon
    elif lon > a[_MAXLON]:
        a[_MAXLON] = lon


def build(source: Path, limit: int | None = None) -> pd.DataFrame:
    acc: dict[str, list] = {}
    meta: dict[str, tuple] = {}  # key -> (city_key, civic_number, street_key)

    total = kept = 0
    with open(source, "r", encoding="utf-8", errors="replace", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            total += 1
            if limit and total > limit:
                break
            if total % 500_000 == 0:
                log.info("  ...scanned %d rows (%d usable)", total, kept)

            city = ref.city_key(row.get("city"))
            civic = str(row.get("street_no") or "").strip().upper()
            street_key = ref.normalize_street_for_match(row.get("street"))
            if not city or not civic or not street_key:
                continue

            try:
                lat = float(row.get("latitude") or "")
                lon = float(row.get("longitude") or "")
            except (TypeError, ValueError):
                continue
            if not (LAT_RANGE[0] <= lat <= LAT_RANGE[1] and LON_RANGE[0] <= lon <= LON_RANGE[1]):
                continue

            key = f"{city}|{civic}|{street_key}"
            _accumulate(acc, key, lat, lon)
            meta.setdefault(key, (city, civic, street_key))
            kept += 1

    log.info("Scanned %d rows; %d usable; %d distinct civic addresses", total, kept, len(acc))

    rows = []
    for key in sorted(acc):
        n, slat, slon, min_lat, max_lat, min_lon, max_lon = acc[key]
        lat, lon = slat / n, slon / n
        dlat = (max_lat - min_lat) * M_PER_DEG_LAT
        dlon = (max_lon - min_lon) * M_PER_DEG_LAT * math.cos(math.radians(lat))
        city, civic, street_key = meta[key]
        rows.append({
            "id": hashlib.sha1(key.encode("utf-8")).hexdigest()[:16],
            "city_key": city,
            "civic_number": civic,
            "street_key": street_key,
            "latitude": round(lat, 7),
            "longitude": round(lon, 7),
            "n_points": n,
            "radius_m": int(math.hypot(dlat, dlon) / 2),
        })

    return pd.DataFrame(rows, columns=["id", "city_key", "civic_number", "street_key",
                                       "latitude", "longitude", "n_points", "radius_m"])


def load(db: Database, df: pd.DataFrame) -> int:
    schema = settings.silver_schema
    points = df.copy()
    points["updated_at"] = datetime.now(timezone.utc).isoformat()
    db.write_table(points, settings.on_address_point_map_table, schema=schema, if_exists="replace")
    log.info("Loaded %d ON civic addresses -> %s", len(points), settings.on_address_point_map_table)
    return len(points)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Build the Ontario civic-address geocode supplement from ODA."
    )
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--limit", type=int, default=None, help="stop after N rows")
    parser.add_argument("--load", action="store_true", help="load DB table too")
    args = parser.parse_args()

    if not args.source.exists():
        log.error("Source not found: %s", args.source)
        return 1

    df = build(args.source, limit=args.limit)
    REF_DIR.mkdir(parents=True, exist_ok=True)
    df.to_csv(ON_ADDRESS_POINT_CSV, index=False)
    log.info("Wrote %s (%d civic addresses)", ON_ADDRESS_POINT_CSV, len(df))

    if not df.empty:
        log.info("ON address-point precision: median radius %.0f m, 90th pct %.0f m",
                 df["radius_m"].median(), df["radius_m"].quantile(0.9))

    if args.load:
        load(Database(), df)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
