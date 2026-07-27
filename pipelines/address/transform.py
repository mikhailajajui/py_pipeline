"""Transform step: rule-based Canadian address cleaning/standardization.

Design note
-----------
Addresses are highly structured, so the backbone is deterministic rules + the
FSA->city golden map (auditable). The postal code's FSA (first 3 chars) is the
source of truth for city and province. `parse_freeform()` remains a hook for
optional ML-assisted parsing (usaddress / libpostal) on the fuzzy tail.

Order of operations matters:
  1. normalize null tokens / whitespace / case
  2. parse street (directionals BEFORE any PC-style OCR digit fixes, so French
     'O' = Ouest = West is never turned into '0')
  3. normalize postal code + extract FSA (with OCR fixes on the PC only)
  4. overwrite city and province from the FSA (the anchor rule)
  5. compute quality flags + is_valid
"""
from __future__ import annotations

import re
from difflib import get_close_matches

import pandas as pd

from . import reference as ref


_UNIT_KEYWORD_RE = re.compile(
    r"\b(APT|APARTMENT|APP|APPARTEMENT|UNIT|UNITE|SUITE|STE|BUREAU|PH|PENTHOUSE)\b\.?\s*#?\s*([0-9]+[A-Z]?(?:-[0-9]+[A-Z]?)?)",
)
_HASH_UNIT_RE = re.compile(r"#\s*([0-9]+[A-Z]?)")
# A unit designator: a letter prefix (one or more letters, e.g. "PH") plus
# digits (PH3), digits with an optional single trailing letter (4, 123A), a
# single optional leading letter plus digits (B5), or pure letters with no
# digit at all (D, AB -- e.g. "D-99 Crestway", a lettered building/block
# designator). The civic side is always digit-led: it's a house number,
# never a unit designator.
_UNIT_TOKEN = r"(?:[A-Z]+[0-9]+[A-Z]?|[A-Z]+|[A-Z]?[0-9]+[A-Z]?)"
_CIVIC_TOKEN = r"[0-9]+[A-Z]?"
# Leading "N-N Street" Canadian form: 4-123 Main St (unit 4, civic 123),
# B5-2370 Main St (unit B5, civic 2370), D-99 Crestway (unit D, civic 99), or
# a civic range 123-125 Main St — disambiguated in parse_street().
_UNIT_CIVIC_RE = re.compile(rf"^\s*({_UNIT_TOKEN})\s*-\s*({_CIVIC_TOKEN})\s+(.*)$")
# "N-N, Street": same unit-civic hyphen form, but followed by a comma instead
# of running straight into the street name -- e.g. "1-300, Rue Goyer" (Quebec
# convention: unit 1, civic 300, Rue Goyer).
_UNIT_CIVIC_COMMA_STREET_RE = re.compile(rf"^\s*({_UNIT_TOKEN})\s*-\s*({_CIVIC_TOKEN})\s*,\s*(.*)$")
# "N, N - Street": comma-separated unit before a hyphen-separated civic-street,
# e.g. "1400, 888 - 3rd St SW" (Calgary downtown-tower convention: suite 1400
# at 888 - 3rd St SW). Checked before the plain hyphen forms above so the
# comma doesn't get treated as noise and the "888" doesn't get misread as
# the civic number's own unit-hyphen split.
_UNIT_COMMA_CIVIC_RE = re.compile(r"^\s*([0-9]+[A-Z]?)\s*,\s*([0-9]+[A-Z]?)\s*-\s*(.*)$")
# "N, Street": a bare civic number followed by a comma before the street name
# -- a common Quebec convention (e.g. "2393, Blvd des Oiseaux"). Checked last
# since it has no second number to disambiguate against.
_CIVIC_COMMA_STREET_RE = re.compile(r"^\s*([0-9]+[A-Z]?)\s*,\s*(.*)$")
# "Civic-Nth Street": the token after the hyphen is an ordinal that is itself
# the START of the street name, not a civic/unit number -- Edmonton/Calgary's
# numbered-street-grid convention, e.g. "11111-82nd Ave NW" (civic 11111 on
# 82 Avenue). Distinguished from a unit-civic split by the two-letter
# ordinal suffix stuck directly to the number with no space, which a real
# civic/unit number never has.
_CIVIC_HYPHEN_ORDINAL_STREET_RE = re.compile(r"^\s*([0-9]+[A-Z]?)\s*-\s*([0-9]+(?:ST|ND|RD|TH)\b.*)$")
# A civic number with a dangling trailing hyphen and no unit number ever
# filled in after it -- e.g. "255- Kristen Grove". Requires the hyphen to be
# followed directly by the street name (a letter), not a digit, so it can
# never misfire on a genuine "4-123 Brant St" unit-civic pair.
_CIVIC_TRAILING_HYPHEN_RE = re.compile(r"^\s*([0-9]+[A-Z]?)\s*-\s*([A-Z].*)$")
# A leading floor descriptor before the real civic number: "30th Floor - 360
# Main St" or "Third Floor, 14505 Bannister Rd SE". Ordinal can be numeric
# (30TH) or spelled out (English only for now -- no French spelled-out
# ordinal has shown up in the data yet); separator can be a hyphen, a comma,
# or nothing at all.
_ORDINAL_WORDS = ("FIRST", "SECOND", "THIRD", "FOURTH", "FIFTH", "SIXTH",
                  "SEVENTH", "EIGHTH", "NINTH", "TENTH")
