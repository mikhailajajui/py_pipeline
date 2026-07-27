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


def test_letter_prefixed_unit_civic_hyphen():
    """B5-2370 Midland Ave = unit B5, civic 2370 -- a real apartment/condo
    format that used to fall through as NO_CIVIC because the unit token
    starts with a letter, not a digit."""
    r = parse_street("B5-2370 Midland Ave")
    assert r["unit"] == "UNIT B5"
    assert r["street"] == "2370 MIDLAND AVE"
    assert r["civic_number"] == "2370"
    assert r["street_name"] == "MIDLAND AVE"
    assert "NO_CIVIC" not in r["flags"]


def test_dangling_hyphen_after_keyword_unit_extraction_is_stripped():
    """'Suite 200 - 290 Bremner Blvd' used to leave '- 290 BREMNER BLVD' behind
    after extracting the unit, so the civic number silently failed to parse
    (NO_CIVIC on a perfectly valid address)."""
    r = parse_street("Suite 200 - 290 Bremner Blvd")
    assert r["unit"] == "STE 200"
    assert r["street"] == "290 BREMNER BLVD"
    assert r["civic_number"] == "290"
    assert r["street_name"] == "BREMNER BLVD"
    assert "NO_CIVIC" not in r["flags"]


def test_civic_comma_street_quebec_convention():
    """'2393, Blvd des Oiseaux' -- civic number then comma then street name,
    a common Quebec convention. Used to leave the comma stuck to the civic
    number, so civic_number silently came back empty."""
    r = parse_street("2393, Blvd des Oiseaux")
    assert r["civic_number"] == "2393"
    assert r["street_name"] == "BLVD DES OISEAUX"
    assert "NO_CIVIC" not in r["flags"]


def test_unit_comma_civic_hyphen_street_convention():
    """'1400, 888 - 3rd St SW' -- suite 1400 at 888 - 3rd St SW, a downtown-
    tower convention (comma-separated unit, hyphen-separated civic-street)."""
    r = parse_street("1400, 888 - 3rd St SW")
    assert r["unit"] == "UNIT 1400"
    assert r["civic_number"] == "888"
    assert r["street_name"] == "3RD ST SW"


def test_range_civic_preserved():
    r = parse_street("123-125 Main St")
    assert r["street"].startswith("123-125")
    assert r["unit"] == ""


def test_range_civic_is_not_flagged_no_civic():
    """A recognized range legitimately has no single civic number -- that is
    different from failing to parse one, and must not mark the row invalid."""
    r = parse_street("123-125 Main St")
    assert "NO_CIVIC" not in r["flags"]


def test_same_digit_length_unit_civic_is_not_misread_as_a_range():
    """'1007-2770 Windwood Dr' -- unit 1007, civic 2770. Same digit-length as
    a range, but far enough apart in magnitude that it clearly isn't one
    (a ~1800-address range on one building would be absurd)."""
    r = parse_street("1007-2770 Windwood Dr")
    assert r["unit"] == "UNIT 1007"
    assert r["civic_number"] == "2770"
    assert r["street_name"] == "WINDWOOD DR"
    assert "NO_CIVIC" not in r["flags"]


def test_close_same_digit_length_pair_is_still_a_range():
    """A close pair like 123-125 stays a range even after the magnitude
    refinement -- only far-apart same-length pairs flip to unit-civic."""
    r = parse_street("123-125 Main St")
    assert r["unit"] == ""
    assert r["street"].startswith("123-125")


def test_pure_letter_unit_civic_hyphen():
    """'D-99 Crestway' -- unit D (no digit in the unit token at all), civic 99."""
    r = parse_street("D-99 Crestway")
    assert r["unit"] == "UNIT D"
    assert r["civic_number"] == "99"
    assert r["street_name"] == "CRESTWAY"
    assert "NO_CIVIC" not in r["flags"]


def test_unit_civic_comma_street_quebec_convention():
    """'1-300, Rue Goyer' -- unit 1, civic 300, Rue Goyer (hyphen then comma,
    the reverse order from the '1400, 888 - 3rd St SW' pattern)."""
    r = parse_street("1-300, Rue Goyer")
    assert r["unit"] == "UNIT 1"
    assert r["civic_number"] == "300"
    assert r["street_name"] == "RUE GOYER"


