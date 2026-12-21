"""User-added Composio toolkits: stored definitions load into the catalog, saves reach every pod."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta

import pytest

from app.config.oauth_config import (
    OAUTH_INTEGRATIONS,
    all_integrations,
    get_integration_by_id,
    set_instance_integrations,
    set_user_toolkit_integrations,
)
from app.models.composio_toolkit_models import ComposioToolkitDoc, ToolkitRecord
from app.services.composio import user_toolkits
from app.services.composio.instance_toolkits import build_toolkit_integration
from app.services.composio.user_toolkits import (
    delete_user_toolkit,
    load_user_toolkits,
    save_user_toolkit,
)
from app.services.runtime.config_updates import USER_TOOLKITS_SCOPE
from tests.composio_toolkit_fakes import FakeIntegrationRegistry, FakeToolkitsRepository
from tests.helpers import captured_wide_event

ATTIO = ToolkitRecord(
    slug="attio",
    name="Attio",
    description="CRM for fast-moving teams",
    category="crm",
    auth_scheme="OAUTH2",
)
CREATED_AT = datetime(2026, 1, 1, tzinfo=UTC)


def _doc(record: ToolkitRecord, auth_config_id: str = "ac_1") -> ComposioToolkitDoc:
    return ComposioToolkitDoc(
        **record.model_dump(),
        auth_config_id=auth_config_id,
        created_by="u1",
        created_at=CREATED_AT,
    )


@pytest.fixture
def published(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    scopes: list[str] = []

    async def _publish(scope: str) -> None:
        scopes.append(scope)

    monkeypatch.setattr(user_toolkits, "publish_config_update", _publish)
    return scopes


def _store(monkeypatch: pytest.MonkeyPatch, *docs: ComposioToolkitDoc) -> FakeToolkitsRepository:
    fake = FakeToolkitsRepository(list(docs))
    monkeypatch.setattr(user_toolkits, "composio_toolkits_repository", fake)
    return fake


@pytest.fixture(autouse=True)
def registry(monkeypatch: pytest.MonkeyPatch) -> FakeIntegrationRegistry:
    fake = FakeIntegrationRegistry()
    monkeypatch.setattr(user_toolkits, "integration_repository", fake)
    return fake


@pytest.fixture(autouse=True)
def _clean_layers() -> Iterator[None]:
    yield
    set_user_toolkit_integrations([])
    set_instance_integrations([])


async def test_loading_installs_each_definition_with_its_stored_auth_config(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _store(monkeypatch, _doc(ATTIO, auth_config_id="ac_attio"))

    await load_user_toolkits()

    integration = get_integration_by_id("attio")
    assert integration is not None
    assert integration.origin == "user"
    assert integration.composio_config is not None
    assert integration.composio_config.auth_config_id == "ac_attio"
    assert "attio" not in {i.id for i in all_integrations()}


async def test_a_definition_shadowing_a_code_id_is_skipped_loudly_and_the_rest_still_load(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    code_id = OAUTH_INTEGRATIONS[0].id
    _store(monkeypatch, _doc(ATTIO), _doc(ATTIO.model_copy(update={"slug": code_id})))

    async with captured_wide_event() as event:
        await load_user_toolkits()

    assert get_integration_by_id("attio") is not None
    assert get_integration_by_id(code_id) in OAUTH_INTEGRATIONS
    assert any(code_id in str(w) for w in event["warnings"])


async def test_a_definition_the_admin_since_enabled_is_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_instance_integrations([build_toolkit_integration(ATTIO, origin="instance")])
    _store(monkeypatch, _doc(ATTIO))

    await load_user_toolkits()

    integration = get_integration_by_id("attio")
    assert integration is not None
    assert integration.origin == "instance"


async def test_saving_stores_applies_locally_and_publishes_the_scope(
    monkeypatch: pytest.MonkeyPatch, published: list[str], registry: FakeIntegrationRegistry
) -> None:
    fake = _store(monkeypatch)

    outcome = await save_user_toolkit(ATTIO, auth_config_id="ac_1", created_by="u1")

    assert outcome.created is True
    assert fake.docs["attio"].created_by == "u1"
    assert fake.docs["attio"].created_at.utcoffset() == timedelta(0)
    assert get_integration_by_id("attio") is not None
    assert "attio" in registry.registered
    assert published == [USER_TOOLKITS_SCOPE]


async def test_a_second_save_returns_the_winners_definition_and_is_not_created(
    monkeypatch: pytest.MonkeyPatch, published: list[str]
) -> None:
    _store(monkeypatch)
    await save_user_toolkit(ATTIO, auth_config_id="ac_first", created_by="u1")

    outcome = await save_user_toolkit(ATTIO, auth_config_id="ac_second", created_by="u2")

    assert outcome.created is False
    assert outcome.doc.auth_config_id == "ac_first"
    integration = get_integration_by_id("attio")
    assert integration is not None and integration.composio_config is not None
    assert integration.composio_config.auth_config_id == "ac_first"


async def test_deleting_removes_the_definition_everywhere(
    monkeypatch: pytest.MonkeyPatch, published: list[str]
) -> None:
    _store(monkeypatch, _doc(ATTIO))
    await load_user_toolkits()

    assert await delete_user_toolkit("attio") is True

    assert get_integration_by_id("attio") is None
    assert published == [USER_TOOLKITS_SCOPE]
    assert await delete_user_toolkit("attio") is False
