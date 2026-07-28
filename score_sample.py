"""Score the cleaner's output for `org_messy_sample.csv` against ground truth.

Two populations, scored differently, because only one of them has a knowable
correct answer:

**Generated rows (U0201+)** — `gen_messy_sample.py` broke a real OpenAddresses
address to make each row, so the true city, province and postal code are known
exactly. These are scored on the answer:

    expect=clean     city, province and postal code must all come back right
    expect=conflict  the postal code and city name different places on purpose;
                     correct means flagging it, not silently picking a side
    expect=invalid   no address in the row at all; must come back is_valid=False

**Hand-collected rows (U0001-U0200)** — only 1 of the 200 is internally
self-consistent (the file reuses filler postal codes like `K0A 1B0` across rows
claiming different cities), so "the correct city" is not knowable and is not
scored. What is scored is the decision, which is checkable by reading the row:

    expect=clean     must find the postal code that is visibly in the text
    expect=non_ca    must be flagged non-Canadian, not cleaned as Canadian
    expect=invalid   must come back is_valid=False

A row counts as correct only if its whole verdict is correct. The headline
number is the share of all 435 rows the cleaner got right.

Usage:
    python score_sample.py --output canada_clean_output.csv
    python score_sample.py --output out.csv --failures     # list what's wrong
"""
from __future__ import annotations

import argparse
import re
import importlib.util
import sys
from pathlib import Path

import pandas as pd

from config.settings import ROOT_DIR


def _load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


ref = _load_module("_sc_reference", ROOT_DIR / "pipelines" / "address" / "reference.py")
log = _load_module("_sc_logger", ROOT_DIR / "utils" / "logger.py").get_logger("score")

GEN_LABELS = ROOT_DIR / "data" / "bronze" / "org_messy_sample_labels.csv"
HAND_LABELS = ROOT_DIR / "data" / "bronze" / "org_messy_hand_labels.csv"

# Flags that mean "this row was not silently accepted as a clean address".
CONFLICT_FLAGS = ("CITY_OVERWRITTEN", "PROVINCE_CORRECTED", "CITY_CONFLICT",
                  "RURAL_PC_UNRESOLVED", "CITY_UNCONFIRMED")


# The notebook strips a bureaucratic descriptor off a city for display
# (`City of Hamilton` -> `Hamilton`). Ground truth holds the raw source value,
# so the same strip is applied to both sides before comparing — otherwise the
# cleaner is marked wrong for doing exactly what it is specified to do.
_ADMIN_PREFIX_RE = re.compile(
    r"^(CITY OF|TOWN OF|TOWNSHIP OF|MUNICIPALITY OF|REGIONAL MUNICIPALITY OF|"
    r"COUNTY OF|VILLAGE OF|FORMER)\s+")
_ADMIN_SUFFIX_RE = re.compile(r"\s+(COUNTY|REGION)$")


def _pc_eq(a, b) -> bool:
    return ref.pc_key(a) == ref.pc_key(b)


def _city_eq(a, b) -> bool:
    def norm(v):
        v = ref.norm_ws(v)
        v = _ADMIN_PREFIX_RE.sub("", v)
        v = _ADMIN_SUFFIX_RE.sub("", v)
        return ref.city_key(v)
    return norm(a) == norm(b)


def score_generated(out: pd.Series, truth: pd.Series) -> tuple[bool, str]:
    """Score a generated row on the answer itself."""
    flags = str(out.quality_flags or "")

    if truth.expect == "invalid":
        return (not out.is_valid), "should have been rejected"

    if truth.expect == "conflict":
        flagged = any(f in flags for f in CONFLICT_FLAGS) or not out.is_valid
        return flagged, "PC/city conflict was neither flagged nor rejected"

    # expect == "clean"
    if not _city_eq(out.city, truth.true_city):
        # A postal code that genuinely spans several communities cannot name
        # the city. Saying so is the correct answer, so a flagged mismatch
        # counts — an unflagged one is still a miss.
        if "CITY_LOW_CONFIDENCE" in flags and _pc_eq(out.postal_code, truth.true_pc):
            return True, ""
        return False, f"city {out.city!r} != {truth.true_city!r}"
    if truth.true_prov and out.region != truth.true_prov:
        return False, f"province {out.region!r} != {truth.true_prov!r}"
    if truth.true_pc and not _pc_eq(out.postal_code, truth.true_pc):
        return False, f"postal code {out.postal_code!r} != {truth.true_pc!r}"
    if not truth.true_pc and str(out.postal_code).strip():
        return False, f"invented postal code {out.postal_code!r} where none exists"

    # The street matters as much as the city. Without this the cleaner can put a
    # person's name in `street`, lose the real address into `unit`, and still
    # score as correct because the postal code happened to resolve.
    if truth.true_street:
        want = ref.normalize_street_for_match(truth.true_street)
        got = ref.normalize_street_for_match(out.street_name or out.street)
        if want != got:
            return False, f"street {(out.street_name or out.street)!r} != {truth.true_street!r}"
        if truth.true_civic and ref.norm_ws(out.civic_number) != ref.norm_ws(truth.true_civic):
            return False, f"civic {out.civic_number!r} != {truth.true_civic!r}"
    return True, ""


