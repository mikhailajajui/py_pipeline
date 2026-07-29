# Building-Level Geocoding — `ontario_address_cleaning.ipynb`

**Status:** implemented and executed end to end (29 cells, 0 errors, 229 s full run).
Every number in this document is measured on this machine, not estimated.

This documents the geocoding stack added to the **notebook**. It is separate from
the `ADDR` tier in `pipelines/address/geocode.py` — see
[§10 How this differs from the pipeline's `ADDR` tier](#10-how-this-differs-from-the-pipelines-addr-tier)
before assuming they are the same thing.

---

## 1. The problem

`geocode_row()` resolved every address to a **postal-code centroid**. That is the
wrong unit of answer for an address, and the failure is not subtle:

- **`G3A 1W8`** is 663 source records — 660 clustered in
  Saint-Augustin-de-Desmaures plus **one** stray at `51.227, -58.651`, about
  1,100 km away on Quebec's Lower North Shore. The published `geo_radius_m` was
  **552,865 m**. Without that single record it is **6,351 m** — an 87× inflation,
  while the centroid itself moved only 1,661 m. `geo_radius_m` is a
  bounding-box diagonal, so one bad point destroys it, while the coordinate is a
  mean and barely notices.
- **`geo_source = 'PC'` did not mean precise.** 47 of 255 PC-tier rows exceeded
  1 km; 32 exceeded 10 km (`K0A 1B0` → 15.8 km, `T0A 0M0` → 62.5 km).
- **`is_valid` ignored geocoding entirely** — it is computed in Step 4, before
  Step 5 runs. 32 of 38 rows with a >10 km radius were `is_valid = True`.
- **`M5V 2T6`**, the notebook's own showcase code, does not exist in the
  countrywide dump at all (verified: zero occurrences across all 17.4M lines).
  It is a large-volume-receiver code — a tower with its own postal code and no
  civic address behind it.

Two houses on the same postal code got byte-identical coordinates. That defeats
any `GROUP BY` on location and makes a Power BI map a cluster of stacked pins.

---

## 2. Data sources, measured

The two OpenAddresses products in `data/ca/` are **complements, not competitors**,
and the whole design follows from the way their coverage is inverted.

| | `ca/countrywide-addresses-country.geojson` | `data/ca/<prov>/*addresses*.geojson` |
|---|---|---|
| records | 17,362,476 | **21,277,241** |
| geometry present | 93.6% | **99.9%** |
| street | ~93% | 91.6% |
| civic number | ~93% | 90.4% |
| **postal code** | **99.6%** | **10.3%** |
| city | high | 35.9% |
| unit | — | 6.5% |
| size | 5.06 GB, 1 file | 11.0 GB, 213 files, 12 provinces |

The countrywide file knows *which postal code*. The provincial extracts know
*where the building is*. Neither can be keyed on its own:

- the provincial extracts cannot be looked up by postal code — the field is 10%
  populated, and `city` is 36%, so neither is a usable key;
- the countrywide file cannot give a building — it collapses every address
  sharing a code onto one centroid.

**So the postal code supplies city, province and a spatial anchor; the provincial
extracts supply the roof.** That is the entire architecture.

### Provincial extract inventory

| province | files | lines | | province | files | lines |
|---|---:|---:|---|---|---:|---:|
| `on` | 85 | 6,991,532 | | `nb` | 4 | 820,564 |
| `qc` | 11 | 6,727,248 | | `mb` | 4 | 704,580 |
| `bc` | 79 | 3,280,930 | | `sk` | 3 | 174,108 |
| `ns` | 4 | 1,341,912 | | `pe` | 1 | 82,598 |
| `ab` | 17 | 1,057,946 | | `nl` | 2 | 54,725 |
| | | | | `yt` | 2 | 33,902 |
| | | | | `nt` | 1 | 7,196 |

Nunavut (`nu`) has no extract. It is reserved in `PROV_ID` so the index does not
need rebuilding if one appears.

---

## 3. Architecture

```mermaid
flowchart TB
    subgraph SRC["Sources (git-ignored, downloaded separately)"]
        CW["ca/countrywide-addresses-country.geojson<br/>17.4M records · 99.6% postcode"]
        PROV["data/ca/&lt;prov&gt;/*addresses*.geojson<br/>21.3M records · 99.9% geometry"]
    end

    subgraph BUILD["Build (cached; skipped when the outputs exist)"]
        S2A["Step 2a — build_reference_maps()<br/>~5 min"]
        S5B["Step 5b — build_rooftop_index()<br/>181 s"]
    end

    subgraph REF["data/reference/"]
        PCC[("openaddresses_pc_city.csv")]
        FSAC[("openaddresses_fsa_city.csv")]
        PCP[("openaddresses_pc_point.csv")]
        FSAP[("openaddresses_fsa_point.csv")]
        RT[("rooftop/*.npy + streets.txt<br/>16.28M points · 297 MB")]
    end

    subgraph RESOLVE["Per row"]
        S4["Step 4 — clean<br/>postal code → city, province"]
        S5["Step 5 — postal / FSA centroid<br/>= the spatial anchor"]
        S5D["Step 5d — cascade<br/>rooftop, anchored"]
    end

    CW --> S2A --> PCC & FSAC & PCP & FSAP
    PROV --> S5B --> RT
    PCC & FSAC --> S4 --> S5
    PCP & FSAP --> S5
    S5 -- "anchor (lat, lon, radius)" --> S5D
    RT --> S5D
    S5D --> OUT["canada_clean_output.csv"]
```

---

## 4. The index (Step 5b)

One streaming pass, regexes rather than `json.loads` — 11 GB, and only three
properties are needed. Street normalization is memoized on the raw string:
21.3M points share only ~240K distinct spellings, so the cache turns a per-row
Python cost into a per-street one.

```
21,277,241 lines read
19,770,787 points extracted        (131 s)  — the rest lack street, number or geometry
 3,492,626 exact duplicates dropped ( 49 s)  — city and county extracts overlap
16,278,161 points retained
   240,669 distinct street keys
   277,083 (province, street) groups          mean fanout 58.7, max 45,689
       297 MB arrays + 3 MB street dictionary
       181 s total
```

### Layout — compressed sparse row

CSR is the standard way to store a static graph: sorted key arrays plus offset
arrays into the next level. A lookup is two binary searches.

```
csr_key   uint64[277,083]     prov<<32 | street_id, sorted   ── search #1 ──> group
csr_off   int64[277,084]      [start, end) into the point arrays
─── inside a group, points are sorted by civic number ───
num       uint32[16,278,161]                                 ── search #2 ──> point
suf       uint8                "76A" → ord('A'); 0 when absent
lat       int32                degrees × 1e7  (~1 cm)
lon       int32
```

`int32 × 1e7` is safe for Canada: the extremes (`84e7`, `-142e7`) sit well inside
int32. Arrays are memory-mapped, so the resident set grows only with what is
actually touched — 37 MB in practice against 248 MB fully resident.

### Rebuilding

```python
REBUILD_ROOFTOP = True     # Step 5b; otherwise it skips when the arrays exist
```

Also rebuilds automatically if any of the ten output files is missing. Without
the source extracts, set `USE_ROOFTOP = False` in Step 5d and the notebook
degrades to the postal-code tiers — exactly what it did before.

---

## 5. The street key

Source and cleaner disagree about how a street is written in three ways, each of
which silently destroys a match. The key normalizes all three **on both sides**.

| source | cleaner | key |
|---|---|---|
| `rue Champlain` | `CHAMPLAIN RUE` | `CHAMPLAIN\|RUE` |
| `chemin du Haut-Fossambault` | `HAUT FOSSAMBAULT CH` | `HAUT FOSSAMBAULT\|CH` |
| `rue Notre-Dame Ouest` | `NOTRE DAME W RUE` | `NOTRE DAME W\|RUE` |
| `ST CLAIR AVENUE WEST` | `St. Clair Ave W` | `ST CLAIR W\|AVE` |

1. **Type position.** Quebec writes the type in front, the cleaner writes it at
   the back. The key extracts it from either end and stores it separately.
2. **French articles.** `du`, `de`, `de la`, `l'` are in the source and routinely
   dropped by typists.
3. **French directionals.** `Ouest`/`Est`/`Nord`/`Sud` never reach `DIRECTIONALS`,
   which only knows the English set.

> **This is load-bearing, not polish.** Left unhandled, the entire **6.7M-point
> Quebec extract matches nothing**, and it fails looking like a coverage gap
> rather than a bug. Verified 12/12 on paired dialect spellings.

`ST` is deliberately excluded from the leading-type strip — it leads as *Saint*
(`ST CLAIR AVE`), never as *Street*. `WAY` and `TRAIL` are excluded for the same
reason.

---

## 6. The resolution cascade (Step 5d)

Each tier runs only when the one above found nothing.

| `geo_source` | what matched | `geo_precision_m` |
|---|---|---|
| `ROOFTOP` | province + street + civic number, nearest the anchor | 0 |
| `ROOFTOP_UNIQUE` | as above, no anchor available but only one match province-wide | 0 |
| `ROOFTOP_ALT_TYPE` | after recovering a wrong street type (`MAPLE ST` → `MAPLE AVE`) | 0 |
| `ROOFTOP_FUZZY` | after recovering a misspelled street name | 0 |
| `NEAREST_CIVIC` | same street, closest civic number that exists | gap × local spacing |
| `STREET` | same street, nearest point to the anchor | half the street's extent |
| `PC` | postal-code centroid (Step 5) | `geo_radius_m` |
| `FSA` | FSA centroid (Step 5) | `geo_radius_m` |
| `""` | nothing recoverable | — |

### The anchor is the disambiguation mechanism

`100 MAIN ST` exists in dozens of towns per province. The postal-code centroid
from Step 5 says which one this row means, so the match never has to trust a city
string a human typed. Without an anchor, only an **unambiguous** province-wide
match is accepted (`ROOFTOP_UNIQUE`); a neighbouring civic number is never
guessed.

The search radius adapts to how loose the anchor is —
`max(25 km, geo_radius_m × 1.5)` — so a row anchored on a 100 km FSA centroid
searches wider instead of rejecting every candidate.

### Approximate tiers must beat what they replace

`RUE SAINTE-CATHERINE 3405` resolves to a `STREET` point **15.5 km** wide, while
its postal code `H3B 4W8` is a **0 m** centroid. Preferring street-level
unconditionally was a real bug caught by reading the output. `NEAREST_CIVIC` and
`STREET` now only win when `geo_precision_m` is genuinely tighter than the
`geo_radius_m` they would replace. The four `ROOFTOP*` tiers always win — they
are the building.

### What is *not* taken from the rooftop match

| field | source | why |
|---|---|---|
| `city` | postal code | the extracts populate `city` on 36% of rows. A stable city string is the whole point for a `GROUP BY` — taking it from the postal code is what makes it stable |
| `region` | postal code FSA | same, and a typed province that disagrees is corrected |
| `unit` | **the bronze row** | 6.5% populated in the extracts. The customer's own `52-123 MAPLE AVE` is authoritative; the reference data genuinely does not know this |

---

## 7. Output schema

Columns added or changed by this work, in `canada_clean_output.csv`:

| column | type | meaning |
|---|---|---|
| `latitude`, `longitude` | float | best available point |
| `geo_source` | str | the tier from the table above |
| `geo_precision_m` | float | estimated error of *this* answer. 0 for rooftop tiers |
| `geo_civic_gap` | float | `\|requested − matched\|` civic number; 0 on exact, `NaN` on centroid tiers |
| `geo_radius_m` | float | **unchanged**, retained for compatibility — the Step 5 centroid radius |
| `quality_flags` | str | gains `GEO_ROOFTOP`, `GEO_NEAREST_CIVIC`, … |

Filter for address-grade points with `geo_source LIKE 'ROOFTOP%'`, or more
loosely `geo_precision_m <= 100`.

> `is_valid` still does **not** consider geocoding — it is computed in Step 4,
> before any coordinate exists. Unchanged by this work, and worth knowing.

### Configuration (Step 5c / 5d)

```python
ROOFTOP_MMAP     = True      # 37 MB mmap'd vs 248 MB resident; 79% of the speed
USE_ROOFTOP      = True      # False → postal-code tiers only
ANCHOR_RADIUS_M  = 25_000.0  # floor for the search box around the anchor
MAX_CIVIC_GAP    = 500       # beyond this a "neighbouring" number is not a neighbour
ALLOW_ALT_TYPE   = True      # recover a wrong street type
ALLOW_FUZZY      = True      # recover a misspelled street name
```

`ALT_TYPE` and `FUZZY` build their auxiliary maps **lazily**, so a run that never
needs them never pays for them. `FUZZY` buckets street cores by their first three
characters and runs `difflib` inside the bucket only — unbounded fuzzy matching
over 240K street names would cost more than the rest of the pipeline combined.

---

## 8. Evaluation (Step 7)

Six lookup paths are built over the **same** extracted points, measured, and
checked against a ground truth that uses no index at all.

### Method

- **Query set:** 2,000 lookups drawn from the real cleaned rows (repeated to make
  the timings stable), not invented addresses.
- **Ground truth:** `naive-scan` streams Ontario's raw geojson and answers every
  query in one pass. This is the definition of correct.
- Per-row paths are timed individually (p50/p95). Batch paths answer everything
  in one shot, so their per-lookup figure is derived, not a latency anyone
  experiences.
- Queries are pre-converted to plain dicts: a pandas `.iloc[i]` Series costs
  ~100 µs by itself and would swamp every per-row path being measured.

### Results

```
path                build  peak RAM    lookups/s        p50        p95  mode
naive-scan             --        --          2.8   351,759u         --  scan
pydict            149.06s     5944M      141,936       1.7u       6.7u  row
duckdb-join         0.76s        1M       43,060      23.2u         --  batch
csrfast-ram         0.79s      248M       38,535      28.4u      41.8u  row
csrfast-mmap        0.66s       37M       30,417      36.7u      54.9u  row
csr-mmap            0.74s       37M       18,662      46.1u     128.6u  row
pandas-merge        0.54s      814M          545   1,834.0u         --  batch
```

`naive-scan` read 6,991,532 lines in 33.1 s to answer 94 distinct queries —
**352 ms per query amortized**, against 37 µs indexed. That is the ~10,000×
the index buys.

### Accuracy

**`csrfast` reproduces the no-index answer on 67 of 67 resolved queries.**

### What the numbers actually say

- **`csrfast-mmap` is what the notebook runs** — 15% of the RAM for 79% of the
  speed of the fully-resident variant. Flip `ROOFTOP_MMAP` to change it.
- **Number-first beats distance-first by 1.6×** (`csrfast-mmap` 30,417/s vs
  `csr-mmap` 18,662/s). Points inside a group are already sorted by civic number,
  so the number can be binary-searched down to a handful of rows *before* any
  distance is computed. The obvious implementation measures distance across the
  whole group first — ~45K wasted float ops on a street like ON `MAIN ST`. Both
  variants are in the benchmark so the difference is visible rather than asserted.
- **`pydict` is 4.7× faster per lookup and disqualified anyway** — 5.9 GB peak
  and 149 s to build. It is the only path that reaches single-digit microseconds,
  because it is the only one that avoids per-call numpy overhead.
- **`duckdb-join` wins on bulk** at 1 MB peak, and is the right choice for a
  full silver-layer reload. But it implements **tier 1 only** — `NEAREST_CIVIC`,
  `ALT_TYPE` and `FUZZY` are row-at-a-time logic, so a batch path that "wins" is
  winning a smaller race.
- **`pandas-merge` is the trap.** It looks like the idiomatic answer and is
  **79× slower** than DuckDB on the identical join, because it materializes
  against the full 16.3M-row frame.
- **p95 matters more than p50 here.** Memory-mapped arrays pay page faults on
  first touch: `csr-mmap` has a 2.8× p50→p95 spread, `csrfast-mmap` only 1.5×,
  because it touches far fewer pages.

> **A correction worth recording.** The design estimate for this index was
> "sub-microsecond, several million lookups/sec". That is achievable in C; in
> Python the numpy per-call overhead puts the floor around **28 µs**. Only
> `pydict`, which uses no numpy at all, reaches 1.7 µs. The measurement is the
> answer, not the estimate.

---

## 9. Measured effect on the sample

435 rows, `data/bronze/org_messy_sample.csv`:

| `geo_source` | rows | share |
|---|---:|---:|
| `ROOFTOP` | 139 | 32.0% |
| `PC` | 117 | 26.9% |
| `NEAREST_CIVIC` | 14 | 3.2% |
| `ROOFTOP_UNIQUE` | 12 | 2.8% |
| `FSA` | 9 | 2.1% |
| `ROOFTOP_ALT_TYPE` | 7 | 1.6% |
| `STREET` | 3 | 0.7% |
| `ROOFTOP_FUZZY` | 2 | 0.5% |
| *(unmatched)* | 132 | 30.3% |

- **Building-level or better: 177 / 435 (40.7%)** — previously 0%.
- Geocoded at all: 303 / 435 (69.7%).
- 9 rows recovered by the typo tiers (`ALT_TYPE` + `FUZZY`) that exact matching
  lost.

> An earlier run reported 46.9% building-level. The lower figure is the
> **more accurate** one: fixing the tier-ordering bug moved 27 rows back to `PC`
> because the postal centroid was genuinely tighter than the street-level guess
> that had been overriding it.

---

## 10. How this differs from the pipeline's `ADDR` tier

`pipelines/address/geocode.py` already has an `ADDR` tier via
`build_address_point_map.py` (see
[`docs/address_level_geocoding_design.md`](docs/address_level_geocoding_design.md)).
It is **not** the same mechanism:

| | pipeline `ADDR` | notebook `ROOFTOP` |
|---|---|---|
| source | `ca/countrywide` (17.4M) | `data/ca/<prov>/` (21.3M) |
| key | postal code + civic number + street | province + street + civic number |
| postal code | **required in the source record** | used only as a spatial anchor |
| disambiguation | the postal code itself | nearest to the postal centroid |
| street matching | exact after `normalize_street_for_match` | + order-insensitive type, French articles/directionals, wrong-type and fuzzy recovery |

The consequence: `ADDR` cannot use the provincial extracts at all, because their
`postcode` field is 10.3% populated. Decoupling the key from the postal code is
what unlocks 21.3M points at 99.9% geometry. Porting this tier into
`pipelines/address/` would be the natural follow-up — it is not done.

---

## 11. Known limitations

1. **`is_valid` still ignores geocoding.** Computed in Step 4, before any
   coordinate exists. A row with a 552 km centroid can still be `is_valid=True`.
2. **30.3% unmatched** are rows with no recoverable postal code *or* street.
   The rooftop tier cannot help them; nothing here changed that.
3. **The 435-row sample is largely synthetic.** The tier mix on real data will
   differ. The `67/67` agreement against ground truth is the figure to trust,
   since it is measured against a definition rather than against the sample's
   composition.
4. **No Nunavut extract**, and provincial coverage is uneven — 85 files for
   Ontario, 1 for PEI. Rural coverage is materially worse than urban.
5. **LVR and PO-box postal codes are unreachable by any address dataset.**
   `M5V 2T6` has no civic address behind it. Fixing that class needs
   Statistics Canada's PCCF or Canada Post's PCAD, both licensed.
6. **Fuzzy matching is bucketed by the first three characters** of the street
   core, so a typo in the first three letters is not recovered.
7. **`geo_radius_m` is still the old bounding-box statistic** on the `PC`/`FSA`
   tiers, with the outlier sensitivity described in §1. `geo_precision_m` is the
   column to trust on the rooftop tiers.

---

## 12. Operational notes

```bash
# Sources (git-ignored, ~16 GB total, downloaded separately from OpenAddresses)
data/ca/countrywide-addresses-country.geojson    5.06 GB
data/ca/<prov>/*addresses*.geojson              11.0  GB, 213 files

# Generated, git-ignored, rebuildable
data/reference/openaddresses_*.csv               Step 2a, ~5 min
data/reference/rooftop/                          Step 5b, 181 s, 297 MB
data/reference/rooftop/points.parquet            Step 7 benchmark only, 284 MB
```

`.gitignore` covers `data/reference/rooftop/`. Dependencies: `numpy` (core) and
`duckdb` (dev — only the `duckdb-join` benchmark path needs it; the notebook's
own tier does not).

Full notebook run: **229 s** with both caches warm.
