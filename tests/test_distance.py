"""Great-circle distance helpers: known distances, shapes, and determinism.

Pure — no database, so these run without the `mssql-python` driver.

The reference distances are independent of the implementation: a degree of
latitude and the antipodal half-circumference both follow from the radius
constant alone, and the Toronto-Montreal pair is a published figure. Asserting
the code against itself would only prove it is consistent.
"""
import math

import numpy as np
import pandas as pd
import pytest

from pipelines.address.distance import (
    EARTH_RADIUS_M,
    grid_bin,
    haversine_m,
    nearest,
    pair_distances,
    pair_matrix,
    radius_of_gyration,
)

# CN Tower and downtown Montreal. Published great-circle separation ~505 km.
CN_TOWER = (43.6426, -79.3871)
MONTREAL = (45.5019, -73.5674)
VANCOUVER = (49.2827, -123.1207)


# --- haversine_m -------------------------------------------------------------

def test_identical_points_are_zero_apart():
    assert haversine_m(*CN_TOWER, *CN_TOWER) == 0.0


def test_distance_is_symmetric():
    there = haversine_m(*CN_TOWER, *MONTREAL)
    back = haversine_m(*MONTREAL, *CN_TOWER)
    assert there == pytest.approx(back, abs=1e-9)


def test_one_degree_of_latitude_is_a_360th_of_the_circumference():
    expected = 2 * np.pi * EARTH_RADIUS_M / 360
    assert haversine_m(0, 0, 1, 0) == pytest.approx(expected, abs=0.001)


def test_a_degree_of_latitude_is_the_same_length_at_every_latitude():
    """Meridians are great circles. A formula that shrank this with latitude
    would be confusing longitude for latitude."""
    assert haversine_m(0, 0, 1, 0) == pytest.approx(haversine_m(60, 0, 61, 0), abs=0.001)


def test_a_degree_of_longitude_shrinks_with_latitude():
    """cos(60 degrees) = 0.5, so the parallel at 60N is half as long."""
    at_equator = haversine_m(0, 0, 0, 1)
    at_sixty = haversine_m(60, 0, 60, 1)
    assert at_sixty == pytest.approx(at_equator * 0.5, rel=1e-4)


def test_toronto_to_montreal_matches_the_published_distance():
    d = haversine_m(*CN_TOWER, *MONTREAL)
    assert d == pytest.approx(505_000, abs=3_000)


def test_antipodal_points_are_half_a_circumference_apart():
    """The arcsin domain clip lives here: `a` can exceed 1 by a few ulps."""
    assert haversine_m(0, 0, 0, 180) == pytest.approx(np.pi * EARTH_RADIUS_M, rel=1e-12)


def test_broadcasting_produces_the_n_by_b_matrix():
    u_lat, u_lon = np.array([43.65, 45.50]), np.array([-79.38, -73.57])
    b_lat, b_lon = np.array([43.64, 45.51, 49.28]), np.array([-79.39, -73.56, -123.12])
    d = haversine_m(u_lat[:, None], u_lon[:, None], b_lat[None, :], b_lon[None, :])
    assert d.shape == (2, 3)
    assert d[0, 0] == pytest.approx(haversine_m(43.65, -79.38, 43.64, -79.39))


def test_scalar_inputs_return_a_scalar_shaped_result():
    assert haversine_m(*CN_TOWER, *MONTREAL).shape == ()


# --- nearest -----------------------------------------------------------------

def _grid():
    """Three users, three branches: user i is closest to branch i."""
    u_lat, u_lon = [43.65, 45.50, 49.28], [-79.38, -73.57, -123.12]
    b_lat, b_lon = [43.64, 45.51, 49.29], [-79.39, -73.56, -123.13]
    return u_lat, u_lon, b_lat, b_lon


def test_each_point_finds_its_own_branch():
    idx, dist = nearest(*_grid(), k=1)
    assert idx[:, 0].tolist() == [0, 1, 2]
    # Same city, so all three are within a couple of kilometres.
    assert (dist[:, 0] < 3_000).all()


def test_runner_up_is_ranked_second_and_further_away():
    idx, dist = nearest(*_grid(), k=2)
    assert idx.shape == dist.shape == (3, 2)
    assert (dist[:, 1] > dist[:, 0]).all()
    # Toronto's runner-up is Montreal, not Vancouver.
    assert idx[0, 1] == 1


def test_an_exact_tie_resolves_to_the_lowest_branch_index():
    """Two branches on the same coordinate — a duplicated branch row, which is
    the only way to get a bit-identical tie; mirroring a user between two points
    does not, because `-79.38 +/- 0.01` are not equidistant in float. Stability
    is what makes the winner repeatable rather than an implementation accident.
    """
    idx, dist = nearest([43.65], [-79.38], [43.64, 43.64], [-79.39, -79.39], k=2)
    assert dist[0, 0] == dist[0, 1]
    assert idx[0].tolist() == [0, 1]


