# silver_layer

Bronze → Silver ETL. Reads raw data from the **bronze** layer, cleans/standardizes
it, and writes validated data to the **silver** layer. First implemented pipeline:
**address** — Canadian addresses typed by hand into free-text form fields.

## Layout

```
silver_layer/
├── .env                      # static config values (git-ignored)
├── .env.example              # template — copy to .env
├── pyproject.toml            # pytest + coverage config
├── config/                   # loads .env, exposes global `settings`
│   └── settings.py
├── utils/                    # database read/write + logging
│   ├── database.py           # SQLAlchemy read/write of DataFrames (any DB)
│   └── logger.py
├── pipelines/                # one folder per transform/clean pipeline
│   ├── base.py               # Extract→Transform→Load contract
│   └── address/
│       ├── extract.py        # read bronze.raw_addresses
│       ├── transform.py      # rule-based cleaning + quality flags
│       ├── geocode.py        # attach latitude/longitude
│       ├── load.py           # write silver.clean_addresses
│       ├── pipeline.py       # wires the stages together
│       ├── reference.py      # Canadian address data + pure string logic
│       ├── build_fsa_map.py  # OpenAddresses → city reference tables
│       ├── build_point_map.py# OpenAddresses → PC/FSA geocode reference tables
│       ├── build_address_point_map.py # OpenAddresses → civic-address geocode table
│       ├── build_on_address_point_map.py # ODA (Ontario) → ON civic-address supplement
│       └── curate_cities.py  # human-in-the-loop FSA→city overrides
├── data/
│   ├── ca/                   # OpenAddresses Canada dumps (large, not in git)
│   ├── ODA_ON_v1.csv         # Ontario Data Addresses dump (large, not in git)
│   ├── bronze/               # raw input samples
│   ├── reference/            # generated lookup CSVs
│   └── review/               # human curation worksheets
├── tests/                    # unit tests (conftest.py holds shared fixtures)
├── seed_bronze.py            # load hand-written edge-case rows for a demo
└── main.py                   # CLI: run a pipeline by name
```

## Setup

```bash
cd silver_layer
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                    # then edit values
```

