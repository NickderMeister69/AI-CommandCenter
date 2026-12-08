from cart import total


def test_quantity_counts():
    assert total([(250, 2), (100, 1)]) == 600
