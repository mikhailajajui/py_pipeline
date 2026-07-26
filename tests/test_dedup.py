"""Row identity through `clean_addresses`: what the dedup step keeps and drops.

`transform.clean_addresses` ends with a `drop_duplicates` on the standardized
address columns, and `id` is NOT part of that key. Two records that resolve to
the same address therefore collapse into one and an `id` disappears from silver
without a flag or a log line.

These tests pin the current behaviour rather than endorse it. On the Corporations
Canada corpus it silently drops 91 of 3407 sample rows (2.7%) and 255,239 of
1,553,857 full-corpus rows, because registered offices legitimately repeat — one
law firm's address is shared by thousands of corporations. If silver is meant to
be an address dimension that is correct, and the id->address mapping belongs in a
bridge table; if silver is meant to be per-record, this is data loss. Either way
the choice should fail a test when it changes.
"""
from pipelines.address.transform import clean_addresses

FSA_MAP = {"M5V": "Toronto"}

# One shared registered office, the case that actually collapses.
AT_BREMNER = {"address_line1": "290 Bremner Blvd", "city": "Toronto",
              "province": "ON", "postal_code": "M5V 3L9"}


def test_same_address_different_ids_collapses_to_one_row(make_frame):
    """Two corporations at one registered office -> one silver row."""
    df = make_frame({**AT_BREMNER, "id": 1}, {**AT_BREMNER, "id": 2})
    assert len(clean_addresses(df, fsa_city_map=FSA_MAP)) == 1


def test_the_first_id_is_the_one_that_survives(make_frame):
    """Which id wins is arbitrary but must be deterministic — downstream joins
    on silver.id would otherwise shuffle between runs."""
    df = make_frame({**AT_BREMNER, "id": 1}, {**AT_BREMNER, "id": 2})
    assert clean_addresses(df, fsa_city_map=FSA_MAP).iloc[0]["id"] == 1


def test_dedup_happens_after_standardization_not_before(make_frame):
    """The two rows differ only in spelling and spacing, so they are distinct in
    bronze and identical once cleaned. Dedup must see the cleaned form."""
    df = make_frame(
        {**AT_BREMNER, "id": 1, "address_line1": "290  bremner   blvd", "city": "toronto"},
        {**AT_BREMNER, "id": 2, "address_line1": "290 BREMNER BLVD", "city": "TORONTO"},
    )
    assert len(clean_addresses(df, fsa_city_map=FSA_MAP)) == 1


def test_different_units_at_one_street_address_are_kept_apart(make_frame):
    """Unit is extracted out of address_line1, so suite 200 and suite 300 must
    not collapse into a single row."""
    df = make_frame(
        {**AT_BREMNER, "id": 1, "address_line1": "Suite 200 - 290 Bremner Blvd"},
        {**AT_BREMNER, "id": 2, "address_line1": "Suite 300 - 290 Bremner Blvd"},
    )
    out = clean_addresses(df, fsa_city_map=FSA_MAP)
    assert len(out) == 2, "unit is part of address identity and must not be deduped away"


def test_distinct_addresses_are_all_preserved(make_frame):
    df = make_frame(
        {**AT_BREMNER, "id": 1, "address_line1": "290 Bremner Blvd"},
        {**AT_BREMNER, "id": 2, "address_line1": "301 Front St W"},
        {**AT_BREMNER, "id": 3, "address_line1": "1 Blue Jays Way"},
    )
    out = clean_addresses(df, fsa_city_map=FSA_MAP)
    assert len(out) == 3
    assert sorted(out["id"]) == [1, 2, 3]
