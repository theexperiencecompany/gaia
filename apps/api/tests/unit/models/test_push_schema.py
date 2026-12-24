"""The phone app's type for a push comes from the model that sends it."""

from functools import partial

from pydantic import JsonValue
import pytest

from app.constants.push_policy import ChatNews, PushScreen
from app.models.push_schema import with_push_schema
from tests.helpers import at


def test_the_push_and_the_enums_it_names_are_published_beside_what_a_route_already_did() -> None:
    kinds: dict[str, JsonValue] = {"title": "NotificationKind", "enum": ["as-the-route-has-it"]}
    document: dict[str, JsonValue] = {"components": {"schemas": {"NotificationKind": kinds}}}

    published = with_push_schema(document)

    schemas = partial(at, published, "components", "schemas")
    assert schemas("NotificationKind") == kinds
    assert schemas("PushScreen", "enum") == list(PushScreen)
    assert schemas("ChatNews", "enum") == list(ChatNews)
    assert schemas("PushData", "properties", "opens") == {"$ref": "#/components/schemas/PushScreen"}
    push = schemas("PushData")
    assert isinstance(push, dict) and "$defs" not in push
    assert document == {"components": {"schemas": {"NotificationKind": kinds}}}


@pytest.mark.parametrize("document", [{"components": []}, {"components": {"schemas": []}}])
def test_a_document_with_nowhere_to_publish_fails_loudly(document: dict[str, JsonValue]) -> None:
    with pytest.raises(SystemExit, match=r"^the OpenAPI document has no components\.schemas$"):
        with_push_schema(document)
