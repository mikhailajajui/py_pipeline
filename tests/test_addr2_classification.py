"""addr2 sometimes holds a duplicate province or the city itself instead of
(or as well as) a unit designator -- classify_addr2() and its use in
clean_addresses() must recover that instead of feeding it to clean_unit().

Real dirty-data examples that motivated this file: addr2 = "Toronto" (a
plain city duplicate), "Hamilton ON" / "Hamilton Ontario" (city + province
compound), and "hamilton onrtatio" (compound with a misspelled province)."""
import pytest

from pipelines.address.transform import classify_addr2, clean_addresses

KNOWN_CITIES = {"TORONTO", "BURLINGTON", "HAMILTON", "OTTAWA"}

# All 13 province/territory codes this pipeline recognizes.
ALL_PROVINCE_CODES = ["NL", "NS", "PE", "NB", "QC", "ON", "MB", "SK", "AB", "BC", "YT", "NT", "NU"]


# ---------------------------------------------------------------------------
# classify_addr2 -- pure classification
# ---------------------------------------------------------------------------
def test_blank_is_unclassified():
    assert classify_addr2("", KNOWN_CITIES) == ("", "")
    assert classify_addr2(None, KNOWN_CITIES) == ("", "")


@pytest.mark.parametrize("code", ALL_PROVINCE_CODES)
def test_every_province_code_is_classified_as_province(code):
    assert classify_addr2(code, KNOWN_CITIES) == ("PROVINCE", code)


@pytest.mark.parametrize("name, code", [
    ("Ontario", "ON"),
    ("Quebec", "QC"),
    ("Alberta", "AB"),
    ("British Columbia", "BC"),
    ("Manitoba", "MB"),
    ("Saskatchewan", "SK"),
    ("New Brunswick", "NB"),
    ("Nova Scotia", "NS"),
    ("Prince Edward Island", "PE"),
    ("Newfoundland and Labrador", "NL"),
    ("Yukon", "YT"),
    ("Northwest Territories", "NT"),
    ("Nunavut", "NU"),
])
def test_full_province_name_is_classified_as_province(name, code):
    assert classify_addr2(name, KNOWN_CITIES)[0] == "PROVINCE"


@pytest.mark.parametrize("name", [
    "Québec", "Nouvelle-Écosse", "Nouveau-Brunswick", "Colombie-Britannique",
    "Terre-Neuve-et-Labrador", "Île-du-Prince-Édouard",
])
def test_french_province_name_is_classified_as_province(name):
    assert classify_addr2(name, KNOWN_CITIES)[0] == "PROVINCE"


@pytest.mark.parametrize("city", ["Toronto", "Burlington", "Hamilton", "Ottawa"])
def test_known_city_is_classified_as_city(city):
    assert classify_addr2(city, KNOWN_CITIES) == ("CITY", city.upper())


@pytest.mark.parametrize("value", ["toronto", "TORONTO", "ToRoNtO", "  Toronto  "])
def test_known_city_case_and_whitespace_insensitive(value):
    assert classify_addr2(value, KNOWN_CITIES)[0] == "CITY"


@pytest.mark.parametrize("value", ["Apt 4", "4B", "Unit 200", "Suite 12A", "#417", "PH3", "Basement"])
def test_ordinary_unit_falls_through_to_unit(value):
    assert classify_addr2(value, KNOWN_CITIES)[0] == "UNIT"


def test_unknown_city_not_in_known_cities_falls_through_to_unit():
    """No known-city set includes it -- can't be distinguished from a real
    unit designator, so it's treated the same as before."""
    assert classify_addr2("Kalamazoo", KNOWN_CITIES)[0] == "UNIT"


