"""without_size_caps takes maxLength/maxItems out of a JSON schema and nothing else."""

from pydantic import BaseModel, JsonValue
import pytest

from app.agents.llm.schema_caps import not_holdable, without_size_caps


@pytest.mark.parametrize(
    ("schema", "stripped"),
    [
        ({"type": "string", "maxLength": 5, "minLength": 1}, {"type": "string", "minLength": 1}),
        (
            {"type": "array", "maxItems": 2, "minItems": 1, "items": {"maxLength": 3}},
            {"type": "array", "minItems": 1, "items": {}},
        ),
        (
            {"anyOf": [{"type": "string", "maxLength": 5}, {"type": "null"}]},
            {"anyOf": [{"type": "string"}, {"type": "null"}]},
        ),
        (
            {"$defs": {"Item": {"properties": {"name": {"maxLength": 9}}, "maxItems": 4}}},
            {"$defs": {"Item": {"properties": {"name": {}}}}},
        ),
        (
            {"definitions": {"maxItems": {"type": "string", "maxLength": 9}}},
            {"definitions": {"maxItems": {"type": "string"}}},
        ),
        (
            {"patternProperties": {"maxLength": {"type": "array", "maxItems": 9}}},
            {"patternProperties": {"maxLength": {"type": "array"}}},
        ),
    ],
)
def test_a_cap_is_removed_wherever_a_schema_sits(schema: JsonValue, stripped: JsonValue) -> None:
    assert without_size_caps(schema) == stripped


@pytest.mark.parametrize("keyword", ["enum", "const", "default", "examples"])
def test_data_that_looks_like_a_cap_is_left_alone(keyword: str) -> None:
    """A default or an enum member is the tool's data, whatever its keys are called."""
    schema: JsonValue = {keyword: [{"maxLength": 1, "maxItems": 2}], "maxLength": 3}

    assert without_size_caps(schema) == {keyword: [{"maxLength": 1, "maxItems": 2}]}


def test_an_argument_named_like_a_cap_keeps_its_place_and_loses_its_own_cap() -> None:
    schema: JsonValue = {
        "properties": {
            "maxItems": {"type": "integer"},
            "maxLength": {"type": "string", "maxLength": 4},
        }
    }

    assert without_size_caps(schema) == {
        "properties": {"maxItems": {"type": "integer"}, "maxLength": {"type": "string"}}
    }


def test_a_keyword_holding_no_schema_map_is_passed_through() -> None:
    assert without_size_caps({"properties": True, "required": ["a"]}) == {
        "properties": True,
        "required": ["a"],
    }


@pytest.mark.parametrize("value", [None, True, 3, "maxLength"])
def test_a_bare_value_is_returned_as_it_is(value: JsonValue) -> None:
    assert without_size_caps(value) == value


def test_the_schema_passed_in_is_not_changed() -> None:
    schema: JsonValue = {"properties": {"name": {"maxLength": 9}}}

    without_size_caps(schema)

    assert schema == {"properties": {"name": {"maxLength": 9}}}


class _Inner(BaseModel):
    words: str
    size: int = 3


class _Loose(BaseModel):
    names: dict[str, str]
    inner: _Inner | None
    many: list[_Inner]


class _Closed(BaseModel):
    names: list[str]
    note: str | None


def test_a_field_with_a_default_or_an_open_map_cannot_be_held() -> None:
    """Regression: the provider refused such a schema, and every test faked the model."""
    assert not_holdable(_Loose.model_json_schema()) == [
        "._Inner.size is not required",
        ".names is an open map",
    ]
    assert not_holdable(_Closed.model_json_schema()) == []


OPEN: JsonValue = {"type": "object"}


@pytest.mark.parametrize(
    ("schema", "spots"),
    [
        (OPEN, ["it is an open map"]),
        ([OPEN, {"type": "string"}, OPEN], ["it is an open map"] * 2),
        ({"type": "array", "items": OPEN}, ["it is an open map"]),
        (
            {"properties": {"a": {"anyOf": [OPEN, {"type": "null"}]}}, "required": ["a"]},
            [".a is an open map"],
        ),
        (
            {"properties": {"a": {"type": "array", "items": OPEN}, "b": {}}},
            [".a is not required", ".b is not required", ".a is an open map"],
        ),
        (
            {"default": OPEN, "properties": {"a": OPEN}, "required": ["a"]},
            [".a is an open map"],
        ),
        ({"properties": True, "type": "object"}, ["it is an open map"]),
        ("object", []),
    ],
)
def test_every_loose_spot_is_named_by_its_path(schema: JsonValue, spots: list[str]) -> None:
    assert not_holdable(schema) == spots