Targets **SQL Server only**, via Microsoft's [`mssql-python`](https://pypi.org/project/mssql-python/)
driver — see [SQL Server notes](#sql-server-notes). Point `DB_*` at your instance;
`DB_USER` blank means Windows/trusted auth.

## Run the address pipeline (Canada)

City source of truth is the **full 6-char postal code**; the **FSA** (first 3
chars) is a fallback for urban codes not present in the data. Rural FSAs (2nd char
`0`) span many towns, so they get no FSA fallback. The first five reference tables
are built from the OpenAddresses countrywide dump
(`data/ca/countrywide-addresses-country.geojson`, 17.3M addresses):

| table | rows | purpose |
|---|---|---|
| `pc_city_map` | 856,834 | full postal code → city. Primary. |
| `fsa_city_map` | 1,672 | FSA → dominant city. Fallback. |
| `address_point_map` | — | full civic address (postal code + civic number + street) → the real OpenAddresses point. Most precise. |
| `pc_point_map` | 842,983 | full postal code → centroid + precision radius. Primary geocode fallback. |
| `fsa_point_map` | 1,669 | FSA → centroid + precision radius. Geocode fallback of last resort. |
| `on_address_point_map` | — | **Ontario-only supplement**, built from `data/ODA_ON_v1.csv` (ODA, ~4M rows). Same "exact civic address" role as `address_point_map`, but keyed by (city, civic number, street) instead of postal code — ODA has a `postal_code` on only ~4% of rows (vs ~99.9% for the OpenAddresses dump), so it can't key a postal-code lookup. Supplements `address_point_map`; never replaces it, and covers no other province. |

City resolution order: exact postal code (`CITY_FROM_PC`) → urban FSA
(`CITY_FROM_FSA`) → rural miss (`RURAL_PC_UNRESOLVED`, flagged invalid).

```bash
# 1. Build the golden reference tables from OpenAddresses (one-time, ~2 min each)
python -m pipelines.address.build_fsa_map --load             # city maps
python -m pipelines.address.build_point_map --load           # PC/FSA centroid geocode maps
python -m pipelines.address.build_address_point_map --load   # civic-address geocode map
python -m pipelines.address.build_on_address_point_map --load # ON civic-address supplement (from data/ODA_ON_v1.csv)

# 2. Run the pipeline
python seed_bronze.py         # hand-written edge cases -> bronze
python main.py address        # clean + geocode bronze -> silver
```

`pipelines/address/curate_cities.py` (`--build`/`--load`) remains for **manual
overrides** of specific FSAs via a human-reviewed CSV.

Full edge-case catalog: [`docs/address_edge_cases.md`](docs/address_edge_cases.md).

## Geocoding

`geocode.py` runs after cleaning, so it geocodes the *corrected* postal code and
street rather than whatever the user typed. It adds `latitude`, `longitude`,
`geo_source`, and `geo_radius_m` to silver, trying four tiers in order:

| `geo_source` | meaning | typical precision |
|---|---|---|
| `ADDR` | exact civic address (postal code + civic number + street) matched against a real OpenAddresses point | the real point — `geo_radius_m` is 0 unless multiple source units share one entrance |
| `ON_ADDR` | Ontario-only: exact civic number + street + **cleaned city** (no postal code) matched against a real ODA point, tried when `ADDR` misses | the real point, same as `ADDR` |
| `PC` | exact 6-char postal code centroid (used when `ADDR`/`ON_ADDR` don't match) | median 56 m, p90 188 m |
| `FSA` | FSA centroid (flagged `GEO_FROM_FSA`) | kilometres — a region marker |
| `""` | no match (flagged `GEO_UNMATCHED`) | — |

`ADDR` only fires once `build_address_point_map` has been run *and* the row's
cleaned civic number + street name exactly match an OpenAddresses entry — most
rows still resolve on `PC`. `ON_ADDR` only fires once
`build_on_address_point_map` has been run, the row is Ontario, and `ADDR`
already missed. See
[`docs/address_level_geocoding_design.md`](docs/address_level_geocoding_design.md)
for the design.

**`geo_radius_m` is not decoration.** It reports how far the farthest contributing
address point sat from the published centroid. 1.6% of postal codes in the map
exceed 1 km — rural routes and PO-box codes covering a whole delivery area. Filter
on `geo_source = 'PC' AND geo_radius_m <= 1000` when you need an address-grade
point.

**Building-level geocoding lives in the notebook, not the pipeline (yet).**
`ontario_address_cleaning.ipynb` adds a `ROOFTOP` tier built from the
per-province extracts in `data/ca/<prov>/` (21.3M points, 99.9% geometry) rather
than the countrywide dump — it keys on province + street + civic number and uses
the postal centroid only as a spatial anchor, which is what lets it use extracts
whose `postcode` field is 10.3% populated. It resolves 40.7% of the sample to a
building against `ADDR`'s postal-code-keyed match, and ships a measured
comparison of six lookup implementations. See
[`README_GEO.md`](README_GEO.md).

## Bronze data samples

`data/bronze/` holds real human-typed Canadian addresses, not synthetic ones:

| file | rows | what it is |
|---|---|---|
| `seed_bronze.csv` | 3,407 | stratified sample — 1,200 clean + up to 180 per defect class |
| `seed_bronze_labels.csv` | 3,407 | per-row `defects` labels, joins on `id` |
| `ca_addresses_full.csv` | 1,553,857 | the full corpus |
| `ca_addresses_full_labels.csv` | 1,553,857 | per-row defect labels |
| `ca_city_typo_gold.csv` | 9,158 | candidate typo → correction pairs |
| `sampel_A.csv`, `org_messy_sample.csv` | — | original hand-collected samples |

Source: **Corporations Canada — Federal Corporations** (ISED), all four English
bulk files, under the
[Open Government Licence – Canada](https://open.canada.ca/en/open-government-licence-canada).
These are registered-office addresses typed by incorporators into a web form, so
the defects are genuine: `Mississuaga`, `Scarbrough`, `TOTENHAM`, doubled spaces,
`ALL CAPS`, postal codes without the space, suite prefixes, `c/o` routing.

Two caveats before you trust these files:

- The registry validates `country`, `province`, and `postal_code` at entry, so the
  corpus contains **no** country/province garbage and almost no malformed postal
  codes. Those defect classes exist only in `seed_bronze.py`'s hand-written rows.
  Keep both.
- `ca_city_typo_gold.csv` is a **candidate list, not ground truth**. It was
  derived by comparing the typed city against `pc_city_map`, so scoring the
  pipeline against it is circular — the pipeline uses the same map. It also mixes
  genuine keystroke errors with legitimate aliases (`PTE-CLAIRE` → `POINTE
  CLAIRE`) and EN/FR borough names (`MONTREAL NORTH` → `MONTREAL NORD`).

## Test

```bash
pytest                    # 72 tests, ~2s
pytest --cov              # coverage config lives in pyproject.toml
```

`tests/conftest.py` provides `make_row` / `make_frame` (bronze row factories) and
`tmp_db` (a `Database` pointed at a dedicated `pytest_tmp` database on the same
SQL Server instance `.env` targets — there's no local-file/SQLite fallback).

## SQL Server notes

The driver is [`mssql-python`](https://pypi.org/project/mssql-python/), Microsoft's
DB-API 2.0 driver (built on DDBC, not the ODBC Driver Manager). It has **no
SQLAlchemy dialect** — pandas' `to_sql`/`read_sql` only accept a SQLAlchemy
connectable or a `sqlite3` connection, and error against a raw `mssql-python`
connection (it falls back to SQLite-style introspection: `Invalid object name
'sqlite_master'`). So `utils/database.py` doesn't use pandas' SQL I/O at all —
it hand-rolls:

- **Reads** via `cursor.execute(sql)` + `cursor.arrow().to_pandas()` (needs
  `pyarrow`, also in `requirements.txt`), and `cursor.arrow_batch(n)` for
  `read_batches`.
- **Writes** via a hand-built `CREATE TABLE` (see `_sql_type`/`_create_table_sql`)
  followed by `cursor.bulkcopy()` — a real bulk-load API, not batched
  `executemany`, so there's no bind-parameter cap to chunk around.

Three things are still on you:

- **Create the schemas first.** Nothing here issues `CREATE SCHEMA`; `bronze`
  and `silver` must already exist or every write fails.
- **`if_exists="replace"` drops and recreates the table**, losing indexes,
  constraints, and grants each run. Fine for a demo, not for a real warehouse —
  truncate-and-insert or a staging table plus `MERGE` is the normal pattern.
- **Windows auth vs SQL auth.** Leave `DB_USER` blank for `Trusted_Connection=yes`;
  set both `DB_USER`/`DB_PASSWORD` for SQL auth instead. `DB_EXTRA_ARGS` is
  appended to the connection string as-is (semicolon-separated keywords, e.g.
  `TrustServerCertificate=yes` for a self-signed local dev cert).

Handled for you, and pinned by `tests/test_database.py`:

- **Text columns are forced to `NVARCHAR`.** Left to a default, SQL Server's
  non-Unicode `TEXT` would mangle the accents this pipeline exists to preserve
  (`MONTRÉAL`, `LA POCATIÈRE`).

This has been run end-to-end against a live local SQL Server instance (seed →
transform → silver write), not just verified at the SQL-compilation level.
Reference-map loading still reads whole tables into memory (`pc_city_map` and
`pc_point_map` are ~850k rows each), which is fine locally and questionable
across a network.

## Design

Address cleaning is **rule-based** (deterministic, auditable): postal-code
normalization + position-aware OCR fixes, FSA extraction, city overwrite from the
golden maps, province derive/correct from the FSA, bilingual (EN/FR) suffix &
directional standardization (French `Ouest`/`O` = West, never `0`), unit
extraction, country aliasing, plus per-row `quality_flags`, `is_valid`, and
`city_original`/`province_original` for audit. `transform.parse_freeform()` is a
hook to add ML-assisted parsing (`usaddress` / libpostal) later for the fuzzy tail
— rules first, ML only where they fall short.

## customer_id and address_id

Every bronze row survives into silver as its own row keyed by `customer_id`
(from bronze `id`) — no row is ever dropped for sharing an address with
another. `address_id` is a deterministic hash of the standardized
(street, unit, city, region, postal_code); customers who genuinely share one
address (e.g. a law firm's registered office used by many corporations) share
one `address_id`. Group by `address_id` (e.g. in Power BI) to recover the
address dimension without losing which customers live there. This used to be
the other way — see git history / `tests/test_dedup.py` for the fixed
"dedup silently drops rows" bug, where `drop_duplicates` on the standardized
address key (without `id` in it) silently dropped 91 of 3,407 sample rows
(255,239 of the full corpus).

## Known limitations

Measured on the 3,407-row sample and reproduces at scale:

- **City overwrite regresses ~6.5% of rows.** `CITY_FROM_PC` fires on 96% of rows,
  so `pc_city_map` overrides user input unconditionally — and OpenAddresses
  carries pre-amalgamation localities where Canada Post accepts the modern
  municipality. Correct input gets made worse: `TORONTO`→`NORTH YORK` (52×),
  `OTTAWA`→`GLOUCESTER` (14×), `MONTREAL`→`SAINT-LAURENT` (9×). The fix is to gate
  the overwrite on edit distance: accept the map when the typed city is close to
  it (a typo), keep user input when it is far (a valid alias).

## Add a new pipeline

1. `pipelines/<name>/` with `extract.py`, `transform.py`, `load.py`, `pipeline.py`.
2. Subclass `BasePipeline` and implement `extract/transform/load`.
3. Register it in `pipelines/__init__.py` → `PIPELINES`.
