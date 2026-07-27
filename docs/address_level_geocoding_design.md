# Address-Level Geocoding — Design

**Status:** implemented and tested (100 tests passing, `pytest -q`). The `ADDR` tier,
`build_address_point_map.py`, and the shared `reference.normalize_street_for_match`
described below are real, not proposed. This document is kept as the design record.

## Goal

Today `geocode.py` resolves every row to a **postal-code centroid** (or FSA centroid on
fallback) — see [`docs/address_edge_cases.md`](address_edge_cases.md) and the README's
Geocoding section. Two houses sharing a postal code get the *same* lat/lon, and
`geo_radius_m` exists specifically to disclose how far that centroid can sit from any real
house on the block (median 56 m, but 1.6% of codes exceed 1 km).

OpenAddresses' source records (`data/ca/countrywide-addresses-country.geojson`) carry `number`
and `street` per line, not just `postcode`. The goal is a **third, more precise geocode
tier** that matches the pipeline's own cleaned civic number + street name against those raw
points directly, so an exact address gets its own coordinate instead of an averaged one —
falling back to the existing PC → FSA centroids when no exact match exists.

Tier order after this change, most precise first:

1. **`ADDR`** — civic number + street name + postal code → the real OpenAddresses point.
2. **`PC`** — full postal code → centroid (existing).
3. **`FSA`** — FSA prefix → centroid (existing).
4. **none** — `GEO_UNMATCHED` (existing).

## High-level architecture

```mermaid
flowchart TB
    subgraph SRC["Source"]
        OA["data/ca/countrywide-addresses-country.geojson<br/>(OpenAddresses, 17.3M lines)"]
    end

    subgraph BUILD["Reference-map build (one-time / periodic)"]
        BFM["build_fsa_map.py<br/>city, region"]
        BPM["build_point_map.py<br/>PC/FSA centroids"]
        BAPM["build_address_point_map.py  (NEW)<br/>number + street points"]
    end

    subgraph REF["silver schema — golden reference tables"]
        FCM[("fsa_city_map")]
        PCM[("pc_city_map")]
        PPM[("pc_point_map")]
        FPM[("fsa_point_map")]
        APM[("address_point_map  (NEW)")]
    end

    subgraph RUNTIME["Address pipeline (per run)"]
        BRZ[("bronze.raw_addresses")]
        EX["extract.py"]
        TR["transform.py<br/>clean_addresses()"]
        GEO["geocode.py<br/>geocode_addresses()"]
        LD["load.py"]
        SLV[("silver.clean_addresses")]
    end

    OA --> BFM --> FCM
    OA --> BFM --> PCM
    OA --> BPM --> PPM
    OA --> BPM --> FPM
    OA --> BAPM --> APM

    BRZ --> EX --> TR
    FCM --> TR
    PCM --> TR
    TR --> GEO
    APM --> GEO
    PPM --> GEO
    FPM --> GEO
    GEO --> LD --> SLV
```

## Low-level architecture (function level)

```mermaid
flowchart TB
    subgraph "build_address_point_map.py (NEW)"
        direction TB
        B_main["main()"] --> B_build["build(source, limit)"]
        B_build --> B_parse["per line:<br/>_NUM_RE / _STREET_RE / _POST_RE / _COORD_RE"]
        B_parse --> B_key["ref.address_match_key(postal_code, number, street)"]
        B_key --> B_acc["_accumulate(acc, key, lat, lon)<br/>(reused from build_point_map.py)"]
        B_acc --> B_rows["_rows(acc)  →  DataFrame<br/>[postal_code, civic_number, street_key, lat, lon, n_points, radius_m]"]
        B_rows --> B_csv["openaddresses_address_point.csv"]
        B_main --> B_load["load(db, df)<br/>write_table(..., 'address_point_map', if_exists='replace')"]
    end

    subgraph "reference.py (additions)"
        direction TB
        R_norm["normalize_street_for_match(street)<br/>— extracted from transform.parse_street's<br/>directional/suffix token pass, made standalone<br/>so build + runtime use ONE normalization"]
        R_key["address_match_key(postal_code, civic_number, street)<br/>→ 'PCKEY|CIVIC|NORMALIZED_STREET'"]
        R_load["load_address_point_map(db, table, schema)<br/>→ {key: (lat, lon, radius_m)}<br/>(mirrors _load_point_map, zip()-based)"]
        R_norm --> R_key
    end

    subgraph "transform.py (change)"
        direction TB
        T_parse["parse_street(value)"] --> T_out["adds civic_number to returned dict<br/>(currently only embeds it inside 'street')"]
    end

    subgraph "geocode.py (change)"
        direction TB
        G_fn["geocode_addresses(df, address_point_map, pc_point_map, fsa_point_map)"]
        G_fn --> G_t0{"ADDR: address_match_key(pc, civic_number, street)<br/>in address_point_map?"}
        G_t0 -->|hit| G_addr["source = 'ADDR'<br/>lat, lon, radius_m from map"]
        G_t0 -->|miss| G_t1{"PC: pc_key in pc_point_map?"}
        G_t1 -->|hit| G_pc["source = 'PC'  (existing)"]
        G_t1 -->|miss| G_t2{"FSA: fsa in fsa_point_map?"}
        G_t2 -->|hit| G_fsa["source = 'FSA'  (existing)"]
        G_t2 -->|miss| G_none["lat/lon = None<br/>GEO_UNMATCHED  (existing)"]
    end

    subgraph "pipeline.py (change)"
        direction TB
        P_ex["AddressPipeline.extract()"] --> P_load["ref.load_address_point_map(...)<br/>alongside existing pc/fsa point-map loads"]
        P_tr["AddressPipeline.transform()"] --> P_call["geocode_addresses(clean, self.address_point_map,<br/>self.pc_point_map, self.fsa_point_map)"]
    end

    R_key -.shared normalization.-> B_key
    R_key -.shared normalization.-> G_t0
    T_out -.civic_number feeds.-> G_t0
    R_load -.builds dict passed into.-> G_fn
```

