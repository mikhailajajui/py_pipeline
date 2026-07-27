"""Canadian address reference data and low-level helpers.

Everything that is *data* (lookup tables) or *pure string logic* for Canadian
addresses lives here so `transform.py` stays a readable orchestration layer.

Postal code shape: `A1A 1A1`  ->  L D L D L D  (letter/digit alternating).
FSA = Forward Sortation Area = the first 3 characters (`A1A`).
Business rule: one FSA maps to exactly one city (the golden `fsa_city_map`).
"""
from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Optional

import pandas as pd

# ---------------------------------------------------------------------------
# Null / placeholder tokens — any of these (case-insensitive) means "empty".
# ---------------------------------------------------------------------------
NULL_TOKENS = {
    "", "NULL", "N/A", "NA", "N.A.", "NONE", "NIL", "-", "--", ".", "..",
    "UNKNOWN", "UNK", "XXX", "XX", "TBD", "TBA", "?", "??", "0",
}

# ---------------------------------------------------------------------------
# Postal-code letter/digit rules.
# Letters never used anywhere in Canadian PCs: D F I O Q U.
# Letters never used as the FIRST letter: W Z (in addition to the above).
# ---------------------------------------------------------------------------
PC_VALID_LETTERS = set("ABCEGHJKLMNPRSTVWXYZ")          # positions 3 & 5
PC_VALID_FIRST_LETTERS = set("ABCEGHJKLMNPRSTVXY")      # position 1 (no W, Z)

# OCR / typo fixes, applied per position class.
_DIGIT_FIX = {"O": "0", "I": "1", "L": "1", "S": "5", "B": "8", "Z": "2", "G": "6"}
_LETTER_FIX = {"0": "O", "1": "I", "5": "S", "8": "B", "2": "Z", "6": "G"}

_PC_ANY_RE = re.compile(r"[A-Za-z0-9]")
_PC_IN_TEXT_RE = re.compile(r"[A-Za-z]\d[A-Za-z]\s?\d[A-Za-z]\d")

# ---------------------------------------------------------------------------
# FSA first letter -> province/territory.  X = NT or NU (ambiguous by letter).
# ---------------------------------------------------------------------------
PROVINCE_BY_FSA_LETTER = {
    "A": "NL", "B": "NS", "C": "PE", "E": "NB",
    "G": "QC", "H": "QC", "J": "QC",
    "K": "ON", "L": "ON", "M": "ON", "N": "ON", "P": "ON",
    "R": "MB", "S": "SK", "T": "AB", "V": "BC",
    "X": "NT",  # NT/NU share X; default NT, may be refined by fsa map
    "Y": "YT",
}

# Province/territory names (EN + FR) -> 2-letter code.
PROVINCE_NAME_TO_ABBR = {
    "NEWFOUNDLAND": "NL", "NEWFOUNDLAND AND LABRADOR": "NL", "TERRE-NEUVE": "NL",
    "TERRE-NEUVE-ET-LABRADOR": "NL",
    "NOVA SCOTIA": "NS", "NOUVELLE-ECOSSE": "NS", "NOUVELLE ECOSSE": "NS",
    "PRINCE EDWARD ISLAND": "PE", "ILE-DU-PRINCE-EDOUARD": "PE",
    "NEW BRUNSWICK": "NB", "NOUVEAU-BRUNSWICK": "NB", "NOUVEAU BRUNSWICK": "NB",
    "QUEBEC": "QC",
    "ONTARIO": "ON",
    "MANITOBA": "MB",
    "SASKATCHEWAN": "SK",
    "ALBERTA": "AB",
    "BRITISH COLUMBIA": "BC", "COLOMBIE-BRITANNIQUE": "BC",
    "YUKON": "YT",
    "NORTHWEST TERRITORIES": "NT", "TERRITOIRES DU NORD-OUEST": "NT",
    "NUNAVUT": "NU",
}
VALID_PROVINCE_CODES = set(PROVINCE_BY_FSA_LETTER.values()) | {"NU"}

