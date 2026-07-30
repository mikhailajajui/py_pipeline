"""Generate a synthetic transaction history: which branches each customer uses.

Writes two files, a fact table and the customer dimension it needs:

    data/bronze/transactions.csv    transaction_id, customer_id, branch_id,
                                    txn_ts, amount, channel
    data/bronze/customer_branch.csv customer_id, registered_branch_id,
                                    registered_at, registration_source
    data/bronze/customer_branch_labels.csv
                                    customer_id, cohort, commute_branch_id
                                    -- ground truth, joins on customer_id

**These transactions are invented. Nothing measured on them is a finding about
real customers.** They exist so `customer_transactions.ipynb` can be built and
verified end to end: the generator plants a known pattern, and the notebook's job
is to recover it. A number the notebook reports is evidence that the *analysis*
works, never evidence about a real branch network. Point the notebook at real
transactions and every conclusion has to be re-earned.

Why not uniform random customer-to-branch assignment: it would make the whole
exercise vacuous. Under uniform assignment transaction density is flat noise,
every customer looks equally far from their branch, and "which branches is this
customer using" has no answer worth computing. So the generator uses the model
that actually governs retail branch choice:

**Distance decay.** A customer's probability of transacting at a branch falls
exponentially with distance from their anchor: `p ~ exp(-d / DECAY_KM)`. At the
default 15 km scale, a branch 5 km away is ~4x more likely than one 25 km away.
A small uniform floor is added on top so distant branches still catch the
occasional travel transaction rather than being impossible.

**A commuter cohort.** Decay alone would make almost every customer's busiest
branch their nearest one, and the analysis would have nothing to find. So a
configurable share of customers (default 20%) get a second anchor 25-150 km away
-- a workplace, a parent, an old address -- weighted to dominate their home
branch. These are the customers whose behaviour disagrees with their
registration, which is the pattern the notebook is built to surface. It is
planted deliberately: recovering it validates the pipeline and says nothing
about anybody's real commute.

Which customers were planted is written to a **labels sidecar**, the same
convention `gen_messy_sample.py` uses for `org_messy_sample_labels.csv`. The
notebook scores its recovery against that file rather than against a number
copied into prose, so the check stays honest when the parameters change. The
sidecar is optional on load — point the notebook at real transactions, where no
ground truth exists, and it skips the scoring instead of failing.

**The registered branch is the nearest branch to the customer's address**, as
specified. For the 132 rows whose address could not be geocoded there is no
"nearest", so one is assigned at random and marked
`registration_source = ASSIGNED_NO_ADDRESS` -- those customers still transact,
and dropping them would quietly understate volume by a third. They are given a
real anchor branch and the same decay around it, so their transaction *pattern*
is realistic; the only thing missing is our ability to place them on a map.

The date window ends on a fixed default date, not `today`, so re-running the
script produces a byte-identical file.

Usage:
    python gen_transactions.py                        # ~4.8k txns, seed 42
    python gen_transactions.py --txns-per-customer 25 # busier customers
    python gen_transactions.py --decay-km 40          # flatter, more travel
    python gen_transactions.py --commuter-share 0     # no planted cohort
    python gen_transactions.py --dry-run
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from pipelines.address.distance import haversine_m, nearest

ROOT = Path(__file__).resolve().parent
CLEAN_CSV = ROOT / "canada_clean_output.csv"
BRANCHES_CSV = ROOT / "data" / "bronze" / "branches.csv"
DEFAULT_TXN_OUT = "data/bronze/transactions.csv"
DEFAULT_DIM_OUT = "data/bronze/customer_branch.csv"
DEFAULT_LABELS_OUT = "data/bronze/customer_branch_labels.csv"

# Fixed so the output is reproducible. `today` would rewrite the file daily and
# make "did my change alter the data?" unanswerable.
DEFAULT_END_DATE = "2026-07-01"
DEFAULT_MONTHS = 12

# Channel mix and the amount distribution per channel (lognormal, in dollars).
# ATM withdrawals are small and frequent, advisor appointments large and rare.
CHANNELS = {
    "ATM":       {"share": 0.55, "median": 60.0,   "sigma": 0.7, "in_branch_hours": False},
    "IN_BRANCH": {"share": 0.38, "median": 240.0,  "sigma": 1.0, "in_branch_hours": True},
    "ADVISOR":   {"share": 0.07, "median": 1500.0, "sigma": 1.1, "in_branch_hours": True},
}

# Occasional out-of-town activity, as a second and much wider decay rather than a
# uniform floor. A flat floor spread the travel mass evenly over all 40 branches,
# which made a Toronto customer as likely to transact in Victoria as in Hamilton:
# 34% of customers ended up with a transaction over 100 km from home and the p90
# radius of gyration hit 794 km. Real roaming decays too, just on a longer scale,
# so this keeps travel regional.
# Chosen by sweeping both against the resulting behaviour rather than by taste:
# median 2 distinct branches per customer (max 8), 70% of transactions at the
# registered branch, median transaction 17.7 km, p90 radius of gyration 99 km.
TRAVEL_WEIGHT = 0.008
TRAVEL_SCALE = 20.0   # multiple of DECAY_KM -> ~300 km at the default 15 km

# How strongly a commuter's second anchor outweighs their home one.
COMMUTE_WEIGHT = 1.8
COMMUTE_MIN_KM, COMMUTE_MAX_KM = 25.0, 150.0


def load_inputs() -> tuple[pd.DataFrame, pd.DataFrame]:
    """The cleaned customer addresses and the branch dimension."""
    for path, how in [(CLEAN_CSV, "Run ontario_address_cleaning.ipynb"),
                      (BRANCHES_CSV, "Run: python gen_branches.py")]:
        if not path.exists():
            raise FileNotFoundError(f"Missing {path}. {how}.")

    customers = pd.read_csv(CLEAN_CSV, dtype=str, keep_default_na=False)
    for c in ("latitude", "longitude"):
        customers[c] = pd.to_numeric(customers[c], errors="coerce")

    branches = pd.read_csv(BRANCHES_CSV, dtype=str, keep_default_na=False)
    for c in ("latitude", "longitude"):
        branches[c] = pd.to_numeric(branches[c], errors="coerce")

    if not customers["customer_id"].is_unique:
        raise ValueError("customer_id is not unique in the cleaned output")
    return customers, branches


def assign_anchors(customers: pd.DataFrame, branches: pd.DataFrame,
                   commuter_share: float, rng: np.random.Generator) -> pd.DataFrame:
    """Give every customer a registered branch and the anchor(s) they transact around.

    Returns one row per customer: `registered_branch_id`, `registration_source`,
    `anchor_lat/lon` (where their activity centres), and `commute_branch_idx`
    (-1 for the majority who have no second anchor).
    """
    n_branches = len(branches)
    b_lat = branches["latitude"].to_numpy()
    b_lon = branches["longitude"].to_numpy()

    located = customers["latitude"].notna() & customers["longitude"].notna()

    reg_idx = np.empty(len(customers), dtype=np.int64)
    anchor_lat = np.empty(len(customers), dtype=np.float64)
    anchor_lon = np.empty(len(customers), dtype=np.float64)
    source = np.empty(len(customers), dtype=object)

    # Located: the registered branch is the nearest one to their address, and
    # their own address is the anchor.
    loc_pos = np.flatnonzero(located.to_numpy())
    idx, _ = nearest(customers.loc[located, "latitude"], customers.loc[located, "longitude"],
                     b_lat, b_lon, k=1)
    reg_idx[loc_pos] = idx[:, 0]
    anchor_lat[loc_pos] = customers.loc[located, "latitude"].to_numpy()
    anchor_lon[loc_pos] = customers.loc[located, "longitude"].to_numpy()
    source[loc_pos] = "NEAREST_ADDRESS"

    # Unlocated: no address, so no "nearest". Assign a branch and anchor them on
    # it -- they behave like a normal customer of that branch, we simply cannot
    # place them on a map.
    unloc_pos = np.flatnonzero(~located.to_numpy())
    picked = rng.integers(0, n_branches, size=len(unloc_pos))
    reg_idx[unloc_pos] = picked
    anchor_lat[unloc_pos] = b_lat[picked]
    anchor_lon[unloc_pos] = b_lon[picked]
    source[unloc_pos] = "ASSIGNED_NO_ADDRESS"

    # The planted commuter cohort: a second anchor 25-150 km from the first.
    commute = np.full(len(customers), -1, dtype=np.int64)
    n_commuters = int(round(len(customers) * commuter_share))
    if n_commuters:
        chosen = rng.choice(len(customers), size=n_commuters, replace=False)
        for i in chosen:
            d = haversine_m(anchor_lat[i], anchor_lon[i], b_lat, b_lon)
            band = np.flatnonzero((d >= COMMUTE_MIN_KM * 1000)
                                  & (d <= COMMUTE_MAX_KM * 1000))
            # No branch in the band (a remote customer) -- leave them at home.
            if band.size:
                commute[i] = int(rng.choice(band))

    return pd.DataFrame({
        "customer_id": customers["customer_id"].to_numpy(),
        "registered_branch_idx": reg_idx,
        "registered_branch_id": branches["branch_id"].to_numpy()[reg_idx],
        "registration_source": source,
        "anchor_lat": anchor_lat,
        "anchor_lon": anchor_lon,
        "commute_branch_idx": commute,
    })


def branch_probabilities(anchor_lat: float, anchor_lon: float, commute_idx: int,
                         b_lat: np.ndarray, b_lon: np.ndarray,
                         decay_m: float) -> np.ndarray:
    """Distance-decay choice probabilities over every branch, summing to 1.

    Two terms, both anchored on the *nearest* branch rather than on zero: a tight
    `exp(-(d - dmin) / decay)` for everyday use, plus a small wide one for
    occasional travel.

    Anchoring on `dmin` matters. Absolute decay breaks for remote customers —
    someone 400 km from every branch gets `exp(-400/15) = 0` everywhere, only the
    travel term survives, and they pick among all 40 branches almost uniformly.
    That produced one customer "using" 27 branches. Anchoring keeps the nearest
    branch at weight 1 for everybody, so preference is about relative
    convenience, which is how branch choice actually works.
    """
    d = haversine_m(anchor_lat, anchor_lon, b_lat, b_lon)
    rel = d - d.min()
    p = np.exp(-rel / decay_m) + TRAVEL_WEIGHT * np.exp(-rel / (decay_m * TRAVEL_SCALE))
    if commute_idx >= 0:
        d_work = haversine_m(b_lat[commute_idx], b_lon[commute_idx], b_lat, b_lon)
        p = p + COMMUTE_WEIGHT * np.exp(-d_work / decay_m)
    return p / p.sum()


def draw_timestamps(n: int, channels: np.ndarray, end_date: pd.Timestamp,
                    months: int, rng: np.random.Generator) -> np.ndarray:
    """Plausible timestamps: branch-hours channels land in business hours.

    An ATM withdrawal at 21:40 on a Sunday is normal; an advisor appointment then
    is not, and a density-by-hour chart built on uniform timestamps would say
    branches are equally busy at 03:00.
    """
    start = end_date - pd.DateOffset(months=months)
    all_days = pd.date_range(start, end_date, freq="D", inclusive="left")
    weekdays = all_days[all_days.dayofweek < 5]

    needs_business = np.array([CHANNELS[c]["in_branch_hours"] for c in channels])
    day = np.where(
        needs_business,
        weekdays.to_numpy()[rng.integers(0, len(weekdays), size=n)],
        all_days.to_numpy()[rng.integers(0, len(all_days), size=n)],
    )

    # Business hours 09:30-16:30; ATMs 06:00-23:00.
    minute_of_day = np.where(
        needs_business,
        rng.integers(9 * 60 + 30, 16 * 60 + 30, size=n),
        rng.integers(6 * 60, 23 * 60, size=n),
    )
    return day + (minute_of_day * 60_000_000_000).astype("timedelta64[ns]")


def generate(customers: pd.DataFrame, branches: pd.DataFrame, dim: pd.DataFrame,
             txns_per_customer: float, decay_km: float, end_date: pd.Timestamp,
             months: int, rng: np.random.Generator) -> pd.DataFrame:
    """Draw each customer's transactions, then sort the whole lot into time order."""
    b_lat = branches["latitude"].to_numpy()
    b_lon = branches["longitude"].to_numpy()
    b_id = branches["branch_id"].to_numpy()
    decay_m = decay_km * 1000.0

    names = list(CHANNELS)
    shares = np.array([CHANNELS[c]["share"] for c in names])
    shares = shares / shares.sum()

    # Lognormal counts: a median-ish typical customer with a long tail, rather
    # than everyone having the same activity level.
    sigma = 0.8
    counts = np.maximum(1, np.round(
        rng.lognormal(mean=np.log(txns_per_customer), sigma=sigma, size=len(dim))
    ).astype(int))

    cust_ids, branch_ids = [], []
    for cid, anchor_la, anchor_lo, commute, k in zip(
            dim["customer_id"], dim["anchor_lat"], dim["anchor_lon"],
            dim["commute_branch_idx"], counts):
        p = branch_probabilities(anchor_la, anchor_lo, int(commute), b_lat, b_lon, decay_m)
        picks = rng.choice(len(b_id), size=int(k), p=p)
        cust_ids.extend([cid] * int(k))
        branch_ids.extend(b_id[picks])

    n = len(cust_ids)
    channels = np.array(names, dtype=object)[rng.choice(len(names), size=n, p=shares)]
    ts = draw_timestamps(n, channels, end_date, months, rng)

    medians = np.array([CHANNELS[c]["median"] for c in channels])
    sigmas = np.array([CHANNELS[c]["sigma"] for c in channels])
    amounts = np.round(rng.lognormal(mean=np.log(medians), sigma=sigmas), 2)

    txns = pd.DataFrame({
        "customer_id": cust_ids,
        "branch_id": branch_ids,
        "txn_ts": ts,
        "amount": amounts,
        "channel": channels,
    }).sort_values("txn_ts", kind="stable").reset_index(drop=True)

    # Ids run in time order, the way they would in a real append-only table.
    txns.insert(0, "transaction_id", [f"T{i:06d}" for i in range(1, len(txns) + 1)])
    txns["txn_ts"] = txns["txn_ts"].dt.strftime("%Y-%m-%dT%H:%M")
    return txns


