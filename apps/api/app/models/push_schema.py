"""Publish what a push carries in the OpenAPI document: no route returns it, and the phone app reads it."""

from copy import deepcopy

from pydantic import JsonValue

from app.models.push_models import PushData


def with_push_schema(document: dict[str, JsonValue]) -> dict[str, JsonValue]:
    """Return a copy of the document with PushData and the enums it names among its schemas."""
    document = deepcopy(document)
    components = document["components"]
    if not isinstance(components, dict) or not isinstance(schemas := components["schemas"], dict):
        raise SystemExit("the OpenAPI document has no components.schemas")
    push = PushData.model_json_schema(
        mode="serialization", ref_template="#/components/schemas/{model}"
    )
    for name, body in {**push.pop("$defs"), PushData.__name__: push}.items():
        schemas.setdefault(name, body)
    return document