_FLOOR_RE = re.compile(
    rf"^\s*(\d+(?:ST|ND|RD|TH)|{'|'.join(_ORDINAL_WORDS)})\s+"
    rf"(?:FLOOR|FLR|ETAGE|ÉTAGE)\b\.?\s*[,\-]?\s*(.*)$"
)
_SUSPECT_STREET = {"SAME AS ABOVE", "SEE ABOVE", "SEE LINE 2", "SAME"}


# Real civic ranges sit close together -- consecutive odd/even numbering on
# one block or a small duplex pair (123-125, diff 2; 44-41, diff 3). Every
# same-digit-length pair observed so far that is NOT a genuine range (a unit
# number next to an unrelated civic number) differs by hundreds or more
# (406-180 diff 226; 1007-2770 diff 1763; 4040-5005 diff 965 -- close enough
# in *relative* terms, 19%, to slip past a percentage-based cutoff, which is
# why this is a fixed gap rather than a ratio).
_CIVIC_RANGE_MAX_GAP = 20


def _is_civic_range(left: str, right: str) -> bool:
    """True if a hyphenated "N-N" pair reads as a civic range (123-125) rather
    than a unit-civic split (1007-2770 = unit 1007, civic 2770).

    Two-part heuristic: same digit-length is necessary (a range's two ends
    are civic numbers of comparable magnitude) but not sufficient on its own
    -- same-length pairs can still be a unit-civic split (see
    _CIVIC_RANGE_MAX_GAP above for real examples), so also require the two
    numbers to be within a small absolute gap of each other.
    """
    left_digits = re.sub(r"\D", "", left)
    right_digits = re.sub(r"\D", "", right)
    if not left_digits or not right_digits or len(left_digits) != len(right_digits):
        return False
    a, b = int(left_digits), int(right_digits)
    return abs(a - b) <= _CIVIC_RANGE_MAX_GAP


# ---------------------------------------------------------------------------
# Field-level cleaners
# ---------------------------------------------------------------------------
def _apply_tokens(value: str, mapping: dict) -> str:
    if not value:
        return value
    return " ".join(mapping.get(tok, tok) for tok in value.split(" "))


def _detect_delivery_type(value: str) -> str:
    for kw, tag in ref.DELIVERY_KEYWORDS.items():
        if re.search(rf"\b{re.escape(kw)}\b", value):
            return tag
    return "STREET"