def score_hand(out: pd.Series, truth: pd.Series) -> tuple[bool, str]:
    """Score a hand-collected row on the decision only."""
    flags = str(out.quality_flags or "")

    if truth.expect == "invalid":
        return (not out.is_valid), "should have been rejected"

    if truth.expect == "non_ca":
        handled = ("NON_CA_COUNTRY" in flags) or (not out.is_valid)
        return handled, "non-Canadian row was accepted as Canadian"

    # expect == "clean": the only independently checkable fact is the postal
    # code that is visibly present in the row's text.
    if truth.true_pc:
        if not _pc_eq(out.postal_code, truth.true_pc):
            return False, f"postal code {out.postal_code!r} != {truth.true_pc!r} (readable in the row)"
        return True, ""
    if str(out.postal_code).strip():
        return False, f"invented postal code {out.postal_code!r} where none exists"
    return True, ""


def main() -> int:
    parser = argparse.ArgumentParser(description="Score cleaner output against ground truth.")
    parser.add_argument("--output", default="canada_clean_output.csv",
                        help="the cleaner's output CSV")
    parser.add_argument("--failures", action="store_true", help="list every failing row")
    parser.add_argument("--limit", type=int, default=40, help="how many failures to print")
    args = parser.parse_args()

    out_path = Path(args.output)
    if not out_path.is_absolute():
        out_path = ROOT_DIR / out_path
    if not out_path.exists():
        log.error("Output not found: %s -- run the notebook first", out_path)
        return 1

    out = pd.read_csv(out_path, dtype=str, keep_default_na=False)
    out["is_valid"] = out["is_valid"].astype(str).str.lower().isin(["true", "1"])
    out = out.set_index("customer_id")

    truth = pd.concat([
        pd.read_csv(GEN_LABELS, dtype=str, keep_default_na=False).assign(origin="generated"),
        pd.read_csv(HAND_LABELS, dtype=str, keep_default_na=False).assign(origin="hand"),
    ]).set_index("user_id")

    missing = set(truth.index) - set(out.index)
    if missing:
        log.warning("%d labelled rows absent from the output (e.g. %s)",
                    len(missing), sorted(missing)[:5])

    rows = []
    for uid, t in truth.iterrows():
        if uid not in out.index:
            continue
        o = out.loc[uid]
        ok, why = (score_generated if t.origin == "generated" else score_hand)(o, t)
        rows.append({"user_id": uid, "origin": t.origin, "case": t.case,
                     "expect": t.expect, "ok": ok, "why": why})

    res = pd.DataFrame(rows)
    total = len(res)
    correct = int(res.ok.sum())

    print(f"\n=== SCORECARD — {correct}/{total} correct ({correct / total:.2%}) ===\n")
    by_origin = res.groupby("origin").ok.agg(["sum", "count"])
    for origin, r in by_origin.iterrows():
        print(f"  {origin:10s} {int(r['sum']):>3}/{int(r['count']):<3} ({r['sum'] / r['count']:.1%})")
    print("\n  by expected verdict:")
    for (origin, expect), r in res.groupby(["origin", "expect"]).ok.agg(["sum", "count"]).iterrows():
        print(f"    {origin:10s} {expect:9s} {int(r['sum']):>3}/{int(r['count']):<3} ({r['sum'] / r['count']:.0%})")

    fails = res[~res.ok]
    if not fails.empty:
        print(f"\n  {len(fails)} failing rows, worst cases first:")
        print(fails.groupby("case").size().sort_values(ascending=False).head(12).to_string())
        if args.failures:
            print()
            for _, f in fails.head(args.limit).iterrows():
                print(f"    {f.user_id} [{f.case}/{f.expect}] {f.why}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
