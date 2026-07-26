"""City overwrite/fill from the FSA golden map + validity + province correction."""
from pipelines.address.transform import clean_addresses

FSA_MAP = {"L7R": "Burlington", "M5V": "Toronto"}


def test_variant_city_is_overwritten(make_frame):
    df = make_frame({"id": 1, "city": "brulington", "postal_code": "L7R 2M4",
                     "address_line1": "45 King St"})
    r = clean_addresses(df, fsa_city_map=FSA_MAP).iloc[0]
    assert r["city"] == "Burlington"
    assert r["city_original"] == "BRULINGTON"
    assert "CITY_OVERWRITTEN" in r["quality_flags"]


def test_missing_city_is_filled(make_frame):
    df = make_frame({"id": 2, "city": "N/A", "postal_code": "L7R 3N2",
                     "address_line1": "88 Lakeshore Rd"})
    r = clean_addresses(df, fsa_city_map=FSA_MAP).iloc[0]
    assert r["city"] == "Burlington"
    assert "CITY_FILLED" in r["quality_flags"]


def test_province_corrected_from_fsa(make_frame):
    df = make_frame({"id": 3, "city": "Toronto", "province": "BC",
                     "postal_code": "M5V 1J1", "address_line1": "1 Blue Jays Way"})
    r = clean_addresses(df, fsa_city_map=FSA_MAP).iloc[0]
    assert r["province"] == "ON"
    assert "PROVINCE_CORRECTED" in r["quality_flags"]


def test_unknown_fsa_flagged_invalid(make_frame):
    df = make_frame({"id": 4, "city": "Somewhere", "postal_code": "X9X 9X9",
                     "address_line1": "1 Main St"})
    r = clean_addresses(df, fsa_city_map=FSA_MAP).iloc[0]
    assert "FSA_UNKNOWN" in r["quality_flags"]
    assert not r["is_valid"]


def test_valid_row_has_no_blocking_flags(make_frame):
    df = make_frame({"id": 5, "city": "Burlington", "province": "ON",
                     "postal_code": "L7R 3N2", "address_line1": "123 Brant St"})
    r = clean_addresses(df, fsa_city_map=FSA_MAP).iloc[0]
    assert r["is_valid"]
    assert r["postal_code"] == "L7R 3N2"
