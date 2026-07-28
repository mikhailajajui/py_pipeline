"""Extend `data/bronze/org_messy_sample.csv` with real addresses, deliberately broken.

The hand-collected sample is 200 rows and every defect appears once or twice,
which is too thin to exercise the transform. This script samples *real* Canadian
addresses out of the OpenAddresses countrywide dump and re-types each one the way
a human would get it wrong — one defect case per row.

Because the addresses are real, a generated row is checkable: the street, city,
province and postal code genuinely belong together, so when the transform
recovers `TORONTO / M5V 2T6` from `tornoto / m5v2t6` you know it got the right
answer and not just a plausible one.

Source: `data/ca/countrywide-addresses-country.geojson` (~5 GB, gitignored —
download separately). Rather than stream all of it, this seeks to random byte
offsets and reads the line that follows, which samples the whole country in
seconds. Sampled properties are `number / street / unit / city / region /
postcode`, all populated on ~99% of features.

Schema (unchanged, 6 columns):

    user_id,addr1,addr2,addr3,region,countryType

There is no `pc` column, so the postal code has to be glued onto one of the six
fields — or dropped. Which one is itself a defect case.

New `user_id`s continue from the highest already in the file (U0200 -> U0201), so
appending twice never collides.

A labels sidecar (`org_messy_sample_labels.csv`, joins on `user_id`, `;`-separated
tokens) records the case each row exercises. Tokens reuse the
`seed_bronze_labels.csv` vocabulary — `pc_missing_space`, `ws_internal_double`,
`case_all_caps`, `a1_has_unit`, `city_has_prov_or_pc`, ... — plus tokens for the
defects only this file has (country garbage, self-referencing fields, field
shifts). Only generated rows get labels; the original 200 stay unlabelled.

Usage:
    python gen_messy_sample.py                        # ~5 rows per case, appended
    python gen_messy_sample.py --per-case 20          # 20 rows per case
    python gen_messy_sample.py --rows 300 --seed 7    # random case mix instead
    python gen_messy_sample.py --rows 20 --dry-run    # preview, write nothing
    python gen_messy_sample.py --rows 100 --out data/bronze/extra.csv
    python gen_messy_sample.py --list-cases
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import json
import os
import random
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from config.settings import ROOT_DIR


def _load_module(name: str, path: Path):
    """Import a module straight from its file, skipping the package __init__.

    `pipelines/__init__` and `utils/__init__` both pull in `utils.database`, which
    imports the SQL Server driver. Generating a CSV needs neither, so this script
    reaches for the two modules it actually wants and stays runnable with just
    pandas + python-dotenv installed.
    """
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ref = _load_module("_oa_reference", ROOT_DIR / "pipelines" / "address" / "reference.py")
log = _load_module("_oa_logger", ROOT_DIR / "utils" / "logger.py").get_logger("gen_messy")

DEFAULT_SOURCE = ROOT_DIR / "data" / "ca" / "countrywide-addresses-country.geojson"
SAMPLE_FILE = "data/bronze/org_messy_sample.csv"
COLUMNS = ["user_id", "addr1", "addr2", "addr3", "region", "countryType"]

# Province code -> full name, inverted from the map the transform already uses so
# the two stay in step. First spelling wins (the English one).
PROV_FULL = {}
for _name, _abbr in ref.PROVINCE_NAME_TO_ABBR.items():
    PROV_FULL.setdefault(_abbr, _name.title())

# Canonical abbreviation -> spelled-out form, for the "someone typed it out" case.
SUFFIX_EXPANDED = {
    "ST": "Street", "AVE": "Avenue", "RD": "Road", "BLVD": "Boulevard",
    "DR": "Drive", "LANE": "Lane", "CRT": "Court", "CRES": "Crescent",
    "PL": "Place", "HWY": "Highway", "PKWY": "Parkway", "TERR": "Terrace",
    "CIR": "Circle", "CH": "Chemin",
}

PROV_TYPOS = {
    "ON": ["Ont", "Ont.", "ONT", "Ontarion", "on"],
    "QC": ["PQ", "Que", "Que.", "Quebeck", "qc"],
    "BC": ["B.C.", "bc", "Brit Columbia"],
    "AB": ["Alta", "Alta.", "ab"],
    "NS": ["N.S.", "ns"],
    "NB": ["N.B.", "nb"],
    "MB": ["Man", "man"],
    "SK": ["Sask", "sask"],
    "NL": ["Nfld", "NF", "Nfld."],
    "PE": ["PEI", "P.E.I."],
    "YT": ["Yuk", "YK"],
    "NT": ["NWT", "N.W.T."],
    "NU": ["Nvt"],
}

COUNTRY_OK = ["canada", "Canada", "CANADA", "CAN", "ca", "CA", "Can."]
COUNTRY_TYPOS = ["canda", "Canadá", "CANDA", "canad", "Canadian", "CDN"]
COUNTRY_WRONG = ["USA", "united states", "US", "international", "intl", "Other", ""]

FIRST_NAMES = [
    "John", "Jane", "Robert", "Mary", "Amrit", "Wei", "Liam", "Emily", "Minh",
    "Isabella", "Gurpreet", "Ahmed", "Priya", "David", "Fatima", "Sophie",
    "Grace", "Raj", "James", "Anna", "Yuki", "William", "Olivia", "Noah",
    "Ravi", "Elena", "Amara", "Kelly", "Hiroshi", "Lucia", "Chidi", "Marie",
]
LAST_NAMES = [
    "Smith", "Doe", "Lee", "Patel", "Chen", "Murphy", "O'Brien", "Tremblay",
    "Wong", "Singh", "Hassan", "Sharma", "Kim", "Al-Sayed", "Martin", "Nguyen",
    "Rossi", "White", "Zhang", "Kumar", "Petrov", "Okafor", "Lam", "Gagnon",
    "MacDonald", "Roy", "Bouchard", "Cote", "Leblanc", "Fortin",
]
COMPANIES = [
    "ACME Corp", "Sunrise Bakery Ltd", "Widgets Co", "Some Company Inc.",
    "Company XYZ Ltd", "Northern Logistics Inc", "Maple Holdings Ltd",
    "1234567 Ontario Inc.", "Pinewood Services Corp", "Gestion Tremblay Inc.",
    "Company: Widgets Co", "Blue Heron Consulting",
]
TITLES = ["Dr.", "MR", "MRS", "Mr.", "Ms.", "Prof.", "Mme"]

NOTES = [
    "no fixed address", "call before delivery", "see passport", "Home",
    "hold at depot", "do not mail", "address on file", "TBD", "n/a - see notes",
]
SELF_REFS = ["see above", "see below", "see addr2", "same as addr1", "SEE ABOVE", "same as above"]
NULL_TOKENS = ["N/A", "n/a", "xxx", "XXX", ".", "-", "test", "asdf", "none", "NULL", "0"]

UNIT_WORDS = ["Apt", "Apt.", "Unit", "Suite", "Ste", "unit", "apt", "#"]
FLOORS = ["3rd floor", "2nd Floor", "Ground Floor", "PH", "Basement"]
NON_STREET = ["PO BOX 123", "P.O. Box 4400", "RR 2", "GENERAL DELIVERY", "Rural Route 3", "CP 250"]

_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)     # letter runs, accents included
_FLOAT_CIVIC_RE = re.compile(r"^(\d+)\.0(?=\s|$)")
_CIVIC_WITH_UNIT_RE = re.compile(r"^(\d+)\s+([A-Z])$", re.IGNORECASE)


# --------------------------------------------------------------------------
# Sampling real addresses
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class RealAddress:
    """One well-formed address lifted from OpenAddresses."""
    civic: str
    street: str
    unit: str
    city: str
    prov: str
    pc: str

    @property
    def prov_full(self) -> str:
        return PROV_FULL.get(self.prov, self.prov)


def _titlecase_street(raw: str) -> str:
    """`Sonoma CRT` / `West Royal WAY NW` -> `Sonoma Crt` / `West Royal Way NW`.

    OpenAddresses upper-cases the suffix. Directionals stay upper (`NW`), because
    that is how Canada Post writes them and how the file's own rows read.
    """
    out = []
    for tok in raw.split():
        if tok.upper() in ref._DIRECTIONAL_OUTPUTS and len(tok) <= 2:
            out.append(tok.upper())
        elif tok.isupper() and tok.isalpha():
            out.append(tok.capitalize())
        else:
            out.append(tok)
    return " ".join(out)


def _titlecase_city(raw: str) -> str:
    """`ST. JOHN'S` -> `St. John's`, `L'ÎLE-BIZARD` -> `L'Île-Bizard`.

    `str.title()` gets both wrong (`St. John'S`, `D'Howard`). A single letter
    after an apostrophe is an English possessive and stays lower; a longer run
    is a French elided article and gets capitalized.
    """
    def fix(m: re.Match) -> str:
        word = m.group(0)
        preceded_by_apostrophe = m.start() > 0 and raw[m.start() - 1] in "'’"
        if preceded_by_apostrophe and len(word) == 1:
            return word.lower()
        return word.capitalize()

    return _WORD_RE.sub(fix, raw.lower())


def _clean_civic(raw: str) -> tuple[str, str]:
    """`2525.0 B` -> civic `2525`, unit `B`.

    ~1.3% of civic numbers in the dump were floated somewhere upstream, and a
    fair few carry the unit letter merged into the same field. Both are source
    artifacts rather than anything a human typed, so the number is un-floated
    and a trailing standalone letter is handed back as the unit it actually is
    — leaving it attached produces streets like `A Ellice Rue`.
    """
    value = _FLOAT_CIVIC_RE.sub(r"\1", raw).strip()
    m = _CIVIC_WITH_UNIT_RE.match(value)
    if m:
        return m.group(1), m.group(2)
    return value, ""


def sample_real_addresses(source: Path, count: int, rng: random.Random) -> list[RealAddress]:
    """Pull `count` distinct addresses by seeking to random offsets in the dump.

    A seek lands mid-line, so the partial line is discarded and the next whole one
    is used. That biases very slightly toward long lines, which is irrelevant here.
    """
    size = os.path.getsize(source)
    if size < 4096:
        raise ValueError(f"{source} looks truncated ({size} bytes)")

    seen: set[tuple] = set()
    out: list[RealAddress] = []
    # Cap the attempts so a source full of unusable rows can't spin forever.
    attempts = 0
    max_attempts = max(count * 40, 2000)

    with open(source, "rb") as fh:
        while len(out) < count and attempts < max_attempts:
            attempts += 1
            fh.seek(rng.randrange(0, size - 2048))
            fh.readline()                       # discard the partial line
            line = fh.readline().decode("utf-8", errors="replace").strip()
            if not line:
                continue
            try:
                props = json.loads(line)["properties"]
            except (ValueError, KeyError, TypeError):
                continue

            civic = str(props.get("number", "")).strip()
            street = str(props.get("street", "")).strip()
            city = str(props.get("city", "")).strip()
            prov = str(props.get("region", "")).strip().upper()
            pc = ref.pc_key(props.get("postcode", ""))

            if not (civic and street and city):
                continue
            if prov not in ref.VALID_PROVINCE_CODES:
                continue
            if len(pc) != 6 or not ref._fsa_valid(pc[:3]):
                continue
            # The postal code decides the province; drop rows where the source
            # disagrees with itself, so injected conflicts stay the only ones.
            if ref.province_from_fsa(pc[:3]) != prov:
                continue

            key = (civic, street, pc)
            if key in seen:
                continue
            seen.add(key)

            civic_clean, civic_unit = _clean_civic(civic)
            out.append(RealAddress(
                civic=civic_clean,
                street=_titlecase_street(street),
                unit=str(props.get("unit", "")).strip() or civic_unit,
                city=_titlecase_city(city),
                prov=prov,
                pc=f"{pc[:3]} {pc[3:]}",
            ))

    if len(out) < count:
        log.warning("Wanted %d addresses, sampled %d after %d attempts.",
                    count, len(out), attempts)
    return out


# --------------------------------------------------------------------------
# The row under construction
# --------------------------------------------------------------------------

@dataclass
class Base:
    """Address components mid-mangling, before they are laid into the columns."""
    street: str                 # "123 Maple Ave"
    unit: str                   # "4" or ""
    city: str                   # "Toronto"
    prov: str                   # "ON"
    prov_full: str              # "Ontario"
    pc: str                     # "M5V 2T6"
    name: str = ""              # person/company squatting in addr1
    layout: str = "standard"
    pc_slot: str = "city"       # city | region | a1 | a2 | none
    country: str = ""
    unit_is_phrase: bool = False  # unit is already prose ("3rd floor"), don't prefix it


@dataclass
class Row:
    user_id: str
    addr1: str = ""
    addr2: str = ""
    addr3: str = ""
    region: str = ""
    country: str = ""
    case: str = ""
    defects: list[str] = field(default_factory=list)
    # --- ground truth: the real address this row was broken from ------------
    true_city: str = ""
    true_prov: str = ""
    true_pc: str = ""
    # Street truth is only asserted for cases that leave the street intact —
    # `no_civic` and `po_box` damage it on purpose, so there is nothing to match.
    true_civic: str = ""
    true_street: str = ""
    # What a correct cleaner should do with this row:
    #   clean    -> resolve to true_city / true_prov / true_pc
    #   conflict -> the postal code and the city deliberately disagree; the
    #               right answer is to flag it, not to silently pick a side
    #   invalid  -> no recoverable address here at all; must be rejected
    expect: str = "clean"

    def mark(self, *tokens: str) -> None:
        for t in tokens:
            if t not in self.defects:
                self.defects.append(t)

    def as_record(self) -> dict[str, str]:
        return {"user_id": self.user_id, "addr1": self.addr1, "addr2": self.addr2,
                "addr3": self.addr3, "region": self.region, "countryType": self.country}


def _unit_text(rng: random.Random, base: Base) -> str:
    """`4` -> `Apt 4` / `#4` / `Unit 4`, the way it appears in its own field."""
    if not base.unit:
        return ""
    if base.unit_is_phrase:
        return base.unit
    word = rng.choice(UNIT_WORDS)
    return f"{word}{'' if word == '#' else ' '}{base.unit}"


def _person(rng: random.Random, row: Row) -> str:
    r = rng.random()
    if r < 0.22:
        row.mark("a1_is_company")
        return rng.choice(COMPANIES)
    first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
    if r < 0.45:
        row.mark("a1_is_name", "name_last_first")
        return f"{last}, {first}"          # the comma forces CSV quoting
    if r < 0.55:
        row.mark("a1_is_name", "name_has_title")
        return f"{rng.choice(TITLES)} {first} {last}"
    row.mark("a1_is_name")
    return f"{first} {last}"


def _typo(rng: random.Random, word: str) -> str:
    """One realistic keyboard slip: transpose, drop, double, or swap a letter."""
    if len(word) < 4:
        return word
    i = rng.randrange(1, len(word) - 1)
    op = rng.choice(["transpose", "drop", "double", "swap"])
    if op == "transpose":
        return word[:i] + word[i + 1] + word[i] + word[i + 2:]
    if op == "drop":
        return word[:i] + word[i + 1:]
    if op == "double":
        return word[:i] + word[i] + word[i:]
    neighbours = {"a": "s", "e": "r", "i": "o", "o": "i", "u": "y", "s": "a",
                  "t": "r", "n": "m", "m": "n", "r": "t", "l": "k", "c": "v"}
    ch = word[i].lower()
    return word[:i] + neighbours.get(ch, ch) + word[i + 1:] if ch in neighbours else word


def _city_typo(rng: random.Random, city: str) -> str:
    """Misspell the longest token so the result still looks like the city."""
    parts = city.split()
    idx = max(range(len(parts)), key=lambda i: len(parts[i]))
    parts[idx] = _typo(rng, parts[idx])
    return " ".join(parts)


def _assemble(rng: random.Random, base: Base, row: Row) -> None:
    """Place the postal code, then lay the components into the six columns."""
    street, city, region = base.street, base.city, base.prov
    unit_text = _unit_text(rng, base)

    # The control row is not "defective" for putting the PC in the only sane
    # column available, so its placement goes unlabelled.
    label = row.case != "clean"

    if base.pc_slot == "city":
        city = f"{city} {base.pc}".strip()
        if label:
            row.mark("city_has_prov_or_pc")
    elif base.pc_slot == "region":
        region = f"{region} {base.pc}".strip()
        if label:
            row.mark("pc_in_region")
    elif base.pc_slot == "a1":
        street = f"{street} {base.pc}"
        row.mark("pc_in_a1")
    elif base.pc_slot == "a2":
        unit_text = f"{unit_text} {base.pc}".strip()
        row.mark("pc_in_a2")
    else:
        row.mark("pc_empty")

    if base.layout == "name_first":
        row.addr1 = base.name
        row.addr2 = unit_text or street
        row.addr3 = street if unit_text else city
        row.region = region
        if unit_text:
            row.mark("a2_looks_like_street", "city_dropped")
    elif base.layout == "a2_city":
        # addr1=street, addr2=city, addr3=province, region=spelled-out province
        row.addr1, row.addr2, row.addr3 = street, city, region
        row.region = base.prov_full
        row.mark("field_shift", "prov_not_code")
    elif base.layout == "shifted":
        # Everything one column to the right; region carries the province.
        row.addr1, row.addr2, row.addr3 = unit_text, street, city
        row.region = region
        row.mark("field_shift", "a2_looks_like_street")
    elif base.layout == "compact":
        row.addr1 = f"{unit_text} {street}".strip() if unit_text else street
        row.addr2 = ""
        row.addr3, row.region = city, region
        row.mark("a2_empty")
    else:                                       # standard
        row.addr1, row.addr2, row.addr3, row.region = street, unit_text, city, region

    row.country = base.country or rng.choice(COUNTRY_OK)


# --------------------------------------------------------------------------
# Defect cases. Each mutates `base` (and marks tokens) before assembly.
# --------------------------------------------------------------------------

def case_clean(rng, base, row):
    """Well-formed control row — no defect injected."""
    # `ON M5V 2T6` in the region column is the tidiest this schema allows, since
    # there is nowhere else for a postal code to go.
    base.pc_slot = "region"
    row.mark("clean")


def case_name_in_a1(rng, base, row):
    """Person or company name squats in addr1, address pushed down a column."""
    base.name = _person(rng, row)
    base.layout = "name_first"


def case_unit_hyphen_prefix(rng, base, row):
    """`4-123 Maple Ave` — unit glued to the front of the civic number."""
    unit = base.unit or rng.choice(["4", "12", "52", "201", "301", "1204"])
    base.street = f"{unit}-{base.street}"
    base.unit = ""
    row.mark("a1_has_unit", "unit_hyphen_prefix")


def case_unit_hash_prefix(rng, base, row):
    """`#7-450 Yonge St`."""
    unit = base.unit or rng.choice(["7", "8", "301", "4B"])
    base.street = f"#{unit}-{base.street}"
    base.unit = ""
    row.mark("a1_has_unit", "unit_hash_prefix")


def case_unit_spaced_hyphen(rng, base, row):
    """`52 - 123 Maple Ave` — spaces around the hyphen."""
    unit = base.unit or rng.choice(["3", "52", "104"])
    base.street = f"{unit} - {base.street}"
    base.unit = ""
    row.mark("a1_has_unit", "unit_spaced_hyphen")


def case_unit_trailing_comma(rng, base, row):
    """`123 Main Street, Apt 52` — unit appended after a comma."""
    unit = base.unit or rng.choice(["4", "12", "52"])
    base.street = f"{base.street}, {rng.choice(UNIT_WORDS[:5])} {unit}"
    base.unit = ""
    row.mark("a1_has_unit", "unit_trailing_comma")


def case_unit_separate_field(rng, base, row):
    """Unit gets its own column — `Apt 12`, `Suite 900`, `#301`."""
    if not base.unit:
        base.unit = rng.choice(["4", "9", "12", "210", "900", "301"])
    row.mark("unit_separate_field")


def case_floor_in_a2(rng, base, row):
    """`3rd floor` in addr2 instead of a unit number."""
    base.unit = rng.choice(FLOORS)
    base.unit_is_phrase = True
    row.mark("unit_separate_field", "floor_designator")


def case_pc_missing_space(rng, base, row):
    """`M5V2T6`."""
    base.pc = base.pc.replace(" ", "")
    row.mark("pc_missing_space")


def case_pc_lowercase(rng, base, row):
    """`m5v 2t6`, often with the space gone too."""
    base.pc = base.pc.lower()
    if rng.random() < 0.5:
        base.pc = base.pc.replace(" ", "")
        row.mark("pc_missing_space")
    row.mark("pc_lowercase")


def case_pc_malformed(rng, base, row):
    """OCR confusion in the digit positions: 0->O, 1->I, 5->S, 6->G."""
    fix = {"0": "O", "1": "I", "5": "S", "6": "G", "8": "B", "2": "Z"}
    base.pc = "".join(fix.get(c, c) for c in base.pc)
    row.mark("pc_malformed")


def case_pc_truncated(rng, base, row):
    """Only the FSA survived, or a character got lost."""
    base.pc = base.pc[:3] if rng.random() < 0.5 else base.pc.replace(" ", "")[:5]
    row.mark("pc_malformed", "pc_truncated")


def case_pc_empty(rng, base, row):
    """No postal code anywhere in the row."""
    base.pc_slot = "none"


def case_pc_in_region(rng, base, row):
    """`ON M5V 2T6` in the region column."""
    base.pc_slot = "region"


def case_pc_in_a1(rng, base, row):
    """Postal code typed at the end of the street line."""
    base.pc_slot = "a1"


def case_pc_in_a2(rng, base, row):
    """Postal code typed into the unit line."""
    if not base.unit:
        base.unit = rng.choice(["4", "12", "301"])
    base.pc_slot = "a2"


def case_pc_wrong_city(rng, base, row):
    """A valid postal code that belongs to a different city entirely."""
    other = rng.choice(base_pool)
    if other.pc != base.pc:
        base.pc = other.pc
        row.mark("city_conflict_vs_pc", "pc_wrong_city")


def case_city_has_prov(rng, base, row):
    """`Toronto ON M5V 2T6` — province and postal code leak into the city."""
    base.city = f"{base.city} {base.prov}"
    base.pc_slot = "city"
    row.mark("city_has_prov_or_pc")


def case_city_typo(rng, base, row):
    """`tornoto`, `Missisauga` — a keyboard slip the PC can correct."""
    base.city = _city_typo(rng, base.city)
    row.mark("city_typo_vs_pc")


def case_city_conflict(rng, base, row):
    """The city named is real but is not the one the postal code maps to."""
    other = rng.choice(base_pool)
    if other.city != base.city:
        base.city = other.city
        row.mark("city_conflict_vs_pc")


def case_city_accent_stripped(rng, base, row):
    """`Montreal` for `Montréal`, `Levis` for `Lévis`."""
    stripped = "".join(c for c in unicodedata.normalize("NFD", base.city)
                       if not unicodedata.combining(c))
    if stripped != base.city:
        base.city = stripped
        row.mark("city_variant_vs_pc", "accent_stripped")
    else:
        base.city = _city_typo(rng, base.city)
        row.mark("city_typo_vs_pc")


def case_city_empty(rng, base, row):
    """City column blank; the postal code is the only locator left."""
    base.city = ""
    base.pc_slot = rng.choice(["region", "a1"])
    row.mark("city_empty")


def case_prov_not_code(rng, base, row):
    """`Ontario` instead of `ON`."""
    base.prov = base.prov_full
    row.mark("prov_not_code")


def case_prov_typo(rng, base, row):
    """`Ont.`, `PQ`, `Alta` — the abbreviations people actually use."""
    base.prov = rng.choice(PROV_TYPOS.get(base.prov, [base.prov.lower()]))
    row.mark("prov_typo")


def case_prov_conflict(rng, base, row):
    """A province that contradicts the postal code."""
    other = rng.choice(base_pool)
    if other.prov != base.prov:
        base.prov = other.prov
        row.mark("prov_conflict_vs_pc")


def case_prov_empty(rng, base, row):
    """Region column blank."""
    base.prov = ""
    row.mark("prov_empty")


def case_all_caps(rng, base, row):
    """Whole row shouted."""
    base.street, base.city = base.street.upper(), base.city.upper()
    row.mark("case_all_caps")


def case_all_lower(rng, base, row):
    """Whole row typed without the shift key."""
    base.street, base.city, base.prov = base.street.lower(), base.city.lower(), base.prov.lower()
    row.mark("case_all_lower")


def case_ws_edge(rng, base, row):
    """Leading and trailing spaces, usually from a bad paste."""
    base.street = f"  {base.street}  "
    base.city = f" {base.city}   "
    row.mark("ws_edge")


def case_ws_internal_double(rng, base, row):
    """Doubled spaces inside the street or city."""
    base.street = base.street.replace(" ", "  ", 1)
    if " " in base.city:
        base.city = base.city.replace(" ", "  ", 1)
    row.mark("ws_internal_double")


def case_country_variant(rng, base, row):
    """`CAN`, `ca`, `CANADA` — right country, inconsistent spelling."""
    base.country = rng.choice(COUNTRY_OK)
    row.mark("country_variant")


def case_country_typo(rng, base, row):
    """`canda`, `CDN` — misspelt country."""
    base.country = rng.choice(COUNTRY_TYPOS)
    row.mark("country_typo")


def case_country_wrong(rng, base, row):
    """A Canadian address filed under USA / international / nothing."""
    base.country = rng.choice(COUNTRY_WRONG)
    row.mark("country_conflict")


def case_a1_empty(rng, base, row):
    """Street line blank, address starts in addr2."""
    base.layout = "shifted"
    base.unit = ""
    row.mark("a1_empty")


def case_field_shift(rng, base, row):
    """Every value one column right of where it belongs."""
    base.layout = "a2_city"


def case_compact(rng, base, row):
    """Unit and street crammed into addr1, addr2 left blank."""
    base.layout = "compact"
    if not base.unit:
        base.unit = rng.choice(["4", "12", "301"])


def case_self_ref(rng, base, row):
    """`see above` where an address should be."""
    base.street = rng.choice(SELF_REFS)
    if rng.random() < 0.5:
        base.city = rng.choice(SELF_REFS)
        row.mark("city_self_ref")
    row.mark("a1_self_ref")


def case_null_token(rng, base, row):
    """`N/A`, `xxx`, `.` standing in for a real value."""
    which = rng.choice(["street", "city", "unit"])
    setattr(base, which, rng.choice(NULL_TOKENS))
    if which == "street":
        row.mark("a1_empty")
    if which == "city":
        row.mark("city_empty")
    row.mark("null_token")


def case_note_instead_of_address(rng, base, row):
    """A delivery instruction typed into the address field."""
    base.street = rng.choice(NOTES)
    base.unit = ""
    row.mark("a1_is_note")


def case_po_box(rng, base, row):
    """PO Box / RR / General Delivery instead of a civic address."""
    base.street = rng.choice(NON_STREET)
    base.unit = ""
    row.mark("po_box")


def case_care_of(rng, base, row):
    """`c/o` routing prefixed to the street."""
    base.street = f"c/o {rng.choice(LAST_NAMES)}, {base.street}"
    row.mark("care_of")


def case_no_civic(rng, base, row):
    """Street name with the civic number missing."""
    parts = base.street.split(" ", 1)
    if len(parts) == 2 and parts[0][0].isdigit():
        base.street = parts[1]
        row.mark("no_civic")
    else:
        row.mark("no_civic")


def case_civic_range(rng, base, row):
    """`123-125 Main St` — a range, not a unit. Must survive unit parsing."""
    parts = base.street.split(" ", 1)
    if len(parts) == 2 and parts[0].isdigit():
        n = int(parts[0])
        base.street = f"{n}-{n + 2} {parts[1]}"
        row.mark("civic_range")


def case_civic_alpha(rng, base, row):
    """`123A Queen St` — letter suffix on the civic number."""
    parts = base.street.split(" ", 1)
    if len(parts) == 2 and parts[0].isdigit():
        base.street = f"{parts[0]}{rng.choice('ABC')} {parts[1]}"
        row.mark("civic_alpha")


def case_street_type_expanded(rng, base, row):
    """`ST` typed out as `Street`."""
    toks = base.street.split()
    for i, tok in enumerate(toks):
        if tok.upper() in SUFFIX_EXPANDED:
            toks[i] = SUFFIX_EXPANDED[tok.upper()]
            base.street = " ".join(toks)
            row.mark("street_type_expanded")
            return
    row.mark("street_type_expanded")


def case_row_blank(rng, base, row):
    """Nothing but a country, or not even that."""
    base.street = base.unit = base.city = base.prov = ""
    base.pc_slot = "none"
    base.country = rng.choice(COUNTRY_OK) if rng.random() < 0.5 else ""
    row.mark("row_blank", "a1_empty", "city_empty")


def case_row_all_null(rng, base, row):
    """Every column filled with the same junk token."""
    tok = rng.choice(NULL_TOKENS)
    base.street = base.unit = base.city = base.prov = tok
    base.pc_slot = "none"
    base.country = tok
    row.mark("row_all_null", "a1_empty", "city_empty")


CASES = {
    "clean": case_clean,
    "name_in_a1": case_name_in_a1,
    "unit_hyphen_prefix": case_unit_hyphen_prefix,
    "unit_hash_prefix": case_unit_hash_prefix,
    "unit_spaced_hyphen": case_unit_spaced_hyphen,
    "unit_trailing_comma": case_unit_trailing_comma,
    "unit_separate_field": case_unit_separate_field,
    "floor_in_a2": case_floor_in_a2,
    "pc_missing_space": case_pc_missing_space,
    "pc_lowercase": case_pc_lowercase,
    "pc_malformed": case_pc_malformed,
    "pc_truncated": case_pc_truncated,
    "pc_empty": case_pc_empty,
    "pc_in_region": case_pc_in_region,
    "pc_in_a1": case_pc_in_a1,
    "pc_in_a2": case_pc_in_a2,
    "pc_wrong_city": case_pc_wrong_city,
    "city_has_prov": case_city_has_prov,
    "city_typo": case_city_typo,
    "city_conflict": case_city_conflict,
    "city_accent_stripped": case_city_accent_stripped,
    "city_empty": case_city_empty,
    "prov_not_code": case_prov_not_code,
    "prov_typo": case_prov_typo,
    "prov_conflict": case_prov_conflict,
    "prov_empty": case_prov_empty,
    "case_all_caps": case_all_caps,
    "case_all_lower": case_all_lower,
    "ws_edge": case_ws_edge,
    "ws_internal_double": case_ws_internal_double,
    "country_variant": case_country_variant,
    "country_typo": case_country_typo,
    "country_wrong": case_country_wrong,
    "a1_empty": case_a1_empty,
    "field_shift": case_field_shift,
    "compact": case_compact,
    "self_ref": case_self_ref,
    "null_token": case_null_token,
    "note_instead_of_address": case_note_instead_of_address,
    "po_box": case_po_box,
    "care_of": case_care_of,
    "no_civic": case_no_civic,
    "civic_range": case_civic_range,
    "civic_alpha": case_civic_alpha,
    "street_type_expanded": case_street_type_expanded,
    "row_blank": case_row_blank,
    "row_all_null": case_row_all_null,
}

# Cases that reach for a second real address (wrong city, wrong province, ...).
base_pool: list[RealAddress] = []


# Cases that destroy the address outright — a correct cleaner rejects these
# rather than inventing a city for them.
UNRECOVERABLE_CASES = {"row_blank", "row_all_null", "note_instead_of_address", "self_ref"}

# Cases where the postal code and the city deliberately name different places.
# Neither is knowably right, so the correct behaviour is to flag the conflict.
CONFLICT_CASES = {"pc_wrong_city"}

# Cases that rewrite the street itself, so the original civic number and street
# name are no longer the right answer. Every other case leaves the street intact
# — it may be recased, padded, or moved to a different column, but a cleaner is
# still expected to come back with the same civic number and street name.
STREET_DAMAGING_CASES = {
    "no_civic", "civic_range", "civic_alpha", "street_type_expanded",
    "po_box", "care_of", "note_instead_of_address", "self_ref", "null_token",
    "row_blank", "row_all_null", "a1_empty",
    "unit_hyphen_prefix", "unit_hash_prefix", "unit_spaced_hyphen",
    "unit_trailing_comma",
}


def _record_truth(base: Base, addr: RealAddress, row: Row) -> None:
    """Attach what a correct cleaner should produce for this row.

    `true_pc` is the postal code the row still *carries* somewhere, not the one
    the address really has: a truncated or dropped postal code is genuinely
    unrecoverable, and a cleaner that conjured one up would be wrong. An OCR-
    mangled postal code still counts as present — `TOA INO` has six characters
    and `ocr_fix_pc` can repair it — so those rows do expect a recovery.
    """
    if row.case in UNRECOVERABLE_CASES:
        row.expect = "invalid"
        return

    # Read the truth off the row as assembled, not off the intent. Some layouts
    # drop a field on the floor -- `name_first` pushes the name into addr1 and
    # loses the city -- so a postal code that was "placed" may not have survived
    # into any column. Claiming it is recoverable would score the cleaner
    # against something that genuinely is not there.
    assembled = " ".join([row.addr1, row.addr2, row.addr3, row.region])
    carries_full_pc = (base.pc_slot != "none"
                       and len(ref.pc_key(base.pc)) == 6
                       and ref.pc_key(base.pc) in ref.pc_key(assembled))
    carries_city = ref.city_key(addr.city) in ref.city_key(assembled)

    if not carries_full_pc and not carries_city:
        # Neither the postal code nor the city survived: there is nothing left
        # to resolve the location from, so rejection is the correct outcome.
        row.expect = "invalid"
        return

    row.expect = "conflict" if row.case in CONFLICT_CASES else "clean"
    row.true_city = addr.city
    row.true_prov = addr.prov
    row.true_pc = addr.pc if carries_full_pc else ""

    # The street has to still be somewhere in the row to be worth asserting —
    # a layout that drops it leaves nothing to find.
    if row.case not in STREET_DAMAGING_CASES:
        street_key = ref.normalize_street_for_match(addr.street)
        if street_key and street_key in ref.normalize_street_for_match(assembled):
            row.true_civic = addr.civic
            row.true_street = addr.street


def build_row(rng: random.Random, uid: str, addr: RealAddress, case_name: str) -> Row:
    """Apply one defect case to one real address."""
    row = Row(user_id=uid, case=case_name)
    base = Base(
        street=f"{addr.civic} {addr.street}",
        unit=addr.unit,
        city=addr.city,
        prov=addr.prov,
        prov_full=addr.prov_full,
        pc=addr.pc,
        # ~4% of source units are designator words (BSMT, UPPR, LWR, REAR) rather
        # than numbers. Those stand alone the way Canada Post writes them —
        # prefixing would give `apt APT`. Single letters still take a prefix.
        unit_is_phrase=addr.unit.isalpha() and len(addr.unit) > 1,
        # Where the postal code lands varies row to row in the hand-collected
        # file. Pick a slot up front; the pc_* cases override it deliberately.
        pc_slot=rng.choices(["city", "region", "a1", "a2"], weights=[42, 33, 15, 10])[0],
    )
    CASES[case_name](rng, base, row)

    # A second, unrelated defect on some rows — real data is rarely broken once.
    if rng.random() < 0.25 and case_name not in ("clean", "row_blank", "row_all_null"):
        extra = rng.choice(["case_all_caps", "case_all_lower", "ws_edge",
                            "ws_internal_double", "pc_missing_space",
                            "prov_not_code", "country_variant"])
        if extra != case_name:
            CASES[extra](rng, base, row)

    _assemble(rng, base, row)
    _record_truth(base, addr, row)
    if not row.defects:
        row.mark("clean")
    return row


def generate(addrs: list[RealAddress], start_index: int, rng: random.Random,
             per_case: int | None, total: int | None) -> list[Row]:
    """Stratified (`per_case`) or random-mix (`total`) generation."""
    names = list(CASES)
    plan = [n for n in names for _ in range(per_case)] if per_case else \
           [rng.choice(names) for _ in range(total or 0)]
    rng.shuffle(plan)

    rows = []
    for i, case_name in enumerate(plan):
        addr = addrs[i % len(addrs)]
        rows.append(build_row(rng, f"U{start_index + i + 1:04d}", addr, case_name))
    return rows


# --------------------------------------------------------------------------
# I/O
# --------------------------------------------------------------------------

def next_user_id_index(path: Path) -> int:
    """Highest numeric suffix among existing user_ids, so appends never collide."""
    if not path.exists():
        return 0
    existing = pd.read_csv(path, usecols=["user_id"], dtype=str).fillna("")
    best = 0
    for raw in existing["user_id"]:
        digits = "".join(ch for ch in str(raw) if ch.isdigit())
        if digits:
            best = max(best, int(digits))
    return best


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Break real OpenAddresses addresses into messy sample rows.")
    parser.add_argument("--per-case", type=int, default=5,
                        help="rows per defect case (stratified; default 5)")
    parser.add_argument("--rows", type=int, default=None,
                        help="total rows with a random case mix, instead of --per-case")
    parser.add_argument("--seed", type=int, default=42, help="RNG seed (reproducible)")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE,
                        help="OpenAddresses countrywide geojson")
    parser.add_argument("--file", default=SAMPLE_FILE,
                        help=f"sample CSV to extend (default: {SAMPLE_FILE})")
    parser.add_argument("--out", default="",
                        help="write to this file instead of appending to --file")
    parser.add_argument("--no-labels", action="store_true",
                        help="skip the *_labels.csv sidecar")
    parser.add_argument("--dry-run", action="store_true",
                        help="print rows to stdout and write nothing")
    parser.add_argument("--list-cases", action="store_true",
                        help="print the defect cases and exit")
    args = parser.parse_args()

    if args.list_cases:
        for name, fn in CASES.items():
            doc = (fn.__doc__ or "").strip().splitlines()[0]
            print(f"  {name:24s} {doc}")
        print(f"\n{len(CASES)} cases")
        return 0

    if args.rows is not None and args.rows <= 0:
        parser.error("--rows must be positive")
    if args.rows is None and args.per_case <= 0:
        parser.error("--per-case must be positive")

    if not args.source.exists():
        log.error("Source not found: %s", args.source)
        log.error("The OpenAddresses dump is gitignored — download it to data/ca/ first.")
        return 1

    target = Path(args.file)
    if not target.is_absolute():
        target = ROOT_DIR / target

    per_case = None if args.rows else args.per_case
    wanted = args.rows or per_case * len(CASES)

    rng = random.Random(args.seed)
    log.info("Sampling %d real addresses from %s ...", wanted, args.source.name)
    addrs = sample_real_addresses(args.source, wanted, rng)
    if not addrs:
        log.error("No usable addresses sampled from %s", args.source)
        return 1

    base_pool.clear()
    base_pool.extend(addrs)

    start = next_user_id_index(target)
    rows = generate(addrs, start, rng, per_case, args.rows)
    df = pd.DataFrame([r.as_record() for r in rows], columns=COLUMNS)

    provinces = pd.Series([a.prov for a in addrs]).value_counts()
    log.info("Sampled provinces: %s",
             ", ".join(f"{p}={n}" for p, n in provinces.head(6).items()))

    if args.dry_run:
        writer = csv.DictWriter(sys.stdout, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(df.to_dict("records"))
        log.info("Dry run: %d rows across %d cases, nothing written.",
                 len(df), len({r.case for r in rows}))
        return 0

    if args.out:
        out = Path(args.out)
        if not out.is_absolute():
            out = ROOT_DIR / out
        out.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(out, index=False)
        log.info("Wrote %d rows to %s", len(df), out)
        labels_base, append_labels = out, False
    else:
        if not target.exists():
            parser.error(f"{target} does not exist; pass --out to create a new file")
        df.to_csv(target, mode="a", header=False, index=False)
        log.info("Appended %d rows (U%04d-U%04d) to %s",
                 len(df), start + 1, start + len(df), target)
        labels_base, append_labels = target, True

    if not args.no_labels:
        labels_path = labels_base.with_name(labels_base.stem + "_labels.csv")
        labels = pd.DataFrame([{"user_id": r.user_id, "case": r.case,
                                "expect": r.expect, "true_city": r.true_city,
                                "true_prov": r.true_prov, "true_pc": r.true_pc,
                                "true_civic": r.true_civic, "true_street": r.true_street,
                                "defects": ";".join(r.defects)} for r in rows])
        append = append_labels and labels_path.exists()
        labels.to_csv(labels_path, mode="a" if append else "w",
                      header=not append, index=False)
        log.info("%s %d label rows -> %s",
                 "Appended" if append else "Wrote", len(labels), labels_path)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
