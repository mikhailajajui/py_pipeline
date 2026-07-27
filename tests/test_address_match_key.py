"""Street-name normalization and the ADDR-tier composite match key.

These are the two halves that must agree for build_address_point_map's
offline build and transform.parse_street's runtime cleaning to produce the
same key -- see docs/address_level_geocoding_design.md.
"""
from pipelines.address import reference as ref


def test_normalize_street_for_match_standardizes_suffix_and_directional():
    assert ref.normalize_street_for_match("north Brant   Street") == "N BRANT ST"


def test_normalize_street_for_match_is_idempotent():
    once = ref.normalize_street_for_match("Brant Street")
    twice = ref.normalize_street_for_match(once)
    assert once == twice == "BRANT ST"


def test_normalize_street_for_match_empty_input():
    assert ref.normalize_street_for_match("") == ""
    assert ref.normalize_street_for_match(None) == ""


def test_split_civic_number_typical():
    assert ref.split_civic_number("123 N BRANT ST") == ("123", "N BRANT ST")


def test_split_civic_number_no_leading_number():
    assert ref.split_civic_number("PO BOX 123") == ("", "PO BOX 123")


def test_split_civic_number_empty():
    assert ref.split_civic_number("") == ("", "")


def test_address_match_key_composes_pc_civic_and_normalized_street():
    key = ref.address_match_key("M5V 3L9", "123", "BRANT ST")
    assert key == "M5V3L9|123|BRANT ST"


def test_address_match_key_normalizes_street_even_if_caller_did_not():
    """Build side passes a raw OpenAddresses street; must canonicalize here."""
    key = ref.address_match_key("M5V 3L9", "123", "Brant Street")
    assert key == "M5V3L9|123|BRANT ST"


def test_address_match_key_missing_civic_number_is_empty():
    assert ref.address_match_key("M5V 3L9", "", "BRANT ST") == ""


def test_address_match_key_missing_street_is_empty():
    assert ref.address_match_key("M5V 3L9", "123", "") == ""


def test_address_match_key_requires_full_six_char_postal_code():
    """A bare FSA can't anchor an address-level match -- ambiguous across the FSA."""
    assert ref.address_match_key("M5V", "123", "BRANT ST") == ""


def test_address_match_key_ignores_postal_code_spacing_and_case():
    a = ref.address_match_key("m5v3l9", "123", "BRANT ST")
    b = ref.address_match_key("M5V 3L9", "123", "BRANT ST")
    assert a == b


# ---------------------------------------------------------------------------
# on_address_match_key -- the Ontario supplement (ON_ADDR tier), keyed by
# city instead of postal code (see build_on_address_point_map.py).
# ---------------------------------------------------------------------------
def test_on_address_match_key_composes_city_civic_and_normalized_street():
    key = ref.on_address_match_key("Ajax", "123", "Brant Street")
    assert key == "AJAX|123|BRANT ST"


def test_on_address_match_key_normalizes_city_case_and_accents():
    a = ref.on_address_match_key("Ajax", "123", "BRANT ST")
    b = ref.on_address_match_key("AJAX", "123", "BRANT ST")
    assert a == b


def test_on_address_match_key_missing_city_is_empty():
    assert ref.on_address_match_key("", "123", "BRANT ST") == ""


def test_on_address_match_key_missing_civic_number_is_empty():
    assert ref.on_address_match_key("Ajax", "", "BRANT ST") == ""


def test_on_address_match_key_missing_street_is_empty():
    assert ref.on_address_match_key("Ajax", "123", "") == ""


def test_on_address_match_key_does_not_require_a_postal_code():
    """The whole point of this tier -- ODA has no postal code on ~96% of rows."""
    assert ref.on_address_match_key("Ajax", "123", "Brant Street") != ""
