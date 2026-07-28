"""Derive ground truth for the 200 hand-collected rows of `org_messy_sample.csv`.

The generated rows (U0201+) come with truth attached by `gen_messy_sample.py`,
because the generator knows the real address it broke. The hand-collected rows
(U0001-U0200) do not, and they cannot simply be labelled with a city: only one
of the 200 is internally self-consistent. The file reuses a handful of filler
postal codes across rows naming different places — `K0A 1B0` appears 17 times
(it is really Ashton, rural Ottawa) on rows variously claiming Toronto, Ottawa
and Brampton — so "the correct city" for those rows is not knowable.

So these rows are labelled with what *is* independently checkable by reading
them, and nothing more:

  expect   the verdict a correct cleaner must reach —
             clean   : a Canadian address it should process
             non_ca  : USA / international, to be flagged, not cleaned
             invalid : no address here at all (blank, junk, a delivery note)
  true_pc  the postal code visibly present somewhere in the row's free text.
           This is the honest test: the code is typed as `m5v2t6`, `MSV 2TG`,
           or buried in `region`, and finding it exercises extraction, not a
           lookup table.

`true_city` / `true_prov` are recorded for reference but are NOT scored — they
come from the same postal-code map the cleaner uses, so scoring them would be
circular. City accuracy is measured on the generated rows, where the truth is
real.

Usage:
    python build_handlabels.py            # -> data/bronze/org_messy_hand_labels.csv
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pandas as pd

from config.settings import ROOT_DIR


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ref = _load_module("_hl_reference", ROOT_DIR / "pipelines" / "address" / "reference.py")
log = _load_module("_hl_logger", ROOT_DIR / "utils" / "logger.py").get_logger("handlabels")

SAMPLE = ROOT_DIR / "data" / "bronze" / "org_messy_sample.csv"
OUT = ROOT_DIR / "data" / "bronze" / "org_messy_hand_labels.csv"
PC_CITY = ROOT_DIR / "data" / "reference" / "openaddresses_pc_city.csv"
FSA_CITY = ROOT_DIR / "data" / "reference" / "openaddresses_fsa_city.csv"

HAND_COLLECTED_MAX = 200

# countryType spellings that declare the row non-Canadian. The typo'd ones are
# in the source file verbatim ("united stase").
NON_CA_COUNTRY = {
    "usa", "us", "u.s.", "u.s.a.", "united states", "united stase", "america",
    "international", "intl", "other", "france", "uk",
}

# Filler the source file uses where an address should be. `reference.NULL_TOKENS`
# covers N/A, xxx, `.`, `-`, 0; these are the ones specific to this file.
EXTRA_JUNK = {"test", "asdf", "test test", "test user", "test user 2", "123 fake street"}

# addr1 contents that are a note or a pointer, never an address.
NOT_AN_ADDRESS = {
    "no fixed address", "call before delivery", "see passport", "see visa",
    "see above", "see below", "see addr2", "same as addr1", "same as above",
    "home", "hold at depot", "do not mail", "address on file", "see below",
}

# US state codes appearing in `countryType`. "CA" is excluded on purpose — in
# this file it means Canada, not California.
US_STATE_CODES = {
    "AL", "AK", "AZ", "AR", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL",
    "IN", "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO",
    "MT", "NE", "NV", "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR",
    "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY",
}

# "Looks like a street": contains a number and a word. Deliberately loose so it
# also catches `450 5th Ave` and `Via Roma 1`, where the digit is not leading.
_HAS_DIGIT_RE = re.compile(r"\d")
_HAS_WORD_RE = re.compile(r"[A-Za-z]{2,}")

# A city cell often carries a trailing province: `ottawa ontario`, `Windsor ON`.
_TRAILING_PROV_RE = re.compile(
    r"\s+(" + "|".join(sorted(ref.PROVINCE_NAME_TO_ABBR, key=len, reverse=True))
    + r"|" + "|".join(sorted(ref.VALID_PROVINCE_CODES)) + r")$", re.IGNORECASE)


def _first_pc(cells: list[str]) -> str:
    """The postal code a human would read out of this row, scanning left to right."""
    for cell in cells:
        got = ref.extract_pc_from_text(ref.norm_ws(cell))
        if got:
            return got
    return ""


def _is_junk(value) -> bool:
    return ref.is_null_token(value) or str(value).strip().lower() in EXTRA_JUNK


def _meaningful(cell) -> str:
    """The cell's content, or "" if it is filler, a note, or a bare province."""
    text = str(cell).strip()
    if not text or _is_junk(text) or text.lower() in NOT_AN_ADDRESS:
        return ""
    if ref.norm_ws(text) in ref.VALID_PROVINCE_CODES:
        return ""
    if ref.norm_ws(text) in ref.PROVINCE_NAME_TO_ABBR:
        return ""
    return text


