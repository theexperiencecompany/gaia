from collections.abc import Generator
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.integrations import IntegrationStatus
from app.models.integration_models import (
    Integration,
    IntegrationResponse,
    IntegrationToolsRecord,
    UserIntegrationDocument,
    UserIntegrationResponse,
    UserIntegrationsListResponse,
)
from app.models.user_models import UserDocument
from app.services.integrations.user_integrations import (
    ConnectedIntegration,
    connected_tool_records,
    get_connected_integrations_named,
    get_signed_out_integrations_named,
    get_user_integrations,
)
from tests.connector_factories import approval_of, make_connector_doc, make_connector_spec
from tests.factories import make_user_id

_MOD = "app.services.integrations.user_integrations"


class TestConnectedToolRecords:
    async def test_returns_the_stored_lists_of_exactly_the_connected_integrations(self) -> None:
        records = [IntegrationToolsRecord(integration_id="posthog", tools=[])]
        tools_by_ids = AsyncMock(return_value=records)
        connected = AsyncMock(return_value={"posthog"})

        with (
            patch(f"{_MOD}.get_connected_integration_ids", new=connected),
            patch(f"{_MOD}.integration_repository.tools_by_ids", new=tools_by_ids),
        ):
            result = await connected_tool_records("user1")

        assert result == records
        connected.assert_awaited_once_with("user1")
        tools_by_ids.assert_awaited_once_with({"posthog"})

    async def test_reads_nothing_when_the_user_is_connected_to_nothing(self) -> None:
        tools_by_ids = AsyncMock()

        with (
            patch(f"{_MOD}.get_connected_integration_ids", new=AsyncMock(return_value=set())),
            patch(f"{_MOD}.integration_repository.tools_by_ids", new=tools_by_ids),
        ):
            result = await connected_tool_records("user1")

        assert result == []
        tools_by_ids.assert_not_awaited()


PUBLISHER = "5f0c0ffee0c0ffee0c0ffee1"
ADOPTER = "user-adopter"
CONNECTOR_ID = "listing-test-connector"
_PUBLISHER_USER = UserDocument(
    id=PUBLISHER, email="pat@x.test", name="Pat Publisher", picture="https://x.test/p.png"
)


@contextmanager
def _stored(
    docs: list[Integration], rows: list[UserIntegrationDocument], users: list[UserDocument]
) -> Generator[None]:
    """Serve catalog docs, user rows and users by the ids each read is given, so a wrong id reads nothing."""

    async def find_integrations(ids: list[str]) -> list[Integration]:
        return [doc for doc in docs if doc.integration_id in ids]

    async def find_users(ids: list[str]) -> list[UserDocument]:
        return [user for user in users if user.id in ids]

    async def list_for_user(user_id: str, **_: object) -> list[UserIntegrationDocument]:
        return [row for row in rows if row.user_id == user_id]

    with (
        patch(f"{_MOD}.integration_repository.find_by_ids", find_integrations),
        patch(f"{_MOD}.user_repository.find_by_ids", find_users),
        patch(f"{_MOD}.user_integration_repository.list_for_user", list_for_user),
        patch(f"{_MOD}.user_integration_repository.list_for_user_newest_first", list_for_user),
    ):
        yield


def _connector_doc(is_public: bool) -> Integration:
    doc = make_connector_doc(CONNECTOR_ID, PUBLISHER, make_connector_spec(), name="Live gh")
    return doc.model_copy(update={"is_public": is_public})


def _adopter_row(
    status: IntegrationStatus = IntegrationStatus.CONNECTED,
) -> UserIntegrationDocument:
    approved = approval_of(make_connector_spec("rest"), publisher_id=PUBLISHER, name="Approved gh")
    return UserIntegrationDocument(
        user_id=ADOPTER, integration_id=CONNECTOR_ID, status=status, approved_connector=approved
    )