# ---------------------------------------------------------------------------
# Street suffixes (EN + FR) -> canonical Canada Post abbreviation.
# ---------------------------------------------------------------------------
STREET_SUFFIXES = {
    "STREET": "ST", "ST": "ST",
    "AVENUE": "AVE", "AVE": "AVE", "AV": "AVE",
    "BOULEVARD": "BLVD", "BLVD": "BLVD", "BOUL": "BLVD",
    "ROAD": "RD", "RD": "RD",
    "DRIVE": "DR", "DR": "DR",
    "LANE": "LANE", "LN": "LANE",
    "COURT": "CRT", "CRT": "CRT", "CT": "CRT",
    "CRESCENT": "CRES", "CRES": "CRES", "CR": "CRES",
    "PLACE": "PL", "PL": "PL",
    "HIGHWAY": "HWY", "HWY": "HWY",
    "PARKWAY": "PKWY", "PKWY": "PKWY",
    "TERRACE": "TERR", "TERR": "TERR",
    "CIRCLE": "CIR", "CIR": "CIR",
    "TRAIL": "TRAIL",
    "WAY": "WAY",
    # French
    "RUE": "RUE",
    "CHEMIN": "CH", "CH": "CH",
    "MONTEE": "MONTEE",
    "RANG": "RANG",
    "CROISSANT": "CROIS", "CROIS": "CROIS",
}

# Directionals (EN + FR).  NOTE: French "O"/"OUEST" = West -> canonical "W".
DIRECTIONALS = {
    "NORTH": "N", "N": "N", "NORD": "N",
    "SOUTH": "S", "S": "S", "SUD": "S",
    "EAST": "E", "E": "E", "EST": "E",
    "WEST": "W", "W": "W", "OUEST": "W", "O": "W",
    "NORTHEAST": "NE", "NE": "NE", "NORD-EST": "NE",
    "NORTHWEST": "NW", "NW": "NW", "NORD-OUEST": "NW",
    "SOUTHEAST": "SE", "SE": "SE", "SUD-EST": "SE",
    "SOUTHWEST": "SW", "SW": "SW", "SUD-OUEST": "SW",
}
_DIRECTIONAL_OUTPUTS = set(DIRECTIONALS.values())

# Secondary-unit designators (EN + FR) -> canonical.
SECONDARY_DESIGNATORS = {
    "APT": "APT", "APARTMENT": "APT", "APP": "APT", "APPARTEMENT": "APT",
    "UNIT": "UNIT", "UNITE": "UNIT",
    "SUITE": "STE", "STE": "STE", "BUREAU": "STE",
    "PH": "PH", "PENTHOUSE": "PH",
    "#": "UNIT",
}

# Delivery-mode keywords -> delivery_type tag.
DELIVERY_KEYWORDS = {
    "PO BOX": "POBOX", "P.O. BOX": "POBOX", "POBOX": "POBOX", "BOX": "POBOX",
    "CP": "POBOX", "CASE POSTALE": "POBOX",
    "RR": "RR", "R.R.": "RR", "RURAL ROUTE": "RR",
    "GENERAL DELIVERY": "GD", "GD": "GD", "POSTE RESTANTE": "GD",
}

_WS_RE = re.compile(r"\s+")
_PUNK_RE = re.compile(r"[.,]+")
_CIVIC_RE = re.compile(r"^(\d+[A-Z]?)\s+(.*)$")
_KEY_CLEAN_RE = re.compile(r"[^A-Z0-9]")


# ---------------------------------------------------------------------------
# Generic string helpers
# ---------------------------------------------------------------------------
def is_null_token(value) -> bool:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return True
    return str(value).strip().upper() in NULL_TOKENS


def norm_ws(value) -> str:
    """Collapse whitespace (incl. NBSP/tabs/newlines), strip, uppercase.

    Null tokens -> ''.
    """
    if is_null_token(value):
        return ""
    text = str(value).replace(" ", " ")
    return _WS_RE.sub(" ", text).strip().upper()


def strip_accents(value: str) -> str:
    """Remove diacritics for accent-insensitive matching/clustering."""
    nfkd = unicodedata.normalize("NFKD", value)
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def city_key(value) -> str:
    """Normalized, accent-insensitive key used to cluster city spellings."""
    v = norm_ws(value)
    v = strip_accents(v)
    v = _PUNK_RE.sub("", v)
    v = v.replace("-", " ")
    return _WS_RE.sub(" ", v).strip()


# ---------------------------------------------------------------------------
# Street-name matching (shared by transform.parse_street and
# build_address_point_map, so the offline build and the runtime lookup
# canonicalize suffixes/directionals identically -- otherwise an ADDR-tier
# geocode match would silently never fire).
# ---------------------------------------------------------------------------
def normalize_street_for_match(value) -> str:
    """Canonicalize a street name: directionals + suffixes -> abbreviation.

    Idempotent (already-canonical input maps to itself), so it is safe to
    call on both a raw OpenAddresses street field and an already-normalized
    one.
    """
    v = norm_ws(value)
    if not v:
        return ""
    v = v.replace(".", " ")
    v = _WS_RE.sub(" ", v).strip()
    if not v:
        return ""
    tokens = v.split(" ")
    tokens = [DIRECTIONALS.get(t, t) if t in DIRECTIONALS else t for t in tokens]
    tokens = [STREET_SUFFIXES.get(t, t) for t in tokens]
    return " ".join(tokens).strip()


