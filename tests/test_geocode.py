"""Geocode step: postal-code point, FSA fallback, and the unmatched case.

Runs on already-cleaned (post-`clean_addresses`) frames, using the plain
silver column names (the SL_ prefix lives on the table name, not columns).
"""
import pandas as pd

from pipelines.address.geocode import GEO_COLS, geocode_addresses

# (latitude, longitude, radius_m)
PC_POINTS = {"M5V3L9": (43.64263, -79.38510, 0),
             "V6C2X8": (49.28534, -123.11950, 40)}
FSA_POINTS = {"M5V": (43.6440, -79.3900, 900),
              "A0A": (47.5000, -52.9000, 61000)}
ADDRESS_POINTS = {"M5V3L9|123|BRANT ST": (43.64300, -79.38520, 0)}
ON_ADDRESS_POINTS = {"AJAX|56|RUMBELLOW CRES": (43.88570, -79.01632, 0)}


def _frame(*postal_codes, flags=""):
    return pd.DataFrame([{"postal_code": pc, "quality_flags": flags}
                         for pc in postal_codes])


def _address_frame(rows, flags=""):
    """rows: list of (postal_code, civic_number, street_name) tuples."""
    return pd.DataFrame([
        {"postal_code": pc, "civic_number": civic, "street_name": street,
         "quality_flags": flags}
        for pc, civic, street in rows
    ])


def _on_address_frame(rows, flags=""):
    """rows: list of (postal_code, civic_number, street_name, city) tuples."""
    return pd.DataFrame([
        {"postal_code": pc, "civic_number": civic, "street_name": street,
         "city": city, "quality_flags": flags}
        for pc, civic, street, city in rows
    ])


def test_exact_postal_code_wins():
    r = geocode_addresses(_frame("M5V 3L9"), PC_POINTS, FSA_POINTS).iloc[0]
    assert (r["latitude"], r["longitude"]) == (43.64263, -79.38510)
    assert r["geo_source"] == "PC"


def test_postal_code_matching_ignores_spacing_and_case():
    """`pc_key` normalizes, so the map is keyed on the 6-char form."""
    out = geocode_addresses(_frame("m5v3l9", "M5V 3L9"), PC_POINTS, FSA_POINTS)
    assert out["geo_source"].tolist() == ["PC", "PC"]
    assert out["latitude"].nunique() == 1


def test_falls_back_to_fsa_when_the_postal_code_is_unknown():
    r = geocode_addresses(_frame("M5V 9Z9"), PC_POINTS, FSA_POINTS).iloc[0]
    assert r["geo_source"] == "FSA"
    assert r["latitude"] == 43.6440
    assert "GEO_FROM_FSA" in r["quality_flags"]


def test_unmatched_row_is_flagged_and_left_null():
    r = geocode_addresses(_frame("K1A 0A6"), PC_POINTS, FSA_POINTS).iloc[0]
    assert r["geo_source"] == ""
    assert pd.isna(r["latitude"]) and pd.isna(r["longitude"])
    assert "GEO_UNMATCHED" in r["quality_flags"]


def test_exact_match_adds_no_flag():
    """A clean geocode must not pollute quality_flags."""
    r = geocode_addresses(_frame("M5V 3L9", flags="UNIT_EXTRACTED"),
                          PC_POINTS, FSA_POINTS).iloc[0]
    assert r["quality_flags"] == "UNIT_EXTRACTED"


def test_existing_flags_are_preserved_when_appending():
    r = geocode_addresses(_frame("A0A 1A0", flags="CITY_FROM_PC"),
                          PC_POINTS, FSA_POINTS).iloc[0]
    assert r["quality_flags"] == "CITY_FROM_PC,GEO_FROM_FSA"


def test_radius_is_carried_through():
    """Callers filter on this; an FSA centroid must not look precise."""
    out = geocode_addresses(_frame("V6C 2X8", "A0A 1A0"), PC_POINTS, FSA_POINTS)
    assert out.iloc[0]["geo_radius_m"] == 40
    assert out.iloc[1]["geo_radius_m"] == 61000


def test_empty_frame_still_gains_the_geo_columns():
    out = geocode_addresses(pd.DataFrame(columns=["postal_code", "quality_flags"]),
                            PC_POINTS, FSA_POINTS)
    assert len(out) == 0
    assert all(c in out.columns for c in GEO_COLS)


def test_no_maps_loaded_leaves_every_row_unmatched():
    """The pipeline must still run before build_point_map has been executed."""
    out = geocode_addresses(_frame("M5V 3L9", "V6C 2X8"))
    assert out["geo_source"].tolist() == ["", ""]
    assert out["latitude"].isna().all()


def test_missing_postal_code_column_does_not_crash():
    out = geocode_addresses(pd.DataFrame([{"city": "Toronto", "quality_flags": ""}]),
                            PC_POINTS, FSA_POINTS)
    assert out.iloc[0]["geo_source"] == ""


def test_null_postal_code_is_unmatched_not_an_error():
    out = geocode_addresses(pd.DataFrame([{"postal_code": None, "quality_flags": ""}]),
                            PC_POINTS, FSA_POINTS)
    assert out.iloc[0]["geo_source"] == ""


