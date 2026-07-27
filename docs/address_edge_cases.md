# Address Edge Cases (Canada)

Living catalog of the address edge cases the `address` pipeline handles, and the
`quality_flags` it raises. City source of truth is the **full 6-char postal code**
(precise for both urban and rural), with the **FSA** as a fallback for urban codes
not present in the data. Rural FSAs (2nd char `0`) get no FSA fallback — they span
many towns (17.3M OpenAddresses records: rural FSA median agreement ≈ 19%).

Lookup order per address:
1. `pc_city_map[full_pc]` → city  (`CITY_FROM_PC`)
2. urban `fsa_city_map[fsa]` → city  (`CITY_FROM_FSA`)
3. rural + no exact code → `RURAL_PC_UNRESOLVED`, `is_valid=False`

Two reference tables, built from OpenAddresses (`pipelines/address/build_fsa_map.py`):
- `pc_city_map` — full postal code → city (856,834 codes; median confidence 1.0;
  each row has a deterministic `id = sha1(pc)[:16]`). PRIMARY.
- `fsa_city_map` — FSA → dominant city (1,672 FSAs). Urban FALLBACK.

(`pipelines/address/curate_cities.py` remains for manual overrides.)

Postal code shape: `A1A 1A1` = `L D L D L D` (letter/digit alternating).

## 1. Postal code (the anchor)
| Case | Example | Handling / flag |
|---|---|---|
| Missing | `` | `MISSING_PC`, `is_valid=False` |
| Spacing/case | `l7r3n2`, `L7R3N2` | normalize → `L7R 3N2` |
| Internal whitespace / NBSP | `L7R 3N2` | stripped, re-spaced |
| Wrong length/shape | `123456`, `A1A1A` | `BAD_PC_FORMAT` |
| Forbidden letters (D F I O Q U; W/Z first) | — | OCR-fixed or `BAD_PC_FORMAT` |
| OCR confusions (position-aware) | `MSV 2TG`→`M5V 2T6` | `PC_AUTOCORRECTED` |
| Valid FSA, bad LDU | `L7R Z9!` | FSA still resolves; `BAD_LDU` |
| Rural FSA (2nd char `0`) | `A0A 1A0` | city from full PC → `CITY_FROM_PC`; PC not in map → `RURAL_PC_UNRESOLVED`, `is_valid=False` |
| Urban PC absent, FSA known | `M5V 2T6` | FSA fallback → `CITY_FROM_FSA` |
| FSA not in fallback map | `Z9Z` | `FSA_UNKNOWN`, `is_valid=False` |
| PC embedded in other field | street contains `L7R 3N2` | extracted → `PC_RELOCATED` |
| Province ≠ FSA province | see §5 | `PROVINCE_CORRECTED` |

## 2. City (overwritten from FSA)
| Case | Example | Handling / flag |
|---|---|---|
| Missing (null token) | `N/A`, `-`, `.` | fill from FSA → `CITY_FILLED` |
| Spelling variants | `brulington`, `burlengton` | overwrite → `CITY_OVERWRITTEN` |
| Accents / FR-EN | `Montréal`/`Montreal` | canonical from map; accent-insensitive clustering |
| Abbreviations | `St.`/`Saint Catharines` | canonical from map |
| Extra tokens in field | `Burlington ON L7R` | stripped |
| Borough vs municipality | `Scarborough`→`Toronto` | map decides; `city_original` kept |

`city_original` preserves the pre-overwrite value for audit.

