"""End-to-end curation: cluster bronze -> choose canonical -> load golden map."""
import pandas as pd

from config import settings
from pipelines.address import curate_cities, reference as ref


def test_build_clusters_and_load_overwrites(tmp_path, tmp_db, monkeypatch):
    db = tmp_db

    # Seed bronze with three spellings of Burlington under FSA L7R. The correct
    # spelling appears twice so `suggested_canonical` has an unambiguous winner
    # — with all three tied, Counter falls back to insertion order and the
    # assertion below could not distinguish "picked the most frequent" from
    # "picked the first row".
    bronze = pd.DataFrame([
        {"id": 1, "addr3": "Burlington", "pc": "L7R 3N2"},
        {"id": 2, "addr3": "Burlington", "pc": "L7R 1B2"},
        {"id": 3, "addr3": "brulington", "pc": "L7R 2M4"},
        {"id": 4, "addr3": "burlengton", "pc": "L7R 2G6"},
        {"id": 5, "addr3": "Toronto", "pc": "M5V 3L9"},
    ])
    db.write_table(bronze, settings.address_bronze_table, schema=settings.bronze_schema, if_exists="replace")

    review_csv = tmp_path / "review.csv"
    monkeypatch.setattr(curate_cities, "_review_path", lambda: review_csv)

    # --- build ---
    curate_cities.build(db)
    review = pd.read_csv(review_csv, dtype=str).fillna("").set_index("fsa")

    # All three spellings are offered to the reviewer, with their frequencies.
    variants = review.loc["L7R", "variants"]
    assert "Burlington(2)" in variants
    assert "Brulington" in variants and "Burlengton" in variants

    # The suggestion is the most frequent spelling, not merely non-empty.
    assert review.loc["L7R", "suggested_canonical"] == "Burlington"

    # --- human picks canonical, then load ---
    review.loc["L7R", "chosen_canonical"] = "Burlington"
    review.loc["M5V", "chosen_canonical"] = "Toronto"
    review.reset_index().to_csv(review_csv, index=False)

    n = curate_cities.load(db)
    assert n == 2

    mapping = ref.load_fsa_city_map(db, settings.fsa_city_map_table, schema=settings.silver_schema)
    assert mapping["L7R"] == "Burlington"
    assert mapping["M5V"] == "Toronto"
