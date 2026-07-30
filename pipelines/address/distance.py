"""Great-circle distance helpers: nearest-point joins and pairwise matrices.

Used by `gen_branches.py` (minimum separation between sampled branches, and the
reverse geocode to the nearest postal-code centroid) and copied inline into
`branch_distance.ipynb`, which stays self-contained so it runs in Colab.

**Haversine, not equirectangular.** `ontario_address_cleaning.ipynb` computes
distances with an equirectangular approximation, and is right to: it runs over
every candidate point inside one postal code's search box, where the error is
sub-metre and the cost matters. Nothing here is at street scale — branch pairs
span up to ~5,000 km across Canada, where equirectangular is off by tens of
kilometres. So this module pays for the trig.

Accuracy: spherical, on the IUGG mean radius. Against the WGS84 ellipsoidal
geodesic that is ~0.3-0.5% — about 2 km on the 504 km Toronto-Montreal pair
used as the reference in `tests/test_distance.py`. That is far inside the error
already carried by the coordinates being measured: `geo_precision_m` in
`canada_clean_output.csv` runs to hundreds of metres on rooftop tiers and
kilometres on postal-code centroids. An ellipsoidal geodesic (pyproj, geopy)
would be a new dependency spent below the noise floor.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

# IUGG mean radius. The choice matters more than the formula: an equatorial
# radius (6,378,137 m) would read 0.1% long everywhere.
EARTH_RADIUS_M = 6_371_008.8


def haversine_m(lat1, lon1, lat2, lon2) -> np.ndarray:
    """Great-circle metres between two points, or two broadcastable sets.

    Every argument goes through `np.asarray`, so numpy's broadcasting rules
    decide the output shape. That is what makes the N-by-B matrix a one-liner:

        haversine_m(u_lat[:, None], u_lon[:, None],
                    b_lat[None, :], b_lon[None, :])   # -> (N, B)
    """
    lat1 = np.radians(np.asarray(lat1, dtype=np.float64))
    lon1 = np.radians(np.asarray(lon1, dtype=np.float64))
    lat2 = np.radians(np.asarray(lat2, dtype=np.float64))
    lon2 = np.radians(np.asarray(lon2, dtype=np.float64))

    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = np.sin(dlat / 2.0) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin(dlon / 2.0) ** 2
    # Clip guards the arcsin domain: `a` can land a few ulps above 1 for
    # antipodal points, and np.arcsin(1 + 1e-16) is nan, not pi/2.
    return 2.0 * EARTH_RADIUS_M * np.arcsin(np.sqrt(np.clip(a, 0.0, 1.0)))


def nearest(a_lat, a_lon, b_lat, b_lon, k: int = 2,
            chunk: int = 100_000) -> tuple[np.ndarray, np.ndarray]:
    """The `k` closest B-points to each A-point.

    Returns `(idx, dist_m)`, both shaped `(len(a_lat), k)`: positions into the
    B arrays, nearest first, and the matching distances. `k` is clipped to the
    number of B-points available.

    `k=2` is the default because the runner-up is what makes the winner
    checkable. Two branches 300 m apart and a user coordinate with a 5 km
    precision radius is not a "closest branch" answer, and only the margin
    between first and second exposes that.

    Rows are processed in blocks of `chunk`, so the N-by-B intermediate stays
    bounded no matter how large N gets: 1M users against 40 branches peaks at
    ~32 MB rather than 320 MB.

    Sorted with a stable full `argsort`, not `argpartition`. Branch counts are
    tens, where a sort of B elements is not the bottleneck, and stability buys
    something a partition cannot promise: an exact distance tie always resolves
    to the lowest B index, so repeated runs agree. If B ever reaches thousands,
    the answer is a spatial index (KD-tree / BallTree), not a faster selection.
    """
    a_lat = np.asarray(a_lat, dtype=np.float64).ravel()
    a_lon = np.asarray(a_lon, dtype=np.float64).ravel()
    b_lat = np.asarray(b_lat, dtype=np.float64).ravel()
    b_lon = np.asarray(b_lon, dtype=np.float64).ravel()

    if len(a_lat) != len(a_lon) or len(b_lat) != len(b_lon):
        raise ValueError("latitude and longitude arrays must be the same length")
    if len(b_lat) == 0:
        raise ValueError("no B-points to match against")
    # A missing coordinate would still come back with a real B index attached to
    # a nan distance, which reads downstream as "this user has a branch". Refuse
    # it here so the caller has to make the coverage gate explicit.
    if np.isnan(a_lat).any() or np.isnan(a_lon).any():
        raise ValueError("A-points contain nan coordinates — filter them first")
    if np.isnan(b_lat).any() or np.isnan(b_lon).any():
        raise ValueError("B-points contain nan coordinates")
    if chunk < 1:
        raise ValueError("chunk must be >= 1")

    k = min(k, len(b_lat))
    n = len(a_lat)
    idx = np.empty((n, k), dtype=np.int64)
    dist = np.empty((n, k), dtype=np.float64)

    for lo in range(0, n, chunk):
        hi = min(lo + chunk, n)
        d = haversine_m(a_lat[lo:hi, None], a_lon[lo:hi, None],
                        b_lat[None, :], b_lon[None, :])
        order = np.argsort(d, axis=1, kind="stable")[:, :k]
        idx[lo:hi] = order
        dist[lo:hi] = np.take_along_axis(d, order, axis=1)

    return idx, dist


def pair_distances(ids, lat, lon, include_self: bool = False,
                   a_col: str = "a_id", b_col: str = "b_id") -> pd.DataFrame:
    """Every ordered pair of points as a long edge table.

    Columns: `a_col`, `b_col`, `distance_m`, `distance_km`, `rank` — where
    `rank` 1 is the closest other point to `a_col`. Long form rather than only
    a matrix because it joins: "which branches are within 50 km of each other"
    is a `WHERE` clause here and a reshape there.

    Both directions are emitted. The distance is symmetric, but the *rank* is
    not — B may be A's nearest neighbour while A is only B's third — so
    dropping half the pairs would lose that.
    """
    ids = list(ids)
    d = _self_matrix(ids, lat, lon)

    n = len(ids)
    a_i, b_i = np.meshgrid(np.arange(n), np.arange(n), indexing="ij")
    keep = np.ones((n, n), dtype=bool) if include_self else ~np.eye(n, dtype=bool)

    out = pd.DataFrame({
        a_col: [ids[i] for i in a_i[keep]],
        b_col: [ids[i] for i in b_i[keep]],
        "distance_m": d[keep],
    })
    out["distance_km"] = (out["distance_m"] / 1000.0).round(3)
    out["distance_m"] = out["distance_m"].round(1)
    out["rank"] = out.groupby(a_col)["distance_m"].rank(method="first").astype(int)
    return out.sort_values([a_col, "rank"], kind="stable").reset_index(drop=True)


def pair_matrix(ids, lat, lon) -> pd.DataFrame:
    """The same distances as a wide, symmetric frame with a zero diagonal.

    Readable at branch scale (tens) and awkward beyond it; `pair_distances` is
    the form to build on.
    """
    ids = list(ids)
    d = np.round(_self_matrix(ids, lat, lon), 1)
    return pd.DataFrame(d, index=pd.Index(ids, name="id"), columns=ids)


def grid_bin(lat, lon, cell_km: float = 25.0) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Bin points into roughly equal-area cells. Returns `(key, cell_lat, cell_lon)`.

    `key` is a stable string id per cell; `cell_lat`/`cell_lon` are the cell
    centres, so the result can be plotted directly as a heatmap surface.

    A naive fixed lat/lon grid is *not* equal-area: at 60°N a degree of
    longitude is half its equatorial length, so cells shrink toward the pole and
    a raw count per cell reads as a density gradient that is pure projection
    artefact. Here the latitude band is fixed and the longitude step is widened
    by 1/cos(band centre), which keeps cells within a few percent of each other
    in area across Canada's 41-84°N span.

    Cells are anchored on the equator and the prime meridian rather than on the
    data, so binning two different datasets at the same `cell_km` produces
    aligned, comparable grids.
    """
    lat = np.asarray(lat, dtype=np.float64).ravel()
    lon = np.asarray(lon, dtype=np.float64).ravel()
    if len(lat) != len(lon):
        raise ValueError("lat and lon must be the same length")
    if cell_km <= 0:
        raise ValueError("cell_km must be positive")

    deg_lat = cell_km * 1000.0 / (2 * np.pi * EARTH_RADIUS_M / 360.0)
    row = np.floor(lat / deg_lat)
    band_lat = (row + 0.5) * deg_lat

    # cos() of the band centre, floored so a cell near the pole cannot widen
    # without bound (cos -> 0). Irrelevant for Canada; keeps the function total.
    shrink = np.maximum(np.cos(np.radians(band_lat)), 0.01)
    deg_lon = deg_lat / shrink
    col = np.floor(lon / deg_lon)

    cell_lat = band_lat
    cell_lon = (col + 0.5) * deg_lon
    key = np.array([f"{int(r)}_{int(c)}" for r, c in zip(row, col)], dtype=object)
    return key, np.round(cell_lat, 6), np.round(cell_lon, 6)


