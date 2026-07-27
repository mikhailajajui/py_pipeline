"""Address-point-map builder: civic-address centroids and what gets rejected."""
import json

import pytest

from pipelines.address.build_address_point_map import build


def _feature(postcode, number=None, street=None, lon=None, lat=None):
    geometry = None if lon is None else {"type": "Point", "coordinates": [lon, lat]}
    props = {"postcode": postcode}
    if number is not None:
        props["number"] = number
    if street is not None:
        props["street"] = street
    return json.dumps({"type": "Feature", "properties": props, "geometry": geometry})


@pytest.fixture
def geojson(tmp_path):
    """Write line-delimited GeoJSON features to a temp file, return the path."""
    def _write(*features):
        src = tmp_path / "mini.geojson"
        src.write_text("\n".join(features) + "\n")
        return src
    return _write


def _row(df, postal_code, civic_number, street_key):
    hit = df[(df["postal_code"] == postal_code)
             & (df["civic_number"] == civic_number)
             & (df["street_key"] == street_key)]
    assert len(hit) == 1, f"expected exactly one row for {postal_code}/{civic_number}/{street_key}"
    return hit.iloc[0]


def test_single_address_is_its_own_point(geojson):
    df = build(geojson(_feature("M5V 3L9", "123", "Brant Street", -79.38510, 43.64263)))
    row = _row(df, "M5V3L9", "123", "BRANT ST")
    assert (row["latitude"], row["longitude"]) == (43.64263, -79.38510)
    assert row["n_points"] == 1
    assert row["radius_m"] == 0


def test_street_name_normalized_same_way_as_transform(geojson):
    """OpenAddresses spells it 'Street'; transform.parse_street outputs 'ST'."""
    df = build(geojson(_feature("M5V 3L9", "123", "North Brant Street", -79.0, 43.0)))
    assert df.iloc[0]["street_key"] == "N BRANT ST"


def test_two_units_at_one_civic_address_average_together(geojson):
    df = build(geojson(
        _feature("M5V 3L9", "123", "Brant St", -79.0, 43.0),
        _feature("M5V 3L9", "123", "Brant St", -79.0, 43.2),
    ))
    row = _row(df, "M5V3L9", "123", "BRANT ST")
    assert row["latitude"] == pytest.approx(43.1)
    assert row["n_points"] == 2


def test_different_civic_numbers_stay_distinct(geojson):
    df = build(geojson(
        _feature("M5V 3L9", "123", "Brant St", -79.0, 43.0),
        _feature("M5V 3L9", "125", "Brant St", -79.0, 43.5),
    ))
    assert len(df) == 2
    assert set(df["civic_number"]) == {"123", "125"}


def test_missing_number_is_skipped(geojson):
    df = build(geojson(
        _feature("M5V 3L9", None, "Brant St", -79.0, 43.0),
        _feature("M5V 3L9", "123", "Brant St", -79.0, 43.0),
    ))
    assert len(df) == 1


def test_missing_street_is_skipped(geojson):
    df = build(geojson(
        _feature("M5V 3L9", "123", None, -79.0, 43.0),
        _feature("M5V 3L9", "123", "Brant St", -79.0, 43.0),
    ))
    assert len(df) == 1


def test_null_geometry_is_skipped(geojson):
    df = build(geojson(
        _feature("M5V 3L9", "123", "Brant St"),
        _feature("M5V 3L9", "123", "Brant St", -79.38510, 43.64263),
    ))
    row = _row(df, "M5V3L9", "123", "BRANT ST")
    assert row["n_points"] == 1


def test_partial_postal_code_is_rejected(geojson):
    """Address-level matching needs the full 6-char code; no FSA-only entry."""
    df = build(geojson(_feature("M5V", "123", "Brant St", -79.0, 43.6)))
    assert df.empty


def test_invalid_fsa_is_skipped(geojson):
    df = build(geojson(
        _feature("D1D 1D1", "123", "Brant St", -79.0, 43.0),
        _feature("M5V 3L9", "123", "Brant St", -79.0, 43.0),
    ))
    assert df["postal_code"].tolist() == ["M5V3L9"]


def test_coordinates_outside_canada_are_rejected(geojson):
    df = build(geojson(
        _feature("M5V 3L9", "123", "Brant St", -79.0, 40.0),      # too far south
        _feature("M5V 3L9", "123", "Brant St", 79.0, 43.0),       # wrong hemisphere
        _feature("M5V 3L9", "123", "Brant St", -79.0, 43.64263),  # the only good one
    ))
    row = _row(df, "M5V3L9", "123", "BRANT ST")
    assert row["n_points"] == 1
    assert row["latitude"] == 43.64263


def test_limit_stops_the_scan_early(geojson):
    src = geojson(
        _feature("M5V 3L9", "123", "Brant St", -79.0, 43.0),
        _feature("V6C 2X8", "456", "Oak Ave", -123.1, 49.2),
    )
    df = build(src, limit=1)
    assert df["postal_code"].tolist() == ["M5V3L9"]