def split_civic_number(street: str) -> tuple[str, str]:
    """Split a normalized 'street' string into (civic_number, street_name).

    `street` is the already-cleaned combined form `parse_street` produces
    (e.g. '123 N BRANT ST'). Returns ('', street) when there is no leading
    civic number (e.g. a PO Box line).
    """
    m = _CIVIC_RE.match(street or "")
    if not m:
        return "", street or ""
    return m.group(1), m.group(2)


def address_match_key(postal_code, civic_number, street_name) -> str:
    """Composite key for the address-level (ADDR tier) geocode lookup.

    Empty when any component is missing -- callers must treat that as "no
    match", not look it up (an empty key would collide across unrelated rows).
    """
    pc = pc_key(postal_code)
    civic = _KEY_CLEAN_RE.sub("", str(civic_number or "").upper())
    street = normalize_street_for_match(street_name)
    if len(pc) != 6 or not civic or not street:
        return ""
    return f"{pc}|{civic}|{street}"


def on_address_match_key(city, civic_number, street_name) -> str:
    """Composite key for the Ontario-supplement (ON_ADDR tier) geocode lookup.

    Same idea as `address_match_key`, but keyed by city instead of postal
    code -- built for `data/ODA_ON_v1.csv` (the ODA/Ontario address-points
    dump), whose `postal_code` column is populated on only ~4% of rows (vs
    ~99.9% for the OpenAddresses dump `address_match_key` is built from), so a
    full 6-char postal code can't anchor this one. `city` is expected to
    already be the *cleaned* city (post pc/fsa-map overwrite), since that's
    what both sides of the join use. Empty when any component is missing --
    callers must treat that as "no match".
    """
    city_k = city_key(city)
    civic = _KEY_CLEAN_RE.sub("", str(civic_number or "").upper())
    street = normalize_street_for_match(street_name)
    if not city_k or not civic or not street:
        return ""
    return f"{city_k}|{civic}|{street}"


# ---------------------------------------------------------------------------
# Postal-code helpers
# ---------------------------------------------------------------------------
def ocr_fix_pc(raw6: str) -> tuple[str, bool]:
    """Fix OCR confusions in a 6-char alphanumeric PC body using position class.

    Returns (fixed, changed). `raw6` must already be uppercased and stripped of
    non-alphanumerics (length 6). Positions 0,2,4 = letters; 1,3,5 = digits.
    """
    chars = list(raw6)
    changed = False
    for i, ch in enumerate(chars):
        if i % 2 == 0:  # letter position
            if ch.isdigit() and ch in _LETTER_FIX:
                chars[i] = _LETTER_FIX[ch]
                changed = True
        else:  # digit position
            if ch.isalpha() and ch in _DIGIT_FIX:
                chars[i] = _DIGIT_FIX[ch]
                changed = True
    return "".join(chars), changed


def normalize_pc(value) -> dict:
    """Normalize a Canadian postal code.

    Returns dict: {pc, fsa, valid, autocorrected, bad_ldu, flags:list}.
    - pc: canonical 'A1A 1A1' when derivable, else best-effort/''.
    - fsa: first 3 chars when they form a valid FSA, else ''.
    """
    result = {"pc": "", "fsa": "", "valid": False, "autocorrected": False,
              "bad_ldu": False, "flags": []}

    v = norm_ws(value)
    if not v:
        result["flags"].append("MISSING_PC")
        return result

    body = "".join(_PC_ANY_RE.findall(v))
    if len(body) != 6:
        result["flags"].append("BAD_PC_FORMAT")
        # still try to salvage an FSA from the first 3 usable chars
        fsa_try = _try_fsa(body[:3]) if len(body) >= 3 else ""
        result["fsa"] = fsa_try
        if not fsa_try:
            return result
        result["pc"] = body  # keep raw-ish for audit
        return result

    fixed, changed = ocr_fix_pc(body)
    result["autocorrected"] = changed
    if changed:
        result["flags"].append("PC_AUTOCORRECTED")

    fsa = fixed[:3]
    ldu = fixed[3:]
    fsa_ok = _fsa_valid(fsa)
    ldu_ok = ldu[0].isdigit() and ldu[1].isalpha() and ldu[2].isdigit() and ldu[1] in PC_VALID_LETTERS

    if fsa_ok:
        result["fsa"] = fsa
    else:
        result["flags"].append("BAD_PC_FORMAT")

    if fsa_ok and not ldu_ok:
        result["bad_ldu"] = True
        result["flags"].append("BAD_LDU")

    if fsa_ok and ldu_ok:
        result["pc"] = f"{fsa} {ldu}"
        result["valid"] = True
    elif fsa_ok:
        result["pc"] = f"{fsa} {ldu}"  # keep the (bad) ldu visible, but not "valid"

    return result


