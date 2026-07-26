"""Point-map builder: centroids, precision radius, and what gets rejected."""
import json

import pytest

from pipelines.address.build_point_map import build


def _feature(postcode, lon=None, lat=None):
    geometry = None if lon is None else {"type": "Point", "coordinates": [lon, lat]}
    return json.dumps({"type": "Feature",
                       "properties": {"postcode": postcode},
                       "geometry": geometry})


@pytest.fixture
def geojson(tmp_path):
    """Write line-delimited GeoJSON features to a temp file, return the path."""
    def _write(*features):
        src = tmp_path / "mini.geojson"
        src.write_text("\n".join(features) + "\n")
        return src
    return _write


def test_single_point_is_its_own_centroid(geojson):
    pc_df, _ = build(geojson(_feature("M5V 3L9", -79.38510, 43.64263)))
    row = pc_df.set_index("postal_code").loc["M5V3L9"]
    assert (row["latitude"], row["longitude"]) == (43.64263, -79.38510)
    assert row["n_points"] == 1
    assert row["radius_m"] == 0


def test_centroid_is_the_mean_of_contributing_points(geojson):
    pc_df, _ = build(geojson(
        _feature("M5V 3L9", -79.0, 43.0),
        _feature("M5V 3L9", -79.0, 43.2),
    ))
    row = pc_df.set_index("postal_code").loc["M5V3L9"]
    assert row["latitude"] == pytest.approx(43.1)
    assert row["n_points"] == 2


def test_radius_is_half_the_spread_of_the_source_points(geojson):
    """0.2 degrees of latitude is ~22.3 km, so the radius is ~11.1 km."""
    pc_df, _ = build(geojson(
        _feature("M5V 3L9", -79.0, 43.0),
        _feature("M5V 3L9", -79.0, 43.2),
    ))
    assert pc_df.set_index("postal_code").loc["M5V3L9", "radius_m"] == pytest.approx(11132, rel=0.01)


def test_fsa_map_aggregates_across_postal_codes(geojson):
    pc_df, fsa_df = build(geojson(
        _feature("M5V 3L9", -79.0, 43.0),
        _feature("M5V 1J1", -79.0, 43.2),
    ))
    assert len(pc_df) == 2
    fsa = fsa_df.set_index("fsa").loc["M5V"]
    assert fsa["n_points"] == 2
    assert fsa["latitude"] == pytest.approx(43.1)


def test_null_geometry_is_skipped(geojson):
    """~7% of the countrywide dump has "geometry": null."""
    pc_df, _ = build(geojson(
        _feature("M5V 3L9"),
        _feature("M5V 3L9", -79.38510, 43.64263),
    ))
    assert pc_df.set_index("postal_code").loc["M5V3L9", "n_points"] == 1


def test_coordinates_outside_canada_are_rejected(geojson):
    """Guards against a source that swapped lat/lon or shipped a bad point."""
    pc_df, _ = build(geojson(
        _feature("M5V 3L9", -79.0, 40.0),      # too far south
        _feature("M5V 3L9", 79.0, 43.0),       # wrong hemisphere
        _feature("M5V 3L9", -79.0, 43.64263),  # the only good one
    ))
    row = pc_df.set_index("postal_code").loc["M5V3L9"]
    assert row["n_points"] == 1
    assert row["latitude"] == 43.64263


def test_invalid_fsa_is_skipped(geojson):
    """D, F, I, O, Q, U never appear in a Canadian postal code."""
    pc_df, fsa_df = build(geojson(
        _feature("D1D 1D1", -79.0, 43.0),
        _feature("M5V 3L9", -79.0, 43.0),
    ))
    assert pc_df["postal_code"].tolist() == ["M5V3L9"]
    assert fsa_df["fsa"].tolist() == ["M5V"]


def test_rural_and_urban_codes_are_both_indexed(geojson):
    pc_df, _ = build(geojson(
        _feature("A0A 1A0", -52.9, 47.5),
        _feature("M5V 3L9", -79.0, 43.6),
    ))
    assert set(pc_df["postal_code"]) == {"A0A1A0", "M5V3L9"}


def test_partial_postal_code_lands_in_the_fsa_map_only(geojson):
    """A 3-char code still positions its FSA but cannot be a full-PC entry."""
    pc_df, fsa_df = build(geojson(_feature("M5V", -79.0, 43.6)))
    assert pc_df.empty
    assert fsa_df["fsa"].tolist() == ["M5V"]


def test_limit_stops_the_scan_early(geojson):
    src = geojson(
        _feature("M5V 3L9", -79.0, 43.0),
        _feature("V6C 2X8", -123.1, 49.2),
    )
    pc_df, _ = build(src, limit=1)
    assert pc_df["postal_code"].tolist() == ["M5V3L9"]