def parse_street(value) -> dict:
    """Clean a street line and pull out any embedded unit.

    Returns {street, unit, delivery_type, flags:list}.
    """
    out = {"street": "", "unit": "", "delivery_type": "STREET", "flags": [],
           "civic_number": "", "street_name": ""}
    v = ref.norm_ws(value)
    v = v.replace(".", " ")
    v = re.sub(r"\s+", " ", v).strip()
    if not v:
        out["flags"].append("MISSING_STREET")
        return out

    if v in _SUSPECT_STREET:
        out["flags"].append("SUSPECT_STREET")
        out["street"] = v
        return out

    out["delivery_type"] = _detect_delivery_type(v)

    # Pull a leading floor descriptor out first ("3rd Floor, 123 Main St"),
    # so its own comma/hyphen separator doesn't get mistaken for one of the
    # civic-number forms checked further down.
    mf = _FLOOR_RE.match(v)
    if mf:
        out["unit"] = f"FLR {mf.group(1)}"
        out["flags"].append("UNIT_EXTRACTED")
        v = mf.group(2).strip()

    # Pull "Apt 4" / "Unit 5" / "#4" style units out of the line (unless a
    # floor descriptor already claimed the unit slot above).
    if not out["unit"]:
        m = _UNIT_KEYWORD_RE.search(v)
        if m:
            out["unit"] = f"{ref.SECONDARY_DESIGNATORS.get(m.group(1), m.group(1))} {m.group(2)}"
            v = (v[: m.start()] + " " + v[m.end():]).strip()
            out["flags"].append("UNIT_EXTRACTED")
        else:
            mh = _HASH_UNIT_RE.search(v)
            if mh:
                out["unit"] = f"UNIT {mh.group(1)}"
                v = (v[: mh.start()] + " " + v[mh.end():]).strip()
                out["flags"].append("UNIT_EXTRACTED")
    if out["unit"]:
        # A unit pulled from the middle/end of the line can leave a dangling
        # connector in front of the real civic number, e.g. "Suite 200 - 290
        # Main St" -> "- 290 MAIN ST". Strip it so the civic number is still
        # recognized instead of silently falling through as NO_CIVIC.
        v = re.sub(r"^[\s,\-]+", "", v)

    # A recognized civic range (123-125 Main St) legitimately has no single
    # civic number -- that's different from failing to parse one, so it must
    # not trip NO_CIVIC/is_valid=False below.
    is_recognized_range = False

    # Leading "N-N Street" / "N-N, Street" / "N, N - Street" / "N, Street"
    # forms, disambiguated, checked most-specific (two numbers) first:
    if out["delivery_type"] == "STREET":
        mucc = _UNIT_COMMA_CIVIC_RE.match(v)
        if mucc:
            unit_no, civic_no, rest = mucc.group(1), mucc.group(2), mucc.group(3)
            if not out["unit"]:
                out["unit"] = f"UNIT {unit_no}"
                out["flags"].append("UNIT_EXTRACTED")
            v = f"{civic_no} {rest}".strip()
        else:
            muhc = _UNIT_CIVIC_COMMA_STREET_RE.match(v)
            muc = muhc or _UNIT_CIVIC_RE.match(v)
            if muc:
                unit_no, civic_no, rest = muc.group(1), muc.group(2), muc.group(3)
                # Either a unit-civic (4-123 = unit 4) or a civic range
                # (123-125) -- see _is_civic_range for the heuristic.
                if _is_civic_range(unit_no, civic_no):
                    is_recognized_range = True
                    # Preserve as a range either way; just drop a stray comma
                    # if that's the form it was written in ("123-125, Main
                    # St" -> "123-125 Main St").
                    if muhc:
                        v = f"{unit_no}-{civic_no} {rest}".strip()
                else:
                    if not out["unit"]:
                        out["unit"] = f"UNIT {unit_no}"
                        out["flags"].append("UNIT_EXTRACTED")
                    v = f"{civic_no} {rest}".strip()
            else:
                mcs = _CIVIC_COMMA_STREET_RE.match(v)
                if mcs:
                    v = f"{mcs.group(1)} {mcs.group(2)}".strip()
                else:
                    mos = _CIVIC_HYPHEN_ORDINAL_STREET_RE.match(v)
                    if mos:
                        v = f"{mos.group(1)} {mos.group(2)}".strip()
                    else:
                        mth = _CIVIC_TRAILING_HYPHEN_RE.match(v)
                        if mth:
                            v = f"{mth.group(1)} {mth.group(2)}".strip()

    # Standardize directionals + suffixes (token-wise). Directionals handled
    # here (before any PC OCR logic elsewhere) so FR 'O'=Ouest stays West.
    # Shared with build_address_point_map.py so the ADDR geocode tier's
    # offline build and this runtime cleaning canonicalize identically.
    v = ref.normalize_street_for_match(v)

    out["street"] = re.sub(r"\s+", " ", v).strip()
    out["civic_number"], out["street_name"] = ref.split_civic_number(out["street"])

    # Civic-number presence check (STREET deliveries only) -- based on
    # whether a civic number was actually isolated, not on whether the raw
    # string merely starts with a digit. An ordinal like "30TH FLOOR - 360
    # Main St" or an unparsed "1-300, Rue Goyer" both start with a digit but
    # are not a real civic number; checking the string instead of the actual
    # extraction result let both silently pass as "valid" before.
    if out["delivery_type"] == "STREET" and not out["civic_number"] and not is_recognized_range:
        out["flags"].append("NO_CIVIC")

    return out