def _fsa_valid(fsa: str) -> bool:
    if len(fsa) != 3:
        return False
    return (
        fsa[0] in PC_VALID_FIRST_LETTERS
        and fsa[1].isdigit()
        and fsa[2] in PC_VALID_LETTERS
    )


def _try_fsa(chunk: str) -> str:
    if len(chunk) < 3:
        return ""
    fixed, _ = ocr_fix_pc((chunk + "000")[:6])
    fsa = fixed[:3]
    return fsa if _fsa_valid(fsa) else ""


def extract_pc_from_text(text: str) -> Optional[str]:
    """Find a postal code embedded inside free text; return canonical or None."""
    if not text:
        return None
    m = _PC_IN_TEXT_RE.search(text.upper())
    if not m:
        return None
    norm = normalize_pc(m.group(0))
    return norm["pc"] or None


def province_from_fsa(fsa: str) -> str:
    if not fsa:
        return ""
    return PROVINCE_BY_FSA_LETTER.get(fsa[0], "")


def is_rural_fsa(fsa: str) -> bool:
    """Rural FSAs have '0' as their second character and span many towns,
    so they cannot be resolved to a single city from the FSA alone."""
    return len(fsa) == 3 and fsa[1] == "0"


def pc_key(postcode) -> str:
    """Normalized postal-code key: uppercased, non-alphanumerics removed."""
    return re.sub(r"[^A-Z0-9]", "", str(postcode).upper())


def pc_hash(postcode) -> str:
    """Deterministic 16-hex-char id for a postal code (mirrors source style).

    Stable across processes (uses sha1, not Python's salted hash()). This is a
    surrogate id only — the normalized postal code is the real lookup key.
    """
    return hashlib.sha1(pc_key(postcode).encode("utf-8")).hexdigest()[:16]


def address_id(street: str, unit: str, city: str, region: str, postal_code: str) -> str:
    """Deterministic 16-hex-char id for a standardized address.

    Two customer rows produce the same id iff they collapse to the same
    standardized (street, unit, city, region, postal_code) -- this is the
    shared key customers at one real-world location (e.g. a law firm's
    registered office used by many corporations) join on. Computed from
    already-cleaned fields, so no further normalization here beyond a
    defensive upper/strip (mirrors `pc_hash`'s style).
    """
    key = "|".join(str(part or "").strip().upper()
                   for part in (street, unit, city, region, postal_code))
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# Golden reference tables: pure DataFrame -> dict converters, plus thin
# DB-reading wrappers around them. Kept separate so a DB-free caller (e.g. a
# research notebook that builds these DataFrames straight from OpenAddresses,
# with no database at all) uses the exact same conversion logic as the live
# pipeline instead of a second, drifting copy of it.
# ---------------------------------------------------------------------------
def fsa_city_map_from_df(df: pd.DataFrame) -> dict:
    """{fsa -> canonical_city} from a `fsa_city_map`-shaped DataFrame."""
    if df.empty or "fsa" not in df.columns or "city" not in df.columns:
        return {}
    return {
        str(r["fsa"]).strip().upper(): str(r["city"]).strip()
        for _, r in df.iterrows()
        if str(r.get("fsa", "")).strip()
    }


def pc_city_map_from_df(df: pd.DataFrame) -> dict:
    """{full-6-char-postal-code -> city} from a `pc_city_map`-shaped DataFrame."""
    if df.empty or "postal_code" not in df.columns or "city" not in df.columns:
        return {}
    return {
        pc_key(r["postal_code"]): str(r["city"]).strip()
        for _, r in df.iterrows()
        if str(r.get("postal_code", "")).strip()
    }