def registration_dates(dim: pd.DataFrame, txns: pd.DataFrame,
                       end_date: pd.Timestamp, rng: np.random.Generator) -> pd.Series:
    """A registration date strictly before the customer's first transaction.

    Otherwise the dimension contradicts the fact table -- a customer registered
    after they started transacting -- and any as-of join on it silently drops
    rows.
    """
    first = (pd.to_datetime(txns["txn_ts"]).groupby(txns["customer_id"]).min()
             .reindex(dim["customer_id"]))
    # 30 days to 8 years before the first transaction.
    back = pd.to_timedelta(rng.integers(30, 8 * 365, size=len(dim)), unit="D")
    return (first.to_numpy() - back.to_numpy())


def summarize(txns: pd.DataFrame, dim: pd.DataFrame, branches: pd.DataFrame) -> None:
    """Report the planted structure, so the notebook's findings can be checked."""
    print(f"\n{len(txns):,} transactions for {txns['customer_id'].nunique()} customers "
          f"across {txns['branch_id'].nunique()} of {len(branches)} branches")
    print(f"  window: {txns['txn_ts'].min()} .. {txns['txn_ts'].max()}")
    print(f"  value:  ${txns['amount'].sum():,.2f} total, "
          f"${txns['amount'].median():,.2f} median")
    print(f"  channels: {txns['channel'].value_counts().to_dict()}")

    per_cust = txns.groupby("customer_id").size()
    print(f"  per customer: min {per_cust.min()}, median {int(per_cust.median())}, "
          f"max {per_cust.max()}")

    used = txns.groupby("customer_id")["branch_id"].nunique()
    print(f"  distinct branches used per customer: median {int(used.median())}, "
          f"max {used.max()}")

    # The planted signal: does the busiest branch match the registered one?
    dominant = (txns.groupby(["customer_id", "branch_id"]).size()
                .sort_values(ascending=False).reset_index()
                .drop_duplicates("customer_id").set_index("customer_id")["branch_id"])
    reg = dim.set_index("customer_id")["registered_branch_id"]
    aligned = (dominant.reindex(reg.index) == reg)
    print(f"\n  planted: {int((dim['commute_branch_idx'] >= 0).sum())} customers given a "
          f"second anchor ({(dim['commute_branch_idx'] >= 0).mean():.0%})")
    print(f"  busiest branch != registered branch for {int((~aligned).sum())} customers "
          f"({(~aligned).mean():.0%}) — this is what the notebook should recover")
    print(f"  registration source: {dim['registration_source'].value_counts().to_dict()}")

    share = dim["registration_source"].eq("ASSIGNED_NO_ADDRESS")
    unmappable = txns["customer_id"].isin(dim.loc[share, "customer_id"]).sum()
    print(f"  {unmappable:,} transactions ({unmappable / len(txns):.0%}) belong to "
          "customers with no geocodable address — real volume, absent from every map")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n")[0],
        formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--txns-per-customer", type=float, default=9.0,
                        help="median transactions per customer (default 9, long tail)")
    parser.add_argument("--decay-km", type=float, default=15.0,
                        help="distance-decay scale in km (default 15)")
    parser.add_argument("--commuter-share", type=float, default=0.20,
                        help="share of customers given a second anchor (default 0.20)")
    parser.add_argument("--end-date", default=DEFAULT_END_DATE,
                        help=f"last day of the window (default {DEFAULT_END_DATE}, fixed for reproducibility)")
    parser.add_argument("--months", type=int, default=DEFAULT_MONTHS,
                        help=f"window length in months (default {DEFAULT_MONTHS})")
    parser.add_argument("--seed", type=int, default=42, help="RNG seed (reproducible)")
    parser.add_argument("--out", default=DEFAULT_TXN_OUT, help=f"fact CSV (default {DEFAULT_TXN_OUT})")
    parser.add_argument("--dim-out", default=DEFAULT_DIM_OUT,
                        help=f"customer dimension CSV (default {DEFAULT_DIM_OUT})")
    parser.add_argument("--labels-out", default=DEFAULT_LABELS_OUT,
                        help=f"ground-truth cohort sidecar (default {DEFAULT_LABELS_OUT})")
    parser.add_argument("--no-labels", action="store_true",
                        help="skip the ground-truth sidecar")
    parser.add_argument("--dry-run", action="store_true", help="print, write nothing")
    args = parser.parse_args()

    if not 0.0 <= args.commuter_share <= 1.0:
        parser.error("--commuter-share must be between 0 and 1")
    if args.txns_per_customer <= 0 or args.decay_km <= 0 or args.months < 1:
        parser.error("--txns-per-customer, --decay-km and --months must be positive")

    rng = np.random.default_rng(args.seed)
    customers, branches = load_inputs()
    end_date = pd.Timestamp(args.end_date)
    print(f"{len(customers)} customers, {len(branches)} branches; "
          f"window {args.months} months to {end_date.date()}")

    dim = assign_anchors(customers, branches, args.commuter_share, rng)
    txns = generate(customers, branches, dim, args.txns_per_customer,
                    args.decay_km, end_date, args.months, rng)
    dim["registered_at"] = pd.to_datetime(
        registration_dates(dim, txns, end_date, rng)).strftime("%Y-%m-%d")

    summarize(txns, dim, branches)

    dim_out = dim[["customer_id", "registered_branch_id", "registered_at",
                   "registration_source"]]

    # Ground truth: which customers were given a second anchor, and where.
    is_commuter = dim["commute_branch_idx"] >= 0
    labels = pd.DataFrame({
        "customer_id": dim["customer_id"],
        "cohort": np.where(is_commuter, "COMMUTER", "HOME_ONLY"),
        "commute_branch_id": np.where(
            is_commuter,
            branches["branch_id"].to_numpy()[dim["commute_branch_idx"].clip(lower=0)],
            ""),
    })

    if args.dry_run:
        print("\n--dry-run: nothing written\n")
        print(txns.head(15).to_string(index=False))
        print()
        print(dim_out.head(5).to_string(index=False))
        print()
        print(labels[labels["cohort"] == "COMMUTER"].head(5).to_string(index=False))
        return 0

    writes = [(args.out, txns), (args.dim_out, dim_out)]
    if not args.no_labels:
        writes.append((args.labels_out, labels))
    for rel, frame in writes:
        path = Path(rel) if Path(rel).is_absolute() else ROOT / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        frame.to_csv(path, index=False)
        print(f"\nWrote {len(frame):,} rows to {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