# ---------------------------------------------------------------------------
# Compound "CITY, PROVINCE" / "CITY PROVINCE" -- e.g. "Toronto ON" -- a
# whole-string match against either list fails on these, so a trailing
# recognized province is stripped and the remainder re-checked as a city.
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("value, expected_city", [
    ("Toronto ON", "TORONTO"),
    ("Toronto, ON", "TORONTO"),
    ("Toronto,ON", "TORONTO"),
    ("Toronto  ON", "TORONTO"),          # extra whitespace
    ("toronto on", "TORONTO"),            # lowercase
    ("Toronto Ontario", "TORONTO"),
    ("Toronto, Ontario", "TORONTO"),
    ("Hamilton ON", "HAMILTON"),
    ("Hamilton, Ontario", "HAMILTON"),
    ("Ottawa ON", "OTTAWA"),
    ("Burlington, ON", "BURLINGTON"),
])
def test_city_with_trailing_province_is_recognized(value, expected_city):
    assert classify_addr2(value, KNOWN_CITIES) == ("CITY", expected_city)


def test_unknown_city_with_trailing_province_still_falls_through_to_unit():
    """The remainder still has to be a known city -- an unrecognized one
    plus a province doesn't get invented into a CITY match."""
    assert classify_addr2("Kalamazoo ON", KNOWN_CITIES)[0] == "UNIT"


def test_province_alone_still_wins_over_compound_check():
    """A bare province stays PROVINCE -- the compound-splitting branch is
    only reached when the whole string isn't already a province or city."""
    assert classify_addr2("ON", KNOWN_CITIES) == ("PROVINCE", "ON")


# ---------------------------------------------------------------------------
# Misspelled province names ("Onrtatio" for "Ontario") -- a real example
# found in dirty data. Caught via a close-match check against full province
# names (2-letter codes are too short to fuzzy-match reliably).
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("typo", [
    "Onrtatio",   # transposition (real example from dirty data)
    "Ontarioo",   # extra trailing letter
    "Ontrio",     # missing letter
    "Ontario ",   # trailing space (still exact after norm_ws/strip, sanity check)
])
def test_misspelled_province_alone_is_classified_as_province(typo):
    assert classify_addr2(typo, KNOWN_CITIES)[0] == "PROVINCE"


@pytest.mark.parametrize("value, expected_city", [
    ("Hamilton Onrtatio", "HAMILTON"),
    ("hamilton onrtatio", "HAMILTON"),      # lowercase, exact user-reported case
    ("Hamilton, Onrtatio", "HAMILTON"),
    ("Toronto Ontarioo", "TORONTO"),
])
def test_city_with_misspelled_trailing_province_is_recognized(value, expected_city):
    assert classify_addr2(value, {"HAMILTON", "TORONTO"}) == ("CITY", expected_city)


def test_short_token_typos_are_not_fuzzy_matched():
    """Short tokens (< 5 chars) are excluded from fuzzy matching -- too easy
    to false-positive on a real unit fragment. "Ont" isn't a valid exact
    code/name and is too short to fuzzy-match "Ontario"."""
    assert classify_addr2("Ont", KNOWN_CITIES)[0] == "UNIT"


@pytest.mark.parametrize("value", [
    "Apt 4", "Unit 11", "Ste 200", "Main Floor", "First Floor",
    "Floor 10", "Basement", "Ground Floor", "Rear Unit", "Suite 3300",
    "918 Lovingston Crescent", "Cartier Crescent",
])
def test_ordinary_units_are_not_false_positive_fuzzy_matched(value):
    """Regression guard: real unit strings observed in practice (including
    ones pulled straight from an actual pipeline run) must not get
    reclassified as PROVINCE/CITY by the fuzzy or compound checks."""
    assert classify_addr2(value, KNOWN_CITIES)[0] == "UNIT"


# ---------------------------------------------------------------------------
# clean_addresses -- integration
# ---------------------------------------------------------------------------
def test_addr2_province_fills_blank_region(make_frame):
    df = make_frame({"id": 1, "addr2": "Ontario", "region ": "", "pc": "",
                     "addr1": "1 Main St", "addr3": "Toronto"})
    r = clean_addresses(df).iloc[0]
    assert r["region"] == "ON"
    assert "PROVINCE_FROM_ADDR2" in r["quality_flags"]
    assert r["unit"] == ""


