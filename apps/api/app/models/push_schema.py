"""Publish what a push carries in the OpenAPI document: no route returns it, and the phone app reads it."""

from pydantic import BaseModel, ConfigDict, JsonValue, TypeAdapter

from app.models.push_models import PushData

_JSON_OBJECT = TypeAdapter(dict[str, JsonValue])


class _Components(BaseModel):
    model_config = ConfigDict(extra="allow")

    schemas: dict[str, JsonValue]


class _Document(BaseModel):
    model_config = ConfigDict(extra="allow")

    components: _Components


def with_push_schema(document: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """Return a copy of the document with PushData and the enums it names among its schemas."""
    published = _Document.model_validate(document)
    push = PushData.model_json_schema(ref_template="#/components/schemas/{model}")
    schemas = {**push.pop("$defs"), PushData.__name__: push}
    # A model a route already publishes keeps the route's rendering.
    published.components.schemas = {**schemas, **published.components.schemas}
    return _JSON_OBJECT.validate_python(published.model_dump())