def radius_of_gyration(lat, lon, weights=None) -> float:
    """How spread out a set of points is, in metres, about its weighted centre.

    The standard mobility measure: a customer transacting only at one branch has
    a radius of 0, one splitting evenly between branches 40 km apart has ~20 km.
    It answers a different question from "distance to the nearest branch" —
    spread rather than displacement — so a customer can sit next door to their
    branch and still have a large radius if they also transact across the city.

    Weights are transaction counts, so a branch used fifty times pulls the
    centre fifty times as hard as one used once.
    """
    lat = np.asarray(lat, dtype=np.float64).ravel()
    lon = np.asarray(lon, dtype=np.float64).ravel()
    if len(lat) == 0:
        return float("nan")
    w = (np.ones(len(lat)) if weights is None
         else np.asarray(weights, dtype=np.float64).ravel())
    if len(w) != len(lat):
        raise ValueError("weights must match the number of points")
    total = w.sum()
    if total <= 0:
        return float("nan")

    # Centre in degrees, which is safe here: a customer's transaction points sit
    # within one metro, far from the antimeridian where averaging longitude
    # breaks down.
    c_lat = float((lat * w).sum() / total)
    c_lon = float((lon * w).sum() / total)
    d = haversine_m(c_lat, c_lon, lat, lon)
    return float(np.sqrt((w * d ** 2).sum() / total))


def _self_matrix(ids, lat, lon) -> np.ndarray:
    """Full symmetric distance matrix for one set of points."""
    lat = np.asarray(lat, dtype=np.float64).ravel()
    lon = np.asarray(lon, dtype=np.float64).ravel()
    if not (len(ids) == len(lat) == len(lon)):
        raise ValueError("ids, lat and lon must be the same length")
    if np.isnan(lat).any() or np.isnan(lon).any():
        raise ValueError("points contain nan coordinates")
    d = haversine_m(lat[:, None], lon[:, None], lat[None, :], lon[None, :])
    # Force the diagonal: haversine of a point against itself is a float error
    # away from zero, and a matrix whose diagonal reads 1e-9 fails eyeballing.
    np.fill_diagonal(d, 0.0)
    return d
