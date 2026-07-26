"""Extractor helpers: accent decoding, hashing, and full-PC + FSA maps."""
from pipelines.address import reference as ref
from pipelines.address.build_fsa_map import _decode, build


def test_decode_unicode_escapes():
    assert _decode("LA POCATI\\u00c8RE") == "LA POCATIÈRE"
    assert _decode("MONTR\\u00c9AL") == "MONTRÉAL"
    assert _decode("TORONTO") == "TORONTO"


def test_pc_key_and_hash_are_deterministic():
    assert ref.pc_key("a0a 1a0") == "A0A1A0"
    assert ref.pc_key("M5V-3L9") == "M5V3L9"
    # Hash is stable and normalization-insensitive.
    assert ref.pc_hash("a0a 1a0") == ref.pc_hash("A0A1A0")
    assert len(ref.pc_hash("A0A1A0")) == 16


def test_build_indexes_all_full_pcs_with_hash(tmp_path):
    # Minimal line-delimited GeoJSON: one urban FSA (M5V) and one rural (A0A).
    lines = [
        '{"properties": {"city": "TORONTO", "region": "ON", "postcode": "M5V 3L9"}}',
        '{"properties": {"city": "TORONTO", "region": "ON", "postcode": "M5V 1J1"}}',
        '{"properties": {"city": "AQUAFORTE", "region": "NL", "postcode": "A0A 1A0"}}',
        '{"properties": {"city": "BAULINE", "region": "NL", "postcode": "A0A 1B0"}}',
    ]
    src = tmp_path / "mini.geojson"
    src.write_text("\n".join(lines) + "\n")

    fsa_df, pc_df = build(src)

    fsa = fsa_df.set_index("fsa")
    assert fsa.loc["M5V", "city"] == "TORONTO"
    assert bool(fsa.loc["A0A", "rural"]) is True
    assert bool(fsa.loc["M5V", "rural"]) is False

    # Full-PC map now indexes EVERY full code (urban + rural), each with a hash id.
    pc = pc_df.set_index("postal_code")
    assert pc.loc["A0A1A0", "city"] == "AQUAFORTE"
    assert pc.loc["M5V3L9", "city"] == "TORONTO"      # urban codes indexed too
    assert pc.loc["M5V3L9", "id"] == ref.pc_hash("M5V3L9")
