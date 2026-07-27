"""Build the address-level geocode map from the OpenAddresses countrywide file.

Same source and streaming pattern as `build_point_map.py`, but keyed by the
full civic address (postal code + civic number + street name) instead of just
the postal code, so a row gets the real OpenAddresses point for *that house*
rather than the average of every house sharing its postal code:

  address_point_map : (postal_code, civic_number, street_key) -> centroid.
                       MOST PRECISE geocode tier. `street_key` is normalized
                       with `reference.normalize_street_for_match` -- the same
                       function `transform.parse_street` uses at runtime, so
                       the two sides of the join canonicalize identically.

Only full (6-char) postal codes are indexed: a match here already requires an
exact civic number + street, so there is no meaningful FSA-level version of
this table the way `build_point_map.py` has one.

Usage:
    python -m pipelines.address.build_address_point_map                 # -> reference CSV
    python -m pipelines.address.build_address_point_map --load          # also load DB table
    python -m pipelines.address.build_address_point_map --limit 500000  # quick sample
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from config import settings
from config.settings import ROOT_DIR
from utils import Database, get_logger

from . import reference as ref

log = get_logger("build_address_point_map")

DEFAULT_SOURCE = ROOT_DIR / "data" / "ca" / "countrywide-addresses-country.geojson"
REF_DIR = ROOT_DIR / "data" / "reference"
ADDRESS_POINT_CSV = REF_DIR / "openaddresses_address_point.csv"

_POST_RE = re.compile(r'"postcode":\s*"([^"]*)"')
_NUMBER_RE = re.compile(r'"number":\s*"([^"]*)"')
_STREET_RE = re.compile(r'"street":\s*"((?:[^"\\]|\\.)*)"')
_COORD_RE = re.compile(r'"coordinates":\s*\[\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\]')

# Sanity box for Canada -- drops points that landed in the wrong hemisphere.
LAT_RANGE = (41.0, 84.0)
LON_RANGE = (-142.0, -52.0)

M_PER_DEG_LAT = 111_320.0

# Accumulator layout: [n, sum_lat, sum_lon, min_lat, max_lat, min_lon, max_lon]
_N, _SLAT, _SLON, _MINLAT, _MAXLAT, _MINLON, _MAXLON = range(7)


def _decode(s: str) -> str:
    """Turn a raw JSON string body (with \\uXXXX etc.) into real text."""
    try:
        return json.loads(f'"{s}"')
    except Exception:
        return s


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
    meta: dict[str, tuple] = {}  # key -> (postal_code, civic_number, street_key)

    total = kept = 0
    with open(source, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            total += 1
            if limit and total > limit:
                break
            if total % 2_000_000 == 0:
                log.info("  ...scanned %d lines (%d usable)", total, kept)

            mc = _COORD_RE.search(line)
            if not mc:  # geometry: null
                continue
            mp = _POST_RE.search(line)
            if not mp:
                continue
            pc = ref.pc_key(mp.group(1))
            if len(pc) != 6 or not ref._fsa_valid(pc[:3]):
                continue

            mn = _NUMBER_RE.search(line)
            if not mn or not mn.group(1).strip():
                continue
            civic = mn.group(1).strip().upper()

            ms = _STREET_RE.search(line)
            if not ms:
                continue
            street_key = ref.normalize_street_for_match(_decode(ms.group(1)))
            if not street_key:
                continue

            lon, lat = float(mc.group(1)), float(mc.group(2))
            if not (LAT_RANGE[0] <= lat <= LAT_RANGE[1] and LON_RANGE[0] <= lon <= LON_RANGE[1]):
                continue

            key = f"{pc}|{civic}|{street_key}"
            _accumulate(acc, key, lat, lon)
            meta.setdefault(key, (pc, civic, street_key))
            kept += 1

    log.info("Scanned %d lines; %d usable; %d distinct civic addresses",
             total, kept, len(acc))

    rows = []
    for key in sorted(acc):
        n, slat, slon, min_lat, max_lat, min_lon, max_lon = acc[key]
        lat, lon = slat / n, slon / n
        dlat = (max_lat - min_lat) * M_PER_DEG_LAT
        dlon = (max_lon - min_lon) * M_PER_DEG_LAT * math.cos(math.radians(lat))
        pc, civic, street_key = meta[key]
        rows.append({
            "id": hashlib.sha1(key.encode("utf-8")).hexdigest()[:16],
            "postal_code": pc,
            "civic_number": civic,
            "street_key": street_key,
            "latitude": round(lat, 7),
            "longitude": round(lon, 7),
            "n_points": n,
            "radius_m": int(math.hypot(dlat, dlon) / 2),
        })

    return pd.DataFrame(rows, columns=["id", "postal_code", "civic_number", "street_key",
                                       "latitude", "longitude", "n_points", "radius_m"])


def load(db: Database, df: pd.DataFrame) -> int:
    schema = settings.silver_schema
    points = df.copy()
    points["updated_at"] = datetime.now(timezone.utc).isoformat()
    db.write_table(points, settings.address_point_map_table, schema=schema, if_exists="replace")
    log.info("Loaded %d civic addresses -> %s", len(points), settings.address_point_map_table)
    return len(points)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the address-level geocode map from OpenAddresses.")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--limit", type=int, default=None, help="stop after N lines")
    parser.add_argument("--load", action="store_true", help="load DB table too")
    args = parser.parse_args()

    if not args.source.exists():
        log.error("Source not found: %s", args.source)
        return 1

    df = build(args.source, limit=args.limit)
    REF_DIR.mkdir(parents=True, exist_ok=True)
    df.to_csv(ADDRESS_POINT_CSV, index=False)
    log.info("Wrote %s (%d civic addresses)", ADDRESS_POINT_CSV, len(df))

    if not df.empty:
        log.info("Address-point precision: median radius %.0f m, 90th pct %.0f m",
                 df["radius_m"].median(), df["radius_m"].quantile(0.9))

    if args.load:
        load(Database(), df)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