def test_numeral_ordinal_floor_hyphen_variant():
    """'30th Floor - 360 Main St' -- numeral ordinal + hyphen. Now handled by
    _FLOOR_RE (previously a documented limitation, honestly flagged NO_CIVIC
    rather than silently passing; the fix here is a real parse, not just an
    honest failure)."""
    r = parse_street("30th Floor - 360 Main St")
    assert r["unit"] == "FLR 30TH"
    assert r["civic_number"] == "360"
    assert "NO_CIVIC" not in r["flags"]


def test_genuinely_unparseable_form_is_still_honestly_flagged_invalid():
    """A form with no leading civic number at all must still come back
    NO_CIVIC -- this is the baseline the "silently passes as valid" bugs
    fixed elsewhere in this file were all failing."""
    r = parse_street("Rear of Main St")
    assert r["civic_number"] == ""
    assert "NO_CIVIC" in r["flags"]


def test_word_ordinal_floor_comma_variant():
    """'Third Floor, 14505 Bannister Rd SE' -- spelled-out ordinal + comma,
    the counterpart to the numeral+hyphen form above (which IS now handled)."""
    r = parse_street("Third Floor, 14505 Bannister Rd SE")
    assert r["unit"] == "FLR THIRD"
    assert r["civic_number"] == "14505"
    assert r["street_name"] == "BANNISTER RD SE"


def test_numeral_ordinal_floor_comma_variant():
    r = parse_street("30th Floor, 360 Main St")
    assert r["unit"] == "FLR 30TH"
    assert r["civic_number"] == "360"


def test_same_digit_length_pair_with_close_relative_but_far_absolute_gap_is_not_a_range():
    """'4040-5005 Blvd Lapiniere' -- 19% apart relatively (965/5005), which
    used to slip under a percentage-based cutoff; the fixed absolute-gap
    threshold correctly calls this unit 4040 / civic 5005, not a range."""
    r = parse_street("4040-5005 Blvd Lapiniere")
    assert r["unit"] == "UNIT 4040"
    assert r["civic_number"] == "5005"


def test_multi_letter_prefixed_unit_civic_hyphen():
    """'PH3-50 Ruddington Dr' -- PH3 (Penthouse 3) doesn't fit a single
    leading letter, unlike 'B5'; the unit token must allow multiple letters
    before the digit."""
    r = parse_street("PH3-50 Ruddington Dr")
    assert r["unit"] == "UNIT PH3"
    assert r["civic_number"] == "50"
    assert r["street_name"] == "RUDDINGTON DR"


def test_civic_hyphen_ordinal_street_grid_convention():
    """'11111-82nd Ave NW' -- Edmonton/Calgary numbered-street-grid form:
    civic 11111 on 82 Avenue. '82ND' is the START OF THE STREET NAME, not a
    second civic/unit number -- the two-letter ordinal suffix stuck directly
    to the digit is what distinguishes it from a real unit-civic pair."""
    r = parse_street("11111-82nd Ave NW")
    assert r["unit"] == ""
    assert r["civic_number"] == "11111"
    assert r["street_name"] == "82ND AVE NW"


def test_civic_with_dangling_trailing_hyphen():
    """'255- Kristen Grove' -- a civic number with a stray trailing hyphen
    and no unit number ever filled in; safe to recover the civic number."""
    r = parse_street("255- Kristen Grove")
    assert r["civic_number"] == "255"
    assert r["street_name"] == "KRISTEN GROVE"
    assert "NO_CIVIC" not in r["flags"]


def test_po_box_delivery_type():
    r = parse_street("PO BOX 123")
    assert r["delivery_type"] == "POBOX"


def test_missing_street_flag():
    r = parse_street("")
    assert "MISSING_STREET" in r["flags"]


def test_civic_number_and_street_name_split_for_geocode_matching():
    r = parse_street("123  north Brant   Street")
    assert r["civic_number"] == "123"
    assert r["street_name"] == "N BRANT ST"


def test_civic_number_empty_when_no_leading_number():
    r = parse_street("PO BOX 123")
    assert r["civic_number"] == ""
    assert r["street_name"] == "PO BOX 123"


def test_civic_number_empty_for_civic_range():
    """123-125 has no single civic number to key an ADDR-tier match on."""
    r = parse_street("123-125 Main St")
    assert r["civic_number"] == ""