def clean_unit(value) -> str:
    v = ref.norm_ws(value)
    v = v.replace(".", " ")
    v = re.sub(r"\s+", " ", v).strip()
    if not v:
        return ""
    tokens = v.split(" ")
    if tokens[0] in ref.SECONDARY_DESIGNATORS:
        tokens[0] = ref.SECONDARY_DESIGNATORS[tokens[0]]
    return " ".join(tokens).strip()


def clean_province(value) -> str:
    v = ref.norm_ws(value)
    v = v.replace(".", "")
    if v in ref.VALID_PROVINCE_CODES:
        return v
    # Accent-insensitive lookup (Québec -> QUEBEC -> QC).
    key = ref.strip_accents(v)
    return ref.PROVINCE_NAME_TO_ABBR.get(key, ref.PROVINCE_NAME_TO_ABBR.get(v, v))


def clean_country(value, default: str = "CA") -> str:
    v = ref.norm_ws(value)
    aliases = {"CANADA": "CA", "CAN": "CA", "CA": "CA", "KANADA": "CA", "": default}
    return aliases.get(v, v)


_PROVINCE_FULL_NAMES = list(ref.PROVINCE_NAME_TO_ABBR.keys())


def _fuzzy_province(token: str) -> bool:
    """Catch a misspelled province name (e.g. 'Onrtatio' -> 'Ontario') via a
    close-match check against full province names only -- 2-letter codes
    are too short for fuzzy matching to be reliable, so those still require
    an exact hit in classify_addr2. Cutoff/length chosen and stress-tested
    against real unit strings (APT/UNIT/FLOOR/etc.) to avoid false
    positives; only the province match/no-match matters here, not which
    one, since the caller only uses this to decide the token isn't a unit.
    """
    if len(token) < 5:
        return False
    return bool(get_close_matches(token, _PROVINCE_FULL_NAMES, n=1, cutoff=0.75))


