"""Each check accepts the JSON shape it names and refuses its neighbours."""

from types import MappingProxyType

import pytest

from app.utils.narrowing import is_json_array, is_json_object, is_str_mapping

VIEW = MappingProxyType({"a": 1})


@pytest.mark.parametrize(
    ("value", "is_object", "is_array", "is_mapping"),
    [
        ({"a": 1}, True, False, True),
        ({}, True, False, True),
        ([1], False, True, False),
        ([], False, True, False),
        (VIEW, False, False, True),
        (("a", 1), False, False, False),
        ("text", False, False, False),
        (None, False, False, False),
    ],
)
def test_a_json_value_is_told_apart(
    value: object, is_object: bool, is_array: bool, is_mapping: bool
) -> None:
    assert is_json_object(value) is is_object
    assert is_json_array(value) is is_array
    assert is_str_mapping(value) is is_mapping
