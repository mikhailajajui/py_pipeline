"""Row identity through `clean_addresses`: customer_id vs address_id.

`transform.clean_addresses` keeps one row per bronze row (per customer_id) --
it never drops a customer record. `address_id` is a stable hash of the
standardized address, shared by every customer whose cleaned address matches
(e.g. a law firm's registered office used by many corporations), so grouping
by `address_id` in Power BI (or elsewhere) recovers the address dimension
without losing which customers live there.

This used to be the other way around: an early version deduped on the
standardized address key without `customer_id` in it, so a second corporation
at a shared address silently disappeared -- 91 of 3,407 sample rows, 255,239
of 1,553,857 full-corpus rows, purely because registered offices legitimately
repeat. These tests pin the fixed behaviour.
"""
from pipelines.address.transform import clean_addresses

FSA_MAP = {"M5V": "Toronto"}

# One shared registered office, the case that used to collapse.
AT_BREMNER = {"addr1": "290 Bremner Blvd", "addr3": "Toronto",
              "region ": "ON", "pc": "M5V 3L9"}


def test_same_address_different_ids_are_both_kept(make_frame):
    """Two corporations at one registered office -> two silver rows."""
    df = make_frame({**AT_BREMNER, "id": 1}, {**AT_BREMNER, "id": 2})
    out = clean_addresses(df, fsa_city_map=FSA_MAP)
    assert len(out) == 2
    assert sorted(out["customer_id"]) == [1, 2]


def test_same_address_different_ids_share_one_address_id(make_frame):
    """The shared key customers at one location join on."""
    df = make_frame({**AT_BREMNER, "id": 1}, {**AT_BREMNER, "id": 2})
    out = clean_addresses(df, fsa_city_map=FSA_MAP)
    assert out.iloc[0]["address_id"] == out.iloc[1]["address_id"]
    assert out["address_id"].iloc[0]  # non-empty


def test_address_id_matches_after_standardization_not_before(make_frame):
    """The two rows differ only in spelling and spacing, so they are distinct in
    bronze and identical once cleaned. address_id must see the cleaned form."""
    df = make_frame(
        {**AT_BREMNER, "id": 1, "addr1": "290  bremner   blvd", "addr3": "toronto"},
        {**AT_BREMNER, "id": 2, "addr1": "290 BREMNER BLVD", "addr3": "TORONTO"},
    )
    out = clean_addresses(df, fsa_city_map=FSA_MAP)
    assert out.iloc[0]["address_id"] == out.iloc[1]["address_id"]


def test_different_units_at_one_street_address_get_different_address_ids(make_frame):
    """Unit is extracted out of addr1, so suite 200 and suite 300 must not
    share an address_id even though the street is identical."""
    df = make_frame(
        {**AT_BREMNER, "id": 1, "addr1": "Suite 200 - 290 Bremner Blvd"},
        {**AT_BREMNER, "id": 2, "addr1": "Suite 300 - 290 Bremner Blvd"},
    )
    out = clean_addresses(df, fsa_city_map=FSA_MAP)
    assert len(out) == 2
    assert out.iloc[0]["address_id"] != out.iloc[1]["address_id"]


def test_distinct_addresses_are_all_preserved_with_distinct_address_ids(make_frame):
    df = make_frame(
        {**AT_BREMNER, "id": 1, "addr1": "290 Bremner Blvd"},
        {**AT_BREMNER, "id": 2, "addr1": "301 Front St W"},
        {**AT_BREMNER, "id": 3, "addr1": "1 Blue Jays Way"},
    )
    out = clean_addresses(df, fsa_city_map=FSA_MAP)
    assert len(out) == 3
    assert sorted(out["customer_id"]) == [1, 2, 3]
    assert out["address_id"].nunique() == 3
