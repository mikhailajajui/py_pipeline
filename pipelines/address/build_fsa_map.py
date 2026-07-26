"""Build the city reference maps from the OpenAddresses countrywide file.

The OpenAddresses Canada dump (`ca/countrywide-addresses-country.geojson`) is
line-delimited GeoJSON: one address Feature per line, with `city`, `postcode`
and `region` properties (~17.3M lines / 5 GB). We stream it once and build:

  1. pc_city_map  : full 6-char postal code -> dominant city.  PRIMARY lookup,
                    most precise, used for every address (urban and rural). Each
                    row also carries a deterministic `id` = sha1(pc)[:16].
  2. fsa_city_map : FSA (first 3 chars) -> dominant city.  FALLBACK for urban
                    addresses whose exact postal code isn't in the dataset.
                    (Rural FSAs, 2nd char 0, span many towns -> no FSA fallback.)

City values in the source are JSON-escaped (e.g. `LA POCATI\\u00c8RE`); we decode
them so accents come out correct (`LA POCATIÈRE`).

Usage:
    python -m pipelines.address.build_fsa_map                 # -> reference CSVs
    python -m pipelines.address.build_fsa_map --load          # also load DB tables
    python -m pipelines.address.build_fsa_map --limit 500000  # quick sample
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from config import settings
from config.settings import ROOT_DIR
from utils import Database, get_logger

from . import reference as ref

log = get_logger("build_fsa_map")

DEFAULT_SOURCE = ROOT_DIR / "ca" / "countrywide-addresses-country.geojson"
REF_DIR = ROOT_DIR / "data" / "reference"
FSA_CSV = REF_DIR / "openaddresses_fsa_city.csv"
PC_CSV = REF_DIR / "openaddresses_pc_city.csv"

_CITY_RE = re.compile(r'"city":\s*"((?:[^"\\]|\\.)*)"')
_POST_RE = re.compile(r'"postcode":\s*"([^"]*)"')
_REGION_RE = re.compile(r'"region":\s*"([^"]*)"')


def _decode(s: str) -> str:
    """Turn a raw JSON string body (with \\uXXXX etc.) into real text."""
    try:
        return json.loads(f'"{s}"')
    except Exception:
        return s


def build(source: Path, limit: int | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    city_by_fsa: dict[str, Counter] = defaultdict(Counter)
    region_by_fsa: dict[str, Counter] = defaultdict(Counter)
    city_by_pc: dict[str, Counter] = defaultdict(Counter)   # ALL full postal codes

    total = kept = 0
    with open(source, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            total += 1
            if limit and total > limit:
                break
            if total % 2_000_000 == 0:
                log.info("  ...scanned %d lines (%d usable)", total, kept)

            mp = _POST_RE.search(line)
            if not mp:
                continue
            pc = ref.pc_key(mp.group(1))
            fsa = pc[:3]
            if not ref._fsa_valid(fsa):
                continue
            mc = _CITY_RE.search(line)
            if not mc:
                continue
            city = _decode(mc.group(1)).strip()
            if not city:
                continue

            city_by_fsa[fsa][city] += 1
            mr = _REGION_RE.search(line)
            if mr and mr.group(1).strip():
                region_by_fsa[fsa][mr.group(1).strip().upper()] += 1

            if len(pc) == 6:
                city_by_pc[pc][city] += 1
            kept += 1

    log.info("Scanned %d lines; %d usable; %d FSAs; %d full postal codes",
             total, kept, len(city_by_fsa), len(city_by_pc))

    fsa_rows = []
    for fsa in sorted(city_by_fsa):
        counts = city_by_fsa[fsa]
        top_city, top_n = counts.most_common(1)[0]
        total_n = sum(counts.values())
        region = region_by_fsa[fsa].most_common(1)[0][0] if region_by_fsa[fsa] else ""
        fsa_rows.append({
            "fsa": fsa, "city": top_city, "region": region,
            "n_addresses": total_n, "n_variants": len(counts),
            "confidence": round(top_n / total_n, 4), "rural": fsa[1] == "0",
        })

    pc_rows = []
    for pc in sorted(city_by_pc):
        counts = city_by_pc[pc]
        top_city, top_n = counts.most_common(1)[0]
        total_n = sum(counts.values())
        pc_rows.append({
            "id": ref.pc_hash(pc), "postal_code": pc, "city": top_city,
            "n_addresses": total_n, "confidence": round(top_n / total_n, 4),
        })

    fsa_df = pd.DataFrame(fsa_rows, columns=["fsa", "city", "region", "n_addresses",
                                             "n_variants", "confidence", "rural"])
    pc_df = pd.DataFrame(pc_rows, columns=["id", "postal_code", "city",
                                           "n_addresses", "confidence"])
    return fsa_df, pc_df


def load(db: Database, fsa_df: pd.DataFrame, pc_df: pd.DataFrame) -> tuple[int, int]:
    schema = settings.silver_schema if not db.url.startswith("sqlite") else None
    now = datetime.now(timezone.utc).isoformat()

    fsa_golden = fsa_df[["fsa", "city", "region"]].copy()
    fsa_golden["updated_at"] = now
    db.write_table(fsa_golden, settings.fsa_city_map_table, schema=schema, if_exists="replace")

    pc_golden = pc_df[["id", "postal_code", "city"]].copy()
    pc_golden["updated_at"] = now
    db.write_table(pc_golden, settings.pc_city_map_table, schema=schema, if_exists="replace")

    log.info("Loaded %d FSAs -> %s and %d postal codes -> %s",
             len(fsa_golden), settings.fsa_city_map_table,
             len(pc_golden), settings.pc_city_map_table)
    return len(fsa_golden), len(pc_golden)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build city maps from OpenAddresses.")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--limit", type=int, default=None, help="stop after N lines")
    parser.add_argument("--load", action="store_true", help="load DB tables too")
    args = parser.parse_args()

    if not args.source.exists():
        log.error("Source not found: %s", args.source)
        return 1

    fsa_df, pc_df = build(args.source, limit=args.limit)
    REF_DIR.mkdir(parents=True, exist_ok=True)
    fsa_df.to_csv(FSA_CSV, index=False)
    pc_df.to_csv(PC_CSV, index=False)
    log.info("Wrote %s (%d FSAs) and %s (%d postal codes)",
             FSA_CSV, len(fsa_df), PC_CSV, len(pc_df))

    urban = fsa_df[~fsa_df["rural"]]
    log.info("Urban FSA median confidence: %.3f; full-PC median confidence: %.3f",
             urban["confidence"].median(), pc_df["confidence"].median())

    if args.load:
        load(Database(), fsa_df, pc_df)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
