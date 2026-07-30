# silver_layer — Data Dictionary

| | |
|---|---|
| **Document** | `silver_layer` — Dataset & Field Reference |
| **Version** | 1.0 |
| **Last updated** | 2026-07-29 |
| **Status** | Active |
| **Applies to** | the 15 file-based datasets under `silver_layer/` (bronze inputs, the cleaned output, and the silver build products) |
| **Audience** | analysts and engineers querying or joining any of these files |
| **Companion docs** | [`../README.md`](../README.md) (how to run it) · [`../README_GEO.md`](../README_GEO.md) (geocoding internals) · [`address_level_geocoding_design.md`](address_level_geocoding_design.md) · [`address_edge_cases.md`](address_edge_cases.md) · [`../../docs/DATA_MANUAL.md`](../../docs/DATA_MANUAL.md) (the *parent* project's SQL Server tables — a different data model) |

Every row count, column list, null count and range in this document was read off
the files themselves on the date above, not transcribed from code. Regenerate the
data and the counts move; the column contracts do not.

---

## 1. Purpose & scope

This is the field-level reference for the file-based datasets in `silver_layer`:
what each dataset's grain is, what every column means, where it came from, when
it is null, and what it must not be used for.

**In scope:** the 15 CSV datasets listed in §3, their columns, enumerations, join
keys, and per-dataset caveats.

**Out of scope:** the SQL Server tables written by `main.py address`
(`silver.SL_clean_addresses` and the `*_map` reference tables) — those are
documented in [`../README.md`](../README.md); the parent project's
`dbo.address` / `dbo.user_address` model, documented in
[`../../docs/DATA_MANUAL.md`](../../docs/DATA_MANUAL.md); and the OpenAddresses
source dumps, which are third-party inputs.

### Read this first

Three properties of this data cause more misreadings than anything else:

1. **The transactions and branches are synthetic.** `data/bronze/transactions.csv`,
   `customer_branch.csv`, `customer_branch_labels.csv` and `branches.csv` are
   generated. The *addresses* are real; the *bank* is not. See §9.1.
2. **30.3% of customers have no coordinate.** 132 of 435. They are kept in every
   output with null distances and an explicit flag — never dropped, never zeroed.
   Any map or distance statistic covers the other 303. See §9.2.
3. **All distances are straight-line great-circle metres**, never road distance.
   See §9.4.

---

## 2. Lineage

```mermaid
flowchart TD
    OA[("OpenAddresses<br/>countrywide + provincial<br/>16.3M–21.3M points")]
    MESSY[/"data/bronze/<br/>org_messy_sample.csv<br/>435 real typed addresses"/]

    OA --> REF[("data/reference/<br/>pc_city · fsa_city<br/>pc_point · fsa_point<br/>rooftop index")]
    REF --> CLEAN
    MESSY --> CLEAN

    CLEAN["ontario_address_cleaning.ipynb<br/>clean + geocode"]
    CLEAN --> OUT[/"canada_clean_output.csv<br/>435 × 26"/]

    OA --> GENB["gen_branches.py"]
    GENB --> BR[/"data/bronze/branches.csv<br/>40 × 12"/]

    OUT --> GENT["gen_transactions.py"]
    BR --> GENT
    GENT --> TXN[/"data/bronze/<br/>transactions.csv 5,342<br/>customer_branch.csv 435<br/>customer_branch_labels.csv 435"/]

    OUT --> NB1["branch_distance.ipynb"]
    BR --> NB1
    NB1 --> S1[/"user_nearest_branch.csv<br/>branch_distances.csv<br/>branch_distance_matrix.csv"/]

    OUT --> NB2["customer_transactions.ipynb"]
    BR --> NB2
    TXN --> NB2
    NB2 --> S2[/"customer_transaction_profile.csv<br/>customer_branch_usage.csv<br/>transaction_distances.csv<br/>transaction_density.csv<br/>transaction_density_grid.csv<br/>customer_branch_flows.csv"/]
```

`gen_transactions.py` reads `canada_clean_output.csv` because distance decay needs
to know where customers are. That makes a bronze file depend on a processed one —
unusual, but it is a **fixture generator**, not a pipeline stage, and the same
pattern already exists in `gen_messy_sample.py` (which reads a 5 GB geojson to
write bronze).

---

## 3. Dataset catalog

| Layer | Dataset | Rows | Cols | Grain (1 row =) | Produced by | Real? |
|---|---|---:|---:|---|---|---|
| Bronze | `data/bronze/org_messy_sample.csv` | 435 | 6 | one customer's raw typed address | hand-collected + `gen_messy_sample.py` | ✅ real |
| Bronze | `data/bronze/branches.csv` | 40 | 12 | one branch | `gen_branches.py` | ⚠️ real coordinates, invented network |
| Bronze | `data/bronze/transactions.csv` | 5,342 | 6 | one transaction | `gen_transactions.py` | ❌ synthetic |
| Bronze | `data/bronze/customer_branch.csv` | 435 | 4 | one customer | `gen_transactions.py` | ❌ synthetic |
| Bronze | `data/bronze/customer_branch_labels.csv` | 435 | 3 | one customer | `gen_transactions.py` | ❌ synthetic (ground truth) |
| Reference | `data/reference/*.csv`, `rooftop/` | up to 16.3M | — | see §5 | `build_*.py`, notebook Step 5b | ✅ real (OpenAddresses) |
| Processed | `canada_clean_output.csv` | 435 | 26 | one customer address, cleaned + geocoded | `ontario_address_cleaning.ipynb` | ✅ real |
| Silver | `data/silver/user_nearest_branch.csv` | 435 | 20 | one customer address | `branch_distance.ipynb` | ⚠️ mixed |
| Silver | `data/silver/branch_distances.csv` | 1,560 | 7 | one ordered branch pair | `branch_distance.ipynb` | ⚠️ mixed |
| Silver | `data/silver/branch_distance_matrix.csv` | 40 | 41 | one branch (wide) | `branch_distance.ipynb` | ⚠️ mixed |
| Silver | `data/silver/customer_transaction_profile.csv` | 435 | 30 | **one customer** | `customer_transactions.ipynb` | ❌ synthetic |
| Silver | `data/silver/customer_branch_usage.csv` | 1,048 | 15 | one customer × location used | `customer_transactions.ipynb` | ❌ synthetic |
| Silver | `data/silver/transaction_distances.csv` | 5,342 | 13 | one transaction | `customer_transactions.ipynb` | ❌ synthetic |
| Silver | `data/silver/transaction_density.csv` | 519 | 7 | grain × side × key | `customer_transactions.ipynb` | ❌ synthetic |
| Silver | `data/silver/transaction_density_grid.csv` | 165 | 8 | side × 25 km cell | `customer_transactions.ipynb` | ❌ synthetic |
| Silver | `data/silver/customer_branch_flows.csv` | 561 | 15 | customer FSA × branch | `customer_transactions.ipynb` | ❌ synthetic |

**Which to query.** For "who uses which branch", start at
`customer_branch_usage.csv`. For per-customer summaries,
`customer_transaction_profile.csv`. For geometry with no behaviour,
`user_nearest_branch.csv`. `data/silver/*` is git-ignored — these are build
products, reproducible from the generators and notebooks.

---

## 4. Bronze layer

### 4.1 `data/bronze/org_messy_sample.csv` — raw typed addresses

**435 rows × 6 columns.** Real registered-office addresses from Corporations
Canada (ISED), typed by incorporators into a web form. Free text: the column name
does not guarantee the content.

| Column | Type | Null | Description |
|---|---|---:|---|
| `user_id` | str | 0 | Customer key, `U0001`–`U0435`. The one trustworthy field. |
| `addr1` | str | 21 | Address line 1 — person/company name, unit, and/or street. |
| `addr2` | str | 192 | Address line 2 — street, unit, city, or city + province. |
| `addr3` | str | 40 | Address line 3 — city and variants, overflow, or junk. |
| `region` | str | 38 | Province in any spelling. 178 distinct values for 13 provinces. |
| `countryType` | str | 8 | Country in any spelling. 33 distinct values. |

Defect classes present by design: casing chaos, abbreviation variance, doubled
whitespace, misspellings, combined unit-street tokens (`52-123 Maple Ave`), field
misplacement, placeholder junk (`N/A`, `see above`, `test`), region↔country
mismatch. Ground truth in `org_messy_sample_labels.csv` and
`org_messy_hand_labels.csv`. See [`address_edge_cases.md`](address_edge_cases.md).

### 4.2 `data/bronze/branches.csv` — branch dimension

**40 rows × 12 columns.** The network is fictional; every coordinate is a real
building sampled from the rooftop index. Population-weighted across 10 provinces,
minimum 20 km separation, `--seed 42` reproduces it byte for byte.

| Column | Type | Null | Description |
|---|---|---:|---|
| `branch_id` | str | 0 | PK. `BR001`–`BR040`, assigned after sorting by region → city → street. |
| `branch_name` | str | 0 | Display label, `"City — Street"`, e.g. `Toronto — Heyworth Cres`. Title-cased with apostrophe handling (`St. John's`, not `St. John'S`). Suffixed `#2` when two branches share a city. |
| `civic_number` | int | 0 | Street number from the source point. Range 11–50,858. |
| `unit_suffix` | str | 39 | Alpha suffix on the civic number (`123B` → `B`). Populated on 1 of 40. |
| `street_name` | str | 0 | Human-readable street, **reconstructed** from `street_key` — Quebec rendered type-first (`RUE VERDIS`), elsewhere type-last (`HEYWORTH CRES`). Not the source spelling. |
| `street_key` | str | 0 | The raw normalized index key, `CORE\|TYPE`. Kept so nothing is lost to the reconstruction. May contain an undecoded JSON escape (`\U00C9CORES`) — see §9.5. |
| `city` | str | 0 | City of the nearest postal code, from `pc_city_map`. Upper case. |
| `region` | str | 0 | Province code. 10 values: `AB BC MB NB NL NS ON PE QC SK`. |
| `postal_code` | str | 0 | **Inferred**, not sourced: the nearest centroid in `pc_point_map`, formatted `A1A 1A1`. Trust it only alongside `pc_snap_m`. |
| `latitude` | float | 0 | WGS84. Range 42.03–55.21. |
| `longitude` | float | 0 | WGS84. Range −123.79 to −52.74. |
| `pc_snap_m` | float | 0 | Distance from the branch to the postal centroid that supplied `postal_code`/`city`. Median 63 m, **max 8,352 m**. A large value means the code is a rural delivery marker, not this address. |

### 4.3 `data/bronze/transactions.csv` — transaction fact table

**5,342 rows × 6 columns. Synthetic.** Distance-decay branch choice
(`exp(-(d − d_min)/15 km)` plus a wide regional term), lognormal counts, business
hours for branch channels. Window fixed to 12 months ending 2026-07-01 so reruns
are byte-identical.

| Column | Type | Null | Description |
|---|---|---:|---|
| `transaction_id` | str | 0 | PK. `T000001`–`T005342`, assigned in timestamp order. |
| `customer_id` | str | 0 | FK → `org_messy_sample.user_id`. All 435 customers appear. |
| `branch_id` | str | 0 | FK → `branches.branch_id`. Where the transaction happened. All 40 appear. |
| `txn_ts` | str | 0 | ISO minute precision, `2025-07-01T06:20`. Range 2025-07-01 to 2026-06-30. |
| `amount` | float | 0 | CAD. Lognormal per channel. Range 5.07–26,399. Total $2,315,107. |
| `channel` | str | 0 | `ATM` (2,898) · `IN_BRANCH` (2,050) · `ADVISOR` (394). All three are branch-located, so every transaction has a place. |

### 4.4 `data/bronze/customer_branch.csv` — customer dimension

**435 rows × 4 columns. Synthetic.**

| Column | Type | Null | Description |
|---|---|---:|---|
| `customer_id` | str | 0 | PK. |
| `registered_branch_id` | str | 0 | FK → `branches`. **Defined as the nearest branch to the customer's cleaned address.** See §9.3 for what that forecloses. |
| `registered_at` | str | 0 | `YYYY-MM-DD`, always 30 days–8 years *before* the customer's first transaction, so the dimension never contradicts the fact table. |
| `registration_source` | str | 0 | `NEAREST_ADDRESS` (303) — geocoded, genuinely nearest. `ASSIGNED_NO_ADDRESS` (132) — no coordinate existed, so a branch was assigned at random. |

### 4.5 `data/bronze/customer_branch_labels.csv` — ground truth

**435 rows × 3 columns. Synthetic.** Records which customers had a planted second
anchor, so a notebook can score its recovery instead of asserting it. Same
sidecar convention as `org_messy_sample_labels.csv`. Absent when the transactions
are real — consumers must treat it as optional.

| Column | Type | Null | Description |
|---|---|---:|---|
| `customer_id` | str | 0 | PK / FK. |
| `cohort` | str | 0 | `HOME_ONLY` (363) · `COMMUTER` (72) — given a second anchor 25–150 km from home. |
| `commute_branch_id` | str | 363 | The planted second anchor. Empty for `HOME_ONLY`. |

---

## 5. Reference layer — `data/reference/`

Generated from OpenAddresses, **git-ignored** (35 MB–1.1 GB). Rebuild before
anything else; §10 gives the order. Row counts as documented in
[`../README.md`](../README.md) and `rooftop/meta.json`.

| Dataset | Rows | Key | Purpose |
|---|---:|---|---|
| `openaddresses_pc_city.csv` | 856,834 | `postal_code` (unspaced) | full postal code → city. Primary city source. |
| `openaddresses_fsa_city.csv` | 1,672 | `fsa` | FSA → dominant city + province. Urban fallback. |
| `openaddresses_pc_point.csv` | 842,983 | `postal_code` | postal code → centroid + `radius_m`. |
| `openaddresses_fsa_point.csv` | 1,669 | `fsa` | FSA → centroid + `radius_m`. Last-resort geocode. |
| `rooftop/*.npy`, `streets.txt` | 16,278,161 points, 240,669 street keys, 277,083 CSR groups | `(province, street, civic number)` | Building-level index. Memory-mapped CSR arrays: `prov` `street_id` `num` `suf` `lat` `lon` `csr_key` `csr_off`. `lat`/`lon` are int32 scaled by 1e7. |

`radius_m` is a bounding-box diagonal, so one stray source point inflates it
badly — `G3A 1W8` reads 552,865 m because of a single record 1,100 km from the
other 660. Use it as a warning flag, not a precision estimate.
[`../README_GEO.md`](../README_GEO.md) §1 has the full analysis.

---

## 6. Processed — `canada_clean_output.csv`

**435 rows × 26 columns.** One row per customer address, cleaned and geocoded.
The input to both notebooks. Column order as written.

| Column | Type | Null | Description |
|---|---|---:|---|
| `customer_id` | str | 0 | PK, carried from bronze `user_id`. Unique. |
| `address_id` | str | 0 | SHA-256 prefix of the normalized address. **403 distinct for 435 rows** — deliberately *not* unique: identical addresses collapse to one id. Never use as a PK. |
| `addr1_original` | str | 32 | Bronze `addr1`, whitespace-normalized and upper-cased. |
| `street` | str | 25 | Cleaned street line, civic number + street name. |
| `civic_number` | str | 115 | Extracted number. String, not int — preserves `123A`, `123-125`. |
| `street_name` | str | 33 | Street without the civic number. |
| `addr2_original` | str | 198 | Bronze `addr2`, normalized. |
| `unit` | str | 208 | Unit/suite, extracted from wherever it was typed. |
| `delivery_type` | str | 0 | `STREET` · `POBOX` · `RR`. Non-street deliveries have no civic address. |
| `street_source` | str | 0 | Which bronze field the street came from: `addr1` · `addr2` · `addr3`. Provenance for a field-misplacement fix. |
| `city` | str | 59 | Resolved city. Postal code first, FSA second, text match last. |
| `city_original` | str | 93 | What the customer typed. |
| `region` | str | 115 | Province code, 9 values present. |
| `region_original` | str | 42 | What the customer typed (165 distinct spellings). |
| `postal_code` | str | 148 | Corrected, `A1A 1A1`. |
| `fsa` | str | 148 | First 3 characters of `postal_code`. |
| `pc_source` | str | 148 | Which field the postal code was recovered from: `addr1` `addr2` `addr3` `region`. |
| `country` | str | 0 | 14 raw values retained (`CA` 330, `USA` 27, `INTERNATIONAL` 26, … `ASDF` 2). **Not canonicalized** — non-CA rows are flagged, not corrected. |
| `quality_flags` | str | 0 | Comma-separated. 34 distinct tokens, 106 combinations. Vocabulary in §8.1. |
| `is_valid` | bool | 0 | Row-level verdict. **Computed before geocoding**, so it says nothing about coordinate quality. |
| `latitude` | float | 132 | WGS84. Range 42.30–56.73. |
| `longitude` | float | 132 | WGS84. Range −126.56 to −52.70. |
| `geo_source` | str | 132 | Which tier resolved it. 8 values, §8.2. |
| `geo_radius_m` | float | 148 | Spread of the contributing source points. Range 0–552,865. Bounding-box diagonal — see §5. |
| `geo_precision_m` | float | 132 | Best available precision estimate for this row. Range 0–52,121. **Prefer this over `geo_radius_m`.** |
| `geo_civic_gap` | float | 258 | For `NEAREST_CIVIC`, how many house numbers away the matched point was. Range 0–182,500 (the large values are index noise on ranged addresses). |

---

## 7. Silver layer — `data/silver/`

### 7.1 `user_nearest_branch.csv` — geometric nearest branch

**435 rows × 20 columns.** Every customer address with its closest branch. No
behavioural data — this answers "which branch is nearest", nothing more.

Carries through from §6: `customer_id`, `address_id`, `city`, `region`,
`postal_code`, `latitude`, `longitude`, `geo_source`, `geo_precision_m`,
`is_valid`. Added:

| Column | Type | Null | Description |
|---|---|---:|---|
| `nearest_branch_id` | str | 132 | Closest branch. 34 of 40 branches are somebody's nearest. Empty when unlocated. |
| `nearest_branch_name` / `_city` / `_region` | str | 132 | Denormalized from `branches.csv`. |
| `nearest_distance_m` / `_km` | float | 132 | Great-circle. Range 1,184 m – 390 km; median 17.2 km. |
| `second_branch_id` | str | 132 | Runner-up. Kept so the answer is checkable. |
| `second_distance_m` | float | 132 | Distance to the runner-up. |
| `margin_m` | float | 132 | `second − nearest`. Range 25 m – 790 km. **Compare against `geo_precision_m`**: a margin smaller than the customer's own uncertainty is not a decided answer. |
| `branch_flags` | str | 177 | Semicolon-separated. §8.3. |

### 7.2 `branch_distances.csv` — branch pairs, long

**1,560 rows × 7 columns** = 40² − 40. Both directions of each pair: the distance
is symmetric but `rank` is not.

| Column | Type | Null | Description |
|---|---|---:|---|
| `branch_a` / `branch_b` | str | 0 | The ordered pair. Self-pairs excluded. |
| `branch_a_name` / `branch_b_name` | str | 0 | Denormalized labels. |
| `distance_m` / `distance_km` | float | 0 | 780 distinct values over 1,560 rows — each appears twice, once per direction. Range 20.8 km – 5,060 km. |
| `rank` | int | 0 | 1 = `branch_a`'s closest other branch. 1–39. |

### 7.3 `branch_distance_matrix.csv` — branch pairs, wide

**40 rows × 41 columns.** `branch_id` then one column per branch. Symmetric, zero
diagonal, metres. Readable at this size; use §7.2 to join.

### 7.4 `customer_transaction_profile.csv` — one row per customer

**435 rows × 30 columns.** The headline table. Every customer appears exactly
once, including those with no coordinate.

| Column | Type | Null | Description |
|---|---|---:|---|
| `customer_id` | str | 0 | PK. |
| `cust_city` / `cust_region` / `cust_fsa` / `postal_code` | str | 59/115/148/148 | Customer geography from §6. |
| `cust_lat` / `cust_lon` | float | 132 | Customer coordinate. Null ⇒ every distance below is null. |
| `geo_source` | str | 132 | How the coordinate was resolved — governs how much the distances mean. |
| `registered_branch_id` | str | 0 | From `customer_branch.csv`. |
| `registered_at` | str | 0 | Registration date. |
| `registration_source` | str | 0 | `NEAREST_ADDRESS` / `ASSIGNED_NO_ADDRESS`. |
| `n_txns` | int | 0 | Transactions in the window. Range 1–92, median 9. Sums to 5,342. |
| `txn_value` | float | 0 | Total CAD. Sums to $2,315,107. |
| `first_txn` / `last_txn` | str | 0 | `YYYY-MM-DD`. |
| `n_branches_used` | int | 0 | Distinct locations. Range 1–8, median 2. |
| `txns_at_registered` | int | 0 | Transactions at their own branch. Range 0–90. |
| `home_share` | float | 0 | `txns_at_registered / n_txns`. 0–1, median 0.75. 126 customers are at 1.0. |
| `dominant_branch_id` | str | 0 | Busiest location. Ties broken by `branch_id` for determinism. |
| `dominant_txns` / `dominant_share` | int/float | 0 | Its count and share. |
| `dominant_is_registered` | bool | 0 | Whether the busiest location *is* the registered branch. **The behavioural signal.** |
| `home_distance_m` | float | 132 | Home → registered branch. Constant per customer. A large value is a **coverage** fact, not behaviour. |
| `mean_distance_m` | float | 132 | Transaction-weighted mean home → location used. |
| `max_distance_m` | float | 132 | Furthest single transaction from home. |
| `mean_excess_m` | float | 132 | Mean of `distance − home_distance`. **≥ 0 by construction** (§9.3). |
| `max_excess_m` | float | 132 | Worst single excess. Drives `TRAVELS_PAST_HOME`. |
| `max_branch_gap_m` | float | 0 | Registered branch → furthest location used. **Defined for all 435** — needs no customer address. |
| `radius_of_gyration_m` | float | 0 | Transaction-weighted spread about the customer's own centre. 0 for a single-location customer. Measures *spread*, not displacement. |
| `customer_flags` | str | 74 | Semicolon-separated. §8.4. |

### 7.5 `customer_branch_usage.csv` — customer × location used

**1,048 rows × 15 columns.** One row per customer and each location they
transacted at — 6.0% of the 435 × 40 possible pairs. **This is the table for
"which locations does this customer use, how often, and how far away".**

| Column | Type | Null | Description |
|---|---|---:|---|
| `customer_id` | str | 0 | FK. Composite PK with `branch_id`. |
| `registered_branch_id` | str | 0 | Their own branch, denormalized for filtering. |
| `branch_id` | str | 0 | The location used. |
| `branch_name` / `branch_city` / `branch_region` | str | 0 | Denormalized labels. |
| `rank` | int | 0 | 1 = their busiest location. 1–8. |
| `txns` | int | 0 | **Transaction count at this location.** Range 1–90. Sums to 5,342. |
| `value` | float | 0 | CAD at this location. |
| `share` | float | 0 | This location's cut of the customer's transactions. Sums to 1.0 per customer. |
| `distance_m` / `distance_km` | float | 296 | **Customer's home → this location.** Null for unmappable customers. |
| `gap_from_registered_m` / `_km` | float | 0 | **Registered branch → this location.** 0.0 on their own branch, strictly positive elsewhere. Defined on **all 1,048 rows** because it needs only the registration, not an address — this is the column to use when coverage matters. |
| `is_registered` | bool | 0 | Whether this location is their registered branch. |

### 7.6 `transaction_distances.csv` — enriched fact table

**5,342 rows × 13 columns.** One row per transaction, exactly matching
`transactions.csv`, plus distance.

| Column | Type | Null | Description |
|---|---|---:|---|
| `transaction_id` | str | 0 | PK. |
| `customer_id` / `branch_id` | str | 0 | FKs. |
| `registered_branch_id` | str | 0 | The customer's own branch. |
| `txn_ts` | str | 0 | Parsed to `YYYY-MM-DD HH:MM:SS` on write. |
| `amount` | float | 0 | CAD. |
| `channel` | str | 0 | `ATM` / `IN_BRANCH` / `ADVISOR`. |
| `at_registered_branch` | bool | 0 | True on 70.3% of transactions. |
| `distance_m` | float | 1,802 | Home → branch used. |
| `home_distance_m` | float | 1,802 | Home → registered branch. |
| `excess_m` | float | 1,802 | `distance − home_distance`. ≥ 0; exactly 0 when `at_registered_branch`. |
| `branch_gap_m` | float | 0 | Registered branch → branch used. Address-independent. |
| `cust_mappable` | bool | 0 | Whether the customer has a coordinate. False on 1,802 rows (33.7%). |

### 7.7 `transaction_density.csv` — administrative rollups

**519 rows × 7 columns.** Tidy long form: three grains × two sides in one table.

| Column | Type | Null | Description |
|---|---|---:|---|
| `grain` | str | 0 | `fsa` · `city` · `province`. |
| `side` | str | 0 | `customer_home` — where volume *originates*, **covers only mappable customers**. `branch` — where volume is *captured*, covers everything. |
| `key` | str | 0 | The FSA / city / province value. |
| `txns` | int | 0 | Transaction count. Range 1–2,342. |
| `value` | float | 0 | CAD. |
| `customers` | int | 0 | Distinct customers. |
| `txn_share` | float | 0 | Share of that side's total. |

⚠️ **Never sum across `side`** — that double-counts. And never compare a
`customer_home` total to a `branch` total as if both were complete: the gap
(ON 1,771 vs 2,342) is mostly missing geocodes, not leakage.

### 7.8 `transaction_density_grid.csv` — equal-area surface

**165 rows × 8 columns.** For heatmaps, where administrative boundaries mislead —
an FSA is tiny downtown and enormous in the north, so a count per FSA is partly a
statement about FSA size.

| Column | Type | Null | Description |
|---|---|---:|---|
| `side` | str | 0 | `customer_home` (126 cells) · `branch` (39 cells). |
| `cell` | str | 0 | Cell key, `row_col`. Anchored on the equator and prime meridian, **not** on the data, so two datasets binned at the same size align. |
| `cell_lat` / `cell_lon` | float | 0 | Cell centre — plot here. |
| `txns` | int | 0 | Count. Max 495. |
| `value` | float | 0 | CAD. |
| `customers` | int | 0 | Distinct customers. |
| `cell_km` | float | 0 | Cell size, 25.0. |

Cells are kept ~equal-area by widening the longitude step by 1/cos(latitude). A
raw lat/lon grid would make a 60°N cell half the ground width of a southern one
and its lower count would read as a real density gradient.

### 7.9 `customer_branch_flows.csv` — origin → destination

**561 rows × 15 columns.** Customer FSA → branch, weighted by transactions. The
one genuinely graph-shaped relation here (the branch↔branch matrix is a complete
graph and renders as a hairball).

| Column | Type | Null | Description |
|---|---|---:|---|
| `cust_fsa` | str | 0 | Origin. 214 FSAs. |
| `cust_region` | str | 0 | Origin province. |
| `branch_id` | str | 0 | Destination. |
| `txns` | int | 0 | Flow weight. Range 1–151. |
| `value` | float | 0 | CAD. |
| `customers` | int | 0 | Distinct customers on this flow. |
| `mean_distance_m` | float | 0 | Mean home → branch over the flow's transactions. |
| `branch_name` / `_city` / `_region` / `branch_lat` / `branch_lon` | mixed | 0 | Destination attributes, ready to draw. |
| `fsa_registered_branch` | str | 0 | The branch this FSA's customers are most often registered at — the FSA's "own" branch. |
| `is_registered_branch` | bool | 0 | Whether this flow stays home. 66.8% of volume does. |
| `flow_share` | float | 0 | This branch's share of the FSA's outbound volume. |

Covers mappable customers only — an FSA is customer geography.

---

## 8. Enumerations

### 8.1 `quality_flags` (34 tokens, comma-separated)

Counts out of 435.

| Group | Tokens (count) |
|---|---|
| Postal code | `PC_RELOCATED` 287 (typed in the wrong field) · `MISSING_PC` 148 · `FSA_ONLY` 5 |
| City resolution | `CITY_FROM_PC` 258 · `CITY_UNCONFIRMED` 66 · `CITY_UNKNOWN` 59 · `CITY_FILLED` 34 · `CITY_OVERWRITTEN` 32 · `CITY_FROM_FSA` 29 · `CITY_FROM_TEXT` 22 · `CITY_FROM_ADDR2` 16 · `CITY_DUPLICATED_IN_ADDR2` 5 · `CITY_LOW_CONFIDENCE` 4 · `CITY_FROM_FUZZY` 1 |
| Street | `ADDR1_NOT_A_STREET` 91 · `UNIT_EXTRACTED` 84 · `NO_CIVIC` 78 · `STREET_FROM_ADDR2` 54 · `STREET_FROM_ADDR3` 45 · `ADDR3_IS_STREET` 45 · `MISSING_STREET` 25 · `SUSPECT_STREET` 8 |
| Province / country | `NON_CA_COUNTRY` 134 · `PROVINCE_UNKNOWN` 115 · `COUNTRY_CORRECTED` 29 · `PROVINCE_CORRECTED` 9 |
| Geocode outcome | `GEO_UNMATCHED` 148 · `GEO_ROOFTOP` 139 · `GEO_FROM_FSA` 32 · `GEO_NEAREST_CIVIC` 14 · `GEO_ROOFTOP_UNIQUE` 12 · `GEO_ROOFTOP_ALT_TYPE` 7 · `GEO_STREET` 3 · `GEO_ROOFTOP_FUZZY` 2 |

### 8.2 `geo_source` — geocode tier, most precise first

| Value | Rows | Meaning | Typical precision |
|---|---:|---|---|
| `ROOFTOP` | 139 | Exact civic address in the provincial extracts, anchored by the postal centroid | the building |
| `ROOFTOP_UNIQUE` | 12 | Exact address, unambiguous province-wide, no anchor needed | the building |
| `ROOFTOP_ALT_TYPE` | 7 | Matched after recovering a wrong street type (`ST`→`CRES`) | the building |
| `ROOFTOP_FUZZY` | 2 | Matched after correcting a misspelled street | the building |
| `NEAREST_CIVIC` | 14 | Number absent; nearest existing number on the street. See `geo_civic_gap` | tens–hundreds of m |
| `STREET` | 3 | Street found, number unrecoverable — street midpoint | half the street |
| `PC` | 117 | Full postal code centroid | median 56 m, p90 188 m, but tails to km |
| `FSA` | 9 | FSA centroid. Also flagged `GEO_FROM_FSA` | kilometres — a region marker |
| *empty* | 132 | No match. Flagged `GEO_UNMATCHED` | — |

### 8.3 `branch_flags` (semicolon-separated)

| Token | Rows | Meaning |
|---|---:|---|
| `USER_UNLOCATED` | 132 | No coordinate; no nearest branch could be computed. Row retained. |
| `NEAREST_FROM_CENTROID` | 126 | `geo_source` is `PC`/`FSA`, so distance is measured from a neighbourhood marker. |
| `NEAREST_AMBIGUOUS` | 6 | `margin_m` ≤ `geo_precision_m` — moving the customer inside their own uncertainty could change the winner. |

### 8.4 `customer_flags` (semicolon-separated)

| Token | Rows | Meaning |
|---|---:|---|
| `CUSTOMER_UNMAPPABLE` | 132 | No geocoded address. Distances null; transactions still counted. |
| `MULTI_BRANCH` | 89 | Uses ≥ 4 locations. |
| `SPARSE_HISTORY` | 88 | Fewer than 5 transactions — shares and "busiest location" are not reliable. |
| `LOW_HOME_SHARE` | 77 | Under half their transactions at their registered branch (≥ 5 txns). |
| `TRAVELS_PAST_HOME` | 72 | Some transaction > 100 km **further than their registered branch**. Keys on excess, not absolute distance. |
| `REMOTE_CUSTOMER` | 64 | Their own registered branch is > 50 km away. A **coverage gap**, not behaviour. |
| `DOMINANT_NOT_REGISTERED` | 61 | Busiest location is not the registered branch (≥ 5 txns). The actionable signal. |

74 customers carry no flag.

### 8.5 Other small domains

| Column | Dataset | Values |
|---|---|---|
| `delivery_type` | §6 | `STREET` · `POBOX` · `RR` |
| `street_source` | §6 | `addr1` · `addr2` · `addr3` |
| `pc_source` | §6 | `addr1` · `addr2` · `addr3` · `region` |
| `channel` | §4.3, §7.6 | `ATM` · `IN_BRANCH` · `ADVISOR` |
| `registration_source` | §4.4, §7.4 | `NEAREST_ADDRESS` · `ASSIGNED_NO_ADDRESS` |
| `cohort` | §4.5 | `HOME_ONLY` · `COMMUTER` |
| `grain` | §7.7 | `fsa` · `city` · `province` |
| `side` | §7.7, §7.8 | `customer_home` · `branch` |

---

## 9. Data quality & known limitations

### 9.1 The bank is synthetic; the addresses are not

`branches.csv` has real building coordinates but an invented network.
`transactions.csv`, `customer_branch.csv` and `customer_branch_labels.csv` are
entirely generated. **No number derived from them is a finding about real
customers.** The generator plants a known pattern (a 72-customer commuter cohort)
and `customer_transactions.ipynb` recovers it at 58% recall / 69% precision —
that is evidence the *analysis* works, nothing more. Repoint the notebook at real
transactions and every conclusion has to be re-earned.

Only `org_messy_sample.csv`, `canada_clean_output.csv` and the reference layer are
real data.

### 9.2 A third of customers cannot be placed on a map

132 of 435 (30.3%) have no coordinate, and they own **1,802 of 5,342
transactions (33.7%, $820,746)**. They are kept in every output with null
distances and `CUSTOMER_UNMAPPABLE` / `USER_UNLOCATED`. Consequences:

- Any `customer_home` density figure describes the mappable 66.3% only.
- `branch`-side density is complete — every transaction happened at a branch.
- **Nulls are not zeros.** `distance_m` is null, never 0, when unknown; they must
  not aggregate alike.
- Prefer `gap_from_registered_m` / `max_branch_gap_m` when you need a distance
  defined for the whole book.

### 9.3 Registered branch = nearest branch, by definition

`registered_branch_id` *is* the nearest branch to the customer's address. So:

- `excess_m` ≥ 0 always, and `home_distance_m` ≤ `distance_m` always. These are
  identities, not findings.
- **No registration error is detectable.** Nothing in this data can say a customer
  is registered at the wrong branch, because the registration was derived from
  geometry.
- What *is* detectable is behavioural: `dominant_is_registered = False` /
  `DOMINANT_NOT_REGISTERED`.

For the 132 `ASSIGNED_NO_ADDRESS` customers the registration is arbitrary — a
random branch. Exclude them before reasoning about registration quality.

### 9.4 All distances are straight-line

Great-circle metres on a sphere (IUGG mean radius 6,371,008.8 m), ~0.3–0.5% from
the WGS84 geodesic — about 2 km on a 505 km pair, far inside the error the
coordinates already carry. But **the closest branch as the crow flies is not the
closest by road**: a river, a rail corridor or a one-way grid can reverse it.
Columns are named `distance_m`, never `travel_time`. Road distance needs a routing
engine (OSRM, Valhalla) or a paid matrix API.

### 9.5 Smaller caveats

- **`is_valid` predates geocoding.** Computed before coordinates are attached, so
  a row can be `is_valid = True` with a 15 km geocode error.
- **`address_id` is not unique** — 403 distinct over 435 rows, by design.
- **`geo_radius_m` is a bounding-box diagonal.** One stray point inflates it
  87-fold. Prefer `geo_precision_m`.
- **`branches.postal_code` is inferred**, not sourced. Always read `pc_snap_m`
  beside it; the worst is 8,352 m.
- **13,971 of 240,669 rooftop street keys carry undecoded JSON escapes**
  (`\U00C9CORES` for `ÉCORES`) because the index builder scrapes the geojson with
  regexes rather than `json.loads`. `gen_branches.py` decodes them for display and
  keeps the raw key. Street *matching* on accented French names is degraded by
  this — an upstream defect, not fixed here.
- **`country` is not canonicalized.** 14 raw values survive, including `ASDF` and
  `TEST`. Non-CA rows are flagged, not corrected.
- **6 of 40 branches are nobody's nearest** and appear in no
  `user_nearest_branch` row. Expected — no customers near them.
- **`radius_of_gyration_m` is NaN, not 0**, for a customer with no transactions.

---

## 10. Rebuild order

Each step depends on the previous. Reference data is git-ignored and must be
built first.

```bash
cd silver_layer

# 1. Reference layer from the OpenAddresses dumps (large, one-time)
python -m pipelines.address.build_fsa_map --load     # city maps
python -m pipelines.address.build_point_map --load   # PC/FSA centroids
#    rooftop index: ontario_address_cleaning.ipynb Step 5b, REBUILD_ROOFTOP = True

# 2. Clean + geocode -> canada_clean_output.csv
jupyter notebook ontario_address_cleaning.ipynb

# 3. Branch dimension (needs the rooftop index + pc_point)
python gen_branches.py                    # -> data/bronze/branches.csv

# 4. Transactions (needs canada_clean_output.csv + branches.csv)
python gen_transactions.py                # -> 3 files in data/bronze/

# 5. Analytics
jupyter notebook branch_distance.ipynb      # -> 3 files in data/silver/
jupyter notebook customer_transactions.ipynb # -> 6 files in data/silver/
```

Both generators are seeded (`--seed 42`) and reproduce byte-identically.
`gen_transactions.py` fixes its date window to 2026-07-01 rather than using
`today`, for the same reason.

**Verification.** `pytest tests/test_distance.py` (43 tests) covers the shared geo
math. Each notebook ends with a self-checking validation cell —
`branch_distance.ipynb` asserts 14 checks, `customer_transactions.ipynb` 34,
reconciling every aggregate back to its source file and asserting the arithmetic
identities in §9.3. A notebook that runs without raising has passed them.

---

## 11. Glossary

| Term | Definition |
|---|---|
| **FSA** | Forward Sortation Area — first 3 characters of a Canadian postal code. Second character `0` = rural, spanning whole regions. |
| **LDU** | Local Delivery Unit — last 3 characters. |
| **Rooftop** | A coordinate for the actual building, as opposed to a postal-code centroid. |
| **Centroid** | Mean position of all source points sharing a key. Every address on the code gets the same coordinate. |
| **Excess distance** | How much further a transaction went than the customer's registered branch. ≥ 0 here by construction. |
| **Branch gap** | Distance from the registered branch to another branch. Independent of the customer's address. |
| **Radius of gyration** | Weighted spread of a customer's transaction locations about their own centre. Spread, not displacement. |
| **Home share** | Fraction of a customer's transactions at their registered branch. |
| **Dominant branch** | The location with the most transactions — not necessarily the registered one. |
| **Distance decay** | The model behind the synthetic transactions: choice probability falls exponentially with distance. |
| **Commuter cohort** | Customers given a planted second anchor 25–150 km from home, so their behaviour disagrees with their registration. |
| **Mappable** | A customer with a geocoded coordinate; 303 of 435. |
| **Grain** | What one row represents. |
| **Side** | In the density tables, whether volume is attributed to the customer's home or the branch. |