def test_chunking_does_not_change_the_answer():
    """Guards the block arithmetic: one row at a time must equal one pass."""
    whole_idx, whole_dist = nearest(*_grid(), k=2)
    chunked_idx, chunked_dist = nearest(*_grid(), k=2, chunk=1)
    assert np.array_equal(whole_idx, chunked_idx)
    assert np.allclose(whole_dist, chunked_dist)


def test_k_is_clipped_to_the_number_of_branches():
    idx, _ = nearest([43.65], [-79.38], [43.64], [-79.39], k=5)
    assert idx.shape == (1, 1)


def test_missing_user_coordinates_are_refused():
    """A nan coordinate would otherwise return a real branch id beside a nan
    distance, which reads downstream as a located user."""
    with pytest.raises(ValueError, match="nan"):
        nearest([43.65, np.nan], [-79.38, np.nan], [43.64], [-79.39])


def test_no_branches_is_refused():
    with pytest.raises(ValueError, match="no B-points"):
        nearest([43.65], [-79.38], [], [])


def test_mismatched_lat_lon_lengths_are_refused():
    with pytest.raises(ValueError, match="same length"):
        nearest([43.65, 45.50], [-79.38], [43.64], [-79.39])


# --- pair_distances / pair_matrix --------------------------------------------

IDS = ["BR001", "BR002", "BR003"]
LATS = [43.65, 45.50, 49.28]
LONS = [-79.38, -73.57, -123.12]


def test_pair_table_holds_every_ordered_pair_except_self():
    pairs = pair_distances(IDS, LATS, LONS)
    assert len(pairs) == len(IDS) ** 2 - len(IDS)
    assert not (pairs["a_id"] == pairs["b_id"]).any()


def test_self_pairs_are_included_on_request():
    pairs = pair_distances(IDS, LATS, LONS, include_self=True)
    assert len(pairs) == len(IDS) ** 2
    self_rows = pairs[pairs["a_id"] == pairs["b_id"]]
    assert (self_rows["distance_m"] == 0).all()


def test_both_directions_of_a_pair_carry_the_same_distance():
    pairs = pair_distances(IDS, LATS, LONS).set_index(["a_id", "b_id"])
    assert (pairs.loc[("BR001", "BR002"), "distance_m"]
            == pairs.loc[("BR002", "BR001"), "distance_m"])


def test_rank_orders_by_distance_within_each_branch():
    pairs = pair_distances(IDS, LATS, LONS)
    for _, group in pairs.groupby("a_id"):
        assert group["rank"].tolist() == list(range(1, len(group) + 1))
        assert group["distance_m"].is_monotonic_increasing


def test_column_names_are_caller_supplied():
    pairs = pair_distances(IDS, LATS, LONS, a_col="branch_a", b_col="branch_b")
    assert list(pairs.columns) == ["branch_a", "branch_b", "distance_m",
                                   "distance_km", "rank"]


def test_distance_km_agrees_with_distance_m():
    pairs = pair_distances(IDS, LATS, LONS)
    assert np.allclose(pairs["distance_km"], pairs["distance_m"] / 1000, atol=0.001)


def test_matrix_is_square_symmetric_with_a_zero_diagonal():
    m = pair_matrix(IDS, LATS, LONS)
    assert m.shape == (3, 3)
    assert list(m.index) == IDS and list(m.columns) == IDS
    assert np.array_equal(np.diag(m.to_numpy()), np.zeros(3))
    assert np.allclose(m.to_numpy(), m.to_numpy().T)


def test_matrix_and_pair_table_report_the_same_distance():
    m = pair_matrix(IDS, LATS, LONS)
    pairs = pair_distances(IDS, LATS, LONS).set_index(["a_id", "b_id"])
    assert m.loc["BR001", "BR003"] == pytest.approx(
        pairs.loc[("BR001", "BR003"), "distance_m"], abs=0.1)


def test_matrix_reproduces_the_published_toronto_montreal_distance():
    m = pair_matrix(["T", "M", "V"], [CN_TOWER[0], MONTREAL[0], VANCOUVER[0]],
                    [CN_TOWER[1], MONTREAL[1], VANCOUVER[1]])
    assert m.loc["T", "M"] == pytest.approx(505_000, abs=3_000)
    # Sanity on the long pair too: Toronto-Vancouver is ~3,350 km.
    assert m.loc["T", "V"] == pytest.approx(3_350_000, abs=30_000)


def test_mismatched_input_lengths_are_refused():
    with pytest.raises(ValueError, match="same length"):
        pair_distances(IDS, LATS[:2], LONS[:2])


def test_nan_coordinates_are_refused():
    with pytest.raises(ValueError, match="nan"):
        pair_matrix(IDS, [43.65, np.nan, 49.28], LONS)


