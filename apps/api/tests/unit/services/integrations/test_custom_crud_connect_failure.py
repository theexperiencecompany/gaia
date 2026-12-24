"""A custom MCP server that fails to connect is answered to its owner and warned on the server."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from tests.factories import make_user_id
from tests.helpers import last_await

from app.constants.log_tags import LogTag
from app.models.integration_models import CreateCustomIntegrationRequest
from app.schemas.integrations.responses import CustomIntegrationConnectionResult
from app.services.integrations.custom_crud import create_and_connect_custom_integration

INTEGRATION_ID = "custom-mcp-1"
USER_ID = make_user_id()
REFUSED = "Connection refused by https://mcp.example.com"


def _integration() -> MagicMock:
    integration = MagicMock()
    integration.integration_id = INTEGRATION_ID
    return integration


@pytest.mark.parametrize(
    ("bearer_token", "probe", "connect", "error_type"),
    [
        ("secret", None, ConnectionError(REFUSED), "ConnectionError"),
        (None, {"error": REFUSED}, None, None),
        (None, {"requires_auth": False}, ConnectionError(REFUSED), "ConnectionError"),
    ],
    ids=["bearer-connect", "probe", "no-auth-connect"],
)
async def test_a_failed_connect_is_answered_and_warned_with_the_servers_error(
    bearer_token: str | None,
    probe: dict[str, object] | None,
    connect: Exception | None,
    error_type: str | None,
) -> None:
    mcp_client = MagicMock()
    mcp_client.probe_connection = AsyncMock(return_value=probe)
    mcp_client.connect = AsyncMock(side_effect=connect)
    request = CreateCustomIntegrationRequest(
        name="Mine", server_url="https://mcp.example.com", bearer_token=bearer_token
    )
    module = "app.services.integrations.custom_crud"
    with (
        patch(f"{module}.fetch_favicon_from_url", AsyncMock(return_value=None)),
        patch(f"{module}.create_custom_integration", AsyncMock(return_value=_integration())),
        patch(f"{module}._reread", AsyncMock(return_value=_integration())) as get_integration,
        patch(f"{module}.MCPTokenStore", MagicMock(return_value=AsyncMock())),
        patch(f"{module}.log") as log,
    ):
        _, result = await create_and_connect_custom_integration("user-1", request, mcp_client)

    assert result == CustomIntegrationConnectionResult(status="failed", error=REFUSED)
    log.error.assert_not_called()
    log.warning.assert_called_once_with(
        f"{LogTag.INTEGRATION} Custom integration connect failed",
        error=REFUSED,
        error_type=error_type,
        integration_id=INTEGRATION_ID,
    )
    log.set.assert_any_call(integration={"id": INTEGRATION_ID, "status": "error"})
    if bearer_token:
        assert last_await(get_integration).args[0].integration_id == INTEGRATION_ID


@pytest.mark.parametrize("deleted_meanwhile", [False, True])
async def test_a_connect_answers_with_the_stored_row_unless_it_was_deleted(
    deleted_meanwhile: bool,
) -> None:
    created, stored = _integration(), _integration()
    mcp_client = MagicMock()
    mcp_client.connect = AsyncMock(return_value=[])
    request = CreateCustomIntegrationRequest(
        name="Mine", server_url="https://mcp.example.com", bearer_token="secret"
    )
    module = "app.services.integrations.custom_crud"
    reread = AsyncMock(return_value=None if deleted_meanwhile else stored)
    with (
        patch(f"{module}.assert_may_carry_credentials", AsyncMock()),
        patch(f"{module}.fetch_favicon_from_url", AsyncMock(return_value=None)),
        patch(f"{module}.create_custom_integration", AsyncMock(return_value=created)),
        patch(f"{module}.integration_repository.get", reread),
        patch(f"{module}.MCPTokenStore", MagicMock(return_value=AsyncMock())),
        patch(f"{module}.update_user_integration_status", AsyncMock()),
        patch(f"{module}.capture"),
    ):
        integration, _ = await create_and_connect_custom_integration(USER_ID, request, mcp_client)

    assert integration is (created if deleted_meanwhile else stored)
    reread.assert_awaited_once_with(INTEGRATION_ID)