def point_map_from_df(df: pd.DataFrame, key_col: str, key_fn) -> dict:
    """{key -> (latitude, longitude, radius_m)} from a point-map-shaped DataFrame.

    Built with zip() rather than iterrows(): these tables run to ~900k rows and
    iterrows() costs a minute of pipeline start-up on its own.
    """
    needed = {key_col, "latitude", "longitude"}
    if df.empty or not needed.issubset(df.columns):
        return {}
    radius = df["radius_m"] if "radius_m" in df.columns else pd.Series(0, index=df.index)
    return {
        key_fn(k): (lat, lon, int(r) if pd.notna(r) else 0)
        for k, lat, lon, r in zip(df[key_col], df["latitude"], df["longitude"], radius)
        if str(k).strip() and pd.notna(lat) and pd.notna(lon)
    }


def address_point_map_from_df(df: pd.DataFrame) -> dict:
    """{address_match_key -> (lat, lon, radius_m)} from an `address_point_map`-shaped
    DataFrame. Composite key (postal_code, civic_number, street_key), so it can't
    reuse `point_map_from_df`'s single-column key_fn."""
    needed = {"postal_code", "civic_number", "street_key", "latitude", "longitude"}
    if df.empty or not needed.issubset(df.columns):
        return {}
    radius = df["radius_m"] if "radius_m" in df.columns else pd.Series(0, index=df.index)
    out = {}
    for pc, civic, street, lat, lon, r in zip(
        df["postal_code"], df["civic_number"], df["street_key"],
        df["latitude"], df["longitude"], radius,
    ):
        if pd.isna(lat) or pd.isna(lon):
            continue
        key = address_match_key(pc, civic, street)
        if key:
            out[key] = (lat, lon, int(r) if pd.notna(r) else 0)
    return out


def load_fsa_city_map(db, table: str, schema: Optional[str]) -> dict:
    """Load {fsa -> canonical_city} from the golden table. Empty if absent."""
    try:
        df = db.read_table(table, schema=schema)
    except Exception:
        return {}
    return fsa_city_map_from_df(df)


def load_pc_city_map(db, table: str, schema: Optional[str]) -> dict:
    """Load {full-6-char-postal-code -> city} (primary lookup). Empty if absent."""
    try:
        df = db.read_table(table, schema=schema)
    except Exception:
        return {}
    return pc_city_map_from_df(df)


def load_pc_point_map(db, table: str, schema: Optional[str]) -> dict:
    """Load {full-6-char-postal-code -> (lat, lon, radius_m)} (primary geocode)."""
    try:
        df = db.read_table(table, schema=schema)
    except Exception:
        return {}
    return point_map_from_df(df, "postal_code", pc_key)


def load_fsa_point_map(db, table: str, schema: Optional[str]) -> dict:
    """Load {fsa -> (lat, lon, radius_m)} (fallback geocode)."""
    try:
        df = db.read_table(table, schema=schema)
    except Exception:
        return {}
    return point_map_from_df(df, "fsa", lambda k: str(k).strip().upper())


def load_address_point_map(db, table: str, schema: Optional[str]) -> dict:
    """Load {address_match_key -> (lat, lon, radius_m)} (most precise geocode)."""
    try:
        df = db.read_table(table, schema=schema)
    except Exception:
        return {}
    return address_point_map_from_df(df)


def on_address_point_map_from_df(df: pd.DataFrame) -> dict:
    """{on_address_match_key -> (lat, lon, radius_m)} from an
    `on_address_point_map`-shaped DataFrame (city_key, civic_number,
    street_key) -- the Ontario-only ODA supplement built by
    `build_on_address_point_map.py`. Composite key, like
    `address_point_map_from_df`, so it can't reuse `point_map_from_df`'s
    single-column key_fn."""
    needed = {"city_key", "civic_number", "street_key", "latitude", "longitude"}
    if df.empty or not needed.issubset(df.columns):
        return {}
    radius = df["radius_m"] if "radius_m" in df.columns else pd.Series(0, index=df.index)
    out = {}
    for city, civic, street, lat, lon, r in zip(
        df["city_key"], df["civic_number"], df["street_key"],
        df["latitude"], df["longitude"], radius,
    ):
        if pd.isna(lat) or pd.isna(lon):
            continue
        key = on_address_match_key(city, civic, street)
        if key:
            out[key] = (lat, lon, int(r) if pd.notna(r) else 0)
    return out


def load_on_address_point_map(db, table: str, schema: Optional[str]) -> dict:
    """Load {on_address_match_key -> (lat, lon, radius_m)} (Ontario civic-address
    supplement from ODA; empty if absent or not yet built)."""
    try:
        df = db.read_table(table, schema=schema)
    except Exception:
        return {}
    return on_address_point_map_from_df(df)
