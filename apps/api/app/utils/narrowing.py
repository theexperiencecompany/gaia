"""Type tests for values that arrived as JSON, where isinstance alone leaves the key type unknown."""

from collections.abc import Mapping

from typing_extensions import TypeIs


def is_json_object(value: object) -> TypeIs[dict[str, object]]:
    """Whether value is a decoded JSON object; JSON keys are always strings."""
    return isinstance(value, dict)


def is_json_array(value: object) -> TypeIs[list[object]]:
    """Whether value is a decoded JSON array."""
    return isinstance(value, list)


def is_str_mapping(value: object) -> TypeIs[Mapping[str, object]]:
    """Whether value is any mapping of the string keys JSON has, a read-only view included."""
    return isinstance(value, Mapping)
