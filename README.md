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
│       ├── build_point_map.py# OpenAddresses → geocode reference tables
│       └── curate_cities.py  # human-in-the-loop FSA→city overrides
├── ca/                       # OpenAddresses Canada dumps (large, not in git)
├── data/
│   ├── bronze/               # raw input samples
│   ├── reference/            # generated lookup CSVs
│   ├── review/               # human curation worksheets
│   └── warehouse.db          # default local SQLite warehouse
├── tests/                    # unit tests (conftest.py holds shared fixtures)
├── seed_bronze.py            # load hand-written edge-case rows for a demo
└── main.py                   # CLI: run a pipeline by name
```

## Setup

```bash
cd silver_layer
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt        # uncomment your DB driver in the file
cp .env.example .env                    # then edit values
```

Out of the box `.env` uses a local **SQLite** file (`data/warehouse.db`), so it
runs with zero external services. Point `DB_*` at Postgres/SQL Server/MySQL to use
a real warehouse — see [SQL Server notes](#sql-server-notes).

## Run the address pipeline (Canada)

City source of truth is the **full 6-char postal code**; the **FSA** (first 3
chars) is a fallback for urban codes not present in the data. Rural FSAs (2nd char
`0`) span many towns, so they get no FSA fallback. All four reference tables are
built from the OpenAddresses countrywide dump
(`ca/countrywide-addresses-country.geojson`, 17.3M addresses):

| table | rows | purpose |
|---|---|---|
| `pc_city_map` | 856,834 | full postal code → city. Primary. |
| `fsa_city_map` | 1,672 | FSA → dominant city. Fallback. |
| `pc_point_map` | 842,983 | full postal code → centroid + precision radius. Primary. |
| `fsa_point_map` | 1,669 | FSA → centroid + precision radius. Fallback. |

City resolution order: exact postal code (`CITY_FROM_PC`) → urban FSA
(`CITY_FROM_FSA`) → rural miss (`RURAL_PC_UNRESOLVED`, flagged invalid).

```bash
# 1. Build the golden reference tables from OpenAddresses (one-time, ~2 min each)
python -m pipelines.address.build_fsa_map --load      # city maps
python -m pipelines.address.build_point_map --load    # geocode maps

# 2. Run the pipeline
python seed_bronze.py         # hand-written edge cases -> bronze
python main.py address        # clean + geocode bronze -> silver
```

`pipelines/address/curate_cities.py` (`--build`/`--load`) remains for **manual
overrides** of specific FSAs via a human-reviewed CSV.

Full edge-case catalog: [`docs/address_edge_cases.md`](docs/address_edge_cases.md).

## Geocoding

`geocode.py` runs after cleaning, so it geocodes the *corrected* postal code
rather than whatever the user typed. It adds `latitude`, `longitude`,
`geo_source`, and `geo_radius_m` to silver.

| `geo_source` | meaning | typical precision |
|---|---|---|
| `PC` | exact 6-char postal code centroid | median 56 m, p90 188 m |
| `FSA` | FSA centroid (flagged `GEO_FROM_FSA`) | kilometres — a region marker |
| `""` | no match (flagged `GEO_UNMATCHED`) | — |

**`geo_radius_m` is not decoration.** It reports how far the farthest contributing
address point sat from the published centroid. 1.6% of postal codes in the map
exceed 1 km — rural routes and PO-box codes covering a whole delivery area. Filter
on `geo_source = 'PC' AND geo_radius_m <= 1000` when you need an address-grade
point.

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
`tmp_db` (a throwaway SQLite database per test).

## SQL Server notes

SQLite is the local default; SQL Server is the intended target. `utils/database.py`
adapts the write path per dialect, but three things are on you:

- **Install the driver.** Uncomment `pyodbc>=5.0` in `requirements.txt`, set
  `DB_DIALECT=mssql+pyodbc` and
  `DB_EXTRA_ARGS=driver=ODBC+Driver+18+for+SQL+Server`.
- **Create the schemas first.** `to_sql` will not issue `CREATE SCHEMA`; `bronze`
  and `silver` must already exist or every write fails.
- **`if_exists="replace"` drops and recreates the table**, losing indexes,
  constraints, and grants each run. Fine for a demo, not for a real warehouse —
  truncate-and-insert or a staging table plus `MERGE` is the normal pattern.

Handled for you, and pinned by `tests/test_database.py`:

- **Text columns are forced to `NVARCHAR`.** pandas defaults them to `TEXT`, which
  SQL Server renders as the deprecated *non-Unicode* `TEXT` — it would mangle the
  accents this pipeline exists to preserve (`MONTRÉAL`, `LA POCATIÈRE`).
- **Bind-parameter limits.** SQL Server caps a statement at 2,100 parameters
  (SQLite at 32,766). The writer switches SQL Server to executemany with
  `fast_executemany=True` — parameters count per row, not per batch — and caps
  chunksize elsewhere.

None of this has been run against a live SQL Server instance; it is verified at
the SQL-compilation level only. Reference-map loading also reads whole tables into
memory (`pc_city_map` and `pc_point_map` are ~850k rows each), which is fine
against a local file and questionable across a network.

## Design

Address cleaning is **rule-based** (deterministic, auditable): postal-code
normalization + position-aware OCR fixes, FSA extraction, city overwrite from the
golden maps, province derive/correct from the FSA, bilingual (EN/FR) suffix &
directional standardization (French `Ouest`/`O` = West, never `0`), unit
extraction, country aliasing, plus per-row `quality_flags`, `is_valid`, and
`city_original`/`province_original` for audit. `transform.parse_freeform()` is a
hook to add ML-assisted parsing (`usaddress` / libpostal) later for the fuzzy tail
— rules first, ML only where they fall short.

## Known limitations

Both are measured on the 3,407-row sample and reproduce at scale:

- **City overwrite regresses ~6.5% of rows.** `CITY_FROM_PC` fires on 96% of rows,
  so `pc_city_map` overrides user input unconditionally — and OpenAddresses
  carries pre-amalgamation localities where Canada Post accepts the modern
  municipality. Correct input gets made worse: `TORONTO`→`NORTH YORK` (52×),
  `OTTAWA`→`GLOUCESTER` (14×), `MONTREAL`→`SAINT-LAURENT` (9×). The fix is to gate
  the overwrite on edit distance: accept the map when the typed city is close to
  it (a typo), keep user input when it is far (a valid alias).
- **Dedup silently drops rows.** `transform.py` ends with a `drop_duplicates` on
  the standardized address columns that does **not** include `id`, so two records
  at one address collapse and an `id` disappears without a flag — 91 of 3,407
  sample rows, 255,239 of the full corpus, because registered offices legitimately
  repeat. If silver is an address dimension this is correct and the id→address
  mapping belongs in a bridge table; if silver is per-record, it is data loss.
  Current behaviour is pinned by `tests/test_dedup.py`.

## Add a new pipeline

1. `pipelines/<name>/` with `extract.py`, `transform.py`, `load.py`, `pipeline.py`.
2. Subclass `BasePipeline` and implement `extract/transform/load`.
3. Register it in `pipelines/__init__.py` → `PIPELINES`.
