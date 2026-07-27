"""ON-address-point-map builder: the Ontario/ODA civic-address supplement,
keyed by city instead of postal code -- and what gets rejected."""
import csv

import pytest

from pipelines.address.build_on_address_point_map import build

FIELDS = ["latitude", "longitude", "street_no", "street", "city", "postal_code"]


def _row(street_no=None, street=None, city=None, lat=None, lon=None, postal_code=""):
    return {
        "latitude": "" if lat is None else lat,
        "longitude": "" if lon is None else lon,
        "street_no": "" if street_no is None else street_no,
        "street": "" if street is None else street,
        "city": "" if city is None else city,
        "postal_code": postal_code,
    }


@pytest.fixture
def oda_csv(tmp_path):
    """Write ODA-shaped CSV rows to a temp file, return the path."""
    def _write(*rows):
        src = tmp_path / "mini_oda.csv"
        with open(src, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)
        return src
    return _write


def _hit(df, city_key, civic_number, street_key):
    hit = df[(df["city_key"] == city_key)
             & (df["civic_number"] == civic_number)
             & (df["street_key"] == street_key)]
    assert len(hit) == 1, f"expected exactly one row for {city_key}/{civic_number}/{street_key}"
    return hit.iloc[0]


def test_single_address_is_its_own_point(oda_csv):
    df = build(oda_csv(_row("56", "Rumbellow Crescent", "Ajax", 43.88570, -79.01632)))
    row = _hit(df, "AJAX", "56", "RUMBELLOW CRES")
    assert (row["latitude"], row["longitude"]) == (43.88570, -79.01632)
    assert row["n_points"] == 1
    assert row["radius_m"] == 0


def test_street_name_normalized_same_way_as_transform(oda_csv):
    df = build(oda_csv(_row("123", "North Brant Street", "Toronto", 43.0, -79.0)))
    assert df.iloc[0]["street_key"] == "N BRANT ST"


def test_no_postal_code_needed(oda_csv):
    """The whole point of this builder -- ODA rows are usable with no postal code at all."""
    df = build(oda_csv(_row("56", "Rumbellow Crescent", "Ajax", 43.88570, -79.01632, postal_code="")))
    assert len(df) == 1


def test_two_units_at_one_civic_address_average_together(oda_csv):
    df = build(oda_csv(
        _row("123", "Brant St", "Toronto", 43.0, -79.0),
        _row("123", "Brant St", "Toronto", 43.2, -79.0),
    ))
    row = _hit(df, "TORONTO", "123", "BRANT ST")
    assert row["latitude"] == pytest.approx(43.1)
    assert row["n_points"] == 2


def test_different_cities_stay_distinct(oda_csv):
    """Same civic number + street, different city -- must not collide."""
    df = build(oda_csv(
        _row("123", "Brant St", "Toronto", 43.0, -79.0),
        _row("123", "Brant St", "Ottawa", 45.0, -75.0),
    ))
    assert len(df) == 2
    assert set(df["city_key"]) == {"TORONTO", "OTTAWA"}


def test_different_civic_numbers_stay_distinct(oda_csv):
    df = build(oda_csv(
        _row("123", "Brant St", "Toronto", 43.0, -79.0),
        _row("125", "Brant St", "Toronto", 43.5, -79.0),
    ))
    assert len(df) == 2
    assert set(df["civic_number"]) == {"123", "125"}


def test_missing_civic_number_is_skipped(oda_csv):
    df = build(oda_csv(
        _row(None, "Brant St", "Toronto", 43.0, -79.0),
        _row("123", "Brant St", "Toronto", 43.0, -79.0),
    ))
    assert len(df) == 1


def test_missing_street_is_skipped(oda_csv):
    df = build(oda_csv(
        _row("123", None, "Toronto", 43.0, -79.0),
        _row("123", "Brant St", "Toronto", 43.0, -79.0),
    ))
    assert len(df) == 1


def test_missing_city_is_skipped(oda_csv):
    df = build(oda_csv(
        _row("123", "Brant St", None, 43.0, -79.0),
        _row("123", "Brant St", "Toronto", 43.0, -79.0),
    ))
    assert len(df) == 1


def test_missing_coordinates_are_skipped(oda_csv):
    df = build(oda_csv(
        _row("123", "Brant St", "Toronto"),
        _row("123", "Brant St", "Toronto", 43.0, -79.0),
    ))
    assert len(df) == 1


def test_coordinates_outside_canada_are_rejected(oda_csv):
    df = build(oda_csv(
        _row("123", "Brant St", "Toronto", 40.0, -79.0),      # too far south
        _row("123", "Brant St", "Toronto", 43.0, 79.0),       # wrong hemisphere
        _row("123", "Brant St", "Toronto", 43.64263, -79.0),  # the only good one
    ))
    row = _hit(df, "TORONTO", "123", "BRANT ST")
    assert row["n_points"] == 1
    assert row["latitude"] == 43.64263


def test_limit_stops_the_scan_early(oda_csv):
    src = oda_csv(
        _row("123", "Brant St", "Toronto", 43.0, -79.0),
        _row("456", "Oak Ave", "Ottawa", 45.0, -75.0),
    )
    df = build(src, limit=1)
    assert df["city_key"].tolist() == ["TORONTO"]
