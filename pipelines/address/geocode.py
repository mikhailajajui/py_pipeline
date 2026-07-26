"""Geocode step for the address pipeline: attach a lat/lon to cleaned rows.

Runs after `clean_addresses`, so it geocodes the *corrected* postal code rather
than whatever the user typed. Two tiers, most precise first:

  PC   full 6-char postal code -> centroid from `pc_point_map`.
  FSA  first 3 chars -> centroid from `fsa_point_map`. Only worth trusting for
       urban FSAs; a rural FSA (2nd char 0) spans whole regions, so its centroid
       is a region marker, not an address. It is still emitted, with the honest
       `radius_m`, and flagged GEO_FROM_FSA so callers can filter it out.

`geo_radius_m` is the source spread, not a guarantee: it says how far the
farthest contributing address point sat from the centroid we publish.
"""
from __future__ import annotations

import pandas as pd

from . import reference as ref

GEO_COLS = ["latitude", "longitude", "geo_source", "geo_radius_m"]


def geocode_addresses(df: pd.DataFrame, pc_point_map: dict | None = None,
                      fsa_point_map: dict | None = None) -> pd.DataFrame:
    """Add latitude/longitude/geo_source/geo_radius_m to a cleaned frame."""
    pc_points = pc_point_map or {}
    fsa_points = fsa_point_map or {}

    if df.empty:
        for c in GEO_COLS:
            df[c] = pd.Series(dtype="float64" if c != "geo_source" else "object")
        return df

    lats: list[float | None] = []
    lons: list[float | None] = []
    sources: list[str] = []
    radii: list[int | None] = []

    for pc_value in df.get("postal_code", pd.Series([""] * len(df))):
        pc = ref.pc_key(pc_value)
        hit = pc_points.get(pc) if len(pc) == 6 else None
        source = "PC"
        if hit is None:
            hit = fsa_points.get(pc[:3]) if len(pc) >= 3 else None
            source = "FSA"
        if hit is None:
            lats.append(None)
            lons.append(None)
            sources.append("")
            radii.append(None)
            continue
        lat, lon, radius = hit
        lats.append(lat)
        lons.append(lon)
        sources.append(source)
        radii.append(radius)

    df = df.copy()
    df["latitude"] = lats
    df["longitude"] = lons
    df["geo_source"] = sources
    df["geo_radius_m"] = radii

    # Record the coarse and the missing cases in the existing flag column so a
    # geocode problem shows up in the same place as every other quality problem.
    if "quality_flags" in df.columns:
        df["quality_flags"] = [
            _add_flag(flags, "GEO_FROM_FSA" if src == "FSA" else "GEO_UNMATCHED")
            if src != "PC" else flags
            for flags, src in zip(df["quality_flags"], df["geo_source"])
        ]
    return df


def _add_flag(flags, flag: str) -> str:
    current = str(flags or "")
    if not current:
        return flag
    return current if flag in current else f"{current},{flag}"
