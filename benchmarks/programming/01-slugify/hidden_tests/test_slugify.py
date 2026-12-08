import pytest

from slugify import slugify


def test_basic():
    assert slugify("Hallo Welt") == "hallo-welt"


def test_umlauts():
    assert slugify("Größe ändern") == "groesse-aendern"
    assert slugify("ÄÖÜ") == "aeoeue"


def test_collapse_and_trim():
    assert slugify("  --Ein,  Test!! ") == "ein-test"


def test_digits_kept():
    assert slugify("Version 2.0 Release") == "version-2-0-release"


@pytest.mark.parametrize("text", ["", "   ", "!!!", "--"])
def test_empty_raises(text):
    with pytest.raises(ValueError):
        slugify(text)