def test_input_frame_is_not_mutated():
    df = _frame("M5V 3L9")
    geocode_addresses(df, PC_POINTS, FSA_POINTS)
    assert "latitude" not in df.columns


# ---------------------------------------------------------------------------
# ADDR tier — the most precise geocode, wins over PC when both are present.
# ---------------------------------------------------------------------------
def test_exact_civic_address_wins_over_postal_code_centroid():
    df = _address_frame([("M5V 3L9", "123", "BRANT ST")])
    r = geocode_addresses(df, PC_POINTS, FSA_POINTS, ADDRESS_POINTS).iloc[0]
    assert r["geo_source"] == "ADDR"
    assert (r["latitude"], r["longitude"]) == (43.64300, -79.38520)


def test_addr_miss_falls_back_to_pc():
    """Same postal code, different civic number -- not in address_point_map."""
    df = _address_frame([("M5V 3L9", "999", "BRANT ST")])
    r = geocode_addresses(df, PC_POINTS, FSA_POINTS, ADDRESS_POINTS).iloc[0]
    assert r["geo_source"] == "PC"
    assert (r["latitude"], r["longitude"]) == (43.64263, -79.38510)


def test_addr_tier_normalizes_street_before_matching():
    """Row's street_name comes pre-normalized from transform, but the map
    lookup itself must still match on the canonical form."""
    df = _address_frame([("m5v3l9", "123", "Brant Street")])
    r = geocode_addresses(df, PC_POINTS, FSA_POINTS, ADDRESS_POINTS).iloc[0]
    assert r["geo_source"] == "ADDR"


def test_addr_tier_does_not_add_a_flag():
    r = geocode_addresses(_address_frame([("M5V 3L9", "123", "BRANT ST")], flags="UNIT_EXTRACTED"),
                          PC_POINTS, FSA_POINTS, ADDRESS_POINTS).iloc[0]
    assert r["quality_flags"] == "UNIT_EXTRACTED"


def test_no_address_map_loaded_falls_back_to_pc():
    """The pipeline must still run before build_address_point_map has been executed."""
    df = _address_frame([("M5V 3L9", "123", "BRANT ST")])
    r = geocode_addresses(df, PC_POINTS, FSA_POINTS).iloc[0]
    assert r["geo_source"] == "PC"


def test_missing_civic_number_column_does_not_crash_and_skips_addr_tier():
    r = geocode_addresses(_frame("M5V 3L9"), PC_POINTS, FSA_POINTS, ADDRESS_POINTS).iloc[0]
    assert r["geo_source"] == "PC"


# ---------------------------------------------------------------------------
# ON_ADDR tier — Ontario-only supplement, keyed by city instead of postal
# code (data/ODA_ON_v1.csv has a postal code on only ~4% of rows). Fires when
# ADDR misses; never overrides an ADDR hit.
# ---------------------------------------------------------------------------
def test_on_addr_hit_when_addr_misses():
    """No postal code at all -- ADDR can't even form a key -- but city+civic+street matches ODA."""
    df = _on_address_frame([("", "56", "RUMBELLOW CRES", "Ajax")])
    r = geocode_addresses(df, on_address_point_map=ON_ADDRESS_POINTS).iloc[0]
    assert r["geo_source"] == "ON_ADDR"
    assert (r["latitude"], r["longitude"]) == (43.88570, -79.01632)


def test_addr_wins_over_on_addr_when_both_present():
    df = _on_address_frame([("M5V 3L9", "123", "BRANT ST", "Toronto")])
    r = geocode_addresses(df, PC_POINTS, FSA_POINTS, ADDRESS_POINTS, ON_ADDRESS_POINTS).iloc[0]
    assert r["geo_source"] == "ADDR"


def test_on_addr_miss_falls_back_to_pc():
    df = _on_address_frame([("M5V 3L9", "999", "BRANT ST", "Toronto")])
    r = geocode_addresses(df, PC_POINTS, FSA_POINTS, on_address_point_map=ON_ADDRESS_POINTS).iloc[0]
    assert r["geo_source"] == "PC"


def test_on_addr_tier_does_not_add_a_flag():
    r = geocode_addresses(
        _on_address_frame([("", "56", "RUMBELLOW CRES", "Ajax")], flags="UNIT_EXTRACTED"),
        on_address_point_map=ON_ADDRESS_POINTS,
    ).iloc[0]
    assert r["quality_flags"] == "UNIT_EXTRACTED"


def test_no_on_address_map_loaded_falls_back_to_pc_or_unmatched():
    """The pipeline must still run before build_on_address_point_map has been executed."""
    df = _on_address_frame([("", "56", "RUMBELLOW CRES", "Ajax")])
    r = geocode_addresses(df).iloc[0]
    assert r["geo_source"] == ""


def test_missing_city_column_does_not_crash_and_skips_on_addr_tier():
    r = geocode_addresses(_frame("M5V 9Z9"), on_address_point_map=ON_ADDRESS_POINTS).iloc[0]
    assert r["geo_source"] == ""