## Process workflow — per-row geocode decision

```mermaid
flowchart LR
    START(["Cleaned row from transform.py<br/>(street, unit, postal_code, fsa already normalized)"]) --> HAVE{"civic_number and<br/>street parsed?"}

    HAVE -->|no| PCSTEP
    HAVE -->|yes| KEYCALC["key = address_match_key(postal_code, civic_number, street)"]

    KEYCALC --> ADDRLOOKUP{"key in address_point_map?"}
    ADDRLOOKUP -->|yes| ADDRHIT["geo_source = ADDR<br/>lat/lon = exact source point<br/>radius_m = 0 (single point) or small cluster spread"]
    ADDRLOOKUP -->|no| PCSTEP

    PCSTEP["pc = pc_key(postal_code)"] --> PCLOOKUP{"len(pc)==6 and<br/>pc in pc_point_map?"}
    PCLOOKUP -->|yes| PCHIT["geo_source = PC<br/>lat/lon = postal-code centroid  (existing)"]
    PCLOOKUP -->|no| FSASTEP

    FSASTEP["fsa = pc[:3]"] --> FSALOOKUP{"fsa in fsa_point_map?"}
    FSALOOKUP -->|yes| FSAHIT["geo_source = FSA<br/>lat/lon = FSA centroid<br/>flag GEO_FROM_FSA  (existing)"]
    FSALOOKUP -->|no| NONE["lat/lon = None<br/>geo_source = ''<br/>flag GEO_UNMATCHED  (existing)"]

    ADDRHIT --> DONE(["latitude, longitude, geo_source,<br/>geo_radius_m attached to row"])
    PCHIT --> DONE
    FSAHIT --> DONE
    NONE --> DONE
```

## Key design decision: normalization must be shared

The riskiest part of this design isn't the lookup — it's that **the join only works if
`build_address_point_map.py` and `transform.py` normalize street text identically**.
OpenAddresses spells streets differently than bronze input does (`"Main Street"` vs
cleaned `"MAIN ST"`), and today's suffix/directional standardization lives inline inside
`transform.parse_street()` (`transform.py:100-107`). This design pulls that token mapping
out into `reference.normalize_street_for_match()` so both the offline build step and the
runtime geocode step call the *same* function — otherwise every address silently falls
through to the `PC` tier and `ADDR` never fires.

## New reference table

| column | type | meaning |
|---|---|---|
| `id` | text | `sha1(address_match_key)[:16]`, mirrors `pc_hash` pattern |
| `postal_code` | text | full 6-char PC, canonical form |
| `civic_number` | text | street number, as matched |
| `street_key` | text | normalized street name used for the join |
| `latitude` / `longitude` | float | the real OpenAddresses point (or average if duplicates share the key) |
| `n_points` | int | how many source lines fed this key (usually 1) |
| `radius_m` | int | spread across contributing points — 0 for a true single-point match |
| `updated_at` | text | build timestamp |

Config addition mirrors the existing pattern in `config/settings.py:44-47`:
`address_point_map_table` / env var `ADDRESS_POINT_MAP_TABLE`, default `"address_point_map"`.

## Open questions before implementation

- **Unit-level duplicates**: an apartment building has one civic number/street but many
  units at the same lat/lon — expected and fine, `n_points` will just be > 1 with `radius_m`
  ≈ 0.
- **Street-name drift**: OpenAddresses `"9TH AVE"` vs bronze `"NINTH AVENUE"` won't match on
  a literal token swap; decide whether `normalize_street_for_match()` needs a number-word
  table or whether these simply fall through to `PC` (acceptable given `PC` is already
  high-precision for urban codes).
- **Build cost**: this is a third full pass over the 17.3M-line dump (~2 min per existing
  script per the README) — worth checking whether it can be folded into
  `build_point_map.py`'s existing scan instead of a separate script, since both read
  the same lines.