def test_a_single_point_yields_an_empty_pair_table():
    pairs = pair_distances(["BR001"], [43.65], [-79.38])
    assert pairs.empty
    assert list(pairs.columns) == ["a_id", "b_id", "distance_m", "distance_km", "rank"]
    assert isinstance(pairs, pd.DataFrame)


# --- grid_bin ----------------------------------------------------------------

def test_nearby_points_share_a_cell():
    key, _, _ = grid_bin([43.650, 43.655], [-79.380, -79.385], cell_km=25)
    assert key[0] == key[1]


def test_distant_points_land_in_different_cells():
    key, _, _ = grid_bin([43.65, 45.50], [-79.38, -73.57], cell_km=25)
    assert key[0] != key[1]


def test_cell_centre_is_within_the_cell_of_its_point():
    """The returned centre must be close to the point that produced it, or the
    heatmap would plot counts at the wrong place."""
    key, c_lat, c_lon = grid_bin([43.65], [-79.38], cell_km=25)
    assert haversine_m(43.65, -79.38, c_lat[0], c_lon[0]) < 25_000


def test_cells_stay_equal_area_away_from_the_equator():
    """The whole point of the cos() correction. On a fixed lat/lon grid a cell at
    60N is half the ground width of an equatorial one, so a raw count per cell
    reads as a density gradient that is pure projection artefact.

    Measured by walking east and finding where the cell key flips, then
    converting that longitude step to ground metres at that latitude.
    """
    for lat in (43.0, 60.0, 75.0):
        lons = np.arange(0.0, 6.0, 0.0005)
        key, c_lat, _ = grid_bin(np.full(len(lons), lat), lons, cell_km=25)
        edges = np.flatnonzero(key[1:] != key[:-1])
        width_deg = float(np.diff(lons[edges]).mean())
        width_m = width_deg * 111_195.0 * math.cos(math.radians(float(c_lat[0])))
        assert width_m == pytest.approx(25_000, rel=0.02), f"at {lat}N"


def test_grid_is_anchored_not_data_relative():
    """Two datasets binned at the same cell size must align, so the same point
    always lands in the same cell regardless of what it was binned with."""
    alone, _, _ = grid_bin([43.65], [-79.38], cell_km=25)
    with_others, _, _ = grid_bin([10.0, 43.65, 70.0], [10.0, -79.38, -100.0], cell_km=25)
    assert alone[0] == with_others[1]


def test_cell_size_changes_the_binning():
    coarse, _, _ = grid_bin([43.65, 43.80], [-79.38, -79.38], cell_km=100)
    fine, _, _ = grid_bin([43.65, 43.80], [-79.38, -79.38], cell_km=5)
    assert coarse[0] == coarse[1]
    assert fine[0] != fine[1]


def test_grid_bin_rejects_bad_input():
    with pytest.raises(ValueError, match="same length"):
        grid_bin([43.65, 45.0], [-79.38])
    with pytest.raises(ValueError, match="positive"):
        grid_bin([43.65], [-79.38], cell_km=0)


# --- radius_of_gyration ------------------------------------------------------

def test_a_single_location_has_no_spread():
    assert radius_of_gyration([43.65], [-79.38]) == pytest.approx(0.0)


def test_repeated_visits_to_one_place_have_no_spread():
    # Tolerance is a micrometre: averaging identical coordinates and then
    # measuring back to them leaves float noise around 1e-9 m.
    r = radius_of_gyration([43.65, 43.65], [-79.38, -79.38], [10, 5])
    assert r == pytest.approx(0.0, abs=1e-6)


def test_an_even_split_gives_half_the_separation():
    """Two points 2d apart, weighted equally: the centre is the midpoint, so the
    radius is d."""
    a, b = (43.0, -79.0), (44.0, -79.0)
    separation = haversine_m(*a, *b)
    r = radius_of_gyration([a[0], b[0]], [a[1], b[1]])
    assert r == pytest.approx(separation / 2, rel=1e-6)


def test_weighting_pulls_the_centre_toward_the_busier_place():
    """A customer with 99 of 100 transactions at one branch is barely spread."""
    even = radius_of_gyration([43.0, 44.0], [-79.0, -79.0], [1, 1])
    lopsided = radius_of_gyration([43.0, 44.0], [-79.0, -79.0], [99, 1])
    assert lopsided < even / 5


def test_gyration_grows_with_separation():
    near = radius_of_gyration([43.0, 43.1], [-79.0, -79.0])
    far = radius_of_gyration([43.0, 45.0], [-79.0, -79.0])
    assert far > near * 10


def test_no_points_or_no_weight_is_nan_not_zero():
    """A customer with no transactions has an unknown spread, not a spread of
    zero — those must not aggregate the same way."""
    assert np.isnan(radius_of_gyration([], []))
    assert np.isnan(radius_of_gyration([43.65], [-79.38], [0]))


def test_gyration_rejects_mismatched_weights():
    with pytest.raises(ValueError, match="weights"):
        radius_of_gyration([43.0, 44.0], [-79.0, -79.0], [1])
