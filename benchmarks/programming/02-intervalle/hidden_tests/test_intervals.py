import pytest

from intervals import merge_intervals


def test_empty():
    assert merge_intervals([]) == []


def test_overlap_and_unsorted():
    assert merge_intervals([(8, 10), (1, 3), (2, 6)]) == [(1, 6), (8, 10)]


def test_touching():
    assert merge_intervals([(1, 3), (3, 5)]) == [(1, 5)]


def test_contained():
    assert merge_intervals([(1, 10), (2, 3), (4, 5)]) == [(1, 10)]


def test_single_point():
    assert merge_intervals([(4, 4), (1, 2)]) == [(1, 2), (4, 4)]


def test_invalid():
    with pytest.raises(ValueError):
        merge_intervals([(5, 1)])


def test_input_not_modified():
    data = [(3, 4), (1, 2)]
    merge_intervals(data)
    assert data == [(3, 4), (1, 2)]
