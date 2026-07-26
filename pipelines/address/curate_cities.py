"""FSA -> city golden-record curation loop.

The postal-code FSA (first 3 chars) maps to exactly one city, but the free-text
city is entered many ways (Burlington / brulington / burlengton). This script:

  --build : cluster the city spellings seen per FSA in the bronze table and write
            a review CSV with a suggested canonical (the most frequent spelling).
            A human confirms/edits the `chosen_canonical` column.

  --load  : read the completed review CSV and upsert the chosen canonical city
            per FSA into the golden `fsa_city_map` table (the source of truth the
            transform uses to overwrite city).

Usage:
    python -m pipelines.address.curate_cities --build
    #   ... edit data/review/fsa_city_review.csv, fill `chosen_canonical` ...
    python -m pipelines.address.curate_cities --load
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from config import settings
from config.settings import ROOT_DIR
from utils import Database, get_logger

from . import reference as ref

log = get_logger("curate_cities")


def _review_path() -> Path:
    p = ROOT_DIR / settings.city_review_file
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def build(db: Database) -> Path:
    """Cluster city spellings per FSA from bronze -> review CSV."""
    df = db.read_table(settings.address_bronze_table, schema=settings.bronze_schema)

    # fsa -> Counter of raw (display) spellings, keyed by accent-insensitive key.
    per_fsa: dict[str, Counter] = defaultdict(Counter)
    for _, row in df.iterrows():
        pc = ref.normalize_pc(row.get("postal_code"))
        fsa = pc["fsa"]
        if not fsa:
            continue
        city_raw = ref.norm_ws(row.get("city")).title()
        if not city_raw:
            continue
        per_fsa[fsa][city_raw] += 1

    # Already-curated FSAs shouldn't be re-asked (idempotent).
    existing = ref.load_fsa_city_map(db, settings.fsa_city_map_table,
                                     settings.silver_schema if _use_schema(db) else None)

    rows = []
    for fsa in sorted(per_fsa):
        counts = per_fsa[fsa]
        variants = ", ".join(f"{c}({n})" for c, n in counts.most_common())
        suggested = counts.most_common(1)[0][0]
        rows.append({
            "fsa": fsa,
            "variants": variants,
            "suggested_canonical": suggested,
            "chosen_canonical": existing.get(fsa, ""),  # pre-fill if already curated
        })

    review = pd.DataFrame(rows, columns=["fsa", "variants", "suggested_canonical", "chosen_canonical"])
    path = _review_path()
    review.to_csv(path, index=False)
    log.info("Wrote %d FSAs to review file: %s", len(review), path)
    log.info("Fill the 'chosen_canonical' column, then run with --load.")
    return path


def load(db: Database) -> int:
    """Read completed review CSV -> upsert golden fsa_city_map. Returns row count."""
    path = _review_path()
    if not path.exists():
        raise FileNotFoundError(f"Review file not found: {path}. Run --build first.")

    review = pd.read_csv(path).fillna("")
    # chosen_canonical wins; fall back to suggested if the user left it blank.
    records = []
    now = datetime.now(timezone.utc).isoformat()
    for _, r in review.iterrows():
        fsa = str(r["fsa"]).strip().upper()
        city = str(r.get("chosen_canonical", "")).strip() or str(r.get("suggested_canonical", "")).strip()
        if fsa and city:
            records.append({"fsa": fsa, "city": city, "updated_at": now})

    golden = pd.DataFrame(records, columns=["fsa", "city", "updated_at"])
    schema = settings.silver_schema if _use_schema(db) else None
    db.write_table(golden, settings.fsa_city_map_table, schema=schema, if_exists="replace")
    log.info("Loaded %d FSA->city mappings into %s.%s",
             len(golden), schema or "", settings.fsa_city_map_table)
    return len(golden)


def _use_schema(db: Database) -> bool:
    return not db.url.startswith("sqlite")


def main() -> int:
    parser = argparse.ArgumentParser(description="Curate the FSA->city golden record.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--build", action="store_true", help="cluster variants -> review CSV")
    group.add_argument("--load", action="store_true", help="load completed CSV -> fsa_city_map")
    args = parser.parse_args()

    db = Database()
    if args.build:
        build(db)
    else:
        load(db)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
