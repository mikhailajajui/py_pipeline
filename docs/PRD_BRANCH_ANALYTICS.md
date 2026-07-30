# PRD — Customer & Branch Geospatial Analytics

| | |
|---|---|
| **Document** | Product Requirements — Branch Proximity & Customer Transaction Footprint |
| **Version** | 1.0 |
| **Last updated** | 2026-07-29 |
| **Status** | **As-built — for review.** Written after implementation, documenting what was built, what was decided, and what is still open. Requirement statuses are evidence-backed, not aspirational. |
| **Feature area** | `silver_layer` — geospatial analytics on cleaned addresses |
| **Depends on** | the address cleaning + geocoding pipeline (`ontario_address_cleaning.ipynb`, `README_GEO.md`) |
| **Reference** | [`DATA_DICTIONARY.md`](DATA_DICTIONARY.md) — field-level spec for every dataset named here |

> **How to review this document.** §5 is the requirement checklist with delivery
> status and evidence. §6 answers what depends on what. §8 is where the judgement
> calls live — that is the section most worth disagreeing with. §9 lists the risks
> I think you should accept or reject. §10 lists the five decisions I need from you.

---

## 1. Summary

The address pipeline resolves a customer's typed address to a coordinate. Until
now that coordinate answered nothing. This feature makes it useful in two layers:

1. **Branch proximity** — a branch network with real building coordinates, the
   closest branch to each customer, and the distance between every pair of
   branches.
2. **Customer transaction footprint** — which branches each customer actually
   uses, how far past their own branch they travel, and where transaction volume
   is geographically dense.

Delivered as two self-contained notebooks, two seeded data generators, one tested
geo-math module, and a data dictionary. **20 requirements: 17 delivered, 1 open
(§10.1), 2 out of scope.** Both notebooks run in ~3 s and end with a self-checking
validation cell (14 and 34 assertions).

---

## 2. Context & problem

`canada_clean_output.csv` carries `latitude`/`longitude` on 303 of 435 customer
addresses, resolved through a four-tier cascade down to building level. That work
was already done and measured (`README_GEO.md`).

**The problem: nothing consumed it.** No dataset in the repo joined a customer
coordinate to anything. The concrete questions the business could not answer:

| Question | Blocked by |
|---|---|
| Which branch is closest to this customer, and how far? | no branch dimension existed |
| Which branches does this customer actually use? | no transaction data existed |
| How far do customers travel past their own branch? | no distance calculation existed |
| Where is transaction volume dense? | no geographic aggregation existed |
| Which catchments leak volume to other branches? | no origin-destination model existed |

There was also no shared distance function, so any consumer would have
reimplemented great-circle maths — and the one distance helper that did exist
(`_dist_m` in the cleaning notebook) is an equirectangular approximation valid
only at street scale, which would have been silently wrong at branch scale.

---

## 3. Goals & non-goals

### Goals

| # | Goal |
|---|---|
| G1 | Make the existing geocode actionable at the **customer** grain, not just the address grain. |
| G2 | Publish distances that are honest about their own uncertainty, rather than precise-looking numbers with hidden error. |
| G3 | Never silently drop the 30% of customers who cannot be geocoded. |
| G4 | Everything reproducible byte-for-byte from a seed, so a change in output means a change in code. |
| G5 | Notebooks portable to Colab — no imports from `pipelines/`, `config/` or `utils/`. |
| G6 | No new runtime dependencies. |

### Non-goals

| # | Non-goal | Why |
|---|---|---|
| N1 | Road / driving distance | needs a routing engine (OSRM, Valhalla) or paid matrix API; offline notebooks can't. |
| N2 | Real transaction data | none exists in the repo, and the SQL Server instance is unreachable from this environment. |
| N3 | A `pipelines/` ETL stage writing to SQL Server | the request was notebooks; the maths is already in a reusable module if this is wanted later. |
| N4 | Branch network optimisation (where to open/close) | this feature measures; it does not prescribe. |
| N5 | Millimetre-accurate ellipsoidal geodesics | ~0.4% below the noise floor of the coordinates being measured. |