def classify_addr2(value, known_cities: set) -> tuple[str, str]:
    """Some source data puts a duplicate province, or the city itself, in
    `addr2` instead of (or as well as) a unit designator -- classify which
    one it looks like so the caller doesn't feed it straight into
    `clean_unit()`. `known_cities` is a set of `ref.city_key()`-normalized
    city names (built from the golden fsa/pc city maps) used to recognize a
    real city name; anything else falls through as a unit, same as before.

    Also recognizes the compound "CITY, PROVINCE" / "CITY PROVINCE" form
    (e.g. "Toronto ON", "Toronto, Ontario") -- a whole-string match against
    either list fails on these since neither token alone is the whole
    value, so a trailing recognized (or plausibly misspelled, e.g. "Hamilton
    Onrtatio") province is stripped and the remainder re-checked as a city.

    Returns (kind, value): kind is "PROVINCE", "CITY", "UNIT", or ""
    (blank); value is the text to actually use -- the original for
    PROVINCE/UNIT/"", or the province-stripped remainder for a compound
    CITY match (so a redundant "ON"/"Onrtatio" doesn't end up glued onto
    the city).
    """
    v = ref.norm_ws(value)
    if not v:
        return "", ""
    if clean_province(v) in ref.VALID_PROVINCE_CODES:
        return "PROVINCE", v
    if ref.city_key(v) in known_cities:
        return "CITY", v
    if _fuzzy_province(v):
        return "PROVINCE", v
    tokens = re.sub(r",", " ", v).split()
    if len(tokens) >= 2:
        last = tokens[-1]
        if clean_province(last) in ref.VALID_PROVINCE_CODES or _fuzzy_province(last):
            remainder = " ".join(tokens[:-1])
            if ref.city_key(remainder) in known_cities:
                return "CITY", remainder
    return "UNIT", v


# ---------------------------------------------------------------------------
# Optional ML hook
# ---------------------------------------------------------------------------
def parse_freeform(text: str) -> dict:
    """Hook for ML-assisted parsing (usaddress / libpostal). No-op for now."""
    return {}


# ---------------------------------------------------------------------------
# Row + DataFrame transform
# ---------------------------------------------------------------------------
def _transform_row(row: pd.Series, fsa_city_map: dict, pc_city_map: dict,
                   known_cities: set, default_country: str) -> pd.Series:
    flags: list[str] = []

    # --- Country ---
    country = clean_country(row.get("country"), default_country)
    if country != "CA":
        flags.append("NON_CA_COUNTRY")

    # --- Street + unit ---
    parsed = parse_street(row.get("addr1"))
    flags.extend(parsed["flags"])
    street = parsed["street"]
    delivery_type = parsed["delivery_type"]
    civic_number = parsed["civic_number"]
    street_name = parsed["street_name"]

    # addr2 is usually a unit/suite line, but some source data puts a
    # duplicate province or the city itself there instead -- classify it
    # before deciding whether it's safe to feed into clean_unit().
    addr2_raw = ref.norm_ws(row.get("addr2"))
    addr2_kind, addr2_value = classify_addr2(addr2_raw, known_cities)
    unit = parsed["unit"] or (clean_unit(row.get("addr2")) if addr2_kind == "UNIT" else "")

    # --- Postal code / FSA ---
    pc_info = normalize_pc_field(row, flags)
    fsa = pc_info["fsa"]

    # --- City (source of truth: FSA for urban, full postal code for rural) ---
    city_original = ref.norm_ws(row.get("addr3"))
    if ref.is_null_token(city_original):
        city_original = ""
    if addr2_kind == "CITY":
        if not city_original:
            # The real city landed in addr2, not addr3 -- recover it rather
            # than leave city blank. addr2_value has a redundant trailing
            # province already stripped (see classify_addr2).
            city_original = addr2_value
            flags.append("CITY_FROM_ADDR2")
        else:
            flags.append("CITY_DUPLICATED_IN_ADDR2")
    city = city_original
    full_pc_key = pc_info["pc"].replace(" ", "") if pc_info["pc"] else ""

    def _assign(canonical: str) -> str:
        if not city:
            flags.append("CITY_FILLED")
        elif ref.city_key(city) != ref.city_key(canonical):
            flags.append("CITY_OVERWRITTEN")
        return canonical

    # Lookup order: exact postal code (most precise) -> FSA fallback (urban only).
    if len(full_pc_key) == 6 and full_pc_key in pc_city_map:
        city = _assign(pc_city_map[full_pc_key])
        flags.append("CITY_FROM_PC")
    elif fsa and ref.is_rural_fsa(fsa):
        # Rural FSA spans many towns and the exact code wasn't found -> can't trust it.
        flags.append("RURAL_PC_UNRESOLVED")  # keep original; not trustworthy
    elif fsa and fsa in fsa_city_map:
        city = _assign(fsa_city_map[fsa])
        flags.append("CITY_FROM_FSA")
    elif fsa:
        flags.append("FSA_UNKNOWN")
    # (no fsa -> MISSING_PC/BAD_PC already flagged; city left as normalized)

    # --- Province (derive/correct from FSA) ---
    # Bronze's raw header has a trailing space ("region ") — a real quirk of
    # the source export, preserved as-is rather than normalized away.
    province_original = clean_province(row.get("region "))
    if addr2_kind == "PROVINCE":
        if not province_original:
            # The province landed in addr2 instead of the region column.
            province_original = clean_province(addr2_raw)
            flags.append("PROVINCE_FROM_ADDR2")
        else:
            flags.append("PROVINCE_DUPLICATED_IN_ADDR2")
    province = province_original
    fsa_prov = ref.province_from_fsa(fsa)
    if fsa_prov:
        if not province:
            province = fsa_prov
            flags.append("PROVINCE_FILLED")
        elif province != fsa_prov:
            # X = NT/NU ambiguity: don't fight a valid NU against derived NT
            if not (fsa_prov == "NT" and province == "NU"):
                province = fsa_prov
                flags.append("PROVINCE_CORRECTED")

    # --- Validity ---
    blocking = (
        not pc_info["valid"]
        or not street
        or (delivery_type == "STREET" and "NO_CIVIC" in flags)
        or not city
        or country != "CA"
        or "FSA_UNKNOWN" in flags
        or "RURAL_PC_UNRESOLVED" in flags
    )
    is_valid = not blocking

    return pd.Series({
        "customer_id": row.get("id"),
        "address_id": ref.address_id(street, unit, city, province, pc_info["pc"]),
        "street": street,
        "civic_number": civic_number,
        "street_name": street_name,
        "unit": unit,
        "delivery_type": delivery_type,
        "city": city,
        "city_original": city_original,
        "region": province,
        "region_original": province_original,
        "postal_code": pc_info["pc"],
        "fsa": fsa,
        "country": country,
        "quality_flags": ",".join(dict.fromkeys(flags)),  # dedupe, keep order
        "is_valid": is_valid,
    })


