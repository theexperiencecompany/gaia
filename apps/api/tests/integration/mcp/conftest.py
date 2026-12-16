"""Shared fixtures for MCP integration tests."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest


@pytest.fixture(autouse=True)
def _mock_ssrf_guard() -> Iterator[None]:
    """Neutralize the DNS-resolving SSRF guard for the whole MCP integration suite.

    _do_connect and probe_mcp_connection call assert_endpoint_url_allowed,
    which performs real DNS resolution. Integration tests use fake hostnames that
    do not resolve, so patch the guard to a no-op where it is used.
    """
    with (
        patch(
            "app.services.mcp.mcp_client.assert_endpoint_url_allowed",
            new_callable=AsyncMock,
        ),
        patch(
            "app.services.mcp.oauth_discovery.assert_endpoint_url_allowed",
            new_callable=AsyncMock,
        ),
    ):
        yield


@pytest.fixture(autouse=True)
def _no_other_connected_servers() -> Iterator[None]:
    """Collision naming reads the user's other connected servers, and a connect writes its read status; no Postgres here."""
    with (
        patch(
            "app.services.mcp.mcp_client.connected_tool_records",
            new=AsyncMock(return_value=[]),
        ),
        patch(
            "app.services.mcp.mcp_client.user_integration_repository.list_for_user",
            new=AsyncMock(return_value=[]),
        ),
        patch(
            "app.services.integrations.read_status.user_integration_repository.set_read_issue",
            new=AsyncMock(return_value=False),
        ),
    ):
        yield


@pytest.fixture(autouse=True)
def _core_tool_registry(core_tool_registry: None) -> None:
    """Every connect in this suite renames its tools around GAIA's real core tool names."""
