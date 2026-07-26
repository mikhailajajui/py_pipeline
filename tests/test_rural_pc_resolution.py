"""Rural FSAs resolve city from the full postal code, not the FSA."""
from pipelines.address import reference as ref
from pipelines.address.transform import clean_addresses

# Urban FSA map (M5V) + a rural full-PC map (A0A 1A0 -> a specific town).
FSA_MAP = {"M5V": "Toronto", "A0A": "Bay Roberts"}  # A0A dominant city (unreliable)
PC_MAP = {"A0A1A0": "Aquaforte", "A0A1B0": "Bauline"}


def test_rural_fsa_flag():
    assert ref.is_rural_fsa("A0A")
    assert not ref.is_rural_fsa("M5V")


def test_rural_resolved_from_full_pc(make_frame):
    df = make_frame({"id": 1, "city": "", "postal_code": "A0A 1A0",
                     "address_line1": "5 Bay Rd"})
    r = clean_addresses(df, fsa_city_map=FSA_MAP, pc_city_map=PC_MAP).iloc[0]
    assert r["city"] == "Aquaforte"          # from full PC, NOT the FSA dominant
    assert "CITY_FROM_PC" in r["quality_flags"]
    assert r["is_valid"]


def test_rural_unresolved_when_pc_missing_from_map(make_frame):
    df = make_frame({"id": 2, "city": "Somewhere", "postal_code": "A0A 9Z9",
                     "address_line1": "5 Bay Rd"})
    r = clean_addresses(df, fsa_city_map=FSA_MAP, pc_city_map=PC_MAP).iloc[0]
    assert "RURAL_PC_UNRESOLVED" in r["quality_flags"]
    assert not r["is_valid"]                  # rural city not trustworthy -> invalid
    assert r["city"] == "SOMEWHERE"           # original kept, not overwritten


def test_urban_falls_back_to_fsa_map_when_pc_absent(make_frame):
    # M5V 3L9 is not in PC_MAP -> falls back to the FSA map.
    df = make_frame({"id": 3, "city": "toranto", "postal_code": "M5V 3L9",
                     "address_line1": "290 Bremner Blvd"})
    r = clean_addresses(df, fsa_city_map=FSA_MAP, pc_city_map=PC_MAP).iloc[0]
    assert r["city"] == "Toronto"
    assert "CITY_FROM_FSA" in r["quality_flags"]
    assert "CITY_OVERWRITTEN" in r["quality_flags"]


def test_full_pc_wins_over_fsa_for_urban(make_frame):
    # When the exact urban PC is known, it takes precedence over the FSA map.
    pc_map = {"M5V3L9": "Toronto Downtown"}
    df = make_frame({"id": 4, "city": "", "postal_code": "M5V 3L9",
                     "address_line1": "290 Bremner Blvd"})
    r = clean_addresses(df, fsa_city_map=FSA_MAP, pc_city_map=pc_map).iloc[0]
    assert r["city"] == "Toronto Downtown"
    assert "CITY_FROM_PC" in r["quality_flags"]
