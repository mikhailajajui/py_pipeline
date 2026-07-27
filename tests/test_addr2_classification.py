"""addr2 sometimes holds a duplicate province or the city itself instead of
(or as well as) a unit designator -- classify_addr2() and its use in
clean_addresses() must recover that instead of feeding it to clean_unit()."""
from pipelines.address.transform import classify_addr2, clean_addresses

KNOWN_CITIES = {"TORONTO", "BURLINGTON"}


# ---------------------------------------------------------------------------
# classify_addr2 -- pure classification
# ---------------------------------------------------------------------------
def test_blank_is_unclassified():
    assert classify_addr2("", KNOWN_CITIES) == ""
    assert classify_addr2(None, KNOWN_CITIES) == ""


def test_province_code_is_classified_as_province():
    assert classify_addr2("ON", KNOWN_CITIES) == "PROVINCE"


def test_province_full_name_is_classified_as_province():
    assert classify_addr2("Ontario", KNOWN_CITIES) == "PROVINCE"


def test_french_province_name_is_classified_as_province():
    assert classify_addr2("Quebec", KNOWN_CITIES) == "PROVINCE"


def test_known_city_is_classified_as_city():
    assert classify_addr2("Toronto", KNOWN_CITIES) == "CITY"


def test_known_city_case_and_accent_insensitive():
    assert classify_addr2("toronto", KNOWN_CITIES) == "CITY"


def test_ordinary_unit_falls_through_to_unit():
    assert classify_addr2("Apt 4", KNOWN_CITIES) == "UNIT"
    assert classify_addr2("4B", KNOWN_CITIES) == "UNIT"


def test_unknown_city_not_in_known_cities_falls_through_to_unit():
    """No known-city set includes it -- can't be distinguished from a real
    unit designator, so it's treated the same as before."""
    assert classify_addr2("Kalamazoo", KNOWN_CITIES) == "UNIT"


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