class TestUserIntegrationsList:
    @pytest.mark.parametrize("still_stored", [True, False])
    async def test_a_withdrawn_connector_lists_as_the_copy_the_adopter_approved(
        self, still_stored: bool
    ) -> None:
        row = _adopter_row()
        docs = [_connector_doc(is_public=False)] if still_stored else []
        with _stored(docs, [row], [_PUBLISHER_USER]):
            listed = await get_user_integrations(ADOPTER)

        assert row.approved_connector is not None
        approved = row.approved_connector.as_integration(CONNECTOR_ID)
        assert listed == UserIntegrationsListResponse(
            integrations=[
                UserIntegrationResponse(
                    integration_id=CONNECTOR_ID,
                    status=IntegrationStatus.CONNECTED,
                    created_at=row.created_at,
                    connected_at=None,
                    expired_at=None,
                    tools_setup=None,
                    no_longer_published=True,
                    integration=IntegrationResponse.from_integration(approved),
                )
            ],
            total=1,
        )
        assert listed.integrations[0].integration.name == "Approved gh"

    async def test_a_published_connector_lists_live_with_its_creator_beside_an_approved_copy(
        self,
    ) -> None:
        with _stored([_connector_doc(is_public=True)], [_adopter_row()], [_PUBLISHER_USER]):
            listed = await get_user_integrations(ADOPTER)

        [entry] = listed.integrations
        assert (entry.integration_id, entry.no_longer_published) == (CONNECTOR_ID, False)
        assert entry.integration.name == "Live gh"
        assert entry.integration.creator == {
            "name": "Pat Publisher",
            "picture": "https://x.test/p.png",
        }
        # The live spec is not the one approved, so only a reconnect approves it.
        assert entry.status == IntegrationStatus.EXPIRED

    async def test_a_withdrawn_connector_the_user_never_approved_is_not_listed(self) -> None:
        row = _adopter_row().model_copy(update={"approved_connector": None})
        with _stored([_connector_doc(is_public=False)], [row], [_PUBLISHER_USER]):
            listed = await get_user_integrations(ADOPTER)

        assert listed == UserIntegrationsListResponse(integrations=[], total=0)


class TestNamedIntegrations:
    async def test_a_deleted_connector_is_named_by_the_copy_the_user_approved(self) -> None:
        with _stored([], [_adopter_row()], []):
            named = await get_connected_integrations_named(ADOPTER)

        assert named == [ConnectedIntegration(id=CONNECTOR_ID, name="Approved gh")]

    async def test_a_signed_out_deleted_connector_is_named_by_the_copy_the_user_approved(
        self,
    ) -> None:
        with _stored([], [_adopter_row(IntegrationStatus.EXPIRED)], []):
            named = await get_signed_out_integrations_named(ADOPTER)

        assert named == [ConnectedIntegration(id=CONNECTOR_ID, name="Approved gh")]

    async def test_a_stored_connector_keeps_its_live_name(self) -> None:
        with _stored([_connector_doc(is_public=True)], [_adopter_row()], []):
            named = await get_connected_integrations_named(ADOPTER)

        assert named == [ConnectedIntegration(id=CONNECTOR_ID, name="Live gh")]


class TestGetUserIntegrations:
    async def test_a_custom_integration_names_its_creator(self) -> None:
        owner = make_user_id()
        row = UserIntegrationDocument(user_id=owner, integration_id="custom-mcp-1")
        custom = Integration(
            integration_id="custom-mcp-1",
            name="Mine",
            description="Mine",
            category="custom",
            managed_by="mcp",
            created_by=owner,
        )
        creator = UserDocument(id=owner, email="ada@example.com", name="Ada", picture="ada.png")
        find_users = AsyncMock(return_value=[creator])

        with (
            patch(
                f"{_MOD}.user_integration_repository.list_for_user_newest_first",
                new=AsyncMock(return_value=[row]),
            ),
            patch(
                f"{_MOD}.integration_repository.find_by_ids", new=AsyncMock(return_value=[custom])
            ),
            patch(f"{_MOD}.user_repository.find_by_ids", new=find_users),
        ):
            result = await get_user_integrations(owner)

        find_users.assert_awaited_once_with([owner])
        assert result.integrations[0].integration.creator == {"name": "Ada", "picture": "ada.png"}