## 3. Street / line 1
| Case | Example | Handling / flag |
|---|---|---|
| Missing | `` | `MISSING_STREET`, `is_valid=False` |
| Embedded unit | `45 King St Apt 12`, `#4` | split to line 2 → `UNIT_EXTRACTED` |
| Unit-civic hyphen | `4-123 Brant St` (unit 4) | leading unit split off |
| Letter-prefixed unit | `B5-2370 Midland Ave` (unit B5) | leading unit split off |
| Pure-letter unit (no digit at all) | `D-99 Crestway` (unit D) | leading unit split off |
| Multi-letter unit prefix | `PH3-50 Ruddington Dr` (unit PH3) | leading unit split off |
| Dangling connector after a keyword unit | `Suite 200 - 290 Bremner Blvd` | stray `-`/`,` left behind by the keyword extraction is stripped so the civic number still recovers |
| Civic-comma-street (Quebec convention) | `2393, Blvd des Oiseaux` | comma treated as noise, not left stuck to the civic number |
| Unit-hyphen-civic-comma-street | `1-300, Rue Goyer` | unit split off, comma dropped |
| Unit-comma-civic-hyphen-street (Calgary tower convention) | `1400, 888 - 3rd St SW` | unit split off, civic recovered |
| Numbered-street-grid convention (Edmonton/Calgary) | `11111-82nd Ave NW` | `82ND` recognized as the **start of the street name**, not a second civic/unit number |
| Dangling trailing hyphen, no unit ever filled in | `255- Kristen Grove` | stray hyphen stripped, civic recovered |
| Floor descriptor (numeral or word ordinal; hyphen or comma) | `30th Floor - 360 Main St`, `Third Floor, 14505 Bannister Rd SE` | floor split to unit (`FLR 30TH` / `FLR THIRD`), civic recovered |
| Range civic | `123-125 Main St`, `44-41 Earlscourt Terr` | preserved as one string (not split); **valid**, no `NO_CIVIC` — a range legitimately has no single civic number, which is different from failing to parse one |
| Same-digit-length unit-civic, not a range | `1007-2770 Windwood Dr`, `4040-5005 Blvd Lapinière` | disambiguated from a range by absolute numeric gap, not just matching digit-count (see below) |
| Fractional/alpha civic | `123A`, `123 ½` | preserved |
| No civic number recognized by any rule above | `Main St`, `Rear of Main St` | `NO_CIVIC`, `is_valid=False` |
| Suffixes (EN+FR) | `Street/St`, `Rue`, `Boul`→`BLVD` | standardized |
| Directionals (EN+FR) | `Ouest`/`O` = **West** | `O` never treated as `0` |
| PO Box / RR / GD | `PO BOX 123`, `RR 2`, `CP` | `delivery_type` tagged |
| Noise | `same as above` | `SUSPECT_STREET` |

**Range vs. unit-civic disambiguation** (`_is_civic_range` in `transform.py`): a
hyphenated `N-N` pair needs matching digit-length to even be considered a
range, but that alone isn't enough — `1007-2770` and `406-180` are both
same-length yet obviously unrelated magnitudes, not genuine ranges. Real
ranges sit close together (`123-125` differs by 2, `44-41` by 3), so the
check also requires the two numbers to be within a small absolute gap (≤20)
— a fixed gap rather than a percentage, because a relative cutoff (e.g. 20%)
still misclassifies `4040-5005` (19% apart, but unit 4040 / civic 5005, not
a ~1000-address range).

**`civic_number` / `street_name`**: every row also carries these two fields,
split out of the cleaned `street` (used as the ADDR geocode tier's exact-match
key — see [`address_level_geocoding_design.md`](address_level_geocoding_design.md)).
`NO_CIVIC` is driven by whether `civic_number` actually came back non-empty,
not by a cheaper "does the raw string start with a digit" proxy check — the
proxy let ordinals (`30TH FLOOR...`) and unparsed hyphen/comma blobs
(`1-300, Rue Goyer` before its rule existed) silently pass as "valid" even
though no real civic number had been isolated.

## 4. Unit / line 2
Keywords standardized: `Apt/Apartment/App`, `Unit/Unité`, `Suite/Ste/Bureau`,
`PH/Penthouse`, `#`. Ranges (`Apt 4-6`) preserved.

