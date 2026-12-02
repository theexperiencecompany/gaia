"""IntegrationResolver: what a custom integration resolves to, for anyone and for one user."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import ANY, AsyncMock, patch

import pytest
from tests.connector_factories import approval_of, make_connector_doc, make_connector_spec

from app.constants.connectors import CONNECTOR_CATEGORY, MANAGED_BY_CONNECTOR
from app.constants.integrations import IntegrationStatus
from app.models.integration_models import ApprovedConnector, Integration, UserIntegrationDocument
from app.models.mcp_config import AuthType, MCPConfig
from app.services.integrations.integration_resolver import IntegrationResolver, ResolvedIntegration

pytestmark = pytest.mark.unit

_RESOLVER = "app.services.integrations.integration_resolver"
PUBLISHER = "user-publisher"
ADOPTER = "user-adopter"
CONNECTOR_ID = "resolver-test-connector"
OTHER_ID = "resolver-test-other"


@contextmanager
def _stored(
    docs: list[Integration], records: list[UserIntegrationDocument] | None = None
) -> Iterator[AsyncMock]:
    """Serve these catalog docs by id and these user rows by (user, integration); yield the heal spy."""
    by_id = {doc.integration_id: doc for doc in docs}
    by_pair = {(r.user_id, r.integration_id): r for r in records or []}

    async def get_for_user(user_id: str, integration_id: str) -> UserIntegrationDocument | None:
        return by_pair.get((user_id, integration_id))

    heal = AsyncMock()
    with (
        patch(f"{_RESOLVER}.integration_repository.get_custom", AsyncMock(side_effect=by_id.get)),
        patch(f"{_RESOLVER}.integration_repository.heal_top_level_auth", heal),
        patch(f"{_RESOLVER}.user_integration_repository.get_for_user", get_for_user),
    ):
        yield heal


def _connector(is_public: bool, created_by: str = PUBLISHER) -> Integration:
    doc = make_connector_doc(CONNECTOR_ID, created_by, make_connector_spec(), name="Publisher's gh")
    return doc.model_copy(update={"is_public": is_public, "icon_url": "https://x.test/gh.png"})


def _resolved_from(doc: Integration, requires_auth: bool, auth_type: str) -> ResolvedIntegration:
    return ResolvedIntegration(
        integration_id=doc.integration_id,
        name=doc.name,
        description=doc.description,
        category=doc.category,
        managed_by=doc.managed_by,
        source="custom",
        requires_auth=requires_auth,
        auth_type=auth_type,
        mcp_config=doc.mcp_config,
        platform_integration=None,
        custom_doc=doc.model_dump(),
        icon_url=doc.icon_url,
        connector_config=doc.connector_config,
        created_by=doc.created_by,
        is_public=doc.is_public,
    )


def _adopter_row(integration_id: str = CONNECTOR_ID) -> UserIntegrationDocument:
    approved = approval_of(make_connector_spec("rest"), publisher_id=PUBLISHER, name="Approved gh")
    return UserIntegrationDocument(
        user_id=ADOPTER,
        integration_id=integration_id,
        status=IntegrationStatus.CONNECTED,
        approved_connector=approved.model_copy(update={"icon_url": "https://x.test/old.png"}),
    )


async def test_a_custom_connector_resolves_to_every_field_of_its_document() -> None:
    doc = _connector(is_public=True)
    with _stored([doc]) as heal:
        resolved = await IntegrationResolver.resolve(CONNECTOR_ID)

    assert resolved == _resolved_from(doc, requires_auth=False, auth_type="none")
    assert resolved.category == CONNECTOR_CATEGORY
    assert resolved.icon_url == "https://x.test/gh.png"
    assert resolved.is_public is True
    heal.assert_not_awaited()


async def test_a_custom_integration_keeps_its_own_top_level_auth_without_an_mcp_config() -> None:
    doc = _connector(is_public=True).model_copy(
        update={"requires_auth": True, "auth_type": "bearer"}
    )
    with _stored([doc]):
        resolved = await IntegrationResolver.resolve(CONNECTOR_ID)

    assert resolved == _resolved_from(doc, requires_auth=True, auth_type="bearer")


def _mcp_doc(
    doc_requires_auth: bool, mcp_requires_auth: bool, mcp_auth: AuthType | None
) -> Integration:
    return Integration(
        integration_id=OTHER_ID,
        name="Custom MCP",
        description="d",
        category="developer",
        managed_by="mcp",
        source="custom",
        created_by=PUBLISHER,
        requires_auth=doc_requires_auth,
        mcp_config=MCPConfig(
            server_url="https://mcp.x.test", requires_auth=mcp_requires_auth, auth_type=mcp_auth
        ),
    )


@pytest.mark.parametrize(
    ("doc_requires_auth", "mcp_requires_auth", "mcp_auth", "auth_type"),
    [(False, True, None, "oauth"), (True, False, None, "none"), (False, True, "bearer", "bearer")],
)
async def test_an_mcp_config_overrides_and_heals_a_drifted_top_level_auth(
    doc_requires_auth: bool, mcp_requires_auth: bool, mcp_auth: AuthType | None, auth_type: str
) -> None:
    doc = _mcp_doc(doc_requires_auth, mcp_requires_auth, mcp_auth)
    with _stored([doc]) as heal:
        resolved = await IntegrationResolver.resolve(OTHER_ID)

    assert resolved == _resolved_from(doc, requires_auth=mcp_requires_auth, auth_type=auth_type)
    heal.assert_awaited_once_with(OTHER_ID, mcp_requires_auth, auth_type)


async def test_an_mcp_config_that_agrees_with_the_top_level_auth_heals_nothing() -> None:
    doc = _mcp_doc(doc_requires_auth=False, mcp_requires_auth=False, mcp_auth=None)
    with _stored([doc]) as heal:
        resolved = await IntegrationResolver.resolve(OTHER_ID)

    assert resolved == _resolved_from(doc, requires_auth=False, auth_type="none")
    heal.assert_not_awaited()


async def test_a_failed_heal_still_resolves_with_the_mcp_config_auth() -> None:
    doc = _mcp_doc(doc_requires_auth=False, mcp_requires_auth=True, mcp_auth="oauth")
    with _stored([doc]) as heal:
        heal.side_effect = RuntimeError("mongo down")
        resolved = await IntegrationResolver.resolve(OTHER_ID)

    assert resolved == _resolved_from(doc, requires_auth=True, auth_type="oauth")


async def test_a_drifted_top_level_auth_is_warned_on_the_event_with_both_values() -> None:
    doc = _mcp_doc(doc_requires_auth=False, mcp_requires_auth=True, mcp_auth="bearer")
    with _stored([doc]), patch(f"{_RESOLVER}.log") as log:
        await IntegrationResolver.resolve(OTHER_ID)

    log.warning.assert_called_once_with(
        ANY,
        integration_id=OTHER_ID,
        doc_requires_auth=False,
        mcp_requires_auth=True,
        auth_type="bearer",
    )


async def test_resolving_a_frozen_copy_never_writes_to_the_live_document() -> None:
    drifted = _mcp_doc(doc_requires_auth=False, mcp_requires_auth=True, mcp_auth="oauth")
    with (
        _stored([], [_adopter_row()]) as heal,
        patch.object(ApprovedConnector, "as_integration", return_value=drifted),
    ):
        resolved = await IntegrationResolver.resolve_for_user(CONNECTOR_ID, ADOPTER)

    assert resolved is not None and resolved.frozen
    assert (resolved.requires_auth, resolved.auth_type) == (True, "oauth")
    heal.assert_not_awaited()


async def test_a_published_connector_resolves_for_another_user_as_it_is() -> None:
    doc = _connector(is_public=True)
    with _stored([doc], [_adopter_row()]):
        resolved = await IntegrationResolver.resolve_for_user(CONNECTOR_ID, ADOPTER)

    assert resolved == _resolved_from(doc, requires_auth=False, auth_type="none")


async def test_a_private_connector_resolves_for_its_creator_as_it_is() -> None:
    doc = _connector(is_public=False)
    with _stored([doc]):
        resolved = await IntegrationResolver.resolve_for_user(CONNECTOR_ID, PUBLISHER)

    assert resolved == _resolved_from(doc, requires_auth=False, auth_type="none")


def _untimed(doc: dict | None) -> dict:
    """Drop the stamps an Integration takes at construction, which differ between two builds."""
    assert doc is not None
    return {k: v for k, v in doc.items() if k not in ("created_at", "updated_at")}


def _approved_copy_resolved(row: UserIntegrationDocument) -> ResolvedIntegration:
    assert row.approved_connector is not None
    copy = row.approved_connector.as_integration(row.integration_id)
    return ResolvedIntegration(
        integration_id=row.integration_id,
        name="Approved gh",
        description="",
        category=CONNECTOR_CATEGORY,
        managed_by=MANAGED_BY_CONNECTOR,
        source="custom",
        requires_auth=True,
        auth_type="bearer",
        mcp_config=None,
        platform_integration=None,
        custom_doc=_untimed(copy.model_dump()),
        icon_url="https://x.test/old.png",
        connector_config=make_connector_spec("rest"),
        created_by=PUBLISHER,
        is_public=False,
        no_longer_published=True,
        frozen=True,
    )


@pytest.mark.parametrize("still_stored", [True, False])
async def test_a_withdrawn_connector_resolves_for_its_adopter_as_the_copy_they_approved(
    still_stored: bool,
) -> None:
    row = _adopter_row()
    docs = [_connector(is_public=False)] if still_stored else []
    with _stored(docs, [row, _adopter_row(OTHER_ID).model_copy(update={"user_id": PUBLISHER})]):
        resolved = await IntegrationResolver.resolve_for_user(CONNECTOR_ID, ADOPTER)

    assert resolved is not None
    untimed = replace(resolved, custom_doc=_untimed(resolved.custom_doc))
    assert untimed == _approved_copy_resolved(row)


async def test_a_withdrawn_connector_the_user_never_approved_reads_as_no_longer_published() -> None:
    doc = _connector(is_public=False)
    with _stored([doc], [_adopter_row(OTHER_ID)]):
        resolved = await IntegrationResolver.resolve_for_user(CONNECTOR_ID, ADOPTER)

    expected = _resolved_from(doc, requires_auth=False, auth_type="none")
    expected.no_longer_published = True
    assert resolved == expected


async def test_a_withdrawn_connector_read_by_its_own_publisher_has_no_frozen_copy() -> None:
    row = _adopter_row().model_copy(update={"user_id": PUBLISHER})
    with _stored([], [row]):
        assert await IntegrationResolver.resolve_for_user(CONNECTOR_ID, PUBLISHER) is None


async def test_an_unknown_integration_resolves_to_nothing_for_a_user() -> None:
    with _stored([]):
        assert await IntegrationResolver.resolve_for_user(CONNECTOR_ID, ADOPTER) is None
