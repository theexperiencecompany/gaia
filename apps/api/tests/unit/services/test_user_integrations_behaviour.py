from unittest.mock import AsyncMock, patch

from app.models.integration_models import (
    Integration,
    IntegrationToolsRecord,
    UserIntegrationDocument,
)
from app.models.user_models import UserDocument
from app.services.integrations.user_integrations import (
    connected_tool_records,
    get_user_integrations,
)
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
