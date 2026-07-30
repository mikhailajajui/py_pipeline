"""Generate `data/bronze/branches.csv` — a branch dimension on real buildings.

The branch network is fictional; the *locations* are not. Each branch is a point
sampled out of the rooftop index built by `ontario_address_cleaning.ipynb`
(Step 5b) from the OpenAddresses provincial extracts — 16,278,161 civic address
points across 12 provinces and territories. So a branch has a real civic number
on a real street at real coordinates, and `branch_distance.ipynb`'s answers are
checkable against a map instead of merely plausible.

Why sampled rather than hand-written: a hand-written list of forty plausible
branch addresses is forty chances to invent a street that does not exist or pair
a postal code with the wrong city, and nothing in the repo would catch it.

Reads the rooftop `.npy` arrays directly rather than its `points.parquet`
export. The arrays are memory-mapped, so drawing a few hundred candidate rows
touches a few hundred pages; the parquet path would decode most of 283 MB to
reach the same rows.

Sampling is uniform over address points, which concentrates branches in dense
urban areas. That is where branches go, so it is left alone — but uniform
sampling would also happily put three branches on one Toronto block, which is
what `--min-sep-km` exists to prevent.

Inputs (all under `data/reference/`, all git-ignored — build them first):
    rooftop/{prov,street_id,num,suf,lat,lon}.npy, rooftop/streets.txt
        ontario_address_cleaning.ipynb, Step 5b (REBUILD_ROOFTOP = True)
    openaddresses_pc_point.csv, openaddresses_pc_city.csv
        pipelines/address/build_point_map.py and build_fsa_map.py

Usage:
    python gen_branches.py                          # 40 branches, seed 42
    python gen_branches.py --branches 100           # rescale the province quotas
    python gen_branches.py --min-sep-km 50          # spread them further apart
    python gen_branches.py --seed 7 --dry-run       # preview, write nothing
    python gen_branches.py --out data/bronze/x.csv
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from pipelines.address.distance import haversine_m, nearest

ROOT = Path(__file__).resolve().parent
REF_DIR = ROOT / "data" / "reference"
ROOFTOP_DIR = REF_DIR / "rooftop"
PC_POINT_CSV = REF_DIR / "openaddresses_pc_point.csv"
PC_CITY_CSV = REF_DIR / "openaddresses_pc_city.csv"
DEFAULT_OUT = "data/bronze/branches.csv"

# Positional: `prov.npy` stores an index into this list. Copied verbatim from
# the notebook's Step 5b cell -- if the two ever disagree, every branch gets
# labelled with the wrong province and nothing else in the pipeline notices.
PROVINCES_INDEXED = ["AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU",
                     "ON", "PE", "QC", "SK", "YT"]

# Relative branch weight per province, roughly by population. NU is absent from
# OpenAddresses (no provincial extract exists) so it can get no branches, and NT
# and YT have 7k and 24k points respectively -- too thin to be worth a branch at
# the default network size.
PROVINCE_WEIGHTS = {
    "ON": 14, "QC": 9, "BC": 6, "AB": 5, "MB": 1,
    "SK": 1, "NS": 1, "NB": 1, "NL": 1, "PE": 1,
}

# Candidate draws per branch wanted. Uniform sampling clusters in metros, so
# most candidates in a dense province lose the minimum-separation test; this
# buys enough of them to still fill the quota.
CANDIDATES_PER_BRANCH = 60

# A civic number above this is index noise (`num.npy` maxes at 999,237), and 0
# means the source had no number at all. A branch needs a real street address.
MAX_CIVIC_NUMBER = 99_999


def load_rooftop(d: Path) -> dict:
    """Memory-map the rooftop arrays and read the street key table."""
    missing = [n for n in ("prov", "street_id", "num", "suf", "lat", "lon")
               if not (d / f"{n}.npy").exists()]
    if missing or not (d / "streets.txt").exists():
        raise FileNotFoundError(
            f"Rooftop index incomplete at {d} (missing: {', '.join(missing) or 'streets.txt'}). "
            "Build it with ontario_address_cleaning.ipynb Step 5b (REBUILD_ROOFTOP = True)."
        )
    return {
        # `prov` drives the province filter, so it is read outright rather than
        # mapped: 16 MB resident against a full scan on every comparison.
        "prov": np.load(d / "prov.npy"),
        "street_id": np.load(d / "street_id.npy", mmap_mode="r"),
        "num": np.load(d / "num.npy", mmap_mode="r"),
        "suf": np.load(d / "suf.npy", mmap_mode="r"),
        "lat": np.load(d / "lat.npy", mmap_mode="r"),
        "lon": np.load(d / "lon.npy", mmap_mode="r"),
        "streets": (d / "streets.txt").read_text(encoding="utf-8").split("\n"),
    }


def province_quotas(total: int) -> dict[str, int]:
    """Split `total` branches across provinces on PROVINCE_WEIGHTS.

    Largest-remainder, so the quotas always sum to exactly `total` instead of
    drifting by a couple of branches after rounding.
    """
    weight_sum = sum(PROVINCE_WEIGHTS.values())
    exact = {p: total * w / weight_sum for p, w in PROVINCE_WEIGHTS.items()}
    quotas = {p: int(v) for p, v in exact.items()}
    short = total - sum(quotas.values())
    # Ties broken by province code, so the result does not depend on dict order.
    for p in sorted(exact, key=lambda p: (-(exact[p] - quotas[p]), p))[:short]:
        quotas[p] += 1
    return {p: q for p, q in quotas.items() if q > 0}


def sample_points(rooftop: dict, quotas: dict[str, int], min_sep_m: float,
                  seed: int) -> pd.DataFrame:
    """Draw branch points province by province, no two within `min_sep_m`.

    Separation is checked against every branch already accepted, including those
    from other provinces — Ottawa and Gatineau are 5 km apart across a boundary,
    and two branches there would be as redundant as two on one street.
    """
    rng = np.random.default_rng(seed)
    prov = rooftop["prov"]
    num = rooftop["num"]
    kept: list[dict] = []
    kept_lat: list[float] = []
    kept_lon: list[float] = []

    # Fixed province order, so a given seed always produces the same file.
    for code in sorted(quotas):
        pid = PROVINCES_INDEXED.index(code)
        pool = np.flatnonzero(prov == pid)
        if pool.size == 0:
            print(f"  {code}: no points in the rooftop index — skipped", file=sys.stderr)
            continue

        want = quotas[code]
        draw = min(pool.size, want * CANDIDATES_PER_BRANCH)
        candidates = rng.choice(pool, size=draw, replace=False)
        # One fancy-index per array instead of per candidate: the mmap'd reads
        # are the only expensive part of this function.
        c_num = np.asarray(num[candidates], dtype=np.int64)
        c_lat = np.asarray(rooftop["lat"][candidates], dtype=np.float64) / 1e7
        c_lon = np.asarray(rooftop["lon"][candidates], dtype=np.float64) / 1e7
        c_sid = np.asarray(rooftop["street_id"][candidates], dtype=np.int64)
        c_suf = np.asarray(rooftop["suf"][candidates], dtype=np.int64)

        taken = 0
        for i in range(len(candidates)):
            if taken == want:
                break
            if not (1 <= c_num[i] <= MAX_CIVIC_NUMBER):
                continue
            if kept_lat:
                d = haversine_m(c_lat[i], c_lon[i], np.array(kept_lat), np.array(kept_lon))
                if d.min() < min_sep_m:
                    continue
            street_key = rooftop["streets"][c_sid[i]]
            kept.append({
                "civic_number": int(c_num[i]),
                "unit_suffix": chr(c_suf[i]) if c_suf[i] else "",
                "street_key": street_key,
                "street_name": render_street(street_key, code),
                "region": code,
                "latitude": round(float(c_lat[i]), 7),
                "longitude": round(float(c_lon[i]), 7),
            })
            kept_lat.append(float(c_lat[i]))
            kept_lon.append(float(c_lon[i]))
            taken += 1

        if taken < want:
            print(f"  {code}: wanted {want}, placed {taken} — "
                  f"{draw:,} candidates could not yield more at "
                  f"{min_sep_m / 1000:g} km separation", file=sys.stderr)

    return pd.DataFrame(kept)


_ESCAPE_RE = re.compile(r"\\[uU]([0-9A-Fa-f]{4})")
_WORD_RE = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)*", re.UNICODE)


def decode_escapes(value: str) -> str:
    r"""Turn a leftover JSON escape back into its character: `\U00C9` -> `É`.

    13,971 of the index's 240,669 street keys carry these. The rooftop builder
    scrapes the geojson with regexes rather than `json.loads` — a deliberate
    trade for speed over 11 GB, documented in the notebook — so `"Écores"`
    reaches `streets.txt` with the escape intact and then gets upper-cased into
    `\U00C9CORES`. Decoding here fixes the name we publish; the key itself is
    still stored raw, because that is what the index is actually keyed on.
    """
    return _ESCAPE_RE.sub(lambda m: chr(int(m.group(1), 16)), value)


def title_case(value: str) -> str:
    """Title-case that understands apostrophes.

    `str.title()` capitalizes the letter after every apostrophe, giving
    `St. John'S` and `Bois D'Arc`. Here a letter after an apostrophe is
    capitalized only when what precedes it is a one-letter elision — so
    `D'Orléans` and `L'Île` keep their capital while `John's` does not.
    """
    def fix(match: re.Match) -> str:
        parts = match.group(0).split("'")
        out = [parts[0].capitalize()]
        for prev, part in zip(parts, parts[1:]):
            out.append(part.capitalize() if len(prev) == 1 else part.lower())
        return "'".join(out)

    return _WORD_RE.sub(fix, value)


def render_street(street_key: str, region: str) -> str:
    """`CORE|TYPE` -> a readable street name.

    The index key is normalized and order-insensitive by design (see
    `street_index_key` in the notebook), so this is a reconstruction, not the
    source spelling: `CHAMPLAIN|RUE` was written `rue Champlain`. Quebec keys
    are rendered type-first for that reason. The raw key is kept in its own
    column so nothing is lost to the guess.
    """
    core, _, stype = decode_escapes(street_key).partition("|")
    if not stype:
        return core
    return f"{stype} {core}" if region == "QC" else f"{core} {stype}"


def reverse_geocode(branches: pd.DataFrame) -> pd.DataFrame:
    """Attach the nearest postal code, its city, and how far away it was.

    The rooftop index carries no postal code — the provincial extracts populate
    that field on ~10% of rows, which is why the whole pipeline keys city and
    province off the countrywide dump instead. So the branch's postal code is
    inferred from the nearest centroid in `openaddresses_pc_point.csv`, and
    `pc_snap_m` publishes the distance to it rather than implying the match is
    exact: in a sparse area the nearest centroid can be kilometres off, and a
    consumer deserves to see that before joining on it.
    """
    for path in (PC_POINT_CSV, PC_CITY_CSV):
        if not path.exists():
            raise FileNotFoundError(
                f"Missing {path}. Build it with "
                "`python -m pipelines.address.build_point_map` / `build_fsa_map`."
            )

    pc = pd.read_csv(PC_POINT_CSV, usecols=["postal_code", "latitude", "longitude"],
                     dtype={"postal_code": str})
    idx, dist = nearest(branches["latitude"], branches["longitude"],
                        pc["latitude"], pc["longitude"], k=1)
    hits = pc.iloc[idx[:, 0]].reset_index(drop=True)

    cities = pd.read_csv(PC_CITY_CSV, usecols=["postal_code", "city"], dtype=str)
    city_by_pc = dict(zip(cities["postal_code"], cities["city"]))

    out = branches.copy()
    out["postal_code"] = [f"{p[:3]} {p[3:]}" for p in hits["postal_code"]]
    out["city"] = [city_by_pc.get(p, "") for p in hits["postal_code"]]
    out["pc_snap_m"] = np.round(dist[:, 0], 1)
    return out


def name_branches(branches: pd.DataFrame) -> pd.DataFrame:
    """Sort into a stable order, assign `BR###` ids, and build display names."""
    out = (branches
           .sort_values(["region", "city", "street_name", "civic_number"], kind="stable")
           .reset_index(drop=True))
    out["branch_id"] = [f"BR{i:03d}" for i in range(1, len(out) + 1)]

    names = []
    seen: dict[str, int] = {}
    for city, street in zip(out["city"], out["street_name"]):
        base = f"{title_case(city) or 'Unknown'} — {title_case(street)}"
        # Two branches in one city on the same street would otherwise share a
        # label; the city alone repeats often enough to need the counter.
        seen[city] = seen.get(city, 0) + 1
        names.append(base if seen[city] == 1 else f"{base} #{seen[city]}")
    out["branch_name"] = names

    return out[["branch_id", "branch_name", "civic_number", "unit_suffix",
                "street_name", "street_key", "city", "region", "postal_code",
                "latitude", "longitude", "pc_snap_m"]]


def summarize(branches: pd.DataFrame, min_sep_m: float) -> None:
    """Report what was produced, including the checks that could still fail."""
    print(f"\n{len(branches)} branches across {branches['region'].nunique()} provinces")
    print("  per province:", branches["region"].value_counts().to_dict())

    snap = branches["pc_snap_m"]
    print(f"  postal-code snap distance: median {snap.median():,.0f} m, "
          f"max {snap.max():,.0f} m")
    far = branches[snap > 2_000]
    if len(far):
        print(f"  {len(far)} branch(es) snapped >2 km to their postal code — "
              "the code is a neighbourhood marker there, not an address:")
        for _, r in far.iterrows():
            print(f"    {r['branch_id']} {r['city']} {r['region']} "
                  f"{r['postal_code']} ({r['pc_snap_m']:,.0f} m)")

    if len(branches) > 1:
        d = haversine_m(branches["latitude"].to_numpy()[:, None],
                        branches["longitude"].to_numpy()[:, None],
                        branches["latitude"].to_numpy()[None, :],
                        branches["longitude"].to_numpy()[None, :])
        np.fill_diagonal(d, np.inf)
        closest = d.min()
        print(f"  closest pair: {closest / 1000:,.1f} km "
              f"(floor is {min_sep_m / 1000:g} km)")
        assert closest >= min_sep_m, "minimum separation violated"

    missing_city = int((branches["city"] == "").sum())
    if missing_city:
        print(f"  {missing_city} branch(es) have no city for their postal code")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--branches", type=int, default=40,
                        help="how many branches to place (default 40)")
    parser.add_argument("--min-sep-km", type=float, default=20.0,
                        help="minimum distance between any two branches (default 20)")
    parser.add_argument("--seed", type=int, default=42, help="RNG seed (reproducible)")
    parser.add_argument("--out", default=DEFAULT_OUT,
                        help=f"output CSV (default {DEFAULT_OUT})")
    parser.add_argument("--dry-run", action="store_true",
                        help="print the result, write nothing")
    args = parser.parse_args()

    if args.branches < 1:
        parser.error("--branches must be at least 1")
    min_sep_m = args.min_sep_km * 1000.0

    rooftop = load_rooftop(ROOFTOP_DIR)
    print(f"Rooftop index: {len(rooftop['prov']):,} points, "
          f"{len(rooftop['streets']):,} street keys")

    quotas = province_quotas(args.branches)
    print(f"Quotas for {args.branches} branches: {quotas}")

    branches = sample_points(rooftop, quotas, min_sep_m, args.seed)
    if branches.empty:
        print("No branches could be placed.", file=sys.stderr)
        return 1

    branches = name_branches(reverse_geocode(branches))
    summarize(branches, min_sep_m)

    if args.dry_run:
        print("\n--dry-run: nothing written\n")
        print(branches.to_string(index=False))
        return 0

    out_path = ROOT / args.out if not Path(args.out).is_absolute() else Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    branches.to_csv(out_path, index=False)
    print(f"\nWrote {len(branches)} branches to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