def _has_address_content(cells: list[str], known_cities: set[str]) -> bool:
    """True if any cell holds a street or a recognizable city.

    A name, a bare province, or a pile of `test` is not address content — those
    rows have nothing for a cleaner to resolve and must come back rejected.
    """
    for cell in cells:
        text = _meaningful(cell)
        if not text:
            continue
        if _HAS_DIGIT_RE.search(text) and _HAS_WORD_RE.search(text):
            return True
        if ref.city_key(_TRAILING_PROV_RE.sub("", text)) in known_cities:
            return True
    return False


def _verdict(row: pd.Series, pc: str, known_cities: set[str]) -> str:
    cells = [row.addr1, row.addr2, row.addr3, row.region]
    country = str(row.countryType).strip().upper()

    # A recoverable Canadian postal code outranks a wrong country string: the
    # row is Canadian data with a mislabelled country, which is a defect the
    # cleaner should fix, not a reason to skip the row.
    if pc:
        return "clean"

    # Nothing anywhere in the row -- "reject" is the required behaviour, and
    # that is a sharper label than "foreign", so it is tested first.
    if not any(_meaningful(c) for c in cells):
        return "invalid"

    # Foreign rows are checked before content: a real US or overseas address is
    # `non_ca` (flag it, don't clean it), not `invalid`.
    if country.lower() in NON_CA_COUNTRY or country in US_STATE_CODES:
        return "non_ca"

    # Canadian-looking, but only a name or a province -- nothing to resolve.
    if not _has_address_content(cells, known_cities):
        return "invalid"
    return "clean"


def main() -> int:
    df = pd.read_csv(SAMPLE, dtype=str, keep_default_na=False)
    hand = df[df.user_id.str[1:].astype(int) <= HAND_COLLECTED_MAX]
    if hand.empty:
        log.error("No hand-collected rows found in %s", SAMPLE)
        return 1

    pc_city = pd.read_csv(PC_CITY, dtype=str)
    pc2city = dict(zip(pc_city.postal_code, pc_city.city))
    fsa = pd.read_csv(FSA_CITY, dtype=str)
    fsa2city = dict(zip(fsa.fsa, fsa.city))
    fsa2prov = dict(zip(fsa.fsa, fsa.region))

    # Canadian city names the source data actually knows about, for telling a
    # city apart from a person's name in an otherwise bare row.
    known_cities = {ref.city_key(c) for c in pc_city.city.dropna().unique()}
    known_cities |= {ref.city_key(c) for c in fsa.city.dropna().unique()}

    records = []
    for _, row in hand.iterrows():
        pc = _first_pc([row.addr1, row.addr2, row.addr3, row.region])
        key = pc.replace(" ", "")
        records.append({
            "user_id": row.user_id,
            "case": "hand_collected",
            "expect": _verdict(row, pc, known_cities),
            "true_city": pc2city.get(key, "") or fsa2city.get(key[:3], ""),
            "true_prov": fsa2prov.get(key[:3], "") or ref.province_from_fsa(key[:3]),
            "true_pc": pc,
            "defects": "",
        })

    out = pd.DataFrame(records)
    out.to_csv(OUT, index=False)
    log.info("Wrote %d hand-collected labels -> %s", len(out), OUT)
    log.info("verdicts: %s", out.expect.value_counts().to_dict())
    log.info("rows with a readable postal code: %d", (out.true_pc != "").sum())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
