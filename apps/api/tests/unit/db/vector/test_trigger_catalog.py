"""The trigger catalog: one document per registered trigger, embedded from its rich description."""

from types import SimpleNamespace

import pytest

from app.config.oauth_config import all_integrations
from app.constants.catalog import TRIGGERS_NAMESPACE
from app.db.vector import trigger_catalog
from app.db.vector.trigger_catalog import _trigger_docs


def test_every_registered_trigger_has_a_document() -> None:
    expected = {
        trigger.slug
        for integration in all_integrations()
        for trigger in integration.associated_triggers or []
    }

    docs = _trigger_docs()

    assert expected, "the integration catalog registers triggers"
    assert {doc.key for doc in docs} == expected


def test_a_document_carries_what_trigger_search_reads_back() -> None:
    doc = _trigger_docs()[0]

    assert doc.namespace == (TRIGGERS_NAMESPACE,)
    assert doc.index == ["rich_description"]
    assert doc.value is not None
    assert {"slug", "name", "integration_id", "integration_name", "rich_description"} <= set(
        doc.value
    )
    assert doc.value["slug"] == doc.key


@pytest.mark.parametrize("field", ["slug", "name", "integration_id", "integration_name"])
def test_the_fields_trigger_search_validates_are_never_empty(field: str) -> None:
    assert all(doc.value and doc.value[field] for doc in _trigger_docs())


def _registered(monkeypatch: pytest.MonkeyPatch, *, category: str | None, description: str) -> None:
    trigger = SimpleNamespace(slug="NEW_MAIL", name="New mail", description=description)
    integration = SimpleNamespace(
        id="gmail", name="Gmail", category=category, associated_triggers=[trigger]
    )
    monkeypatch.setattr(trigger_catalog, "all_integrations", lambda: [integration])


def test_a_trigger_document_holds_exactly_the_fields_search_reads_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _registered(monkeypatch, category="email", description="Fires on a new message")

    (doc,) = _trigger_docs()

    assert doc.value == {
        "slug": "NEW_MAIL",
        "name": "New mail",
        "description": "Fires on a new message",
        "integration_id": "gmail",
        "integration_name": "Gmail",
        "category": "email",
        "rich_description": (
            "New mail. Fires on a new message. Integration: Gmail. Category: email."
        ),
    }


def test_a_trigger_with_no_description_or_category_embeds_the_blank_and_general(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _registered(monkeypatch, category=None, description="")

    (doc,) = _trigger_docs()

    assert doc.value is not None
    assert doc.value["rich_description"] == "New mail. . Integration: Gmail. Category: general."
