"""A custom MCP server that finishes connecting here emits integration:connected, once, for its owner."""

from typing import Literal
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.integration_models import CreateCustomIntegrationRequest
from app.services.integrations.custom_crud import create_and_connect_custom_integration
from shared.py.analytics import UserId
from shared.py.analytics.catalog.integrations import IntegrationConnected

MODULE = "app.services.integrations.custom_crud"
USER_ID = "507f1f77bcf86cd799439011"
INTEGRATION_ID = "custom-mcp-1"


def _integration() -> MagicMock:
    integration = MagicMock()
    integration.integration_id = INTEGRATION_ID
    return integration


async def _create(
    *, bearer_token: str | None, probe: dict[str, object], connect: AsyncMock
) -> MagicMock:
    mcp_client = MagicMock()
    mcp_client.probe_connection = AsyncMock(return_value=probe)
    mcp_client.connect = connect
    mcp_client.update_integration_auth_status = AsyncMock()
    request = CreateCustomIntegrationRequest(
        name="Mine", server_url="https://mcp.example.com", bearer_token=bearer_token
    )
    with (
        patch(f"{MODULE}.fetch_favicon_from_url", AsyncMock(return_value=None)),
        patch(f"{MODULE}.create_custom_integration", AsyncMock(return_value=_integration())),
        patch(f"{MODULE}._reread", AsyncMock(return_value=_integration())),
        patch(f"{MODULE}.assert_may_carry_credentials", AsyncMock()),
        patch(f"{MODULE}.MCPTokenStore", MagicMock(return_value=AsyncMock())),
        patch(f"{MODULE}.update_user_integration_status", AsyncMock()),
        patch(f"{MODULE}.capture") as capture,
    ):
        await create_and_connect_custom_integration(USER_ID, request, mcp_client)
    return capture


@pytest.mark.parametrize(
    ("bearer_token", "auth_type"),
    [(None, "none"), ("tok-123", "bearer")],
    ids=["no-auth", "bearer"],
)
async def test_a_direct_connect_captures_the_owner_with_its_auth_type(
    bearer_token: str | None, auth_type: Literal["none", "bearer"]
) -> None:
    capture = await _create(
        bearer_token=bearer_token, probe={}, connect=AsyncMock(return_value=["tool"])
    )

    capture.assert_called_once_with(
        UserId(USER_ID), IntegrationConnected(integration_id=INTEGRATION_ID, auth_type=auth_type)
    )


@pytest.mark.parametrize(
    ("bearer_token", "probe"),
    [(None, {"error": "refused"}), (None, {}), ("tok-123", {})],
    ids=["probe-error", "no-auth-connect-fails", "bearer-connect-fails"],
)
async def test_a_connect_that_did_not_finish_captures_nothing(
    bearer_token: str | None, probe: dict[str, object]
) -> None:
    capture = await _create(
        bearer_token=bearer_token, probe=probe, connect=AsyncMock(side_effect=ConnectionError("x"))
    )

    capture.assert_not_called()


async def test_a_new_integration_is_created_with_its_servers_icon() -> None:
    request = CreateCustomIntegrationRequest(name="Mine", server_url="https://mcp.example.com")
    mcp_client = MagicMock(probe_connection=AsyncMock(return_value={"error": "refused"}))
    icon = AsyncMock(side_effect=lambda url: f"{url}/icon.png")
    created = AsyncMock(return_value=_integration())
    with (
        patch(f"{MODULE}.fetch_favicon_from_url", icon),
        patch(f"{MODULE}.create_custom_integration", created),
        patch(f"{MODULE}._reread", AsyncMock(return_value=_integration())),
    ):
        await create_and_connect_custom_integration(USER_ID, request, mcp_client)

    created.assert_awaited_once_with(USER_ID, request, "https://mcp.example.com/icon.png")
