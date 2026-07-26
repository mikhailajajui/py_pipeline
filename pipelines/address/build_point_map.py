"""Build the geocoding reference maps from the OpenAddresses countrywide file.

Same source and streaming pattern as `build_fsa_map`, but keeping the geometry
instead of the city:

  1. pc_point_map  : full 6-char postal code -> centroid (lat, lon).  PRIMARY.
                     A Canadian urban postal code covers one block face or a
                     single large building, so its centroid is a good address
                     point; `radius_m` reports how tightly the source points
                     cluster, so callers can reject the loose ones.
  2. fsa_point_map : FSA -> centroid.  FALLBACK for postal codes missing from
                     the dataset. Coarse by construction (an FSA is a whole
                     neighbourhood, and a rural FSA is a whole region), so
                     `radius_m` matters even more here.

Note the countrywide dump carries `"geometry": null` on ~7% of lines; those rows
contribute a city to `build_fsa_map` but nothing here, hence the lower counts.

Usage:
    python -m pipelines.address.build_point_map                 # -> reference CSVs
    python -m pipelines.address.build_point_map --load          # also load DB tables
    python -m pipelines.address.build_point_map --limit 500000  # quick sample
"""
from __future__ import annotations

import argparse
import math
import re
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from config import settings
from config.settings import ROOT_DIR
from utils import Database, get_logger

from . import reference as ref

log = get_logger("build_point_map")

DEFAULT_SOURCE = ROOT_DIR / "ca" / "countrywide-addresses-country.geojson"
REF_DIR = ROOT_DIR / "data" / "reference"
PC_POINT_CSV = REF_DIR / "openaddresses_pc_point.csv"
FSA_POINT_CSV = REF_DIR / "openaddresses_fsa_point.csv"

_POST_RE = re.compile(r'"postcode":\s*"([^"]*)"')
_COORD_RE = re.compile(r'"coordinates":\s*\[\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\]')

# Sanity box for Canada — drops points that landed in the wrong hemisphere.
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


def _rows(acc: dict[str, list], key_name: str) -> list[dict]:
    out = []
    for key in sorted(acc):
        n, slat, slon, min_lat, max_lat, min_lon, max_lon = acc[key]
        lat, lon = slat / n, slon / n
        # Half the bounding-box diagonal, in metres: how far the farthest
        # contributing point can sit from the centroid we publish.
        dlat = (max_lat - min_lat) * M_PER_DEG_LAT
        dlon = (max_lon - min_lon) * M_PER_DEG_LAT * math.cos(math.radians(lat))
        out.append({
            key_name: key,
            "latitude": round(lat, 7),
            "longitude": round(lon, 7),
            "n_points": n,
            "radius_m": int(math.hypot(dlat, dlon) / 2),
        })
    return out


def build(source: Path, limit: int | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    by_pc: dict[str, list] = {}
    by_fsa: dict[str, list] = {}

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
            fsa = pc[:3]
            if not ref._fsa_valid(fsa):
                continue

            lon, lat = float(mc.group(1)), float(mc.group(2))
            if not (LAT_RANGE[0] <= lat <= LAT_RANGE[1] and LON_RANGE[0] <= lon <= LON_RANGE[1]):
                continue

            _accumulate(by_fsa, fsa, lat, lon)
            if len(pc) == 6:
                _accumulate(by_pc, pc, lat, lon)
            kept += 1

    log.info("Scanned %d lines; %d usable; %d FSAs; %d full postal codes",
             total, kept, len(by_fsa), len(by_pc))

    pc_df = pd.DataFrame(_rows(by_pc, "postal_code"),
                         columns=["postal_code", "latitude", "longitude", "n_points", "radius_m"])
    fsa_df = pd.DataFrame(_rows(by_fsa, "fsa"),
                          columns=["fsa", "latitude", "longitude", "n_points", "radius_m"])
    return pc_df, fsa_df


def load(db: Database, pc_df: pd.DataFrame, fsa_df: pd.DataFrame) -> tuple[int, int]:
    schema = settings.silver_schema if not db.url.startswith("sqlite") else None
    now = datetime.now(timezone.utc).isoformat()

    pc_points = pc_df.copy()
    pc_points["updated_at"] = now
    db.write_table(pc_points, settings.pc_point_map_table, schema=schema, if_exists="replace")

    fsa_points = fsa_df.copy()
    fsa_points["updated_at"] = now
    db.write_table(fsa_points, settings.fsa_point_map_table, schema=schema, if_exists="replace")

    log.info("Loaded %d postal-code points -> %s and %d FSA points -> %s",
             len(pc_points), settings.pc_point_map_table,
             len(fsa_points), settings.fsa_point_map_table)
    return len(pc_points), len(fsa_points)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build geocode maps from OpenAddresses.")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--limit", type=int, default=None, help="stop after N lines")
    parser.add_argument("--load", action="store_true", help="load DB tables too")
    args = parser.parse_args()

    if not args.source.exists():
        log.error("Source not found: %s", args.source)
        return 1

    pc_df, fsa_df = build(args.source, limit=args.limit)
    REF_DIR.mkdir(parents=True, exist_ok=True)
    pc_df.to_csv(PC_POINT_CSV, index=False)
    fsa_df.to_csv(FSA_POINT_CSV, index=False)
    log.info("Wrote %s (%d postal codes) and %s (%d FSAs)",
             PC_POINT_CSV, len(pc_df), FSA_POINT_CSV, len(fsa_df))

    if not pc_df.empty:
        log.info("Postal-code point precision: median radius %.0f m, 90th pct %.0f m",
                 pc_df["radius_m"].median(), pc_df["radius_m"].quantile(0.9))

    if args.load:
        load(Database(), pc_df, fsa_df)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
