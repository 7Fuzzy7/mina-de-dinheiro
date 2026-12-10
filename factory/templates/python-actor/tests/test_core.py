import pytest

from src.core import validate_input


def test_max_results_default():
    assert validate_input({})["maxResults"] == 100


def test_max_results_bounds():
    with pytest.raises(ValueError):
        validate_input({"maxResults": 0})
