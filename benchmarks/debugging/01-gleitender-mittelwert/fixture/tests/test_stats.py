from stats import moving_average


def test_three_values():
    assert moving_average([1, 2, 3], 2) == [1.5, 2.5]
