import pytest

from cart import total


def test_discount_rounds_half_up():
    assert total([(999, 1)], 50) == 500  # 499,5 → 500


def test_discount_rounds_down():
    assert total([(1001, 1)], 10) == 901  # 900,9 → 901


def test_no_items():
    assert total([]) == 0


@pytest.mark.parametrize("discount", [-1, 101])
def test_invalid_discount(discount):
    with pytest.raises(ValueError):
        total([(100, 1)], discount)


def test_negative_quantity():
    with pytest.raises(ValueError):
        total([(100, -1)])
