"""Province derivation and normalization."""
from pipelines.address import reference as ref
from pipelines.address.transform import clean_province


def test_province_from_fsa_letter():
    assert ref.province_from_fsa("L7R") == "ON"
    assert ref.province_from_fsa("H2X") == "QC"
    assert ref.province_from_fsa("A0A") == "NL"
    assert ref.province_from_fsa("V6B") == "BC"
    assert ref.province_from_fsa("") == ""


def test_clean_province_names_and_french():
    assert clean_province("Ontario") == "ON"
    assert clean_province("Québec") == "QC"
    assert clean_province("Nouvelle-Écosse") == "NS"
    assert clean_province("on") == "ON"
    assert clean_province("BC") == "BC"