def normalize_pc_field(row: pd.Series, flags: list) -> dict:
    """Normalize the pc column; if empty, try to recover from street/city."""
    info = ref.normalize_pc(row.get("pc"))
    if not info["fsa"]:
        # try to recover a PC embedded in other free-text fields
        for col in ("addr1", "addr2", "addr3"):
            recovered = ref.extract_pc_from_text(ref.norm_ws(row.get(col)))
            if recovered:
                info = ref.normalize_pc(recovered)
                flags.append("PC_RELOCATED")
                break
    flags.extend(info["flags"])
    return info


def clean_addresses(df: pd.DataFrame, fsa_city_map: dict | None = None,
                    pc_city_map: dict | None = None,
                    default_country: str = "CA") -> pd.DataFrame:
    """Standardize a Canadian address DataFrame.

    Urban FSAs resolve city from `fsa_city_map`; rural FSAs (2nd char 0) resolve
    from `pc_city_map` keyed by the full 6-char postal code.
    """
    fsa_city_map = fsa_city_map or {}
    pc_city_map = pc_city_map or {}
    known_cities = {ref.city_key(v) for v in fsa_city_map.values()} | \
        {ref.city_key(v) for v in pc_city_map.values()}
    cols = ["customer_id", "address_id", "street", "civic_number", "street_name", "unit",
            "delivery_type", "city", "city_original", "region",
            "region_original", "postal_code", "fsa", "country",
            "quality_flags", "is_valid"]
    if df.empty:
        return pd.DataFrame(columns=cols)

    out = df.apply(
        lambda r: _transform_row(r, fsa_city_map, pc_city_map, known_cities, default_country), axis=1
    )

    # No address-level dedup: every customer_id survives as its own row.
    # `address_id` is the shared key for customers who genuinely share one
    # address (e.g. a law firm's registered office used by many
    # corporations) -- collapsing rows here would silently drop customer
    # records instead (see docs/address_edge_cases.md).
    return out[cols].reset_index(drop=True)