## 4b. addr2 misuse (city or province instead of a unit)
`addr2` is usually a unit/suite line, but some source data puts a duplicate
province, or the city itself, there instead of (or as well as) a unit
designator. `classify_addr2()` (`transform.py`) checks `addr2` against the
known province list and `known_cities` (built from `fsa_city_map`/
`pc_city_map`'s values) *before* ever handing it to `clean_unit()` — real
examples that surfaced this: `addr2="Toronto"` (plain duplicate),
`addr2="Hamilton ON"` / `"Hamilton Ontario"` (city+province in one field),
`addr2="hamilton onrtatio"` (compound with a misspelled province).

| Case | Example | Handling / flag |
|---|---|---|
| Genuine unit (unchanged behavior) | `Apt 4`, `Unit 200`, `#417`, `PH3` | fed to `clean_unit()` as before |
| Duplicate province, code or full name (EN/FR) | `ON`, `Ontario`, `Québec` | not treated as a unit; `region` filled if blank (`PROVINCE_FROM_ADDR2`) or flagged if `region` already set (`PROVINCE_DUPLICATED_IN_ADDR2`) |
| Duplicate city, known to the golden maps | `Toronto` (when `addr3` already says Toronto) | `city` unchanged; `CITY_DUPLICATED_IN_ADDR2` |
| City landed in addr2, addr3 blank | `addr2="Toronto"`, `addr3=""` | `city` recovered from addr2 instead of left blank; `CITY_FROM_ADDR2` |
| Compound "city, province" / "city province" | `Toronto ON`, `Toronto, Ontario` | trailing recognized province token stripped; remainder re-checked as a city → `CITY_FROM_ADDR2`/`CITY_DUPLICATED_IN_ADDR2` (never lands in `unit` as `"TORONTO ON"`) |
| Compound with a misspelled province | `Hamilton Onrtatio`, `hamilton onrtatio` | trailing token close-matched against full province names (cutoff tuned against real unit strings to avoid false positives; 2-letter codes excluded from fuzzy matching — too short to be reliable) → same recovery as above |
| Unrecognized city/province (no reference data covers it) | `Kalamazoo`, `Kalamazoo ON` | falls through to unit handling unchanged — can't be distinguished from a real unit designator without a source that knows the name |

`known_cities` is only as complete as the golden maps behind it — a small
town not present in `fsa_city_map`/`pc_city_map` (production) or
`city_name_map` (the standalone `ontario_address_cleaning.ipynb`) still
falls through to unit handling if it shows up in `addr2`. See
[`ontario_address_cleaning.ipynb`](../ontario_address_cleaning.ipynb) for a
related, separately-discovered defect class in that notebook's OpenAddresses
source data: some municipalities' `city` property is a bureaucratic label
rather than the plain name (`"City of Hamilton"` instead of `"Hamilton"`;
Toronto's feed uses pre-amalgamation names exclusively, e.g. `"former
Toronto"`, `"Scarborough"`, `"North York"`) — fixed there via an
administrative-descriptor strip in `city_key()`, not a change to
`classify_addr2()` itself.

## 5. Province / territory
Derived from FSA first letter (authoritative):
`A=NL B=NS C=PE E=NB G/H/J=QC K/L/M/N/P=ON R=MB S=SK T=AB V=BC X=NT/NU Y=YT`.
- Missing → `PROVINCE_FILLED`
- Full name/FR (`Ontario`→`ON`, `Québec`→`QC`) → 2-letter
- Disagrees with FSA → `PROVINCE_CORRECTED` (FSA wins; NT/NU ambiguity preserved)

## 6. Country
Aliases (`Canada/CAN/CA`) → `CA`; missing → default `CA`; other → `NON_CA_COUNTRY`.

## 7. Data-entry / structural / encoding
Null tokens (`NULL/N-A/-/.//UNKNOWN/XXX/TBD`) → empty; whitespace/case normalized;
mojibake repair (planned `ENCODING_FIXED`); `PC_RELOCATED`/`FIELDS_RESLOTTED` for
recovered/shifted fields. No row is ever dropped for sharing an address with
another — see `address_id` below.

## 8. Validity
`is_valid=True` requires: well-formed PC, FSA resolved in map, street present with
civic (for STREET deliveries), city present, province consistent with FSA,
country `CA`. Otherwise `is_valid=False` with the blocking flags set.

A recognized civic range (`123-125 Main St`) is **not** blocked by `NO_CIVIC` —
it legitimately has no single civic number, which the pipeline treats as
different from failing to parse one at all.

## 9. customer_id vs address_id
Every bronze row survives as its own silver row, keyed by `customer_id` (from
bronze `id`) — no row is ever dropped for sharing an address with another.
`address_id` is a deterministic hash of the standardized
(street, unit, city, region, postal_code); customers who genuinely share one
address (e.g. a law firm's registered office used by many corporations) share
one `address_id`, so it is the join key for recovering the address dimension
(e.g. grouping in Power BI) without losing which customers live there.
