"""Postal-code normalization, OCR fixes, and FSA extraction."""
from pipelines.address import reference as ref


def test_spacing_and_case():
    info = ref.normalize_pc("l7r3n2")
    assert info["pc"] == "L7R 3N2"
    assert info["fsa"] == "L7R"
    assert info["valid"] is True


def test_ocr_autocorrect_digit_positions():
    # MSV 2TG -> M5V 2T6  (S->5, G->6 in digit positions)
    info = ref.normalize_pc("MSV 2TG")
    assert info["fsa"] == "M5V"
    assert info["pc"] == "M5V 2T6"
    assert info["autocorrected"] is True
    assert "PC_AUTOCORRECTED" in info["flags"]


def test_missing_pc():
    info = ref.normalize_pc("")
    assert info["fsa"] == ""
    assert "MISSING_PC" in info["flags"]


def test_bad_format():
    info = ref.normalize_pc("123456")
    assert info["valid"] is False
    assert "BAD_PC_FORMAT" in info["flags"]


def test_rural_fsa_valid():
    info = ref.normalize_pc("A0A 1A0")
    assert info["fsa"] == "A0A"
    assert info["valid"] is True


def test_extract_pc_from_text():
    assert ref.extract_pc_from_text("290 BREMNER BLVD M5V 3L9") == "M5V 3L9"
    assert ref.extract_pc_from_text("no code here") is None


def test_null_tokens():
    assert ref.is_null_token("N/A")
    assert ref.is_null_token("-")
    assert ref.is_null_token("unknown")
    assert not ref.is_null_token("Burlington")
