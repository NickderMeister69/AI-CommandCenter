import pytest

from stats import moving_average


def test_window_equals_length():
    assert moving_average([2, 4, 6], 3) == [4.0]


def test_window_one():
    assert moving_average([5, 7], 1) == [5.0, 7.0]


@pytest.mark.parametrize("window", [0, -1, 4])
def test_invalid(window):
    with pytest.raises(ValueError):
        moving_average([1, 2, 3], window)