def test_addr2_province_duplicate_is_flagged_not_refilled(make_frame):
    df = make_frame({"id": 2, "addr2": "ON", "region ": "ON", "pc": "",
                     "addr1": "1 Main St", "addr3": "Toronto"})
    r = clean_addresses(df).iloc[0]
    assert r["region"] == "ON"
    assert "PROVINCE_DUPLICATED_IN_ADDR2" in r["quality_flags"]
    assert "PROVINCE_FROM_ADDR2" not in r["quality_flags"]


def test_addr2_city_fills_blank_addr3(make_frame):
    df = make_frame({"id": 3, "addr2": "Toronto", "addr3": "", "pc": "",
                     "addr1": "1 Main St"})
    r = clean_addresses(df, pc_city_map={"X": "Toronto"}).iloc[0]
    assert r["city_original"] == "TORONTO"
    assert r["city"] == "TORONTO"
    assert "CITY_FROM_ADDR2" in r["quality_flags"]
    assert r["unit"] == ""


def test_addr2_city_duplicate_is_flagged_and_city_unchanged(make_frame):
    df = make_frame({"id": 4, "addr2": "Toronto", "addr3": "Toronto", "pc": "",
                     "addr1": "1 Main St"})
    r = clean_addresses(df, pc_city_map={"X": "Toronto"}).iloc[0]
    assert r["city"] == "TORONTO"
    assert "CITY_DUPLICATED_IN_ADDR2" in r["quality_flags"]
    assert "CITY_FROM_ADDR2" not in r["quality_flags"]


def test_known_cities_built_from_both_fsa_and_pc_maps(make_frame):
    """A city that only appears in fsa_city_map's values must still be
    recognized, not just ones from pc_city_map."""
    df = make_frame({"id": 5, "addr2": "Burlington", "addr3": "", "pc": "",
                     "addr1": "1 Main St"})
    r = clean_addresses(df, fsa_city_map={"L7R": "Burlington"}).iloc[0]
    assert r["city_original"] == "BURLINGTON"
    assert "CITY_FROM_ADDR2" in r["quality_flags"]


def test_ordinary_unit_in_addr2_is_unaffected(make_frame):
    """Regression check: a genuine unit in addr2 still works exactly as
    before this change."""
    df = make_frame({"id": 6, "addr2": "Apt 4", "addr3": "Toronto", "pc": "",
                     "addr1": "1 Main St"})
    r = clean_addresses(df).iloc[0]
    assert r["unit"] == "APT 4"
    assert "CITY_FROM_ADDR2" not in r["quality_flags"]
    assert "PROVINCE_FROM_ADDR2" not in r["quality_flags"]


def test_addr1_unit_still_wins_over_addr2(make_frame):
    """If addr1 itself carries a unit, that stays authoritative -- addr2's
    role is only a fallback."""
    df = make_frame({"id": 7, "addr1": "45 King St Apt 12", "addr2": "Apt 4",
                     "addr3": "Toronto", "pc": ""})
    r = clean_addresses(df).iloc[0]
    assert r["unit"] == "APT 12"


def test_addr2_compound_city_province_fills_blank_addr3(make_frame):
    """The "Hamilton ON" real-world case, end to end: addr3 blank, addr2
    carries both city and province -- city should be recovered clean,
    without the redundant province glued on, and never land in unit."""
    df = make_frame({"id": 8, "addr2": "Hamilton ON", "addr3": "", "pc": "",
                     "addr1": "1 Main St"})
    r = clean_addresses(df, pc_city_map={"X": "Hamilton"}).iloc[0]
    assert r["city_original"] == "HAMILTON"
    assert r["unit"] == ""
    assert "CITY_FROM_ADDR2" in r["quality_flags"]


def test_addr2_compound_city_misspelled_province_fills_blank_addr3(make_frame):
    """The exact user-reported case: "hamilton onrtatio"."""
    df = make_frame({"id": 9, "addr2": "hamilton onrtatio", "addr3": "", "pc": "",
                     "addr1": "1 Main St"})
    r = clean_addresses(df, pc_city_map={"X": "Hamilton"}).iloc[0]
    assert r["city_original"] == "HAMILTON"
    assert r["unit"] == ""
    assert "CITY_FROM_ADDR2" in r["quality_flags"]