---

## 4. Users & use cases

| Persona | Job to be done | Primary dataset |
|---|---|---|
| **Retail network analyst** | "Which branches are nobody's nearest? Where are the coverage gaps?" | `user_nearest_branch.csv`, `customer_transaction_profile.csv` (`REMOTE_CUSTOMER`) |
| **Segmentation / CRM analyst** | "Show me this customer's branches and how they split their activity." | `customer_branch_usage.csv` |
| **Branch manager** | "Who is registered here but transacting elsewhere?" | `customer_transaction_profile.csv` (`DOMINANT_NOT_REGISTERED`) |
| **BI developer** | "Give me tables that join and pivot without reshaping." | `transaction_density.csv`, `customer_branch_flows.csv` |
| **Data engineer** | "What does this column mean and when is it null?" | [`DATA_DICTIONARY.md`](DATA_DICTIONARY.md) |

---

## 5. Requirements

Priority: **M** = must, **S** = should, **C** = could.
Status: ✅ delivered · ⛔ out of scope · ⬜ open.

### 5.1 Branch proximity

| ID | Pri | Requirement | Status | Evidence |
|---|---|---|---|---|
| FR-1 | M | A branch dimension whose coordinates are **real buildings**, not invented points, population-weighted across provinces, with a minimum separation so branches don't stack. | ✅ | `data/bronze/branches.csv`, 40 branches / 10 provinces, sampled from 16.3M rooftop points, closest pair 20.8 km against a 20 km floor. |
| FR-2 | M | Closest branch per customer address, with distance. | ✅ | `user_nearest_branch.csv`: 435 rows, 303 matched, median 17.2 km, max 390 km. |
| FR-3 | M | Distance between every branch and every other branch, in both a joinable and a readable shape. | ✅ | `branch_distances.csv` 1,560 rows (40²−40) + `branch_distance_matrix.csv` 40×40, symmetric, zero diagonal. |
| FR-4 | M | Each nearest-branch answer must carry how much it can be trusted. | ✅ | `branch_flags`: `NEAREST_FROM_CENTROID` 126, `NEAREST_AMBIGUOUS` 6, computed from `margin_m` vs `geo_precision_m`. |
| FR-5 | S | Retain the runner-up branch, so "closest" is falsifiable. | ✅ | `second_branch_id`, `second_distance_m`, `margin_m`; `nearest(k=2)`. |

### 5.2 Customer transaction footprint

