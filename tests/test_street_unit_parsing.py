"""Street cleaning, unit extraction, and bilingual directionals."""
from pipelines.address.transform import parse_street


def test_suffix_and_directional_standardization():
    r = parse_street("123  north Brant   Street")
    assert r["street"] == "123 N BRANT ST"


def test_french_directional_ouest_is_west_not_zero():
    r = parse_street("301 Front St O")     # O = Ouest = West
    assert r["street"].endswith(" W")
    assert "0" not in r["street"].split()[-1]


def test_embedded_apt_unit_extracted():
    r = parse_street("45 King St Apt 12")
    assert r["street"] == "45 KING ST"
    assert r["unit"] == "APT 12"
    assert "UNIT_EXTRACTED" in r["flags"]


def test_unit_civic_hyphen():
    r = parse_street("4-123 Brant St")
    assert r["street"] == "123 BRANT ST"
    assert r["unit"] == "UNIT 4"


def test_range_civic_preserved():
    r = parse_street("123-125 Main St")
    assert r["street"].startswith("123-125")
    assert r["unit"] == ""


def test_po_box_delivery_type():
    r = parse_street("PO BOX 123")
    assert r["delivery_type"] == "POBOX"


def test_missing_street_flag():
    r = parse_street("")
    assert "MISSING_STREET" in r["flags"]
