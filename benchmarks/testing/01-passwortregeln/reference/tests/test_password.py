import pytest

from password import is_strong


def test_strong():
    assert is_strong("Abcdefgh1!xy")


@pytest.mark.parametrize(
    "pw",
    [
        "Abcdefg1!xy",     # 11 Zeichen
        "abcdefgh1!xy",    # kein Großbuchstabe
        "ABCDEFGH1!XY",    # kein Kleinbuchstabe
        "Abcdefghi!xy",    # keine Ziffer
        "Abcdefgh12xy",    # kein Sonderzeichen
        "Abcdefg 1!xy",    # Leerzeichen
        "Abcdefgh1 xyz",   # Leerzeichen als einziges Nicht-Alnum-Zeichen
    ],
)
def test_weak(pw):
    assert not is_strong(pw)