| ID | Pri | Requirement | Status | Evidence |
|---|---|---|---|---|
| FR-6 | M | A transaction fact table at customer × branch × time. | ✅ | `data/bronze/transactions.csv`, 5,342 txns, 435 customers, 40 branches, 12-month window, $2,315,107. |
| FR-7 | M | **One row per customer** summarising their whole footprint. | ✅ | `customer_transaction_profile.csv`, 435 × 30. Median 9 txns across 2 branches, home share 75%. |
| FR-8 | M | **Every location a customer transacted at**, with the transaction count and the distance to it. | ✅ | `customer_branch_usage.csv`, 1,048 rows, `txns` + `distance_km` + `gap_from_registered_km`. |
| FR-9 | M | Distance from the **registered** branch to each location used, not only from home. | ✅ | `gap_from_registered_m/_km`, defined on **1,048 of 1,048** rows vs 752 for `distance_km`. |
| FR-10 | M | Identify customers whose behaviour disagrees with their registration. | ✅ | `dominant_is_registered` + `DOMINANT_NOT_REGISTERED` (61 customers, ≥5 txns). |
| FR-11 | S | Separate genuine travel from mere remoteness. | ✅ | `TRAVELS_PAST_HOME` (excess-based, 72) vs `REMOTE_CUSTOMER` (64). See D-6 and [`DATA_DICTIONARY.md` §9.5](DATA_DICTIONARY.md#95-smaller-caveats). |
| FR-12 | C | A spread metric distinct from displacement. | ✅ | `radius_of_gyration_m`, median 18.8 km, p90 98.3 km. |

### 5.3 Density & flows

| ID | Pri | Requirement | Status | Evidence |
|---|---|---|---|---|
| FR-13 | M | Transaction density at administrative grains, from both the customer side and the branch side. | ✅ | `transaction_density.csv`, 519 rows = {fsa, city, province} × {customer_home, branch}. |
| FR-14 | S | An equal-area density surface that is not distorted by administrative boundary size. | ✅ | `transaction_density_grid.csv`, 165 cells at 25 km, longitude step scaled by 1/cos(lat). |
| FR-15 | S | Origin-destination flows for catchment leakage. | ✅ | `customer_branch_flows.csv`, 561 flows, 214 FSAs, 66.8% retained by the FSA's own branch. |

### 5.4 Cross-cutting

| ID | Pri | Requirement | Status | Evidence |
|---|---|---|---|---|
| FR-16 | M | Customers with no coordinate are **retained and flagged**, never dropped or zero-filled. | ✅ | 132 rows carry `CUSTOMER_UNMAPPABLE`/`USER_UNLOCATED`; distances null, not 0; their 1,802 transactions still counted. Asserted in both notebooks. |
| FR-17 | M | Field-level documentation for every dataset. | ✅ | [`DATA_DICTIONARY.md`](DATA_DICTIONARY.md) — 15 datasets, 213 columns, all enumerations, verified against the files. |

### 5.5 Explicitly not built

| ID | Requirement | Status | Rationale |
|---|---|---|---|
| FR-18 | Graph/GeoJSON export for interactive node-edge visualisation | ⬜ **open — see §10.1** | Analysed and recommended; you pivoted to the customer grain before deciding. |
| FR-19 | `pipelines/` stage writing to SQL Server | ⛔ | Non-goal N3. The maths is in `pipelines/address/distance.py` and reusable. |
| FR-20 | Road / driving distance | ⛔ | Non-goal N1. Columns named `distance_m`, never `travel_time`, so the distinction survives. |

---

## 6. Dependencies

### 6.1 Notebook dependencies

**Code: none.** Both notebooks import only `math`, `numpy`, `pandas` and
`pathlib`. Neither imports from `pipelines/`, `config/`, `utils/`, or any script
in this repo — verified by AST-parsing every code cell. The geo helpers are
inlined copies of `pipelines/address/distance.py` (the tested original), which is
what lets the notebooks run in Colab against nothing but the CSVs.

**Data: yes**, on upstream *files* — but not on each other.

| Notebook | Reads | Produced by |
|---|---|---|
| `branch_distance.ipynb` | `canada_clean_output.csv` | `ontario_address_cleaning.ipynb` |
| | `data/bronze/branches.csv` | `gen_branches.py` |
| `customer_transactions.ipynb` | `canada_clean_output.csv` | `ontario_address_cleaning.ipynb` |
| | `data/bronze/branches.csv` | `gen_branches.py` |
| | `data/bronze/transactions.csv` | `gen_transactions.py` |
| | `data/bronze/customer_branch.csv` | `gen_transactions.py` |
| | `data/bronze/customer_branch_labels.csv` *(optional)* | `gen_transactions.py` |

**The two notebooks are independent of each other.** Neither reads any file the
other writes, so they can run in either order, or alone. The only optional input
is the labels sidecar — guarded by `.exists()`, so pointing the notebook at real
transactions skips the cohort scoring rather than failing.

Each notebook prints an existence check for its inputs in cell 1, naming the
script to run if one is missing.

### 6.2 Script dependencies

Unlike the notebooks, the two generators **do** import from the repo — both use
`pipelines.address.distance`, which is why that module had to be importable
without the SQL Server driver (§9, R-7).

| Script | Imports | Reads |
|---|---|---|
| `gen_branches.py` | `pipelines.address.distance` | `data/reference/rooftop/*`, `openaddresses_pc_point.csv`, `openaddresses_pc_city.csv` |
| `gen_transactions.py` | `pipelines.address.distance` | `canada_clean_output.csv`, `data/bronze/branches.csv` |

`gen_transactions.py` reading a processed file to write a bronze one inverts the
usual layering. It is a **fixture generator**, not a pipeline stage — distance
decay has to know where customers are — and the same pattern already exists in
`gen_messy_sample.py`.

---

## 7. Non-functional requirements

| ID | Requirement | Target | Measured |
|---|---|---|---|
| NFR-1 | **Reproducibility.** Re-running a generator with the same seed produces a byte-identical file. | exact | ✅ verified by diff for all 4 generated files. `gen_transactions.py` pins its window to 2026-07-01 rather than `today` for this reason. |
| NFR-2 | **Runtime.** Interactive, not batch. | < 60 s each | `gen_branches.py` 10.6 s · `gen_transactions.py` 1.0 s · `branch_distance.ipynb` 2.9 s · `customer_transactions.ipynb` 3.1 s |
| NFR-3 | **Memory.** Runs on a laptop and in Colab's free tier. | < 1 GB | ~90 MB peak. The rooftop index is memory-mapped, not loaded. |
| NFR-4 | **Portability.** Notebooks run in Colab with no repo imports. | hard rule | ✅ both are self-contained; helpers inlined with a pointer to the tested module. |
| NFR-5 | **No new dependencies.** | hard rule | ✅ `numpy`, `pandas`, `pyarrow` were already in `requirements.txt`. |
| NFR-6 | **Testability.** The shared maths is unit-tested without a database. | ≥ 90% of branches | ✅ 43 tests in `tests/test_distance.py`, no DB required. |
| NFR-7 | **Scale headroom.** The nearest-branch join must not need a rewrite at 1M customers. | 1M × 50 | ✅ `nearest()` chunks rows; peak intermediate ~32 MB instead of 320 MB. Not load-tested at 1M. |

---

## 8. Key design decisions

Each decision records the alternatives rejected and who made the call. **D-2, D-4,
D-5, D-7, D-8, D-9, D-10 were your calls**; the rest were mine and are open to
challenge.

### D-1 — Haversine, not the existing equirectangular helper *(mine)*

Branch pairs span 5,060 km (Victoria ↔ St. John's), where the cleaning notebook's
`_dist_m` is wrong by tens of km. Haversine is spherical, ~0.4% off the WGS84
geodesic — about 2 km on a 505 km pair, far inside the error the coordinates
already carry (`geo_precision_m` reaches 52 km).
**Rejected:** equirectangular (wrong at range), ellipsoidal geodesic via
pyproj/geopy (new dependency spent below the noise floor).

### D-2 — Branch coordinates sampled from the rooftop index *(yours)*

Every branch sits on a real building. A hand-written list of 40 plausible branch
addresses would be 40 chances to invent a street or mispair a postal code, and
nothing in the repo would catch it.
**Rejected:** curated list from real postal codes; synthetic random points (a
branch could land in a lake and nearest-branch results couldn't be sanity-checked).

### D-3 — Vectorised N×B broadcast, not a spatial index *(mine)*

435 × 40 = 17,400 distances. A KD-tree pays off in the thousands of branches; at
tens, a stable full `argsort` is both faster and buys determinism a partition
cannot promise — an exact tie always resolves to the lowest branch index.
**Rejected:** scipy/sklearn BallTree (new dependency, no benefit at this size);
DuckDB cross-join (viable, no advantage).

### D-4 — Branch pairs published long **and** wide *(yours)*

Long joins, wide reads. Both directions kept in the long form: the distance is
symmetric but `rank` is not.

### D-5 — Transactions generated with distance decay *(yours)*

`p ∝ exp(-(d − d_min)/15 km)` plus a small wide term for regional travel, and a
20% planted commuter cohort.
**Rejected:** uniform random assignment — it would make the deliverable vacuous
(density becomes flat noise, no customer looks closer to their branch than any
other, and "which branches does this customer use" has no answer worth
computing).

Two corrections during implementation, both found by the notebook's own output:

1. Decay anchored on `d_min` rather than absolute distance. Absolute decay made
   remote customers pick almost uniformly (`exp(-400/15)=0` everywhere), producing
   one customer who "used" 27 branches.
2. The travel term changed from a **uniform floor** to a wide **decay**. The floor
   spread travel mass evenly over all 40 branches, so a Toronto customer used
   Victoria as readily as Hamilton — 34% of customers ended up with a >100 km
   transaction and p90 spread hit 794 km. Retuned by sweeping five settings
   against measured behaviour, not by taste.

### D-6 — Registered branch = nearest branch *(yours, with a flagged consequence)*

I raised that this makes registered and nearest identical by construction, so
**no registration error can ever be detected**; you confirmed the definition.
Consequences, now documented as identities rather than findings: `excess_m ≥ 0`
always, `home_distance_m ≤ distance_m` always. The signal that survives is
behavioural — `DOMINANT_NOT_REGISTERED`.
**Rejected:** an independently assigned registered branch (would have enabled
registration-error detection); first-transaction branch.

For the 132 customers with no address the registration is arbitrary
(`ASSIGNED_NO_ADDRESS`) and must be excluded from any registration-quality
analysis.

### D-7 — Density at all three admin grains **plus** a grid **plus** flows *(yours)*

Administrative boundaries are the wrong unit for spotting coverage gaps — an FSA
is tiny downtown and enormous in the north, so a count per FSA is partly a
statement about FSA size. The grid fixes that; the flows add the OD view.

### D-8 — A new notebook, separate from the branch one *(yours)*

Keeps the geometric layer separate from the behavioural layer.
**Rejected:** rewriting or extending `branch_distance.ipynb` (one notebook doing
two jobs, re-running geometry to get a transaction number).

The plan was for `customer_transactions.ipynb` to look up
`branch_distance_matrix.csv` for the registered-to-used branch distance. **It does
not** — it recomputes `branch_gap_m` from the two branch coordinates, because one
broadcast over 40 branches is cheaper than loading and joining the matrix. The
side effect is better than the plan: **the two notebooks share no output**, so
neither depends on the other and they can run in either order or alone. Both need
only `branches.csv` and `canada_clean_output.csv`. See §6.1.

### D-9 — `customer_branch_usage.csv` stays long, not pivoted wide *(yours)*

Median customer uses 2 locations, max 8 — a wide 435 × 80 grid would be 94% empty
cells, and a 41st branch would change the schema.
**Rejected:** wide per-branch column groups; wide top-N columns.

### D-10 — Ground truth ships as a labels sidecar *(mine, following repo precedent)*

`customer_branch_labels.csv` records which customers were planted, so the notebook
**scores** its recovery (58% recall, 69% precision) instead of me writing a
number into prose that would rot on the next parameter change. Same convention as
the existing `org_messy_sample_labels.csv`. Loading is optional — point the
notebook at real transactions and scoring is skipped rather than faked.

### D-11 — Synthetic provenance stated on every surface *(mine)*

The notebook header, every summary block, the README, the data dictionary and the
per-dataset catalog all mark which data is generated. A fabricated number that
escapes into a slide is indistinguishable from a real one.

---

## 9. Risks & limitations

Severity is about the risk of someone drawing a wrong conclusion.

| ID | Risk | Sev | Mitigation in place | Residual |
|---|---|---|---|---|
| R-1 | **Transactions are synthetic.** Someone reports a finding about real customers. | 🔴 High | Marked in the notebook header, every summary, README, catalog (✅/⚠️/❌ per dataset), and §9.1 of the dictionary. Recovery scored against planted labels so the numbers read as pipeline validation. | A screenshot of one table loses the caveat. Accept, or gate the outputs behind a filename prefix like `SYNTHETIC_`. |
| R-2 | **30% of customers unmappable.** A map or median is read as covering the whole book. | 🔴 High | Retained + flagged; nulls never zeros; density split into `customer_home` (incomplete) vs `branch` (complete); coverage printed before any density figure. | Someone averages `distance_km` ignoring nulls. Partly unavoidable. |
| R-3 | **Registered = nearest**, so registration error is undetectable (D-6). | 🟠 Med | Stated in the dictionary §9.3, the notebook Step 5 preamble, and the README. | If registration quality is ever the real question, this needs D-6 revisited. |
| R-4 | **Straight-line ≠ driving.** A river reverses "closest". | 🟠 Med | Columns named `distance_m`; called out in three documents. | Real for last-mile decisions. See §10.2. |
| R-5 | `is_valid` is computed **before** geocoding, so a valid row can carry a 15 km error. | 🟠 Med | Documented; `geo_precision_m` and `branch_flags` carry the geocode truth. | Pre-existing pipeline behaviour, not changed here. |
| R-6 | 13,971 of 240,669 rooftop street keys hold undecoded JSON escapes (`\U00C9CORES`). | 🟡 Low here | `gen_branches.py` decodes for display, keeps the raw key. | **Upstream defect.** Degrades rooftop *matching* on accented French streets — affects the geocoder, not this feature. See §10.3. |
| R-7 | 4 test modules still can't collect without the SQL Server driver. | 🟡 Low | I made `conftest.py` and the two package `__init__` imports lazy — 214 previously-uncollectable tests now run. | The 4 `test_build_*` modules are pure tests blocked by an import-time dependency. See §10.4. |
| R-8 | `branch_distance_matrix.csv` is a **complete graph** — unusable as a node-link diagram. | 🟡 Low | Documented; §10.1 proposes sparsification. | Only bites if someone feeds it to a force-directed layout. |
| R-9 | Scale untested beyond 435 customers. | 🟡 Low | `nearest()` chunks; NFR-7 reasons about 1M × 50. | Not load-tested. Cheap to do if it matters. |

---

## 10. Open questions — decisions I need from you

### 9.1 Interactive visualisation exports (FR-18)

Analysed but not built. My recommendation, unchanged: the branch↔branch matrix is
a complete graph (40 nodes, 780 undirected edges, 100% density) and renders as a
hairball; the **customer→branch relation** is the one with real topology (303
edges, 34 hubs, degree 1–51). And since every node has a real coordinate, a map
beats any layout algorithm.

Proposed, if you want it: `branch_graph.json` (`{nodes, links}`, edges sparsified
to `rank ≤ k`, deduped to the upper triangle) and `branch_graph.geojson` (Points +
LineStrings for deck.gl / kepler.gl / Leaflet), plus the bipartite customer→branch
edge list. **Decision needed: build it, and map-based or abstract layout?**

### 9.2 Driving distance (FR-20)

Currently out of scope. If "closest branch" is ever going to drive a customer-facing
recommendation, straight-line is not good enough. **Decision needed: is a routing
engine (self-hosted OSRM) in scope for a later phase?**

### 9.3 The rooftop street-key escape defect (R-6)

~6% of street keys are mangled, which costs the *geocoder* matches on accented
French street names. Fixing it means changing `ontario_address_cleaning.ipynb`
Step 5b to decode escapes and rebuilding the index (~3 min).
**Decision needed: fix it, given it improves geocode coverage beyond this feature?**

### 9.4 Unblocking the last 4 test modules (R-7)

`test_build_point_map`, `test_build_fsa_map`, `test_build_address_point_map`,
`test_build_on_address_point_map` are pure tests (36 test functions) that fail to
collect only because their builders import `Database` at module scope. The same
one-line lazy-import fix I applied elsewhere would unblock them.
**Decision needed: in scope, or leave it?**

### 9.5 Synthetic-data guardrail (R-1)

**Decision needed:** is documentation sufficient, or should generated outputs be
renamed (`SYNTHETIC_transactions.csv`) / written to a separate `data/synthetic/`
directory so the provenance is impossible to lose?

---

## 11. Acceptance criteria

All met at the time of writing.

| # | Criterion | Result |
|---|---|---|
| AC-1 | Both notebooks execute end to end with zero cell errors, headless. | ✅ 20 and 28 cells, 0 errors |
| AC-2 | Every in-notebook validation assertion passes. | ✅ 14 + 34 = 48 checks |
| AC-3 | Unit tests pass without a database. | ✅ 43 in `test_distance.py`; 228 in the non-DB suite |
| AC-4 | Generators reproduce byte-identically. | ✅ 4 of 4 files |
| AC-5 | Row counts reconcile to source: profile and usage both sum to 5,342 transactions; profile has exactly 435 rows. | ✅ asserted in-notebook |
| AC-6 | Geometry validated against figures **not** produced by this code: 1° latitude = 111.19 km, Toronto–Montréal ≈ 505 km, cell width equal-area within 2% at 43/60/75°N. | ✅ |
| AC-7 | An independent formula (equirectangular) picks the same nearest branch for ≥99% of customers. | ✅ 100% agreement |
| AC-8 | Arithmetic identities hold: `excess_m ≥ 0`, zero excess at the registered branch, shares sum to 1, matrix symmetric with zero diagonal. | ✅ |
| AC-9 | Every column in every dataset appears in the data dictionary. | ✅ 213 columns checked programmatically |
| AC-10 | Documented statistics match the files. | ✅ 30 derived figures re-verified; **4 stale numbers found and corrected** |

---

## 12. Deliverables

| File | Type | Lines |
|---|---|---|
| `pipelines/address/distance.py` | module — haversine, nearest, pairwise, grid_bin, radius_of_gyration | 239 |
| `tests/test_distance.py` | 43 unit tests | 335 |
| `gen_branches.py` | generator → `branches.csv` | 370 |
| `gen_transactions.py` | generator → 3 bronze files | 430 |
| `branch_distance.ipynb` | notebook → 3 silver files | 20 cells (10 code) |
| `customer_transactions.ipynb` | notebook → 6 silver files | 28 cells (14 code) |
| `docs/DATA_DICTIONARY.md` | field-level reference | 628 |
| `docs/PRD_BRANCH_ANALYTICS.md` | this document | 399 |
| `README.md` | two new sections + layout + doc links | +178 |
| `pipelines/__init__.py`, `pipelines/address/__init__.py`, `tests/conftest.py` | lazy imports so pure tests run without the SQL Server driver | small |

Data produced: 4 bronze files (committed), 9 silver files (git-ignored build
products).

---

## 13. Rollout

No migration, no schema change, no service. Everything is additive: new files,
plus three small edits that made previously-uncollectable tests run.

To reproduce from scratch, see [`DATA_DICTIONARY.md` §10](DATA_DICTIONARY.md#10-rebuild-order).
Short form:

```bash
cd silver_layer
python gen_branches.py          # needs the rooftop index + pc_point reference
python gen_transactions.py      # needs canada_clean_output.csv + branches.csv
jupyter notebook branch_distance.ipynb
jupyter notebook customer_transactions.ipynb
pytest tests/test_distance.py
```

**Rollback:** delete the new files and revert the three `__init__`/`conftest`
edits. Nothing else depends on this feature.

---

## 14. Changelog

| Version | Date | Change |
|---|---|---|
| 1.0 | 2026-07-29 | As-built PRD covering branch proximity + customer transaction footprint, written after implementation. |
