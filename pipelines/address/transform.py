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

import pandas as pd

from . import reference as ref


_UNIT_KEYWORD_RE = re.compile(
    r"\b(APT|APARTMENT|APP|APPARTEMENT|UNIT|UNITE|SUITE|STE|BUREAU|PH|PENTHOUSE)\b\.?\s*#?\s*([0-9]+[A-Z]?(?:-[0-9]+[A-Z]?)?)",
)
_HASH_UNIT_RE = re.compile(r"#\s*([0-9]+[A-Z]?)")
# Leading "N-N Street" Canadian form: 4-123 Main St (unit 4, civic 123) or a
# civic range 123-125 Main St — disambiguated in parse_street().
_UNIT_CIVIC_RE = re.compile(r"^\s*([0-9]+[A-Z]?)\s*-\s*([0-9]+[A-Z]?)\s+(.*)$")
_SUSPECT_STREET = {"SAME AS ABOVE", "SEE ABOVE", "SEE LINE 2", "SAME"}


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
    out = {"street": "", "unit": "", "delivery_type": "STREET", "flags": []}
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

    # Pull "Apt 4" / "Unit 5" / "#4" style units out of the line.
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

    # Leading "N-N Street": either a unit-civic (4-123 = unit 4) or a civic
    # range (123-125). Heuristic: same digit-length on both sides => range
    # (keep as-is); different length => unit-civic (split the unit off).
    if out["delivery_type"] == "STREET":
        muc = _UNIT_CIVIC_RE.match(v)
        if muc:
            unit_no, civic_no, rest = muc.group(1), muc.group(2), muc.group(3)
            left_digits = re.sub(r"\D", "", unit_no)
            right_digits = re.sub(r"\D", "", civic_no)
            is_range = len(left_digits) == len(right_digits)
            if not is_range:
                if not out["unit"]:
                    out["unit"] = f"UNIT {unit_no}"
                    out["flags"].append("UNIT_EXTRACTED")
                v = f"{civic_no} {rest}".strip()

    # Standardize directionals + suffixes (token-wise). Directionals handled
    # here (before any PC OCR logic elsewhere) so FR 'O'=Ouest stays West.
    tokens = v.split(" ")
    tokens = [ref.DIRECTIONALS.get(t, t) if t in ref.DIRECTIONALS else t for t in tokens]
    tokens = [ref.STREET_SUFFIXES.get(t, t) for t in tokens]
    v = " ".join(tokens).strip()

    # Civic-number presence check (STREET deliveries only).
    if out["delivery_type"] == "STREET" and not re.match(r"^\d", v):
        out["flags"].append("NO_CIVIC")

    out["street"] = re.sub(r"\s+", " ", v).strip()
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
                   default_country: str) -> pd.Series:
    flags: list[str] = []

    # --- Country ---
    country = clean_country(row.get("country"), default_country)
    if country != "CA":
        flags.append("NON_CA_COUNTRY")

    # --- Street + unit ---
    parsed = parse_street(row.get("address_line1"))
    flags.extend(parsed["flags"])
    street = parsed["street"]
    unit = parsed["unit"] or clean_unit(row.get("address_line2"))
    delivery_type = parsed["delivery_type"]

    # --- Postal code / FSA ---
    pc_info = normalize_pc_field(row, flags)
    fsa = pc_info["fsa"]

    # --- City (source of truth: FSA for urban, full postal code for rural) ---
    city_original = ref.norm_ws(row.get("city"))
    if ref.is_null_token(city_original):
        city_original = ""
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
    province_original = clean_province(row.get("province") if "province" in row else row.get("state"))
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
        "id": row.get("id"),
        "address_line1": street,
        "address_line2": unit,
        "delivery_type": delivery_type,
        "city": city,
        "city_original": city_original,
        "province": province,
        "province_original": province_original,
        "postal_code": pc_info["pc"],
        "fsa": fsa,
        "country": country,
        "quality_flags": ",".join(dict.fromkeys(flags)),  # dedupe, keep order
        "is_valid": is_valid,
    })


def normalize_pc_field(row: pd.Series, flags: list) -> dict:
    """Normalize the postal_code column; if empty, try to recover from street/city."""
    info = ref.normalize_pc(row.get("postal_code"))
    if not info["fsa"]:
        # try to recover a PC embedded in other free-text fields
        for col in ("address_line1", "address_line2", "city"):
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
    cols = ["id", "address_line1", "address_line2", "delivery_type", "city",
            "city_original", "province", "province_original", "postal_code",
            "fsa", "country", "quality_flags", "is_valid"]
    if df.empty:
        return pd.DataFrame(columns=cols)

    out = df.apply(
        lambda r: _transform_row(r, fsa_city_map, pc_city_map, default_country), axis=1
    )

    # Drop exact duplicates on the standardized key columns.
    key = ["address_line1", "address_line2", "city", "province", "postal_code"]
    out = out.drop_duplicates(subset=key).reset_index(drop=True)
    return out[cols]
