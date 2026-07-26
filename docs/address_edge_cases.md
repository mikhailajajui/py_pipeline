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
| Range civic | `123-125 Main St` | preserved (not a unit) |
| Fractional/alpha civic | `123A`, `123 ½` | preserved |
| No civic number | `Main St` | `NO_CIVIC` |
| Suffixes (EN+FR) | `Street/St`, `Rue`, `Boul`→`BLVD` | standardized |
| Directionals (EN+FR) | `Ouest`/`O` = **West** | `O` never treated as `0` |
| PO Box / RR / GD | `PO BOX 123`, `RR 2`, `CP` | `delivery_type` tagged |
| Noise | `same as above` | `SUSPECT_STREET` |

## 4. Unit / line 2
Keywords standardized: `Apt/Apartment/App`, `Unit/Unité`, `Suite/Ste/Bureau`,
`PH/Penthouse`, `#`. Ranges (`Apt 4-6`) preserved.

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
mojibake repair (planned `ENCODING_FIXED`); exact dedupe on standardized key;
`PC_RELOCATED`/`FIELDS_RESLOTTED` for recovered/shifted fields.

## 8. Validity
`is_valid=True` requires: well-formed PC, FSA resolved in map, street present with
civic (for STREET deliveries), city present, province consistent with FSA,
country `CA`. Otherwise `is_valid=False` with the blocking flags set.
