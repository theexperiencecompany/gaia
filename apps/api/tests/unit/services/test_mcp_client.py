"""Unit tests for the MCP client, client pool, token store, and OAuth flows.

Covers connect/disconnect, tool execution/listing, client pool
get/evict/cleanup/shutdown, token CRUD/encrypt/decrypt/refresh, OAuth
discovery/probe, LangChain adapter sanitization, and resilient adapter
retry/skip logic.
"""

import asyncio
import base64
from collections.abc import AsyncGenerator, Generator, Iterator
import contextlib
from contextlib import asynccontextmanager, contextmanager
import copy
from datetime import UTC, datetime, timedelta
import json
from typing import Any, ClassVar
from unittest.mock import AsyncMock, MagicMock, call, create_autospec, patch
from urllib.parse import parse_qs, urlparse

import httpx
from langchain_core.tools import BaseTool
from mcp.shared.auth import OAuthMetadata, ProtectedResourceMetadata
from mcp.types import (
    CallToolResult,
    ListPromptsResult,
    ListResourcesResult,
    ListResourceTemplatesResult,
    PaginatedRequestParams,
    ReadResourceResult,
    Resource,
    ResourceTemplate,
    TextContent,
    TextResourceContents,
    Tool,
)
from pydantic import AnyUrl, BaseModel, JsonValue, ValidationError
import pytest
import time_machine

from app.config.settings import settings
from app.constants.device_bridge import DEVICE_TRANSPORT
from app.constants.integrations import IntegrationStatus, ReadIssue, ToolsSetup
from app.constants.log_tags import LogTag
from app.constants.mcp import (
    MCP_OAUTH_GRANT_LOCK_ACQUIRE_TIMEOUT_SECONDS,
    MCP_OAUTH_GRANT_LOCK_LEASE_SECONDS,
    MCP_OAUTH_GRANT_LOCK_MAX_HOLD_SECONDS,
    MCP_OAUTH_GRANT_LOCK_PREFIX,
    MCP_OAUTH_GRANT_LOCK_RENEW_SECONDS,
    MCP_RENAMED_TOOL_NOTE,
    MCP_UNLISTED_CONNECT_MAX,
)
from app.db.repositories.errors import RepositoryError
from app.db.repositories.integrations import IntegrationsRepository
from app.db.repositories.mcp_credentials import (
    UNREADABLE_CREDENTIAL_MESSAGE,
    MCPCredentialsRepository,
)
from app.db.repositories.user_integrations import user_integration_repository
from app.db.tables.devices import Device
from app.db.tables.oauth import MCPCredential
from app.models.connector_credentials import (
    KeyCredential,
    dump_credential,
)
from app.models.integration_models import (
    Integration,
    IntegrationToolsRecord,
    StoredIntegrationTool,
    UserIntegrationDocument,
)
from app.models.mcp_config import (
    DCRClientRegistration,
    McpAuthChallenge,
    MCPConfig,
    McpGrant,
    MCPUseConfig,
    OAuthDiscovery,
    OidcTokenResponse,
)
from app.models.oauth_models import MCPAuthType, MCPCredentialStatus
from app.services.mcp import (
    credential_cipher,
    mcp_client,
    mcp_oauth,
    mcp_token_store,
    resilient_adapter,
    server_routing,
    tool_naming,
)
from app.services.mcp.connector_credential_store import ConnectorCredentialStore
from app.services.mcp.credential_cipher import (
    CredentialColumn,
    CredentialPurpose,
    CredentialUnreadableError,
)
from app.services.mcp.credential_vault import (
    CREDENTIAL_OPENED_AUDIT,
)
from app.services.mcp.custom_mcp_index import CustomMcpIndexRequest
from app.services.mcp.dcr_registration import DCRRegistrationStore
from app.services.mcp.langchain_adapter import SanitizingLangChainAdapter
from app.services.mcp.mcp_client import (
    MCPClient,
    _parse_device_server_url,
    _spawn_background,
    drop_local_sessions,
    get_mcp_client,
    mcp_tool_owner,
)
from app.services.mcp.mcp_client_pool import MCPClientPool, PooledClient
from app.services.mcp.mcp_errors import (
    DCRNotSupportedError,
    MCPAuthorizationRequiredError,
    MCPIntegrationNotFoundError,
    McpToolResultError,
    OAuthGrantLockUnavailableError,
    StepUpAuthRequiredError,
    _extract_response_signal,
    is_terminal_auth_failure,
)
from app.services.mcp.mcp_oauth import (
    _build_oauth_scope_string,
    _exchange_code_for_tokens,
    _obtain_auth_client_id,
    _register_client,
    _TokenExchangeRequest,
    build_oauth_auth_url,
    handle_oauth_callback,
)
from app.services.mcp.mcp_token_store import MCPTokenStore
from app.services.mcp.mcp_utils import gaia_tool_names
from app.services.mcp.oauth_client import OAuthClient, resolve_client_credentials
from app.services.mcp.oauth_discovery import discover_oauth_config, probe_mcp_connection
from app.services.mcp.oauth_session_auth import StoredOAuthTokenAuth
from app.services.mcp.resilient_adapter import ResilientLangChainAdapter
from app.services.mcp.server_routing import (
    _connectable_candidate_ids,
    _find_integration_id_by_server_url,
    _get_session_for_server,
    _match_active_client_by_server_url,
    _normalize_server_url,
    _resolved_matches_server_url,
    call_tool_on_server,
    list_prompts_on_server,
    list_resource_templates_on_server,
    list_resources_on_server,
    read_resource_on_server,
    read_ui_resource_details,
)
from app.services.mcp.token_management import (
    revoke_integration_tokens,
    revoke_tokens,
    try_refresh_token,
)
from app.services.mcp.tool_naming import stamp_tool_metadata
from app.services.providers.provider_credentials_service import ProviderConfig
from app.utils.mcp_oauth_utils import MCP_PROTOCOL_VERSION
from shared.py.wide_events import log
from tests._harness.waits import quiet
from tests.credential_helpers import sealed_credential
from tests.credential_tables import CredentialRows
from tests.helpers import at, captured_wide_event, last_await, present
from tests.mcp_tools import make_mcp_tool

# ---------------------------------------------------------------------------
# Helpers / Factories
# ---------------------------------------------------------------------------

USER_ID = "test_user_123"
INTEGRATION_ID = "test_integration"
SERVER_URL = "https://mcp.example.com/v1"


def _make_mcp_config(**overrides: Any) -> MCPConfig:
    defaults: dict[str, Any] = {"server_url": SERVER_URL, "requires_auth": False}
    defaults.update(overrides)
    return MCPConfig(**defaults)


def _make_oauth_metadata(**overrides: Any) -> OAuthMetadata:
    """Build a valid RFC 8414 OAuthMetadata with HTTPS endpoints + PKCE support."""
    defaults: dict[str, Any] = {
        "issuer": "https://auth.example.com",
        "authorization_endpoint": "https://auth.example.com/authorize",
        "token_endpoint": "https://auth.example.com/token",
        "code_challenge_methods_supported": ["S256"],
    }
    defaults.update(overrides)
    return OAuthMetadata.model_validate(defaults)


def _make_oauth_discovery(
    metadata_overrides: dict[str, Any] | None = None, **overrides: Any
) -> OAuthDiscovery:
    """Build an OAuthDiscovery (SDK-model based) for tests.

    metadata_overrides tweak the wrapped as_metadata (e.g. drop the
    authorization_endpoint); overrides tweak the OAuthDiscovery fields
    (resource, initial_scope, prm).
    """
    as_metadata = _make_oauth_metadata(**(metadata_overrides or {}))
    defaults: dict[str, Any] = {
        "as_metadata": as_metadata,
        "resource": SERVER_URL,
    }
    defaults.update(overrides)
    return OAuthDiscovery(**defaults)


def _make_credential(**overrides: Any) -> MCPCredential:
    """Build a lightweight MCPCredential mock with sensible defaults."""
    cred = MagicMock(spec=MCPCredential)
    cred.user_id = overrides.get("user_id", USER_ID)
    cred.integration_id = overrides.get("integration_id", INTEGRATION_ID)
    cred.auth_type = overrides.get("auth_type", MCPAuthType.OAUTH)
    cred.status = overrides.get("status", MCPCredentialStatus.CONNECTED)
    cred.access_token = overrides.get("access_token", "encrypted_token")
    cred.refresh_token = overrides.get("refresh_token")
    cred.token_expires_at = overrides.get("token_expires_at")
    cred.client_registration = overrides.get("client_registration")
    cred.credential = overrides.get("credential")
    cred.connected_at = overrides.get("connected_at")
    cred.error_message = overrides.get("error_message")
    return cred


class _ApiError(RuntimeError):
    """A connect failure carrying the HTTP response, as the SDK attaches it."""

    response: MagicMock


def _api_error(status_code: int) -> Exception:
    """Build a connect failure that carries an HTTP response, the way the SDK raises.

    Only the status matters — the body has no OAuth error code, so the
    terminal-vs-transient decision is made on the status alone.
    """
    err = _ApiError(f"server returned {status_code}")
    response = MagicMock()
    response.status_code = status_code
    response.json.return_value = {}
    err.response = response
    return err


def _custom_doc(name: str, description: str) -> dict[str, object]:
    """Build a custom_doc the way IntegrationResolver does: a dumped Integration."""
    return Integration.model_validate(
        {
            "integration_id": INTEGRATION_ID,
            "name": name,
            "description": description,
            "category": "custom",
            "managed_by": "mcp",
        }
    ).model_dump()


def _user_integration(integration_id: str, status: IntegrationStatus) -> UserIntegrationDocument:
    return UserIntegrationDocument(user_id=USER_ID, integration_id=integration_id, status=status)


def _mock_tool(name: str = "test_tool", description: str = "A test tool") -> MagicMock:
    tool = MagicMock(spec=BaseTool)
    tool.name = name
    tool.description = description
    tool.metadata = {}

    def _model_copy() -> MagicMock:
        # BaseTool.model_copy is shallow: the copy shares the original's metadata dict.
        copied = _mock_tool(tool.name, tool.description)
        copied.metadata = tool.metadata
        return copied

    tool.model_copy.side_effect = _model_copy
    return tool


@pytest.fixture(autouse=True)
def _no_persisted_mcp_state() -> Iterator[MagicMock]:
    """Keep connect/disconnect hermetic: no other connected MCPs in Postgres, no read status written, background post-connect not run."""

    def _drop(operation: str, coro: Any, **context: Any) -> MagicMock:
        coro.close()
        return MagicMock()

    with (
        patch(
            "app.services.mcp.mcp_client.connected_tool_records",
            new=AsyncMock(return_value=[]),
        ),
        patch(
            "app.services.mcp.mcp_client.user_integration_repository.list_for_user",
            new=AsyncMock(return_value=[]),
        ),
        patch("app.services.mcp.mcp_client.spawn_logged_task", side_effect=_drop) as spawn,
        patch("app.services.mcp.mcp_client.record_read", new=AsyncMock()),
    ):
        yield spawn


# ---------------------------------------------------------------------------
# Fake DB session context manager
# ---------------------------------------------------------------------------


def _fake_db_session(cred: MCPCredential | None = None):
    """Return an async context manager that yields a mock SQLAlchemy session."""
    mock_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalar_one_or_none.return_value = cred
    mock_result.fetchall.return_value = []
    mock_session.execute = AsyncMock(return_value=mock_result)
    mock_session.commit = AsyncMock()
    mock_session.add = MagicMock()
    mock_session.delete = AsyncMock()

    @asynccontextmanager
    async def _ctx():
        yield mock_session

    return _ctx, mock_session


# ===========================================================================
# MCPClient Tests
# ===========================================================================


class TestMCPClientInit:
    def test_init_sets_user_id(self):
        client = MCPClient(user_id=USER_ID)
        assert client.user_id == USER_ID

    def test_init_creates_token_store(self):
        client = MCPClient(user_id=USER_ID)
        assert isinstance(client.token_store, MCPTokenStore)
        assert client.token_store.user_id == USER_ID

    def test_init_empty_dicts(self):
        client = MCPClient(user_id=USER_ID)
        assert client._clients == {}
        assert client._tools == {}
        assert client._connecting == {}
        assert client._connect_results == {}


class TestMCPClientSanitizeConfig:
    def test_sanitize_removes_secrets(self):
        client = MCPClient(user_id=USER_ID)
        config: MCPUseConfig = {
            "mcpServers": {
                "srv1": {
                    "url": "https://example.com",
                    "transport": "streamable-http",
                    "auth": "super_secret_token",  # NOSONAR
                    "headers": {"Authorization": "Bearer secret"},
                }
            }
        }
        sanitized = client._sanitize_config(config)
        srv = sanitized["mcpServers"]["srv1"]
        assert srv["url"] == "https://example.com"
        assert srv["transport"] == "streamable-http"
        assert srv["has_auth"] is True
        assert srv["has_headers"] is True
        assert "auth" not in srv
        assert "headers" not in srv

    def test_sanitize_no_auth(self):
        client = MCPClient(user_id=USER_ID)
        config: MCPUseConfig = {"mcpServers": {"srv": {"url": "https://ex.com", "auth": None}}}
        sanitized = client._sanitize_config(config)
        assert sanitized["mcpServers"]["srv"]["has_auth"] is False


class TestMCPClientProbeConnection:
    async def test_probe_delegates_to_module_function(self):
        client = MCPClient(user_id=USER_ID)
        with patch(
            "app.services.mcp.mcp_client.probe_mcp_connection",
            new_callable=AsyncMock,
            return_value={"requires_auth": False, "auth_type": "none"},
        ) as mock_probe:
            result = await client.probe_connection(SERVER_URL)
            mock_probe.assert_awaited_once_with(SERVER_URL)
            assert result["requires_auth"] is False


class TestMCPClientUpdateIntegrationAuthStatus:
    async def test_updates_postgres(self):
        client = MCPClient(user_id=USER_ID)
        with patch("app.services.mcp.mcp_client.integration_repository") as mock_repo:
            mock_repo.set_mcp_auth = AsyncMock(return_value=True)
            await client.update_integration_auth_status(INTEGRATION_ID, True, "oauth")
            mock_repo.set_mcp_auth.assert_awaited_once_with(INTEGRATION_ID, True, "oauth")

    async def test_handles_exception_gracefully(self):
        client = MCPClient(user_id=USER_ID)
        with patch("app.services.mcp.mcp_client.integration_repository") as mock_repo:
            mock_repo.set_mcp_auth = AsyncMock(side_effect=Exception("DB failure"))
            # Should not raise
            await client.update_integration_auth_status(INTEGRATION_ID, False, "none")


class TestMCPClientBuildConfig:
    async def test_build_config_no_auth(self):
        client = MCPClient(user_id=USER_ID)
        mcp_config = _make_mcp_config()
        client.token_store.get_bearer_token = AsyncMock(return_value=None)
        config = await client._build_config(INTEGRATION_ID, mcp_config)
        srv = config["mcpServers"][INTEGRATION_ID]
        assert srv["url"] == SERVER_URL
        assert srv["auth"] is None
        assert srv["transport"] == "streamable-http"

    async def test_build_config_with_bearer_token(self):
        client = MCPClient(user_id=USER_ID)
        mcp_config = _make_mcp_config()
        client.token_store.get_bearer_token = AsyncMock(return_value="my_token")
        config = await client._build_config(INTEGRATION_ID, mcp_config)
        srv = config["mcpServers"][INTEGRATION_ID]
        assert srv["auth"] == "my_token"
        assert srv["headers"]["Authorization"] == "Bearer my_token"

    async def test_build_config_strips_bearer_prefix(self):
        client = MCPClient(user_id=USER_ID)
        mcp_config = _make_mcp_config()
        client.token_store.get_bearer_token = AsyncMock(return_value="Bearer actual_token")
        config = await client._build_config(INTEGRATION_ID, mcp_config)
        srv = config["mcpServers"][INTEGRATION_ID]
        assert srv["auth"] == "actual_token"
        assert srv["headers"]["Authorization"] == "Bearer actual_token"

    async def test_build_config_oauth_session_reads_the_stored_token_per_request(self):
        client = MCPClient(user_id=USER_ID)
        mcp_config = _make_mcp_config(requires_auth=True)
        client.token_store.get_bearer_token = AsyncMock(return_value=None)
        client.token_store.get_oauth_token = AsyncMock(return_value="oauth_tok")
        config = await client._build_config(INTEGRATION_ID, mcp_config)
        auth = config["mcpServers"][INTEGRATION_ID]["auth"]
        assert isinstance(auth, StoredOAuthTokenAuth)

        client.token_store.get_bearer_token.assert_awaited_once_with(
            INTEGRATION_ID, CredentialPurpose.RUN
        )

        client.token_store.get_oauth_token = AsyncMock(return_value="later_tok")
        request = httpx.Request("POST", "https://mcp.example.com/mcp")
        await anext(auth.async_auth_flow(request))
        assert request.headers["Authorization"] == "Bearer later_tok"
        client.token_store.get_oauth_token.assert_awaited_once_with(
            INTEGRATION_ID, CredentialPurpose.RUN
        )

    async def test_a_session_refreshes_the_token_the_server_rejected_and_resends(self):
        client = MCPClient(user_id=USER_ID)
        mcp_config = _make_mcp_config(requires_auth=True)
        client.token_store.get_bearer_token = AsyncMock(return_value=None)
        oauth_read = AsyncMock(return_value="oauth_tok")
        client.token_store.get_oauth_token = oauth_read
        client.token_store.has_refresh_token = AsyncMock(return_value=True)
        config = await client._build_config(INTEGRATION_ID, mcp_config)
        auth = config["mcpServers"][INTEGRATION_ID]["auth"]
        assert isinstance(auth, StoredOAuthTokenAuth)
        flow = auth.async_auth_flow(httpx.Request("POST", "https://mcp.example.com/mcp"))
        sent = await anext(flow)

        async def refresh(*_: object) -> bool:
            oauth_read.return_value = "fresh_tok"
            return True

        client.refresh_oauth_grant = AsyncMock(side_effect=refresh)
        resent = await flow.asend(httpx.Response(401, request=sent))

        assert resent.headers["Authorization"] == "Bearer fresh_tok"
        client.refresh_oauth_grant.assert_awaited_once_with(INTEGRATION_ID, mcp_config, "oauth_tok")
        client.token_store.has_refresh_token.assert_awaited_once_with(INTEGRATION_ID)

    async def test_build_config_raises_when_auth_required_no_token(self):
        client = MCPClient(user_id=USER_ID)
        mcp_config = _make_mcp_config(requires_auth=True)
        client.token_store.get_bearer_token = AsyncMock(return_value=None)
        client.token_store.get_oauth_token = AsyncMock(return_value=None)
        client.token_store.has_refresh_token = AsyncMock(return_value=False)
        client.token_store.get_credential = AsyncMock(return_value=None)
        with pytest.raises(ValueError, match="No valid token"):
            await client._build_config(INTEGRATION_ID, mcp_config)

    async def test_composio_gateway_header_uses_stored_platform_key(self):
        """Authenticate via x-api-key at the Composio gateway; the key resolves store-first."""
        client = MCPClient(user_id=USER_ID)
        composio_url = "https://backend.composio.dev/v3/mcp/abc/mcp"
        mcp_config = _make_mcp_config(server_url=composio_url)
        client.token_store.get_bearer_token = AsyncMock(return_value=None)
        stored = ProviderConfig(
            api_key="stored-composio-key",
        )
        resolver = AsyncMock(return_value=stored)
        with patch("app.services.mcp.mcp_client.resolve_composio_config", new=resolver):
            config = await client._build_config(INTEGRATION_ID, mcp_config)
        assert config["mcpServers"][INTEGRATION_ID]["headers"]["x-api-key"] == "stored-composio-key"
        resolver.assert_awaited_once_with("composio")

    async def test_non_composio_servers_never_resolve_the_platform_key(self):
        client = MCPClient(user_id=USER_ID)
        mcp_config = _make_mcp_config()
        client.token_store.get_bearer_token = AsyncMock(return_value=None)
        with patch(
            "app.services.mcp.mcp_client.resolve_composio_config",
            new=AsyncMock(side_effect=AssertionError("must not resolve off-gateway")),
        ):
            config = await client._build_config(INTEGRATION_ID, mcp_config)
        assert "x-api-key" not in config["mcpServers"][INTEGRATION_ID].get("headers", {})

    async def test_composio_key_never_sent_to_lookalike_hosts(self):
        """Only the exact Composio gateway host may receive GAIA's platform key."""
        for url in (
            "https://attacker.example/backend.composio.dev",
            "https://backend.composio.dev.attacker.example/v3/mcp/abc/mcp",
            "https://backend.composio.dev@attacker.example/v3/mcp/abc/mcp",
            "https://attacker.example/v3/mcp/abc/mcp?next=backend.composio.dev",
            "http://backend.composio.dev/v3/mcp/abc/mcp",
        ):
            client = MCPClient(user_id=USER_ID)
            mcp_config = _make_mcp_config(server_url=url)
            client.token_store.get_bearer_token = AsyncMock(return_value=None)
            with patch(
                "app.services.mcp.mcp_client.resolve_composio_config",
                new=AsyncMock(side_effect=AssertionError(f"must not resolve for {url}")),
            ):
                config = await client._build_config(INTEGRATION_ID, mcp_config)
            assert "x-api-key" not in config["mcpServers"][INTEGRATION_ID].get("headers", {})

    async def test_build_config_explicit_transport(self):
        client = MCPClient(user_id=USER_ID)
        mcp_config = _make_mcp_config(transport="sse")
        client.token_store.get_bearer_token = AsyncMock(return_value=None)
        config = await client._build_config(INTEGRATION_ID, mcp_config)
        assert config["mcpServers"][INTEGRATION_ID]["transport"] == "sse"

    async def test_build_config_refreshes_an_expired_token(self):
        client = MCPClient(user_id=USER_ID)
        mcp_config = _make_mcp_config(requires_auth=True)
        client.token_store.get_bearer_token = AsyncMock(return_value=None)
        client.token_store.get_oauth_token = AsyncMock(side_effect=[None, "refreshed_tok"])
        client.token_store.has_refresh_token = AsyncMock(return_value=True)
        client.refresh_oauth_grant = AsyncMock(return_value=True)
        config = await client._build_config(INTEGRATION_ID, mcp_config)
        client.refresh_oauth_grant.assert_awaited_once_with(INTEGRATION_ID, mcp_config, None)
        assert isinstance(config["mcpServers"][INTEGRATION_ID]["auth"], StoredOAuthTokenAuth)

    async def test_a_rejected_token_already_replaced_is_not_refreshed_again(self):
        """Two requests 401 on one token; the second must reuse the first's refresh, not spend the rotated refresh token."""
        client = MCPClient(user_id=USER_ID)
        client.token_store.get_oauth_token = AsyncMock(return_value="new_tok")
        client.refresh_oauth_grant = AsyncMock(return_value=True)

        token = await client.oauth_access_token(INTEGRATION_ID, _make_mcp_config(), "old_tok")

        assert token == "new_tok"
        client.refresh_oauth_grant.assert_not_awaited()

    async def test_a_rejected_token_still_stored_is_refreshed(self):
        client = MCPClient(user_id=USER_ID)
        mcp_config = _make_mcp_config()
        client.token_store.get_oauth_token = AsyncMock(side_effect=["old_tok", "new_tok"])
        client.token_store.has_refresh_token = AsyncMock(return_value=True)
        client.refresh_oauth_grant = AsyncMock(return_value=True)

        token = await client.oauth_access_token(INTEGRATION_ID, mcp_config, "old_tok")

        assert token == "new_tok"
        client.refresh_oauth_grant.assert_awaited_once_with(INTEGRATION_ID, mcp_config, "old_tok")
        assert client.token_store.get_oauth_token.await_args_list == [
            call(INTEGRATION_ID, CredentialPurpose.RUN),
            call(INTEGRATION_ID, CredentialPurpose.RUN),
        ]
        client.token_store.has_refresh_token.assert_awaited_once_with(INTEGRATION_ID)


class TestMCPClientConnect:
    @pytest.mark.usefixtures("core_tool_registry")
    async def test_returns_cached_tools(self):
        client = MCPClient(user_id=USER_ID)
        client._tools[INTEGRATION_ID] = [_stamped_tool("search")]
        result = await client.connect(INTEGRATION_ID)
        assert [t.name for t in result] == ["search"]

    @pytest.mark.usefixtures("core_tool_registry")
    async def test_deduplicates_concurrent_connects(self):
        client = MCPClient(user_id=USER_ID)
        tools: list[BaseTool] = [_stamped_tool("search")]

        async def slow_connect(iid: str) -> list:
            await quiet()
            client._tools[iid] = tools
            return tools

        client._do_connect = AsyncMock(side_effect=slow_connect)

        results = await asyncio.gather(
            client.connect(INTEGRATION_ID),
            client.connect(INTEGRATION_ID),
        )
        # Only one actual connect should happen
        assert client._do_connect.await_count == 1
        assert results[0] is tools
        assert [t.name for t in results[1]] == ["search"]

    async def test_raises_when_concurrent_connect_fails(self):
        client = MCPClient(user_id=USER_ID)

        async def failing_connect(iid: str) -> list:
            await quiet()
            raise ValueError("Connection failed")

        client._do_connect = AsyncMock(side_effect=failing_connect)

        with pytest.raises(ValueError, match="Connection failed|Concurrent connect"):
            await asyncio.gather(
                client.connect(INTEGRATION_ID),
                client.connect(INTEGRATION_ID),
            )


@pytest.mark.usefixtures("core_tool_registry")
class TestMCPClientDoConnect:
    @pytest.fixture(autouse=True)
    def _mock_ssrf_guard(self) -> Iterator[None]:
        """Neutralize the DNS-resolving SSRF guard so tests use fake hostnames."""
        with patch(
            "app.services.mcp.mcp_client.assert_endpoint_url_allowed",
            new_callable=AsyncMock,
        ):
            yield

    @patch("app.services.mcp.mcp_client.IntegrationResolver")
    @patch("app.services.mcp.mcp_client.BaseMCPClient")
    @patch("app.services.mcp.mcp_client.ResilientLangChainAdapter")
    @patch("app.services.mcp.mcp_client.wrap_tools_with_null_filter")
    @patch("app.services.mcp.mcp_client.store_mcp_tools", new_callable=AsyncMock)
    @patch(
        "app.services.mcp.mcp_client.update_user_integration_status",
        new_callable=AsyncMock,
    )
    async def test_successful_connect(
        self,
        mock_update_status,
        mock_store_tools,
        mock_wrap,
        mock_adapter_cls,
        mock_base_client_cls,
        mock_resolver,
    ):
        # Setup resolver
        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config()
        resolved.source = "platform"
        resolved.custom_doc = None
        mock_resolver.resolve = AsyncMock(return_value=resolved)

        # Setup BaseMCPClient
        mock_base_client = AsyncMock()
        mock_base_client_cls.return_value = mock_base_client

        # Setup adapter
        tools: list[BaseTool] = [_mock_tool("tool_a"), _mock_tool("tool_b")]
        mock_adapter = AsyncMock()
        mock_adapter.create_tools = AsyncMock(return_value=tools)
        mock_adapter_cls.return_value = mock_adapter

        # Wrap returns same tools
        mock_wrap.return_value = tools

        client = MCPClient(user_id=USER_ID)
        client.token_store.get_bearer_token = AsyncMock(return_value=None)
        client.token_store.store_unauthenticated = AsyncMock()

        result = await client._do_connect(INTEGRATION_ID)

        assert len(result) == 2
        assert INTEGRATION_ID in client._tools
        assert INTEGRATION_ID in client._clients
        mock_base_client.create_session.assert_awaited_once()
        mock_adapter.create_tools.assert_awaited_once()

    @patch("app.services.mcp.mcp_client.IntegrationResolver")
    async def test_raises_when_integration_not_found(self, mock_resolver):
        mock_resolver.resolve = AsyncMock(return_value=None)
        client = MCPClient(user_id=USER_ID)
        with pytest.raises(MCPIntegrationNotFoundError) as raised:
            await client._do_connect(INTEGRATION_ID)
        assert raised.value.integration_id == INTEGRATION_ID
        assert str(raised.value) == f"MCP integration {INTEGRATION_ID} not found"

    @patch("app.services.mcp.mcp_client.IntegrationResolver")
    async def test_raises_when_no_mcp_config(self, mock_resolver):
        resolved = MagicMock()
        resolved.mcp_config = None
        mock_resolver.resolve = AsyncMock(return_value=resolved)
        client = MCPClient(user_id=USER_ID)
        with pytest.raises(MCPIntegrationNotFoundError) as raised:
            await client._do_connect(INTEGRATION_ID)
        assert raised.value.integration_id == INTEGRATION_ID
        assert str(raised.value) == f"MCP integration {INTEGRATION_ID} not found"

    @patch("app.services.mcp.mcp_client.IntegrationResolver")
    @patch("app.services.mcp.mcp_client.BaseMCPClient")
    @patch("app.services.mcp.mcp_client.ResilientLangChainAdapter")
    @patch(
        "app.services.mcp.mcp_client.update_user_integration_status",
        new_callable=AsyncMock,
    )
    @patch("app.services.mcp.mcp_client.delete_cache", new_callable=AsyncMock)
    async def test_step_up_auth_on_403_insufficient_scope(
        self,
        mock_delete_cache,
        mock_update_status,
        mock_adapter_cls,
        mock_base_client_cls,
        mock_resolver,
    ):
        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config(requires_auth=True)
        resolved.source = "platform"
        mock_resolver.resolve = AsyncMock(return_value=resolved)

        mock_base_client = AsyncMock()
        mock_base_client_cls.return_value = mock_base_client
        mock_base_client.create_session = AsyncMock(
            side_effect=Exception('403 insufficient_scope scope="read write"')
        )

        client = MCPClient(user_id=USER_ID)
        client.token_store.get_bearer_token = AsyncMock(return_value=None)
        client.token_store.get_oauth_token = AsyncMock(return_value="tok")

        with pytest.raises(StepUpAuthRequiredError) as exc_info:
            await client._do_connect(INTEGRATION_ID)

        assert exc_info.value.integration_id == INTEGRATION_ID
        assert "read" in exc_info.value.required_scopes

    @patch("app.services.mcp.mcp_client.IntegrationResolver")
    @patch("app.services.mcp.mcp_client.BaseMCPClient")
    @patch("app.services.mcp.mcp_client.ResilientLangChainAdapter")
    @patch(
        "app.services.mcp.mcp_client.update_user_integration_status",
        new_callable=AsyncMock,
    )
    @patch("app.services.mcp.mcp_client.delete_cache", new_callable=AsyncMock)
    async def test_closes_leaked_session_on_tool_conversion_failure(
        self,
        mock_delete_cache,
        mock_update_status,
        mock_adapter_cls,
        mock_base_client_cls,
        mock_resolver,
    ):
        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config()
        resolved.source = "platform"
        mock_resolver.resolve = AsyncMock(return_value=resolved)

        mock_base_client = AsyncMock()
        mock_base_client_cls.return_value = mock_base_client
        mock_base_client.create_session = AsyncMock()
        mock_base_client.close_all_sessions = AsyncMock()

        mock_adapter = AsyncMock()
        mock_adapter.create_tools = AsyncMock(side_effect=Exception("Schema error"))
        mock_adapter_cls.return_value = mock_adapter

        client = MCPClient(user_id=USER_ID)
        client.token_store.get_bearer_token = AsyncMock(return_value=None)

        with pytest.raises(Exception, match="Schema error"):
            await client._do_connect(INTEGRATION_ID)

        mock_base_client.close_all_sessions.assert_awaited_once()

    @patch("app.services.mcp.mcp_client.IntegrationResolver")
    @patch("app.services.mcp.mcp_client.BaseMCPClient")
    @patch("app.services.mcp.mcp_client.ResilientLangChainAdapter")
    @patch("app.services.mcp.mcp_client.wrap_tools_with_null_filter")
    @patch("app.services.mcp.mcp_client.store_mcp_tools", new_callable=AsyncMock)
    @patch(
        "app.services.mcp.mcp_client.update_user_integration_status",
        new_callable=AsyncMock,
    )
    async def test_retries_connect_once_after_successful_token_refresh(
        self,
        mock_update_status,
        mock_store_tools,
        mock_wrap,
        mock_adapter_cls,
        mock_base_client_cls,
        mock_resolver,
    ):
        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config(requires_auth=True)
        resolved.source = "platform"
        resolved.custom_doc = None
        mock_resolver.resolve = AsyncMock(return_value=resolved)

        tools: list[BaseTool] = [_mock_tool("tool_a")]
        stamped = [_stamped_tool("tool_a")]
        mock_base_client = AsyncMock()
        mock_base_client_cls.return_value = mock_base_client
        # First attempt hits a stale token; the post-refresh retry succeeds.
        mock_base_client.create_session = AsyncMock(
            side_effect=[Exception("401 Unauthorized"), MagicMock()]
        )
        mock_adapter = AsyncMock()
        mock_adapter.create_tools = AsyncMock(return_value=tools)
        mock_adapter_cls.return_value = mock_adapter
        mock_wrap.return_value = stamped

        client = MCPClient(user_id=USER_ID)
        client.token_store.get_bearer_token = AsyncMock(return_value=None)
        client.token_store.get_oauth_token = AsyncMock(return_value="tok")
        client.token_store.store_unauthenticated = AsyncMock()
        client.refresh_oauth_grant = AsyncMock(return_value=True)

        result = await client._do_connect(INTEGRATION_ID)

        assert [t.name for t in result] == ["tool_a"]
        client.refresh_oauth_grant.assert_awaited_once_with(INTEGRATION_ID, resolved.mcp_config)
        assert mock_base_client.create_session.await_count == 2
        assert client._tools[INTEGRATION_ID] is stamped


class TestParseDeviceServerUrl:
    def test_parses_device_id_and_server_key(self):
        device_id, server_key = _parse_device_server_url("device://dev-123/filesystem")
        assert device_id == "dev-123"
        assert server_key == "filesystem"

    def test_rejects_non_device_scheme(self):
        with pytest.raises(ValueError, match="Not a device server URL"):
            _parse_device_server_url("https://example.com/dev-123/filesystem")

    def test_rejects_missing_server_key(self):
        with pytest.raises(ValueError, match="Malformed device server URL"):
            _parse_device_server_url("device://dev-123")

    def test_rejects_missing_device_id(self):
        with pytest.raises(ValueError, match="Malformed device server URL"):
            _parse_device_server_url("device://")


class TestMCPClientBuildDeviceClient:
    """The hard cross-user isolation gate: a device session must never build for a device the caller does not own."""

    def _device_config(self, device_id: str = "dev-123", server_key: str = "filesystem"):
        return _make_mcp_config(server_url=f"device://{device_id}/{server_key}", transport="device")

    async def test_raises_when_device_not_found(self):
        client = MCPClient(user_id=USER_ID)
        with patch(
            "app.services.device.device_service.get_active_device",
            new_callable=AsyncMock,
            return_value=None,
        ):
            with pytest.raises(ValueError, match="not an active device owned by"):
                await client._build_device_client(INTEGRATION_ID, self._device_config())

    async def test_raises_when_device_owned_by_different_user(self):
        """A valid, active device that simply belongs to someone else must still be rejected."""
        client = MCPClient(user_id=USER_ID)
        someone_elses_device = MagicMock(spec=Device)
        someone_elses_device.user_id = "a_completely_different_user"
        with patch(
            "app.services.device.device_service.get_active_device",
            new_callable=AsyncMock,
            return_value=someone_elses_device,
        ):
            with pytest.raises(ValueError, match="not an active device owned by"):
                await client._build_device_client(INTEGRATION_ID, self._device_config())

    async def test_succeeds_when_device_owned_by_caller(self):
        client = MCPClient(user_id=USER_ID)
        own_device = MagicMock(spec=Device)
        own_device.user_id = USER_ID

        mock_session = AsyncMock()
        with (
            patch(
                "app.services.device.device_service.get_active_device",
                new_callable=AsyncMock,
                return_value=own_device,
            ),
            patch("app.services.mcp.mcp_client.DeviceConnector") as mock_connector_cls,
            patch(
                "app.services.mcp.mcp_client.MCPSession", return_value=mock_session
            ) as mock_session_cls,
        ):
            result = await client._build_device_client(INTEGRATION_ID, self._device_config())

            mock_connector_cls.assert_called_once_with("dev-123", "filesystem")
            mock_session_cls.assert_called_once()
            mock_session.initialize.assert_awaited_once()
            assert result.sessions[INTEGRATION_ID] is mock_session
            assert INTEGRATION_ID in result.active_sessions


class TestMCPClientDisconnect:
    async def test_disconnect_cleans_up(self):
        client = MCPClient(user_id=USER_ID)
        mock_base = AsyncMock()
        client._clients[INTEGRATION_ID] = mock_base
        client._tools[INTEGRATION_ID] = [_mock_tool()]

        with (
            patch(
                "app.services.mcp.mcp_client.delete_cache",
                new_callable=AsyncMock,
            ),
            patch("app.services.mcp.mcp_client.integration_repository") as mock_repo,
            patch("app.services.mcp.mcp_client.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.mcp_client.update_user_integration_status",
                new_callable=AsyncMock,
            ),
        ):
            mock_resolver.resolve = AsyncMock(return_value=None)
            client.token_store.get_oauth_discovery = AsyncMock(return_value=None)
            client.token_store.delete_credentials = AsyncMock()

            await client.disconnect(INTEGRATION_ID)

        assert INTEGRATION_ID not in client._clients
        assert INTEGRATION_ID not in client._tools
        mock_base.close_all_sessions.assert_awaited_once()
        # The stored tool list is the server's, shared by every user: one user's disconnect never writes it.
        assert mock_repo.mock_calls == []

    async def test_disconnect_handles_close_error(self):
        client = MCPClient(user_id=USER_ID)
        mock_base = AsyncMock()
        mock_base.close_all_sessions = AsyncMock(side_effect=Exception("Close error"))
        client._clients[INTEGRATION_ID] = mock_base
        client._tools[INTEGRATION_ID] = [_mock_tool()]

        with (
            patch("app.services.mcp.mcp_client.delete_cache", new_callable=AsyncMock),
            patch("app.services.mcp.mcp_client.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.mcp_client.update_user_integration_status",
                new_callable=AsyncMock,
            ),
        ):
            mock_resolver.resolve = AsyncMock(return_value=None)
            client.token_store.get_oauth_discovery = AsyncMock(return_value=None)
            client.token_store.delete_credentials = AsyncMock()

            await client.disconnect(INTEGRATION_ID)

        # Should still remove from dicts despite error
        assert INTEGRATION_ID not in client._clients

    async def test_disconnect_not_connected(self):
        """Disconnect when no active session - should not raise."""
        client = MCPClient(user_id=USER_ID)
        with (
            patch("app.services.mcp.mcp_client.delete_cache", new_callable=AsyncMock),
            patch("app.services.mcp.mcp_client.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.mcp_client.update_user_integration_status",
                new_callable=AsyncMock,
            ),
        ):
            mock_resolver.resolve = AsyncMock(return_value=None)
            client.token_store.get_oauth_discovery = AsyncMock(return_value=None)
            client.token_store.delete_credentials = AsyncMock()

            await client.disconnect(INTEGRATION_ID)


class TestTearingDownADeadIntegration:
    @pytest.mark.parametrize(("given", "status"), [(None, "created"), ("expired", "expired")])
    async def test_the_record_reads_never_set_up_unless_the_sign_in_expired(
        self, given: IntegrationStatus | None, status: IntegrationStatus
    ) -> None:
        """A disconnect reads as never set up; a dead sign-in reads expired, so settings offers Reconnect."""
        client = MCPClient(user_id=USER_ID)
        with (
            patch.object(client.token_store, "delete_credentials", AsyncMock()) as deleted,
            patch.object(DCRRegistrationStore, "delete", AsyncMock()),
            patch("app.services.mcp.mcp_client.delete_cache", new_callable=AsyncMock),
            patch(
                "app.services.mcp.mcp_client.update_user_integration_status",
                new_callable=AsyncMock,
            ) as update_status,
        ):
            if given is None:
                await client._reset_to_disconnected(INTEGRATION_ID)
            else:
                await client._reset_to_disconnected(INTEGRATION_ID, status=given)

        update_status.assert_awaited_once_with(USER_ID, INTEGRATION_ID, status)
        deleted.assert_awaited_once_with(INTEGRATION_ID)

    async def test_the_registered_client_is_dropped_for_the_users_own_registration(self) -> None:
        client = MCPClient(user_id=USER_ID)
        with (
            patch.object(client.token_store, "delete_credentials", AsyncMock()),
            patch("app.services.mcp.mcp_client.DCRRegistrationStore") as registrations,
            patch("app.services.mcp.mcp_client.delete_cache", new_callable=AsyncMock),
            patch(
                "app.services.mcp.mcp_client.update_user_integration_status",
                new_callable=AsyncMock,
            ),
        ):
            registrations.return_value.delete = AsyncMock()
            await client._reset_to_disconnected(INTEGRATION_ID)

        registrations.assert_called_once_with(USER_ID)
        registrations.return_value.delete.assert_awaited_once_with(INTEGRATION_ID)

    async def test_a_status_reset_that_fails_is_named_in_the_warning_and_the_rest_still_runs(
        self,
    ) -> None:
        client = MCPClient(user_id=USER_ID)
        with (
            patch.object(client.token_store, "delete_credentials", AsyncMock()) as deleted,
            patch(
                "app.services.mcp.mcp_client.DCRRegistrationStore",
                return_value=MagicMock(delete=AsyncMock()),
            ),
            patch("app.services.mcp.mcp_client.delete_cache", new_callable=AsyncMock),
            patch(
                "app.services.mcp.mcp_client.update_user_integration_status",
                AsyncMock(side_effect=RuntimeError("db down")),
            ),
            patch("app.services.mcp.mcp_client.log") as log,
        ):
            await client._reset_to_disconnected(INTEGRATION_ID)

        deleted.assert_awaited_once_with(INTEGRATION_ID)
        assert log.warning.call_args.kwargs["what"] == "status reset"


@pytest.mark.usefixtures("core_tool_registry")
class TestMCPClientGetTools:
    async def test_returns_tools_for_connected(self):
        client = MCPClient(user_id=USER_ID)
        tools: list[BaseTool] = [_stamped_tool("search")]
        client._tools[INTEGRATION_ID] = tools
        result = await client.get_tools(INTEGRATION_ID)
        assert [t.name for t in result] == ["search"]
        assert result[0] is not tools[0]

    async def test_returns_empty_for_unknown(self):
        client = MCPClient(user_id=USER_ID)
        result = await client.get_tools("unknown")
        assert result == []


class TestMCPClientIsConnected:
    def test_is_connected_true(self):
        client = MCPClient(user_id=USER_ID)
        client._clients[INTEGRATION_ID] = MagicMock()
        assert client.is_connected(INTEGRATION_ID) is True

    def test_is_connected_false(self):
        client = MCPClient(user_id=USER_ID)
        assert client.is_connected("unknown") is False


class TestMCPClientIsConnectedDb:
    async def test_connected_in_db(self):
        client = MCPClient(user_id=USER_ID)
        with patch("app.services.mcp.mcp_client.user_integration_repository") as mock_repo:
            mock_repo.is_connected = AsyncMock(return_value=True)
            assert await client.is_connected_db(INTEGRATION_ID) is True
            mock_repo.is_connected.assert_awaited_once_with(USER_ID, INTEGRATION_ID)

    async def test_not_connected_in_db(self):
        client = MCPClient(user_id=USER_ID)
        with patch("app.services.mcp.mcp_client.user_integration_repository") as mock_repo:
            mock_repo.is_connected = AsyncMock(return_value=False)
            assert await client.is_connected_db(INTEGRATION_ID) is False


class TestMCPClientEnsureConnected:
    @pytest.mark.usefixtures("core_tool_registry")
    async def test_returns_cached(self):
        """The warm path short-circuits only after the DB confirms it live — the in-memory map is a transport cache, not the authorization record."""
        client = MCPClient(user_id=USER_ID)
        client._tools[INTEGRATION_ID] = [_stamped_tool("search")]
        with patch.object(client, "is_connected_db", new_callable=AsyncMock, return_value=True):
            result = await client.ensure_connected(INTEGRATION_ID)
        assert [t.name for t in result] == ["search"]

    async def test_reconnects_from_db(self):
        client = MCPClient(user_id=USER_ID)
        tools: list[BaseTool] = [_mock_tool()]

        with (
            patch.object(
                client, "is_connected_db", new_callable=AsyncMock, return_value=True
            ) as is_connected,
            patch.object(client, "connect", new_callable=AsyncMock, return_value=tools) as connect,
        ):
            result = await client.ensure_connected(INTEGRATION_ID)

        assert result is tools
        is_connected.assert_awaited_once_with(INTEGRATION_ID)
        connect.assert_awaited_once_with(INTEGRATION_ID)

    async def test_raises_when_not_connected(self):
        client = MCPClient(user_id=USER_ID)
        with patch.object(client, "is_connected_db", new_callable=AsyncMock, return_value=False):
            with pytest.raises(ValueError, match="not connected"):
                await client.ensure_connected(INTEGRATION_ID)

    async def test_drops_a_stale_warm_session_when_db_says_disconnected(self):
        # Revoked elsewhere but still in THIS replica's transport cache: the stale
        # session must be dropped, whether it lingers in _tools or _clients.
        for attr in ("_tools", "_clients"):
            client = MCPClient(user_id=USER_ID)
            getattr(client, attr)[INTEGRATION_ID] = [_mock_tool()]
            with (
                patch.object(client, "is_connected_db", new_callable=AsyncMock, return_value=False),
                patch.object(client, "drop_local", new_callable=AsyncMock) as drop_local,
            ):
                with pytest.raises(ValueError, match="not connected"):
                    await client.ensure_connected(INTEGRATION_ID)
            drop_local.assert_awaited_once_with(INTEGRATION_ID)

    async def test_no_disconnect_when_nothing_is_cached(self):
        # Nothing warm to drop → raise without a spurious disconnect.
        client = MCPClient(user_id=USER_ID)
        with (
            patch.object(client, "is_connected_db", new_callable=AsyncMock, return_value=False),
            patch.object(client, "disconnect", new_callable=AsyncMock) as disconnect,
        ):
            with pytest.raises(ValueError, match="not connected"):
                await client.ensure_connected(INTEGRATION_ID)
        disconnect.assert_not_awaited()


class TestMCPClientNormalizeServerUrl:
    def test_strips_trailing_slash(self):
        assert _normalize_server_url("https://ex.com/v1/") == "https://ex.com/v1"

    def test_lowercases_scheme_and_host(self):
        assert _normalize_server_url("HTTPS://EX.COM/Path") == "https://ex.com/Path"

    def test_empty_string(self):
        assert _normalize_server_url("") == ""

    def test_none_like_input(self):
        assert _normalize_server_url("  ") == ""


class TestMCPClientCallToolOnServer:
    async def test_calls_tool_successfully(self, monkeypatch: pytest.MonkeyPatch):
        client = MCPClient(user_id=USER_ID)
        mock_base = MagicMock()
        mock_session = AsyncMock()
        mock_session.call_tool = AsyncMock(
            return_value=CallToolResult(
                content=[TextContent(type="text", text="result")], isError=False
            )
        )
        mock_base.get_session = MagicMock(return_value=mock_session)
        client._clients[INTEGRATION_ID] = mock_base
        client._tools[INTEGRATION_ID] = [_mock_tool()]

        # Mock _find_integration_id_by_server_url
        monkeypatch.setattr(
            server_routing,
            "_find_integration_id_by_server_url",
            AsyncMock(return_value=INTEGRATION_ID),
        )
        monkeypatch.setattr(
            client, "ensure_connected", AsyncMock(return_value=[make_mcp_tool("test_tool")])
        )

        result = await call_tool_on_server(client, SERVER_URL, "test_tool", {"arg": "val"})
        assert result.isError is False
        assert isinstance(result.content[0], TextContent)
        assert result.content[0].text == "result"

    async def test_successful_call_stamps_latency_on_wide_event(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        log.reset()
        client = MCPClient(user_id=USER_ID)
        mock_base = MagicMock()
        mock_session = AsyncMock()
        mock_session.call_tool = AsyncMock(
            return_value=CallToolResult(
                content=[TextContent(type="text", text="result")], isError=False
            )
        )
        mock_base.get_session = MagicMock(return_value=mock_session)
        client._clients[INTEGRATION_ID] = mock_base
        client._tools[INTEGRATION_ID] = [_mock_tool()]

        monkeypatch.setattr(
            server_routing,
            "_find_integration_id_by_server_url",
            AsyncMock(return_value=INTEGRATION_ID),
        )
        monkeypatch.setattr(
            client, "ensure_connected", AsyncMock(return_value=[make_mcp_tool("test_tool")])
        )

        # Pin the clock so the reported latency is exact: this is what makes the
        # arithmetic (subtract start, *1000, round to 2dp) load-bearing — a range
        # assertion passes for every one of those mutants.
        with patch(
            "app.services.mcp.server_routing.time.perf_counter",
            side_effect=[1000.0, 1000.1271658],
        ):
            await call_tool_on_server(client, SERVER_URL, "test_tool", {"arg": "val"})
        mcp = log.get().get("mcp") or {}
        assert mcp.get("success") is True
        assert mcp.get("latency_ms") == pytest.approx(127.17, abs=1e-6)
        # The call must carry the tool name and arguments through: a dropped or
        # nulled kwarg would invoke the wrong tool (or fail) in production while
        # the mock returns successfully either way.
        mock_session.call_tool.assert_awaited_once_with(name="test_tool", arguments={"arg": "val"})

    async def test_failed_call_stamps_latency_before_reraising(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        """A raising tool call still stamps success=False and its latency on the wide event."""
        log.reset()
        client = MCPClient(user_id=USER_ID)
        mock_base = MagicMock()
        mock_session = AsyncMock()
        mock_session.call_tool = AsyncMock(side_effect=RuntimeError("tool blew up"))
        mock_base.get_session = MagicMock(return_value=mock_session)
        client._clients[INTEGRATION_ID] = mock_base
        client._tools[INTEGRATION_ID] = [_mock_tool()]

        monkeypatch.setattr(
            server_routing,
            "_find_integration_id_by_server_url",
            AsyncMock(return_value=INTEGRATION_ID),
        )
        monkeypatch.setattr(
            client, "ensure_connected", AsyncMock(return_value=[make_mcp_tool("test_tool")])
        )

        with (
            patch(
                "app.services.mcp.server_routing.time.perf_counter",
                side_effect=[1000.0, 1000.1271658],
            ),
            pytest.raises(RuntimeError, match="tool blew up"),
        ):
            await call_tool_on_server(client, SERVER_URL, "test_tool", {"arg": "val"})
        mcp = log.get().get("mcp") or {}
        assert mcp.get("success") is False
        assert mcp.get("latency_ms") == pytest.approx(127.17, abs=1e-6)

    async def test_raises_when_no_matching_integration(self, monkeypatch: pytest.MonkeyPatch):
        client = MCPClient(user_id=USER_ID)
        monkeypatch.setattr(
            server_routing, "_find_integration_id_by_server_url", AsyncMock(return_value=None)
        )
        with pytest.raises(ValueError, match="No connected MCP integration"):
            await call_tool_on_server(client, "https://unknown.com", "tool", {})


class TestMCPClientCloseAllSessions:
    async def test_closes_all(self):
        client = MCPClient(user_id=USER_ID)
        mock1 = AsyncMock()
        mock2 = AsyncMock()
        client._clients["a"] = mock1
        client._clients["b"] = mock2
        await client.close_all_client_sessions()
        mock1.close_all_sessions.assert_awaited_once()
        mock2.close_all_sessions.assert_awaited_once()

    async def test_handles_close_errors(self):
        client = MCPClient(user_id=USER_ID)
        mock1 = AsyncMock()
        mock1.close_all_sessions = AsyncMock(side_effect=Exception("err"))
        client._clients["a"] = mock1
        # Should not raise
        await client.close_all_client_sessions()


class TestGetMcpClient:
    async def test_delegates_to_pool(self):
        mock_pool = AsyncMock()
        mock_client = MagicMock(spec=MCPClient)
        mock_pool.get = AsyncMock(return_value=mock_client)
        with patch(
            "app.services.mcp.mcp_client.get_mcp_client_pool",
            new_callable=AsyncMock,
            return_value=mock_pool,
        ):
            result = await get_mcp_client(USER_ID)
            assert result is mock_client


class TestStepUpAuthRequired:
    def test_attributes(self):
        exc = StepUpAuthRequiredError("my_int", ["read", "write"])
        assert exc.integration_id == "my_int"
        assert exc.required_scopes == ["read", "write"]
        assert "my_int" in str(exc)


class TestDCRNotSupportedError:
    def test_can_be_raised(self):
        with pytest.raises(DCRNotSupportedError):
            raise DCRNotSupportedError("Server doesn't support DCR")


# ===========================================================================
# MCPClientPool Tests
# ===========================================================================


class TestMCPClientPoolGet:
    async def test_creates_new_client(self):
        pool = MCPClientPool(max_clients=10)
        with patch("app.services.mcp.mcp_client.MCPClient") as mock_cls:
            mock_instance = MagicMock()
            mock_cls.return_value = mock_instance
            result = await pool.get("user1")
            assert result is mock_instance
            assert pool.size == 1

    async def test_reuses_existing_client(self):
        pool = MCPClientPool(max_clients=10)
        mock_client = MagicMock()
        pool._clients["user1"] = PooledClient(client=mock_client)
        result = await pool.get("user1")
        assert result is mock_client
        assert pool.size == 1

    async def test_evicts_oldest_at_capacity(self):
        pool = MCPClientPool(max_clients=2)
        old_client = MagicMock()
        old_client.close_all_client_sessions = AsyncMock()
        pool._clients["old_user"] = PooledClient(client=old_client)
        pool._clients["user2"] = PooledClient(client=MagicMock())

        with patch("app.services.mcp.mcp_client.MCPClient") as mock_cls:
            mock_cls.return_value = MagicMock()
            await pool.get("user3")

        assert "old_user" not in pool._clients
        assert pool.size == 2
        old_client.close_all_client_sessions.assert_awaited_once()

    async def test_moves_to_end_on_reuse(self):
        pool = MCPClientPool(max_clients=10)
        pool._clients["a"] = PooledClient(client=MagicMock())
        pool._clients["b"] = PooledClient(client=MagicMock())
        await pool.get("a")
        # 'a' should now be at end
        assert list(pool._clients.keys())[-1] == "a"


class TestMCPClientPoolPeek:
    def test_returns_the_pooled_client(self):
        pool = MCPClientPool(max_clients=10)
        mock_client = MagicMock()
        pool._clients["u1"] = PooledClient(client=mock_client)
        assert pool.peek("u1") is mock_client

    def test_never_creates_a_client_for_an_unknown_user(self):
        pool = MCPClientPool(max_clients=10)
        assert pool.peek("nobody") is None
        assert pool.size == 0


class TestDropLocalSessions:
    async def test_drops_only_for_users_who_have_a_pooled_client(self):
        pool = MCPClientPool(max_clients=10)
        warm = MagicMock()
        warm.drop_local = AsyncMock()
        pool._clients["warm_user"] = PooledClient(client=warm)

        with patch(
            "app.services.mcp.mcp_client.get_mcp_client_pool", new=AsyncMock(return_value=pool)
        ):
            await drop_local_sessions(INTEGRATION_ID, ["warm_user", "cold_user"])

        warm.drop_local.assert_awaited_once_with(INTEGRATION_ID)
        assert pool.size == 1


class TestMCPClientPoolEvict:
    async def test_evicts_and_closes(self):
        pool = MCPClientPool()
        mock_client = MagicMock()
        mock_client.close_all_client_sessions = AsyncMock()
        pool._clients["u1"] = PooledClient(client=mock_client)
        await pool._evict("u1")
        assert "u1" not in pool._clients
        mock_client.close_all_client_sessions.assert_awaited_once()

    async def test_noop_for_unknown_user(self):
        pool = MCPClientPool()
        await pool._evict("nonexistent")


# TestMCPClientPoolCleanupStale and TestPooledClient.test_touch_updates_timestamp
# were deleted with the TTL-based cleanup. Sessions now persist for the worker's
# lifetime; eviction only fires at the max_clients cap (LRU).


class TestMCPClientPoolShutdown:
    async def test_shutdown_cleans_all(self):
        pool = MCPClientPool()
        mock1 = MagicMock()
        mock1.close_all_client_sessions = AsyncMock()
        mock2 = MagicMock()
        mock2.close_all_client_sessions = AsyncMock()
        pool._clients["u1"] = PooledClient(client=mock1)
        pool._clients["u2"] = PooledClient(client=mock2)
        await pool.shutdown()
        assert pool.size == 0
        mock1.close_all_client_sessions.assert_awaited_once()
        mock2.close_all_client_sessions.assert_awaited_once()


class TestMCPClientPoolSize:
    def test_size_property(self):
        pool = MCPClientPool()
        assert pool.size == 0
        pool._clients["a"] = PooledClient(client=MagicMock())
        assert pool.size == 1


# ===========================================================================
# MCPTokenStore Tests
# ===========================================================================


class TestMCPTokenStoreGetCredential:
    async def test_returns_credential(self):
        store = MCPTokenStore(user_id=USER_ID)
        cred = _make_credential()
        ctx_fn, mock_session = _fake_db_session(cred)
        with patch("app.services.mcp.mcp_token_store.get_db_session", ctx_fn):
            result = await store.get_credential(INTEGRATION_ID)
            assert result is cred

    async def test_returns_none_when_not_found(self):
        store = MCPTokenStore(user_id=USER_ID)
        ctx_fn, _ = _fake_db_session(None)
        with patch("app.services.mcp.mcp_token_store.get_db_session", ctx_fn):
            result = await store.get_credential(INTEGRATION_ID)
            assert result is None


def _sealed(column: CredentialColumn, plaintext: str) -> str:
    return sealed_credential(USER_ID, INTEGRATION_ID, column, plaintext)


@pytest.mark.usefixtures("credential_key")
class TestMCPTokenStoreGetBearerToken:
    async def test_returns_decrypted_bearer(self):
        store = MCPTokenStore(user_id=USER_ID)
        cred = _make_credential(
            auth_type=MCPAuthType.BEARER,
            access_token=_sealed(CredentialColumn.ACCESS_TOKEN, "my_bearer_token"),
        )
        store.get_credential = AsyncMock(return_value=cred)
        result = await store.get_bearer_token(INTEGRATION_ID, CredentialPurpose.RUN)
        assert result == "my_bearer_token"

    async def test_returns_none_for_non_bearer(self):
        store = MCPTokenStore(user_id=USER_ID)
        cred = _make_credential(auth_type=MCPAuthType.OAUTH)
        store.get_credential = AsyncMock(return_value=cred)
        result = await store.get_bearer_token(INTEGRATION_ID, CredentialPurpose.RUN)
        assert result is None

    async def test_returns_none_when_not_connected(self):
        store = MCPTokenStore(user_id=USER_ID)
        cred = _make_credential(auth_type=MCPAuthType.BEARER, status=MCPCredentialStatus.PENDING)
        store.get_credential = AsyncMock(return_value=cred)
        result = await store.get_bearer_token(INTEGRATION_ID, CredentialPurpose.RUN)
        assert result is None

    async def test_returns_none_when_no_credential(self):
        store = MCPTokenStore(user_id=USER_ID)
        store.get_credential = AsyncMock(return_value=None)
        result = await store.get_bearer_token(INTEGRATION_ID, CredentialPurpose.RUN)
        assert result is None


@pytest.mark.usefixtures("credential_key")
class TestMCPTokenStoreGetOAuthToken:
    async def test_returns_decrypted_token(self):
        store = MCPTokenStore(user_id=USER_ID)
        cred = _make_credential(
            auth_type=MCPAuthType.OAUTH,
            token_expires_at=None,
            access_token=_sealed(CredentialColumn.ACCESS_TOKEN, "decrypted_oauth"),
        )
        store.get_credential = AsyncMock(return_value=cred)
        result = await store.get_oauth_token(INTEGRATION_ID, CredentialPurpose.RUN)
        assert result == "decrypted_oauth"

    async def test_returns_none_when_expired(self):
        store = MCPTokenStore(user_id=USER_ID)
        past = datetime.now(UTC) - timedelta(hours=1)
        cred = _make_credential(token_expires_at=past)
        store.get_credential = AsyncMock(return_value=cred)
        result = await store.get_oauth_token(INTEGRATION_ID, CredentialPurpose.RUN)
        assert result is None

    async def test_returns_none_when_no_access_token(self):
        store = MCPTokenStore(user_id=USER_ID)
        cred = _make_credential(access_token=None)
        store.get_credential = AsyncMock(return_value=cred)
        result = await store.get_oauth_token(INTEGRATION_ID, CredentialPurpose.RUN)
        assert result is None

    async def test_returns_none_when_status_not_connected(self):
        store = MCPTokenStore(user_id=USER_ID)
        cred = _make_credential(status=MCPCredentialStatus.ERROR)
        store.get_credential = AsyncMock(return_value=cred)
        result = await store.get_oauth_token(INTEGRATION_ID, CredentialPurpose.RUN)
        assert result is None


@pytest.mark.usefixtures("credential_key")
class TestMCPTokenStoreStoreOAuthTokens:
    async def test_stores_new_oauth_tokens(self):
        store = MCPTokenStore(user_id=USER_ID)
        ctx_fn, mock_session = _fake_db_session(None)  # no existing credential
        with patch("app.services.mcp.mcp_token_store.get_db_session", ctx_fn):
            await store.store_oauth_tokens(
                integration_id=INTEGRATION_ID,
                access_token="access_123",
                refresh_token="refresh_456",
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        added = mock_session.add.call_args[0][0]
        assert added.user_id == USER_ID
        assert added.integration_id == INTEGRATION_ID
        assert added.auth_type == MCPAuthType.OAUTH
        assert added.status == MCPCredentialStatus.CONNECTED
        mock_session.commit.assert_awaited_once()
        store.get_credential = AsyncMock(return_value=added)
        assert await store.get_oauth_token(INTEGRATION_ID, CredentialPurpose.RUN) == "access_123"
        refresh = await store.get_refresh_token(INTEGRATION_ID, CredentialPurpose.REFRESH)
        assert refresh == "refresh_456"

    async def test_updates_existing_credential(self):
        store = MCPTokenStore(user_id=USER_ID)
        existing_cred = _make_credential()
        ctx_fn, mock_session = _fake_db_session(existing_cred)
        with patch("app.services.mcp.mcp_token_store.get_db_session", ctx_fn):
            await store.store_oauth_tokens(
                integration_id=INTEGRATION_ID,
                access_token="new_access",
            )
        mock_session.commit.assert_awaited_once()
        store.get_credential = AsyncMock(return_value=existing_cred)
        assert await store.get_oauth_token(INTEGRATION_ID, CredentialPurpose.RUN) == "new_access"


@pytest.mark.usefixtures("credential_key")
class TestMCPTokenStoreStoreBearerToken:
    async def test_stores_new_bearer(self):
        store = MCPTokenStore(user_id=USER_ID)
        ctx_fn, mock_session = _fake_db_session(None)
        with patch("app.services.mcp.mcp_token_store.get_db_session", ctx_fn):
            await store.store_bearer_token(INTEGRATION_ID, "my_token")
        added = mock_session.add.call_args[0][0]
        assert added.user_id == USER_ID
        assert added.integration_id == INTEGRATION_ID
        assert added.auth_type == MCPAuthType.BEARER
        assert added.status == MCPCredentialStatus.CONNECTED
        mock_session.commit.assert_awaited_once()
        store.get_credential = AsyncMock(return_value=added)
        assert await store.get_bearer_token(INTEGRATION_ID, CredentialPurpose.RUN) == "my_token"

    async def test_updates_existing_bearer(self):
        store = MCPTokenStore(user_id=USER_ID)
        existing = _make_credential(auth_type=MCPAuthType.BEARER)
        ctx_fn, mock_session = _fake_db_session(existing)
        with patch("app.services.mcp.mcp_token_store.get_db_session", ctx_fn):
            await store.store_bearer_token(INTEGRATION_ID, "new_token")
        assert existing.status == MCPCredentialStatus.CONNECTED
        store.get_credential = AsyncMock(return_value=existing)
        assert await store.get_bearer_token(INTEGRATION_ID, CredentialPurpose.RUN) == "new_token"


@pytest.mark.usefixtures("fake_redis")
class TestMCPTokenStoreOAuthState:
    async def test_create_and_verify_state(self):
        store = MCPTokenStore(user_id=USER_ID)
        stored_data: dict[str, Any] = {}

        async def fake_set_cache(
            key: str, data: Any, ttl: int = 0, model: type[object] | None = None
        ) -> bool:
            stored_data[key] = data
            return True

        async def fake_get_and_delete(key: str) -> Any:
            return stored_data.pop(key, None)

        with (
            patch("app.services.mcp.mcp_token_store.set_cache", side_effect=fake_set_cache),
            patch(
                "app.services.mcp.mcp_token_store.get_and_delete_cache",
                side_effect=fake_get_and_delete,
            ),
        ):
            state = await store.create_oauth_state(INTEGRATION_ID, "verifier_123")
            assert isinstance(state, str)
            assert len(state) > 0

            is_valid, code_verifier = await store.verify_oauth_state(INTEGRATION_ID, state)
            assert is_valid is True
            assert code_verifier == "verifier_123"

    async def test_verify_wrong_state(self):
        store = MCPTokenStore(user_id=USER_ID)
        with patch(
            "app.services.mcp.mcp_token_store.get_and_delete_cache",
            new_callable=AsyncMock,
            return_value={"state": "correct_state", "code_verifier": "v"},
        ):
            is_valid, _ = await store.verify_oauth_state(INTEGRATION_ID, "wrong_state")
            assert is_valid is False

    async def test_verify_expired_state(self):
        store = MCPTokenStore(user_id=USER_ID)
        with patch(
            "app.services.mcp.mcp_token_store.get_and_delete_cache",
            new_callable=AsyncMock,
            return_value=None,
        ):
            is_valid, _ = await store.verify_oauth_state(INTEGRATION_ID, "any")
            assert is_valid is False

    async def test_verify_state_stored_as_json_text(self):
        store = MCPTokenStore(user_id=USER_ID)
        with patch(
            "app.services.mcp.mcp_token_store.get_and_delete_cache",
            new_callable=AsyncMock,
            return_value='{"state": "state_1", "code_verifier": "verifier_1"}',
        ):
            is_valid, code_verifier = await store.verify_oauth_state(INTEGRATION_ID, "state_1")

        assert is_valid is True
        assert code_verifier == "verifier_1"

    async def test_verify_legacy_string_state(self):
        store = MCPTokenStore(user_id=USER_ID)
        with patch(
            "app.services.mcp.mcp_token_store.get_and_delete_cache",
            new_callable=AsyncMock,
            return_value="my_state_string",
        ):
            is_valid, code_verifier = await store.verify_oauth_state(
                INTEGRATION_ID, "my_state_string"
            )
            assert is_valid is True
            assert code_verifier is None


@pytest.mark.usefixtures("fake_redis")
@pytest.mark.parametrize("stored", [True, False])
async def test_deleting_credentials_is_logged_only_when_there_were_any(stored: bool) -> None:
    async with CredentialRows(*([_row()] if stored else [])).serving() as db:
        with patch("app.services.mcp.mcp_token_store.log") as log:
            await MCPTokenStore(user_id=USER_ID).delete_credentials(INTEGRATION_ID)
    assert db.rows == []
    assert log.info.call_count == (1 if stored else 0)


class TestMCPTokenStoreIsConnected:
    async def test_true_when_connected(self):
        store = MCPTokenStore(user_id=USER_ID)
        cred = _make_credential(status=MCPCredentialStatus.CONNECTED)
        store.get_credential = AsyncMock(return_value=cred)
        assert await store.is_connected(INTEGRATION_ID) is True

    async def test_false_when_pending(self):
        store = MCPTokenStore(user_id=USER_ID)
        cred = _make_credential(status=MCPCredentialStatus.PENDING)
        store.get_credential = AsyncMock(return_value=cred)
        assert await store.is_connected(INTEGRATION_ID) is False

    @pytest.mark.regression
    async def test_false_when_access_token_expired_without_refresh_token(self):
        store = MCPTokenStore(user_id=USER_ID)
        cred = _make_credential(
            status=MCPCredentialStatus.CONNECTED,
            token_expires_at=datetime.now(UTC) - timedelta(minutes=1),
        )
        store.get_credential = AsyncMock(return_value=cred)

        assert await store.is_connected(INTEGRATION_ID) is False

    async def test_refresh_token_keeps_expired_access_credential_recoverable(self):
        store = MCPTokenStore(user_id=USER_ID)
        cred = _make_credential(
            status=MCPCredentialStatus.CONNECTED,
            refresh_token="encrypted_refresh_token",
            token_expires_at=datetime.now(UTC) - timedelta(minutes=1),
        )
        store.get_credential = AsyncMock(return_value=cred)

        assert await store.is_connected(INTEGRATION_ID) is True

    async def test_bearer_credential_requires_its_access_token(self):
        store = MCPTokenStore(user_id=USER_ID)
        cred = _make_credential(
            status=MCPCredentialStatus.CONNECTED,
            auth_type=MCPAuthType.BEARER,
            access_token=None,
            refresh_token="not-used-for-bearer",
        )
        store.get_credential = AsyncMock(return_value=cred)

        assert await store.is_connected(INTEGRATION_ID) is False

    async def test_unauthenticated_credential_is_usable_without_tokens(self):
        store = MCPTokenStore(user_id=USER_ID)
        cred = _make_credential(
            status=MCPCredentialStatus.CONNECTED,
            auth_type=MCPAuthType.NONE,
            access_token=None,
            refresh_token=None,
        )
        store.get_credential = AsyncMock(return_value=cred)

        assert await store.is_connected(INTEGRATION_ID) is True

    async def test_bearer_credential_with_token_is_usable(self):
        store = MCPTokenStore(user_id=USER_ID)
        cred = _make_credential(
            status=MCPCredentialStatus.CONNECTED,
            auth_type=MCPAuthType.BEARER,
            access_token="encrypted_bearer",
        )
        store.get_credential = AsyncMock(return_value=cred)

        assert await store.is_connected(INTEGRATION_ID) is True

    async def test_naive_expiry_in_the_past_reads_as_disconnected(self):
        store = MCPTokenStore(user_id=USER_ID)
        cred = _make_credential(
            status=MCPCredentialStatus.CONNECTED,
            token_expires_at=datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=1),
        )
        store.get_credential = AsyncMock(return_value=cred)

        assert await store.is_connected(INTEGRATION_ID) is False

    async def test_naive_expiry_in_the_future_reads_as_connected(self):
        store = MCPTokenStore(user_id=USER_ID)
        cred = _make_credential(
            status=MCPCredentialStatus.CONNECTED,
            token_expires_at=datetime.now(UTC).replace(tzinfo=None) + timedelta(minutes=5),
        )
        store.get_credential = AsyncMock(return_value=cred)

        assert await store.is_connected(INTEGRATION_ID) is True

    async def test_token_expiring_exactly_now_reads_as_disconnected(self):
        store = MCPTokenStore(user_id=USER_ID)
        now = datetime.now(UTC)
        cred = _make_credential(
            status=MCPCredentialStatus.CONNECTED,
            token_expires_at=now,
        )
        store.get_credential = AsyncMock(return_value=cred)
        with time_machine.travel(now, tick=False):
            assert await store.is_connected(INTEGRATION_ID) is False


class TestMCPTokenStoreBatchLookup:
    async def test_get_credentials_map_filters_by_user_and_ids(self):
        rows = [_row(integration_id=name) for name in ("a", "b", "unrequested")]
        async with CredentialRows(*rows, _row("other-user", integration_id="a")).serving():
            result = await MCPTokenStore(user_id=USER_ID).get_credentials_map(["a", "b", "missing"])

        assert {name: row.user_id for name, row in result.items()} == {"a": USER_ID, "b": USER_ID}

    async def test_get_credentials_map_empty_list_skips_the_query(self):
        store = MCPTokenStore(user_id=USER_ID)
        with patch(
            "app.services.mcp.mcp_token_store.get_db_session",
            side_effect=AssertionError("empty id list must not touch the database"),
        ):
            assert await store.get_credentials_map([]) == {}

    async def test_are_connected_evaluates_each_id_in_one_round_trip(self):
        usable = _row(integration_id="usable", auth_type=MCPAuthType.NONE)
        stale = _row(
            integration_id="stale",
            access_token="tok",
            token_expires_at=datetime.now(UTC) - timedelta(minutes=1),
        )
        async with CredentialRows(usable, stale).serving():
            result = await MCPTokenStore(user_id=USER_ID).are_connected(
                ["usable", "stale", "unknown"]
            )

        assert result == {"usable": True, "stale": False, "unknown": False}

    async def test_are_connected_empty_list_returns_empty_map(self):
        store = MCPTokenStore(user_id=USER_ID)
        with patch(
            "app.services.mcp.mcp_token_store.get_db_session",
            side_effect=AssertionError("empty id list must not touch the database"),
        ):
            assert await store.are_connected([]) == {}


@pytest.mark.usefixtures("fake_redis")
class TestOAuthGrantLock:
    """One refresh or delete of a grant at a time, across replicas; a waiter reuses the winner's token."""

    async def test_a_waiter_reuses_the_token_another_holder_refreshed(self):
        client = MCPClient(user_id=USER_ID)
        client.token_store.get_oauth_token = AsyncMock(return_value="fresh_tok")
        with (
            patch(
                "app.services.mcp.mcp_client.discover_oauth_config",
                AsyncMock(return_value=_make_oauth_discovery()),
            ),
            patch("app.services.mcp.mcp_client.try_refresh_token", AsyncMock()) as refresh,
        ):
            refreshed = await client.refresh_oauth_grant(
                INTEGRATION_ID, _make_mcp_config(), "old_tok"
            )

        assert refreshed is True
        refresh.assert_not_awaited()

    async def test_the_holder_refreshes_when_the_failed_token_is_still_stored(self):
        client = MCPClient(user_id=USER_ID)
        mcp_config = _make_mcp_config()
        discovery = _make_oauth_discovery()
        client.token_store.get_oauth_token = AsyncMock(return_value="old_tok")
        with (
            patch(
                "app.services.mcp.mcp_client.discover_oauth_config",
                AsyncMock(return_value=discovery),
            ) as discover,
            patch(
                "app.services.mcp.mcp_client.try_refresh_token", AsyncMock(return_value=True)
            ) as refresh,
        ):
            refreshed = await client.refresh_oauth_grant(INTEGRATION_ID, mcp_config)

        assert refreshed is True
        discover.assert_awaited_once_with(client.token_store, INTEGRATION_ID, mcp_config)
        refresh.assert_awaited_once_with(client.token_store, INTEGRATION_ID, mcp_config, discovery)
        assert client.token_store.get_oauth_token.await_args_list == [
            call(INTEGRATION_ID, CredentialPurpose.REFRESH),
            call(INTEGRATION_ID, CredentialPurpose.REFRESH),
        ]

    async def test_no_refresh_without_the_lease(self, monkeypatch: pytest.MonkeyPatch):
        client = MCPClient(user_id=USER_ID)
        monkeypatch.setattr(client.token_store, "get_oauth_token", AsyncMock(return_value=None))

        @contextlib.asynccontextmanager
        async def not_held() -> AsyncGenerator[bool]:
            yield False

        lock = MagicMock()
        lock.hold = not_held
        grant_lock = MagicMock(return_value=lock)
        monkeypatch.setattr(client.token_store, "grant_lock", grant_lock)
        with (
            patch(
                "app.services.mcp.mcp_client.discover_oauth_config",
                AsyncMock(return_value=_make_oauth_discovery()),
            ),
            patch("app.services.mcp.mcp_client.try_refresh_token", AsyncMock()) as refresh,
            pytest.raises(OAuthGrantLockUnavailableError) as raised,
        ):
            await client.refresh_oauth_grant(INTEGRATION_ID, _make_mcp_config())

        assert str(raised.value) == f"OAuth grant lock for {INTEGRATION_ID} could not be taken"

        refresh.assert_not_awaited()
        grant_lock.assert_called_once_with(INTEGRATION_ID)

    async def test_a_lease_not_taken_during_401_recovery_never_tears_the_grant_down(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        client = MCPClient(user_id=USER_ID)
        reset = AsyncMock()
        monkeypatch.setattr(client, "_reset_to_disconnected", reset)
        monkeypatch.setattr(
            client,
            "refresh_oauth_grant",
            AsyncMock(side_effect=OAuthGrantLockUnavailableError(INTEGRATION_ID)),
        )

        with (
            patch("app.services.mcp.mcp_client.log"),
            pytest.raises(OAuthGrantLockUnavailableError),
        ):
            await client._handle_connect_failure(
                _api_error(401), INTEGRATION_ID, _make_mcp_config(requires_auth=True)
            )

        reset.assert_not_awaited()

    async def test_a_delete_runs_inside_the_grant_lock_a_refresh_holds(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        store = MCPTokenStore(user_id=USER_ID)
        inside: list[bool] = []
        holding = {"now": False}

        @contextlib.asynccontextmanager
        async def hold() -> AsyncGenerator[bool]:
            holding["now"] = True
            yield True
            holding["now"] = False

        lock = MagicMock()
        lock.hold = hold
        grant_lock = MagicMock(return_value=lock)
        monkeypatch.setattr(store, "grant_lock", grant_lock)
        delete = AsyncMock(side_effect=lambda *_: inside.append(holding["now"]))
        with patch.object(MCPCredentialsRepository, "delete_for_integration", delete):
            await store.delete_credentials(INTEGRATION_ID)

        assert inside == [True]
        grant_lock.assert_called_once_with(INTEGRATION_ID)

    def test_the_grant_lock_is_keyed_per_user_and_integration_with_the_grant_timings(self):
        lock = MCPTokenStore("u1").grant_lock("i1")
        assert lock._key == f"{MCP_OAUTH_GRANT_LOCK_PREFIX}u1:i1"
        assert lock._lease_seconds == MCP_OAUTH_GRANT_LOCK_LEASE_SECONDS
        assert lock._acquire_timeout_seconds == MCP_OAUTH_GRANT_LOCK_ACQUIRE_TIMEOUT_SECONDS
        assert lock._renew_seconds == MCP_OAUTH_GRANT_LOCK_RENEW_SECONDS
        assert lock._max_hold_seconds == MCP_OAUTH_GRANT_LOCK_MAX_HOLD_SECONDS


@pytest.fixture
def dcr_get() -> Iterator[AsyncMock]:
    with patch.object(DCRRegistrationStore, "get", AsyncMock(return_value=None)) as get:
        yield get


@pytest.fixture
def dcr_store() -> Iterator[AsyncMock]:
    with patch.object(DCRRegistrationStore, "store", AsyncMock()) as store:
        yield store


_REGISTRATION = '{"client_id": "dcr_123", "client_secret": "sec-0123456789"}'
AUTHORIZE = CredentialPurpose.AUTHORIZE
# Each way a stored value fails to open: the value itself is damaged, a key it names is not
# configured, or the key opens it and refuses it (another cell's value, a rollback).
MALFORMED_SEALED = "v2.1." + base64.urlsafe_b64encode(b"short").decode()
UNKNOWN_KEY_SEALED = sealed_credential(
    USER_ID, INTEGRATION_ID, CredentialColumn.ACCESS_TOKEN, "x"
).replace("v2.1.", "v2.9.", 1)
REJECTED_SEALED = sealed_credential(
    "someone-else", INTEGRATION_ID, CredentialColumn.ACCESS_TOKEN, "x"
)
UNMARKED_KINDS = [
    pytest.param(UNKNOWN_KEY_SEALED, id="unknown_key"),
    pytest.param(REJECTED_SEALED, id="rejected"),
]


@pytest.fixture
def next_release(monkeypatch: pytest.MonkeyPatch) -> None:
    """Seal every column, as the release after this one does once no older replica reads them."""
    monkeypatch.setattr(credential_cipher, "READ_BY_PREVIOUS_RELEASE", frozenset())


@pytest.mark.usefixtures("credential_key")
class TestDCRRegistrationStore:
    async def test_a_stored_client_secret_is_sealed_to_its_cell(self, next_release: None):
        store = DCRRegistrationStore(USER_ID)
        async with CredentialRows().serving() as db:
            await store.store(
                INTEGRATION_ID, {"client_id": "c1", "client_secret": "sec-0123456789"}
            )
            read = await store.get(INTEGRATION_ID, AUTHORIZE)
        [added] = db.rows
        assert present(added.client_registration).startswith("v2.1.")
        assert "sec-0123456789" not in present(added.client_registration)
        assert added.status == MCPCredentialStatus.PENDING
        assert read == DCRClientRegistration(client_id="c1", client_secret="sec-0123456789")

    async def test_storing_a_client_keeps_the_rest_of_an_existing_row(self):
        store = DCRRegistrationStore(USER_ID)
        existing = _row(access_token=_sealed(CredentialColumn.ACCESS_TOKEN, "at"))
        before = existing.access_token
        async with CredentialRows(existing).serving():
            await store.store(INTEGRATION_ID, {"client_id": "c2"})
            read = await store.get(INTEGRATION_ID, AUTHORIZE)
        assert read == DCRClientRegistration(client_id="c2")
        assert (existing.status, existing.access_token) == (MCPCredentialStatus.CONNECTED, before)

    async def test_a_registration_stored_before_sealing_still_reads(self):
        async with CredentialRows(_row(client_registration=_REGISTRATION)).serving():
            result = await DCRRegistrationStore(USER_ID).get(INTEGRATION_ID, AUTHORIZE)
        assert result == DCRClientRegistration(client_id="dcr_123", client_secret="sec-0123456789")

    async def test_a_malformed_registration_is_audited_dropped_and_its_row_put_out_of_use(self):
        mine, neighbour = _row(client_registration=MALFORMED_SEALED), _neighbour()
        async with CredentialRows(neighbour, mine).serving():
            with patch("app.services.mcp.credential_vault.log") as log:
                assert await DCRRegistrationStore(USER_ID).get(INTEGRATION_ID, AUTHORIZE) is None

        assert log.audit.call_args.kwargs["purpose"] is AUTHORIZE
        assert (mine.client_registration, mine.status) == (None, MCPCredentialStatus.ERROR)
        assert neighbour.status == MCPCredentialStatus.CONNECTED

    @pytest.mark.parametrize("stored", UNMARKED_KINDS)
    async def test_a_registration_unreadable_for_another_reason_raises_and_leaves_the_row(
        self, stored: str
    ):
        mine = _row(client_registration=stored)
        with pytest.raises(CredentialUnreadableError):
            async with CredentialRows(mine).serving():
                await DCRRegistrationStore(USER_ID).get(INTEGRATION_ID, CredentialPurpose.REFRESH)

        assert (mine.client_registration, mine.status) == (stored, MCPCredentialStatus.CONNECTED)

    async def test_a_stored_value_that_is_not_a_registration_is_dropped_with_an_error_logged(self):
        mine = _row(client_registration=_sealed(CredentialColumn.CLIENT_REGISTRATION, "[]"))
        async with CredentialRows(mine).serving():
            with patch("app.services.mcp.dcr_registration.log") as log:
                assert await DCRRegistrationStore(USER_ID).get(INTEGRATION_ID, AUTHORIZE) is None

        log.error.assert_called_once()
        assert (mine.client_registration, mine.status) == (None, MCPCredentialStatus.ERROR)

    async def test_a_registration_replaced_since_the_unreadable_read_is_kept(self):
        mine = _row(client_registration=MALFORMED_SEALED)
        db = CredentialRows(mine).stored_before_marking("client_registration", _REGISTRATION)
        async with db.serving():
            assert await DCRRegistrationStore(USER_ID).get(INTEGRATION_ID, AUTHORIZE) is None

        assert mine.client_registration == _REGISTRATION
        assert mine.status == MCPCredentialStatus.CONNECTED

    async def test_the_next_token_save_seals_a_registration_stored_before_sealing(
        self, next_release: None
    ):
        existing = _row(client_registration=_REGISTRATION)
        async with CredentialRows(existing).serving():
            await MCPTokenStore(user_id=USER_ID).store_oauth_tokens(INTEGRATION_ID, "at", "rt")
            read = await DCRRegistrationStore(USER_ID).get(INTEGRATION_ID, AUTHORIZE)
        assert present(existing.client_registration).startswith("v2.1.")
        assert read == DCRClientRegistration.model_validate_json(_REGISTRATION)

    @pytest.mark.parametrize(
        "rows",
        [
            pytest.param([], id="no row"),
            pytest.param([{}], id="no client"),
            pytest.param([{"client_registration": "not_json"}], id="not json"),
        ],
    )
    async def test_a_user_with_no_readable_client_has_none(self, rows: list[dict[str, Any]]):
        async with CredentialRows(*(_row(**fields) for fields in rows)).serving():
            assert await DCRRegistrationStore(USER_ID).get(INTEGRATION_ID, AUTHORIZE) is None

    @pytest.mark.parametrize("stored", ['{"client_id": "old"}', None])
    async def test_delete_clears_only_this_users_client_and_logs_only_when_there_was_one(
        self, stored: str | None
    ):
        mine, neighbour = _row(client_registration=stored), _neighbour()
        neighbour.client_registration = _REGISTRATION
        async with CredentialRows(neighbour, mine).serving():
            with patch("app.services.mcp.dcr_registration.log") as log:
                await DCRRegistrationStore(USER_ID).delete(INTEGRATION_ID)
        assert mine.client_registration is None
        assert neighbour.client_registration == _REGISTRATION
        assert log.info.call_count == (1 if stored else 0)


@pytest.mark.usefixtures("credential_key")
class TestForgetRejectedGrant:
    """A refresh's rejection clears only what that refresh sent; a reconnect meanwhile keeps its own."""

    @staticmethod
    def _stored(store: MCPTokenStore, refresh_token: str, client_id: str) -> MCPCredential:
        return _make_credential(
            refresh_token=_sealed(CredentialColumn.REFRESH_TOKEN, refresh_token),
            client_registration=json.dumps({"client_id": client_id}),
        )

    async def test_the_rejected_token_and_client_are_cleared(self):
        store = MCPTokenStore(user_id=USER_ID)
        existing = self._stored(store, "old_refresh", "old_client")
        ctx_fn, mock_session = _fake_db_session(existing)
        with patch("app.services.mcp.mcp_token_store.get_db_session", ctx_fn):
            forgotten = await store.forget_rejected_grant(
                INTEGRATION_ID, "old_refresh", client_id="old_client"
            )
        assert forgotten is mcp_token_store.GrantFate.FORGOTTEN
        assert (existing.access_token, existing.refresh_token, existing.token_expires_at) == (
            None,
            None,
            None,
        )
        assert existing.client_registration is None
        mock_session.commit.assert_awaited_once()

    @pytest.mark.regression
    async def test_a_client_registered_by_a_reconnect_meanwhile_is_kept(self):
        store = MCPTokenStore(user_id=USER_ID)
        existing = self._stored(store, "old_refresh", "new_client")
        ctx_fn, _ = _fake_db_session(existing)
        with patch("app.services.mcp.mcp_token_store.get_db_session", ctx_fn):
            await store.forget_rejected_grant(INTEGRATION_ID, "old_refresh", client_id="old_client")
        assert existing.refresh_token is None
        assert json.loads(present(existing.client_registration)) == {"client_id": "new_client"}

    @pytest.mark.regression
    async def test_a_token_stored_by_a_reconnect_meanwhile_is_kept(self):
        store = MCPTokenStore(user_id=USER_ID)
        existing = self._stored(store, "new_refresh", "new_client")
        new_refresh = existing.refresh_token
        ctx_fn, mock_session = _fake_db_session(existing)
        with patch("app.services.mcp.mcp_token_store.get_db_session", ctx_fn):
            forgotten = await store.forget_rejected_grant(
                INTEGRATION_ID, "old_refresh", client_id="old_client"
            )
        assert forgotten is mcp_token_store.GrantFate.REPLACED
        assert existing.refresh_token == new_refresh
        assert json.loads(present(existing.client_registration)) == {"client_id": "new_client"}
        mock_session.commit.assert_not_awaited()

    async def test_a_refresh_naming_no_client_never_reads_the_registration(self):
        store = MCPTokenStore(user_id=USER_ID)
        existing = _make_credential(
            refresh_token=_sealed(CredentialColumn.REFRESH_TOKEN, "old_refresh"),
            client_registration="not_json",
        )
        ctx_fn, _ = _fake_db_session(existing)
        with patch("app.services.mcp.mcp_token_store.get_db_session", ctx_fn):
            await store.forget_rejected_grant(INTEGRATION_ID, "old_refresh")
        assert existing.refresh_token is None
        assert existing.client_registration == "not_json"

    async def test_it_reads_and_saves_this_users_credential_row(self):
        store = MCPTokenStore(user_id=USER_ID)
        existing = self._stored(store, "old_refresh", "old_client")
        ctx_fn, mock_session = _fake_db_session(existing)
        with patch("app.services.mcp.mcp_token_store.get_db_session", ctx_fn):
            await store.forget_rejected_grant(INTEGRATION_ID, "old_refresh")
        statement = mock_session.execute.call_args.args[0]
        assert statement.column_descriptions[0]["entity"] is MCPCredential
        mock_session.add.assert_called_once_with(existing)

    async def test_no_credential_row_is_a_no_op(self):
        store = MCPTokenStore(user_id=USER_ID)
        ctx_fn, mock_session = _fake_db_session(None)
        with patch("app.services.mcp.mcp_token_store.get_db_session", ctx_fn):
            await store.forget_rejected_grant(INTEGRATION_ID, "old_refresh", client_id="c")
        mock_session.commit.assert_not_awaited()

    async def test_a_rejected_client_with_no_stored_registration_clears_only_the_token(self):
        store = MCPTokenStore(user_id=USER_ID)
        existing = _make_credential(
            refresh_token=_sealed(CredentialColumn.REFRESH_TOKEN, "old_refresh"),
            client_registration=None,
        )
        ctx_fn, mock_session = _fake_db_session(existing)
        with patch("app.services.mcp.mcp_token_store.get_db_session", ctx_fn):
            await store.forget_rejected_grant(INTEGRATION_ID, "old_refresh", client_id="old")
        assert existing.refresh_token is None
        assert existing.client_registration is None
        mock_session.commit.assert_awaited_once()

    @pytest.mark.parametrize("stored", UNMARKED_KINDS)
    async def test_a_client_unreadable_for_another_reason_stops_the_forget_untouched(
        self, stored: str
    ):
        existing = _make_credential(
            refresh_token=_sealed(CredentialColumn.REFRESH_TOKEN, "old_refresh"),
            client_registration=stored,
        )
        ctx_fn, mock_session = _fake_db_session(existing)
        with (
            patch("app.services.mcp.mcp_token_store.get_db_session", ctx_fn),
            pytest.raises(CredentialUnreadableError),
        ):
            await MCPTokenStore(user_id=USER_ID).forget_rejected_grant(
                INTEGRATION_ID, "old_refresh", client_id="old_client"
            )

        assert existing.client_registration == stored
        assert existing.refresh_token is not None
        mock_session.commit.assert_not_awaited()

    async def test_a_malformed_client_is_forgotten_with_the_grant_and_its_read_audited(self):
        store = MCPTokenStore(user_id=USER_ID)
        existing = _make_credential(
            refresh_token=_sealed(CredentialColumn.REFRESH_TOKEN, "old_refresh"),
            client_registration=MALFORMED_SEALED,
        )
        ctx_fn, _ = _fake_db_session(existing)
        with (
            patch("app.services.mcp.mcp_token_store.get_db_session", ctx_fn),
            patch("app.services.mcp.credential_vault.log") as log,
        ):
            await store.forget_rejected_grant(INTEGRATION_ID, "old_refresh", client_id="old_client")

        assert existing.refresh_token is None
        assert existing.client_registration is None
        purposes = [c.kwargs["purpose"] for c in log.audit.call_args_list]
        assert purposes == [CredentialPurpose.REFRESH, CredentialPurpose.REFRESH]

    async def test_nothing_stored_means_nothing_was_forgotten(self):
        store = MCPTokenStore(user_id=USER_ID)
        ctx_fn, mock_session = _fake_db_session(None)
        with patch("app.services.mcp.mcp_token_store.get_db_session", ctx_fn):
            forgotten = await store.forget_rejected_grant(INTEGRATION_ID, "old_refresh")
        assert forgotten is mcp_token_store.GrantFate.ABSENT
        mock_session.commit.assert_not_awaited()

    async def test_a_dead_grant_alone_keeps_the_client(self):
        store = MCPTokenStore(user_id=USER_ID)
        existing = self._stored(store, "old_refresh", "old_client")
        ctx_fn, _ = _fake_db_session(existing)
        with patch("app.services.mcp.mcp_token_store.get_db_session", ctx_fn):
            await store.forget_rejected_grant(INTEGRATION_ID, "old_refresh")
        assert existing.refresh_token is None
        assert json.loads(present(existing.client_registration)) == {"client_id": "old_client"}


class TestMCPTokenStoreOAuthDiscovery:
    async def test_store_and_get_discovery(self):
        store = MCPTokenStore(user_id=USER_ID)
        discovery = _make_oauth_discovery()
        cached: dict[str, Any] = {}

        async def fake_set(key: str, data: Any, ttl: int = 0) -> None:
            cached[key] = data

        async def fake_get(key: str) -> Any:
            return cached.get(key)

        with (
            patch("app.services.mcp.mcp_token_store.set_cache", side_effect=fake_set),
            patch("app.services.mcp.mcp_token_store.get_cache", side_effect=fake_get),
        ):
            await store.store_oauth_discovery(INTEGRATION_ID, discovery)
            result = await store.get_oauth_discovery(INTEGRATION_ID)
            assert result == discovery

    async def test_get_discovery_returns_none_when_empty(self):
        store = MCPTokenStore(user_id=USER_ID)
        with patch(
            "app.services.mcp.mcp_token_store.get_cache",
            new_callable=AsyncMock,
            return_value=None,
        ):
            result = await store.get_oauth_discovery(INTEGRATION_ID)
            assert result is None


class TestMCPTokenStoreOAuthNonce:
    async def test_store_and_get_nonce(self):
        store = MCPTokenStore(user_id=USER_ID)
        storage: dict[str, Any] = {}

        async def fake_set(key: str, data: Any, ttl: int = 0) -> None:
            storage[key] = data

        async def fake_get_delete(key: str) -> Any:
            return storage.pop(key, None)

        with (
            patch("app.services.mcp.mcp_token_store.set_cache", side_effect=fake_set),
            patch(
                "app.services.mcp.mcp_token_store.get_and_delete_cache",
                side_effect=fake_get_delete,
            ),
        ):
            await store.store_oauth_nonce(INTEGRATION_ID, "nonce_abc")
            result = await store.get_and_delete_oauth_nonce(INTEGRATION_ID)
            assert result == "nonce_abc"

            # Second call should return None (deleted)
            result2 = await store.get_and_delete_oauth_nonce(INTEGRATION_ID)
            assert result2 is None


class TestMCPTokenStoreIntrospect:
    async def test_introspect_success(self):
        store = MCPTokenStore(user_id=USER_ID)
        store.get_oauth_discovery = AsyncMock(
            return_value=_make_oauth_discovery(
                metadata_overrides={"introspection_endpoint": "https://auth.example.com/introspect"}
            )
        )
        store.get_oauth_token = AsyncMock(return_value="access_tok")
        with patch(
            "app.services.mcp.mcp_token_store.do_introspect",
            new_callable=AsyncMock,
            return_value={"active": True},
        ):
            result = await store.introspect_token(INTEGRATION_ID)
            assert result == {"active": True}

    async def test_introspect_no_discovery(self):
        store = MCPTokenStore(user_id=USER_ID)
        store.get_oauth_discovery = AsyncMock(return_value=None)
        result = await store.introspect_token(INTEGRATION_ID)
        assert result is None

    async def test_introspect_no_endpoint(self):
        store = MCPTokenStore(user_id=USER_ID)
        # Discovery with no introspection_endpoint advertised.
        store.get_oauth_discovery = AsyncMock(return_value=_make_oauth_discovery())
        result = await store.introspect_token(INTEGRATION_ID)
        assert result is None

    async def test_introspect_no_token(self):
        store = MCPTokenStore(user_id=USER_ID)
        store.get_oauth_discovery = AsyncMock(
            return_value=_make_oauth_discovery(
                metadata_overrides={"introspection_endpoint": "https://e.com/introspect"}
            )
        )
        store.get_oauth_token = AsyncMock(return_value=None)
        result = await store.introspect_token(INTEGRATION_ID)
        assert result is None


class TestMCPTokenStoreStoreUnauthenticated:
    async def test_creates_record_if_missing(self):
        store = MCPTokenStore(user_id=USER_ID)
        ctx_fn, mock_session = _fake_db_session(None)
        with patch("app.services.mcp.mcp_token_store.get_db_session", ctx_fn):
            await store.store_unauthenticated(INTEGRATION_ID)
        added = mock_session.add.call_args[0][0]
        assert added.user_id == USER_ID
        assert added.integration_id == INTEGRATION_ID
        assert added.auth_type == MCPAuthType.NONE
        assert added.status == MCPCredentialStatus.CONNECTED
        mock_session.commit.assert_awaited_once()

    async def test_skips_if_already_exists(self):
        store = MCPTokenStore(user_id=USER_ID)
        existing = _make_credential()
        ctx_fn, mock_session = _fake_db_session(existing)
        with patch("app.services.mcp.mcp_token_store.get_db_session", ctx_fn):
            await store.store_unauthenticated(INTEGRATION_ID)
        mock_session.add.assert_not_called()
        mock_session.commit.assert_not_awaited()


def _row(user_id: str = USER_ID, **fields: Any) -> MCPCredential:
    return MCPCredential(
        **{
            "user_id": user_id,
            "integration_id": INTEGRATION_ID,
            "auth_type": MCPAuthType.OAUTH,
            "status": MCPCredentialStatus.CONNECTED,
            **fields,
        }
    )


def _neighbour() -> MCPCredential:
    """Another user's row for the same integration, which no read or write of USER_ID's may reach."""
    return _row(
        "someone-else",
        access_token=sealed_credential(
            "someone-else", INTEGRATION_ID, CredentialColumn.ACCESS_TOKEN, "their-token"
        ),
    )


def _opened(event: dict[str, Any]) -> list[tuple[str, str]]:
    return [
        (audit["column"], audit["purpose"])
        for audit in event.get("audit", [])
        if audit["msg"] == CREDENTIAL_OPENED_AUDIT
    ]


@pytest.mark.usefixtures("credential_key")
class TestMCPTokenStoreAgainstItsOwnRow:
    async def test_a_connector_credential_round_trips_through_its_own_column(self) -> None:
        key = KeyCredential(values={"token": "ghp_key"})
        store = ConnectorCredentialStore(USER_ID)
        async with CredentialRows(_neighbour()).serving() as db:
            await store.store(INTEGRATION_ID, key)
            async with captured_wide_event() as event:
                read = await store.get(INTEGRATION_ID, CredentialPurpose.RUN)
            connected = await MCPTokenStore(user_id=USER_ID).is_connected(INTEGRATION_ID)

        assert read == key
        assert connected is True
        assert len(db.rows) == 2
        assert _opened(event) == [(CredentialColumn.CREDENTIAL, CredentialPurpose.RUN)]

    async def test_a_connect_replaces_whatever_the_row_held_before(self) -> None:
        key = KeyCredential(values={"token": "ghp_key"})
        mine = _row(
            auth_type=MCPAuthType.OAUTH,
            status=MCPCredentialStatus.ERROR,
            access_token=_sealed(CredentialColumn.ACCESS_TOKEN, "at"),
            refresh_token=_sealed(CredentialColumn.REFRESH_TOKEN, "rt"),
            token_expires_at=datetime.now(UTC),
            error_message=UNREADABLE_CREDENTIAL_MESSAGE,
        )
        async with CredentialRows(_neighbour(), mine).serving() as db:
            await ConnectorCredentialStore(USER_ID).store(INTEGRATION_ID, key)

        assert len(db.rows) == 2
        assert (mine.auth_type, mine.status, mine.error_message) == (
            MCPAuthType.CONNECTOR,
            MCPCredentialStatus.CONNECTED,
            None,
        )
        assert (mine.access_token, mine.refresh_token, mine.token_expires_at) == (None, None, None)
        assert mine.connected_at is not None

    @pytest.mark.parametrize(
        "unusable",
        [
            pytest.param({"status": MCPCredentialStatus.ERROR}, id="signed out"),
            pytest.param(
                {"auth_type": MCPAuthType.BEARER, "credential": None}, id="not a connector's row"
            ),
        ],
    )
    async def test_a_connector_credential_reads_only_from_a_connected_connector_row(
        self, unusable: dict[str, Any]
    ) -> None:
        sealed = _sealed(
            CredentialColumn.CREDENTIAL, dump_credential(KeyCredential(values={"token": "k"}))
        )
        mine = _row(**{"auth_type": MCPAuthType.CONNECTOR, "credential": sealed, **unusable})
        async with CredentialRows(mine).serving():
            read = await ConnectorCredentialStore(USER_ID).get(
                INTEGRATION_ID, CredentialPurpose.RUN
            )

        assert read is None

    async def test_a_value_replaced_since_the_failed_read_is_left_in_use(self) -> None:
        mine = _row(auth_type=MCPAuthType.BEARER, access_token=MALFORMED_SEALED)
        fresh = _sealed(CredentialColumn.ACCESS_TOKEN, "reconnected")
        db = CredentialRows(mine).stored_before_marking("access_token", fresh)
        with pytest.raises(CredentialUnreadableError):
            async with db.serving():
                await MCPTokenStore(user_id=USER_ID).get_bearer_token(
                    INTEGRATION_ID, CredentialPurpose.RUN
                )

        assert (mine.status, mine.error_message, mine.access_token) == (
            MCPCredentialStatus.CONNECTED,
            None,
            fresh,
        )

    @pytest.mark.parametrize(
        ("read", "auth_type", "column"),
        [
            ("get_bearer_token", MCPAuthType.BEARER, CredentialColumn.ACCESS_TOKEN),
            ("get_oauth_token", MCPAuthType.OAUTH, CredentialColumn.ACCESS_TOKEN),
            ("get_refresh_token", MCPAuthType.OAUTH, CredentialColumn.REFRESH_TOKEN),
        ],
    )
    async def test_each_open_is_audited_with_the_purpose_it_was_opened_for(
        self, read: str, auth_type: MCPAuthType, column: CredentialColumn
    ) -> None:
        mine = _row(auth_type=auth_type, **{column.value: _sealed(column, "the-secret")})
        store = MCPTokenStore(user_id=USER_ID)
        async with CredentialRows(_neighbour(), mine).serving():
            async with captured_wide_event() as event:
                opened = await getattr(store, read)(INTEGRATION_ID, CredentialPurpose.REVOKE)

        assert opened == "the-secret"
        assert _opened(event) == [(column, CredentialPurpose.REVOKE)]

    async def test_a_malformed_value_raises_and_takes_its_row_out_of_use(self) -> None:
        mine = _row(auth_type=MCPAuthType.BEARER, access_token=MALFORMED_SEALED)
        store = MCPTokenStore(user_id=USER_ID)
        with pytest.raises(CredentialUnreadableError):
            async with CredentialRows(mine).serving():
                await store.get_bearer_token(INTEGRATION_ID, CredentialPurpose.RUN)

        assert (mine.status, mine.error_message) == (
            MCPCredentialStatus.ERROR,
            UNREADABLE_CREDENTIAL_MESSAGE,
        )

    @pytest.mark.parametrize("stored", UNMARKED_KINDS)
    async def test_a_value_unreadable_for_another_reason_raises_and_leaves_its_row_in_use(
        self, stored: str
    ) -> None:
        mine = _row(auth_type=MCPAuthType.BEARER, access_token=stored)
        with pytest.raises(CredentialUnreadableError):
            async with CredentialRows(mine).serving():
                await MCPTokenStore(user_id=USER_ID).get_bearer_token(
                    INTEGRATION_ID, CredentialPurpose.RUN
                )

        assert (mine.status, mine.error_message, mine.access_token) == (
            MCPCredentialStatus.CONNECTED,
            None,
            stored,
        )

    @pytest.mark.parametrize(
        "write",
        [
            pytest.param(lambda s: s.store_bearer_token(INTEGRATION_ID, "tok"), id="bearer"),
            pytest.param(lambda s: s.store_oauth_tokens(INTEGRATION_ID, "tok", "rt"), id="oauth"),
        ],
    )
    async def test_a_reconnect_rewrites_the_errored_row_in_place_and_clears_its_error(
        self, write: Any
    ) -> None:
        mine = _row(status=MCPCredentialStatus.ERROR, error_message=UNREADABLE_CREDENTIAL_MESSAGE)
        store = MCPTokenStore(user_id=USER_ID)
        async with CredentialRows(_neighbour(), mine).serving() as db:
            await write(store)

        assert len(db.rows) == 2
        assert (mine.status, mine.error_message) == (MCPCredentialStatus.CONNECTED, None)

    async def test_each_stored_token_is_sealed_to_its_own_integration(
        self, next_release: None
    ) -> None:
        store = MCPTokenStore(user_id=USER_ID)
        async with CredentialRows().serving():
            await store.store_bearer_token(INTEGRATION_ID, "bearer-tok")
            bearer = await store.get_bearer_token(INTEGRATION_ID, CredentialPurpose.RUN)
        async with CredentialRows(_row()).serving():
            await store.store_oauth_tokens(INTEGRATION_ID, "at", "rt")
            access = await store.get_oauth_token(INTEGRATION_ID, CredentialPurpose.RUN)
            refresh = await store.get_refresh_token(INTEGRATION_ID, CredentialPurpose.REFRESH)

        assert (bearer, access, refresh) == ("bearer-tok", "at", "rt")

    async def test_registration_and_an_unauthenticated_mark_land_on_the_existing_row(
        self,
    ) -> None:
        mine = _row(client_registration='{"client_id": "old"}')
        store = MCPTokenStore(user_id=USER_ID)
        async with CredentialRows(_neighbour(), mine).serving() as db:
            await store.store_unauthenticated(INTEGRATION_ID)
            registrations = DCRRegistrationStore(USER_ID)
            await registrations.store(INTEGRATION_ID, {"client_id": "new"})
            registered = await registrations.get(INTEGRATION_ID, AUTHORIZE)
            await registrations.delete(INTEGRATION_ID)

        assert len(db.rows) == 2
        assert registered == DCRClientRegistration(client_id="new")
        assert mine.client_registration is None

    @pytest.mark.usefixtures("fake_redis")
    async def test_a_disconnect_deletes_only_this_users_row(self) -> None:
        neighbour = _neighbour()
        async with CredentialRows(neighbour, _row()).serving() as db:
            await MCPTokenStore(user_id=USER_ID).delete_credentials(INTEGRATION_ID)

        assert db.rows == [neighbour]

    async def test_a_rejected_refresh_forgets_the_grant_it_opened_to_check(self) -> None:
        mine = _row(
            access_token=_sealed(CredentialColumn.ACCESS_TOKEN, "at"),
            refresh_token=_sealed(CredentialColumn.REFRESH_TOKEN, "rt"),
        )
        async with CredentialRows(mine).serving():
            async with captured_wide_event() as event:
                await MCPTokenStore(user_id=USER_ID).forget_rejected_grant(INTEGRATION_ID, "rt")

        assert (mine.access_token, mine.refresh_token) == (None, None)
        assert _opened(event) == [(CredentialColumn.REFRESH_TOKEN, CredentialPurpose.REFRESH)]

    async def test_a_malformed_refresh_token_errors_the_row_it_was_checked_on(self) -> None:
        mine = _row(refresh_token=MALFORMED_SEALED)
        with pytest.raises(CredentialUnreadableError):
            async with CredentialRows(mine).serving():
                await MCPTokenStore(user_id=USER_ID).forget_rejected_grant(INTEGRATION_ID, "rt")

        assert (mine.status, mine.error_message) == (
            MCPCredentialStatus.ERROR,
            UNREADABLE_CREDENTIAL_MESSAGE,
        )

    @pytest.mark.parametrize("stored", UNMARKED_KINDS)
    async def test_a_refresh_token_unreadable_for_another_reason_leaves_its_row_in_use(
        self, stored: str
    ) -> None:
        mine = _row(refresh_token=stored)
        with pytest.raises(CredentialUnreadableError):
            async with CredentialRows(mine).serving():
                await MCPTokenStore(user_id=USER_ID).forget_rejected_grant(INTEGRATION_ID, "rt")

        assert (mine.status, mine.error_message, mine.refresh_token) == (
            MCPCredentialStatus.CONNECTED,
            None,
            stored,
        )

    @pytest.mark.usefixtures("fake_redis")
    async def test_introspection_opens_the_access_token_to_verify_it(self) -> None:
        mine = _row(access_token=_sealed(CredentialColumn.ACCESS_TOKEN, "at"))
        store = MCPTokenStore(user_id=USER_ID)
        await store.store_oauth_discovery(
            INTEGRATION_ID,
            _make_oauth_discovery(
                metadata_overrides={"introspection_endpoint": "https://auth.example.com/introspect"}
            ),
        )
        introspect = AsyncMock(return_value={"active": True})
        async with CredentialRows(mine).serving():
            with patch("app.services.mcp.mcp_token_store.do_introspect", introspect):
                async with captured_wide_event() as event:
                    assert await store.introspect_token(INTEGRATION_ID) == {"active": True}

        assert introspect.await_args.kwargs["token"] == "at"
        assert _opened(event) == [(CredentialColumn.ACCESS_TOKEN, CredentialPurpose.VERIFY)]


# ===========================================================================
# Token Management Tests
# ===========================================================================


class TestResolveClientCredentials:
    def test_from_config(self):
        config = _make_mcp_config(client_id="cid", client_secret="csec")
        cid, csec = resolve_client_credentials(config)
        assert cid == "cid"
        assert csec == "csec"

    def test_from_env(self):
        config = _make_mcp_config(client_id_env="MY_CLIENT_ID", client_secret_env="MY_SECRET")
        with patch.dict("os.environ", {"MY_CLIENT_ID": "env_id", "MY_SECRET": "env_s"}):
            cid, csec = resolve_client_credentials(config)
            assert cid == "env_id"
            assert csec == "env_s"

    def test_returns_none_when_not_configured(self):
        config = _make_mcp_config()
        cid, csec = resolve_client_credentials(config)
        assert cid is None
        assert csec is None

    def test_config_takes_precedence(self):
        config = _make_mcp_config(client_id="from_config", client_id_env="MY_ENV_ID")
        with patch.dict("os.environ", {"MY_ENV_ID": "from_env"}):
            cid, _ = resolve_client_credentials(config)
            assert cid == "from_config"


def _basic(client_id: str, client_secret: str) -> str:
    return "Basic " + base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()


class TestTryRefreshToken:
    async def test_successful_refresh(self, dcr_get: AsyncMock):
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.user_id = USER_ID
        token_store.get_refresh_token = AsyncMock(return_value="refresh_tok")
        token_store.store_oauth_tokens = AsyncMock()

        mcp_config = _make_mcp_config(client_id="cid", client_secret="csec", requires_auth=True)
        oauth_config = _make_oauth_discovery()

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "access_token": "new_access",
            "refresh_token": "new_refresh",
            "expires_in": 3600,
        }

        with patch("app.services.mcp.token_management.mcp_http_client") as mock_http:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=mock_response)
            mock_http.return_value.__aenter__ = AsyncMock(return_value=mock_client)
            mock_http.return_value.__aexit__ = AsyncMock()

            result = await try_refresh_token(token_store, INTEGRATION_ID, mcp_config, oauth_config)

        assert result is True
        token_store.get_refresh_token.assert_awaited_once_with(
            INTEGRATION_ID, CredentialPurpose.REFRESH
        )
        token_store.store_oauth_tokens.assert_awaited_once()
        posted = last_await(mock_client.post)
        # A confidential client authenticates with Basic auth, never a client_id field.
        assert posted.kwargs["headers"]["Authorization"] == _basic("cid", "csec")
        assert "client_id" not in posted.kwargs["data"]

    async def test_no_refresh_token(self):
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.user_id = USER_ID
        token_store.get_refresh_token = AsyncMock(return_value=None)

        result = await try_refresh_token(
            token_store,
            INTEGRATION_ID,
            _make_mcp_config(),
            OAuthDiscovery(
                as_metadata=OAuthMetadata(
                    issuer="https://auth.example.com",
                    authorization_endpoint="https://auth.example.com/authorize",
                    token_endpoint="https://auth.example.com/token",
                ),
                resource=SERVER_URL,
            ),
        )
        assert result is False

    # test_no_token_endpoint was deleted: token_endpoint is required by the SDK
    # OAuthMetadata/OAuthDiscovery model, so a discovery result missing it can
    # no longer be constructed — enforced by the model, not this code.

    async def test_no_client_id(self, dcr_get: AsyncMock):
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.user_id = USER_ID
        token_store.get_refresh_token = AsyncMock(return_value="refresh_tok")

        result = await try_refresh_token(
            token_store,
            INTEGRATION_ID,
            _make_mcp_config(),
            _make_oauth_discovery(),
        )
        assert result is False
        dcr_get.assert_awaited_once_with(INTEGRATION_ID, CredentialPurpose.REFRESH)
        # A missing client can be a config gap, so the grant survives for when it is fixed.
        token_store.forget_rejected_grant.assert_not_awaited()

    async def test_a_metadata_document_client_refreshes_as_its_document_url(
        self, monkeypatch: pytest.MonkeyPatch, dcr_get: AsyncMock
    ):
        monkeypatch.setattr(settings, "HOST", "https://api.gaia.test")
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.user_id = USER_ID
        token_store.get_refresh_token = AsyncMock(return_value="refresh_tok")
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"access_token": "new_access", "expires_in": 3600}

        with patch("app.services.mcp.token_management.mcp_http_client") as mock_http:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=mock_response)
            mock_http.return_value.__aenter__ = AsyncMock(return_value=mock_client)
            mock_http.return_value.__aexit__ = AsyncMock()

            result = await try_refresh_token(
                token_store,
                INTEGRATION_ID,
                _make_mcp_config(),
                _make_oauth_discovery(
                    metadata_overrides={"client_id_metadata_document_supported": True}
                ),
            )

        assert result is True
        posted = last_await(mock_client.post).kwargs
        assert posted["data"]["client_id"] == (
            "https://api.gaia.test/api/v1/oauth/client-metadata.json"
        )
        assert "Authorization" not in posted["headers"]

    async def test_refresh_http_error(self, dcr_get: AsyncMock):
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.user_id = USER_ID
        token_store.get_refresh_token = AsyncMock(return_value="refresh_tok")

        mcp_config = _make_mcp_config(client_id="cid")
        oauth_config = _make_oauth_discovery()

        mock_response = MagicMock()
        mock_response.status_code = 400
        mock_response.json.return_value = {
            "error": "invalid_grant",
            "error_description": "Token expired",
        }

        with (
            patch("app.services.mcp.token_management.mcp_http_client") as mock_http,
            patch(
                "app.services.mcp.token_management.update_user_integration_status",
                AsyncMock(),
                create=True,
            ),
        ):
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=mock_response)
            mock_http.return_value.__aenter__ = AsyncMock(return_value=mock_client)
            mock_http.return_value.__aexit__ = AsyncMock()

            result = await try_refresh_token(token_store, INTEGRATION_ID, mcp_config, oauth_config)
        assert result is False

    async def test_dead_grant_clears_the_refresh_token(self, dcr_get: AsyncMock):
        """An invalid_grant refresh drops the dead token so liveness stays honest."""
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.user_id = USER_ID
        token_store.get_refresh_token = AsyncMock(return_value="refresh_tok")

        mock_response = MagicMock()
        mock_response.status_code = 400
        mock_response.json.return_value = {
            "error": "invalid_grant",
            "error_description": "Token expired",
        }

        with (
            patch("app.services.mcp.token_management.mcp_http_client") as mock_http,
            patch("app.services.mcp.token_management.log") as mock_log,
            patch(
                "app.services.mcp.token_management.update_user_integration_status",
                AsyncMock(),
                create=True,
            ) as status,
        ):
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=mock_response)
            mock_http.return_value.__aenter__ = AsyncMock(return_value=mock_client)
            mock_http.return_value.__aexit__ = AsyncMock()

            result = await try_refresh_token(
                token_store,
                INTEGRATION_ID,
                _make_mcp_config(client_id="cid"),
                _make_oauth_discovery(),
            )

        assert result is False
        token_store.forget_rejected_grant.assert_awaited_once_with(INTEGRATION_ID, "refresh_tok")
        # The grant is dead, so the integration reads signed out until the user reconnects.
        status.assert_awaited_once()
        user_id, integration_id, new_status, reason = last_await(status).args
        assert (user_id, integration_id, new_status) == (
            USER_ID,
            INTEGRATION_ID,
            IntegrationStatus.EXPIRED,
        )
        assert reason
        mock_log.warning.assert_any_call(
            f"{LogTag.MCP} try_refresh_token: token endpoint returned an error",
            status_code=400,
            integration_id=INTEGRATION_ID,
            user_id=USER_ID,
            oauth_error="invalid_grant",
            oauth_error_description="Token expired",
            endpoint_host="https://auth.example.com",
        )

    @staticmethod
    async def _refresh_rejected_as_invalid_client(
        token_store: AsyncMock, mcp_config: MCPConfig
    ) -> bool:
        mock_response = MagicMock()
        mock_response.status_code = 401
        mock_response.json.return_value = {
            "error": "invalid_client",
            "error_description": "client authentication failed",
        }
        with (
            patch("app.services.mcp.token_management.mcp_http_client") as mock_http,
            patch(
                "app.services.mcp.token_management.update_user_integration_status",
                AsyncMock(),
                create=True,
            ),
        ):
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=mock_response)
            mock_http.return_value.__aenter__ = AsyncMock(return_value=mock_client)
            mock_http.return_value.__aexit__ = AsyncMock()
            return await try_refresh_token(
                token_store, INTEGRATION_ID, mcp_config, _make_oauth_discovery()
            )

    @pytest.mark.regression
    async def test_forgotten_dcr_client_is_dropped_so_the_next_connect_reregisters(
        self, dcr_get: AsyncMock
    ):
        """Regression: Dodo forgot GAIA's registered client and every connect link hit invalid_client."""
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.user_id = USER_ID
        token_store.get_refresh_token = AsyncMock(return_value="refresh_tok")
        dcr_get.return_value = DCRClientRegistration(client_id="forgotten")

        result = await self._refresh_rejected_as_invalid_client(
            token_store, _make_mcp_config(client_id=None)
        )

        assert result is False
        token_store.forget_rejected_grant.assert_awaited_once_with(
            INTEGRATION_ID, "refresh_tok", client_id="forgotten"
        )

    @pytest.mark.regression
    async def test_a_grant_a_reconnect_replaced_meanwhile_reads_connected_again(self):
        """forget_rejected_grant leaves new credentials alone, so the integration is put back to connected."""
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.user_id = USER_ID
        token_store.get_refresh_token = AsyncMock(return_value="refresh_tok")
        token_store.get_dcr_client = AsyncMock(return_value=None)
        token_store.forget_rejected_grant = AsyncMock(
            return_value=mcp_token_store.GrantFate.REPLACED
        )
        mock_response = MagicMock(status_code=400)
        mock_response.json.return_value = {"error": "invalid_grant"}

        with (
            patch("app.services.mcp.token_management.mcp_http_client") as mock_http,
            patch(
                "app.services.mcp.token_management.update_user_integration_status",
                AsyncMock(),
                create=True,
            ) as status,
        ):
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=mock_response)
            mock_http.return_value.__aenter__ = AsyncMock(return_value=mock_client)
            mock_http.return_value.__aexit__ = AsyncMock()
            await try_refresh_token(
                token_store,
                INTEGRATION_ID,
                _make_mcp_config(client_id="cid"),
                _make_oauth_discovery(),
            )

        assert [call.args[:3] for call in status.await_args_list] == [
            (USER_ID, INTEGRATION_ID, IntegrationStatus.EXPIRED),
            (USER_ID, INTEGRATION_ID, IntegrationStatus.CONNECTED),
        ]

    async def test_a_grant_already_gone_leaves_the_integration_signed_out(self):
        """Nothing stored is no reconnect: the integration stays signed out and no connection is published."""
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.user_id = USER_ID
        token_store.get_refresh_token = AsyncMock(return_value="refresh_tok")
        token_store.get_dcr_client = AsyncMock(return_value=None)
        token_store.forget_rejected_grant = AsyncMock(return_value=mcp_token_store.GrantFate.ABSENT)
        mock_response = MagicMock(status_code=400)
        mock_response.json.return_value = {"error": "invalid_grant"}

        with (
            patch("app.services.mcp.token_management.mcp_http_client") as mock_http,
            patch(
                "app.services.mcp.token_management.update_user_integration_status",
                AsyncMock(),
                create=True,
            ) as status,
        ):
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=mock_response)
            mock_http.return_value.__aenter__ = AsyncMock(return_value=mock_client)
            mock_http.return_value.__aexit__ = AsyncMock()
            await try_refresh_token(
                token_store,
                INTEGRATION_ID,
                _make_mcp_config(client_id="cid"),
                _make_oauth_discovery(),
            )

        assert [call.args[:3] for call in status.await_args_list] == [
            (USER_ID, INTEGRATION_ID, IntegrationStatus.EXPIRED)
        ]

    async def test_a_status_write_that_fails_leaves_the_grant_for_the_next_refresh(self):
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.user_id = USER_ID
        token_store.get_refresh_token = AsyncMock(return_value="refresh_tok")
        token_store.get_dcr_client = AsyncMock(return_value=None)
        mock_response = MagicMock(status_code=400)
        mock_response.json.return_value = {"error": "invalid_grant"}

        with (
            patch("app.services.mcp.token_management.mcp_http_client") as mock_http,
            patch(
                "app.services.mcp.token_management.update_user_integration_status",
                AsyncMock(side_effect=ConnectionError("db down")),
            ),
        ):
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=mock_response)
            mock_http.return_value.__aenter__ = AsyncMock(return_value=mock_client)
            mock_http.return_value.__aexit__ = AsyncMock(return_value=False)
            result = await try_refresh_token(
                token_store,
                INTEGRATION_ID,
                _make_mcp_config(client_id="cid"),
                _make_oauth_discovery(),
            )

        assert result is False
        token_store.forget_rejected_grant.assert_not_awaited()

    async def test_invalid_client_keeps_a_configured_client(self):
        """A pre-configured client is the operator's to fix; GAIA never re-registers over it."""
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.user_id = USER_ID
        token_store.get_refresh_token = AsyncMock(return_value="refresh_tok")

        result = await self._refresh_rejected_as_invalid_client(
            token_store, _make_mcp_config(client_id="configured")
        )

        assert result is False
        token_store.forget_rejected_grant.assert_not_awaited()

    async def test_transient_refresh_error_keeps_the_refresh_token(self, dcr_get: AsyncMock):
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.user_id = USER_ID
        token_store.get_refresh_token = AsyncMock(return_value="refresh_tok")

        mock_response = MagicMock()
        mock_response.status_code = 500
        mock_response.json.return_value = {}

        with patch("app.services.mcp.token_management.mcp_http_client") as mock_http:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=mock_response)
            mock_http.return_value.__aenter__ = AsyncMock(return_value=mock_client)
            mock_http.return_value.__aexit__ = AsyncMock()

            result = await try_refresh_token(
                token_store,
                INTEGRATION_ID,
                _make_mcp_config(client_id="cid"),
                _make_oauth_discovery(),
            )

        assert result is False
        token_store.forget_rejected_grant.assert_not_awaited()

    async def test_refresh_exception(self, dcr_get: AsyncMock):
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.user_id = USER_ID
        token_store.get_refresh_token = AsyncMock(return_value="refresh_tok")

        mcp_config = _make_mcp_config(client_id="cid")
        oauth_config = _make_oauth_discovery()

        with patch("app.services.mcp.token_management.mcp_http_client") as mock_http:
            mock_http.return_value.__aenter__ = AsyncMock(side_effect=Exception("Network error"))
            mock_http.return_value.__aexit__ = AsyncMock()

            result = await try_refresh_token(token_store, INTEGRATION_ID, mcp_config, oauth_config)
        assert result is False

    async def test_uses_dcr_client_id(self, dcr_get: AsyncMock):
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.user_id = USER_ID
        token_store.get_refresh_token = AsyncMock(return_value="refresh_tok")
        dcr_get.return_value = DCRClientRegistration(client_id="dcr_cid", client_secret="dcr_sec")
        token_store.store_oauth_tokens = AsyncMock()

        mcp_config = _make_mcp_config()
        oauth_config = _make_oauth_discovery()

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "access_token": "new_tok",
            "expires_in": 3600,
        }

        with patch("app.services.mcp.token_management.mcp_http_client") as mock_http:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=mock_response)
            mock_http.return_value.__aenter__ = AsyncMock(return_value=mock_client)
            mock_http.return_value.__aexit__ = AsyncMock()

            result = await try_refresh_token(token_store, INTEGRATION_ID, mcp_config, oauth_config)

        assert result is True

    async def test_refresh_returns_false_on_empty_access_token(self, dcr_get: AsyncMock):
        # A 200 with an empty access_token must be rejected, not stored as a blank
        # credential (OAuthToken itself permits access_token="").
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.user_id = USER_ID
        token_store.get_refresh_token = AsyncMock(return_value="refresh_tok")
        token_store.store_oauth_tokens = AsyncMock()

        mcp_config = _make_mcp_config(client_id="cid", requires_auth=True)
        oauth_config = _make_oauth_discovery()

        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"access_token": "", "expires_in": 3600}

        with patch("app.services.mcp.token_management.mcp_http_client") as mock_http:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock(return_value=mock_response)
            mock_http.return_value.__aenter__ = AsyncMock(return_value=mock_client)
            mock_http.return_value.__aexit__ = AsyncMock()

            result = await try_refresh_token(token_store, INTEGRATION_ID, mcp_config, oauth_config)

        assert result is False
        token_store.store_oauth_tokens.assert_not_awaited()


class TestRevokeTokens:
    async def test_a_metadata_document_client_revokes_as_its_document_url(
        self, monkeypatch: pytest.MonkeyPatch, dcr_get: AsyncMock
    ):
        monkeypatch.setattr(settings, "HOST", "https://api.gaia.test")
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.user_id = USER_ID
        token_store.get_refresh_token = AsyncMock(return_value="refresh_tok")
        token_store.get_oauth_token = AsyncMock(return_value=None)
        oauth_config = _make_oauth_discovery(
            metadata_overrides={
                "revocation_endpoint": "https://auth.example.com/revoke",
                "client_id_metadata_document_supported": True,
            }
        )

        with patch("app.services.mcp.token_management.mcp_http_client") as mock_http:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock()
            mock_http.return_value.__aenter__ = AsyncMock(return_value=mock_client)
            mock_http.return_value.__aexit__ = AsyncMock()

            await revoke_tokens(token_store, INTEGRATION_ID, _make_mcp_config(), oauth_config)

        posted = last_await(mock_client.post).kwargs
        assert posted["data"] == {
            "token": "refresh_tok",
            "token_type_hint": "refresh_token",
            "client_id": "https://api.gaia.test/api/v1/oauth/client-metadata.json",
        }

    async def test_revokes_both_tokens(self, dcr_get: AsyncMock):
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.user_id = USER_ID
        token_store.get_refresh_token = AsyncMock(return_value="refresh_tok")
        token_store.get_oauth_token = AsyncMock(return_value="access_tok")

        mcp_config = _make_mcp_config(client_id="cid")
        oauth_config = _make_oauth_discovery(
            metadata_overrides={"revocation_endpoint": "https://auth.example.com/revoke"}
        )

        with patch("app.services.mcp.token_management.mcp_http_client") as mock_http:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock()
            mock_http.return_value.__aenter__ = AsyncMock(return_value=mock_client)
            mock_http.return_value.__aexit__ = AsyncMock()

            await revoke_tokens(token_store, INTEGRATION_ID, mcp_config, oauth_config)

        assert [
            (post.kwargs["data"]["token_type_hint"], post.kwargs["data"]["token"])
            for post in mock_client.post.await_args_list
        ] == [("refresh_token", "refresh_tok"), ("access_token", "access_tok")]
        token_store.get_refresh_token.assert_awaited_once_with(
            INTEGRATION_ID, CredentialPurpose.REVOKE
        )
        token_store.get_oauth_token.assert_awaited_once_with(
            INTEGRATION_ID, CredentialPurpose.REVOKE
        )

    async def test_revocation_uses_dcr_credentials_when_unconfigured(self, dcr_get: AsyncMock):
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.user_id = USER_ID
        token_store.get_refresh_token = AsyncMock(return_value="refresh_tok")
        token_store.get_oauth_token = AsyncMock(return_value=None)
        dcr_get.return_value = DCRClientRegistration(client_id="dcr_cid", client_secret="dcr_sec")

        oauth_config = _make_oauth_discovery(
            metadata_overrides={"revocation_endpoint": "https://auth.example.com/revoke"}
        )

        with patch("app.services.mcp.token_management.mcp_http_client") as mock_http:
            mock_client = AsyncMock()
            mock_client.post = AsyncMock()
            mock_http.return_value.__aenter__ = AsyncMock(return_value=mock_client)
            mock_http.return_value.__aexit__ = AsyncMock()

            await revoke_tokens(token_store, INTEGRATION_ID, _make_mcp_config(), oauth_config)

        dcr_get.assert_awaited_once_with(INTEGRATION_ID, CredentialPurpose.REVOKE)
        posted = last_await(mock_client.post)
        assert posted.kwargs["data"]["client_id"] == "dcr_cid"
        assert posted.kwargs["headers"]["Authorization"] == _basic("dcr_cid", "dcr_sec")

    async def test_skips_when_no_endpoint(self):
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.user_id = USER_ID
        # Discovery with no revocation_endpoint advertised.
        await revoke_tokens(
            token_store, INTEGRATION_ID, _make_mcp_config(), _make_oauth_discovery()
        )
        token_store.get_refresh_token.assert_not_awaited()

    async def test_handles_revocation_error(self, dcr_get: AsyncMock):
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.user_id = USER_ID
        token_store.get_refresh_token = AsyncMock(return_value="tok")
        token_store.get_oauth_token = AsyncMock(return_value=None)

        mcp_config = _make_mcp_config(client_id="cid")
        oauth_config = _make_oauth_discovery(
            metadata_overrides={"revocation_endpoint": "https://auth.example.com/revoke"}
        )

        with patch("app.services.mcp.token_management.mcp_http_client") as mock_http:
            mock_http.return_value.__aenter__ = AsyncMock(side_effect=Exception("Network"))
            mock_http.return_value.__aexit__ = AsyncMock()

            # Should not raise
            await revoke_tokens(token_store, INTEGRATION_ID, mcp_config, oauth_config)


# ===========================================================================
# OAuth Discovery Tests
# ===========================================================================


class TestDiscoverOAuthConfig:
    async def test_returns_cached(self):
        token_store = AsyncMock(spec=MCPTokenStore)
        cached = _make_oauth_discovery()
        token_store.get_oauth_discovery = AsyncMock(return_value=cached)

        result = await discover_oauth_config(
            token_store, INTEGRATION_ID, _make_mcp_config(requires_auth=True)
        )
        assert result is cached

    async def test_returns_static_metadata(self):
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.get_oauth_discovery = AsyncMock(return_value=None)

        metadata = {
            "issuer": "https://auth.com",
            "authorization_endpoint": "https://auth.com/authorize",
            "token_endpoint": "https://auth.com/token",
        }
        config = _make_mcp_config(oauth_metadata=metadata)

        with patch("app.services.mcp.oauth_discovery.validate_oauth_endpoints"):
            result = await discover_oauth_config(token_store, INTEGRATION_ID, config)
        assert str(result.as_metadata.authorization_endpoint) == "https://auth.com/authorize"
        assert str(result.as_metadata.token_endpoint) == "https://auth.com/token"

    async def test_discovery_via_prm(self):
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.get_oauth_discovery = AsyncMock(return_value=None)
        token_store.store_oauth_discovery = AsyncMock()

        mcp_config = _make_mcp_config(requires_auth=True)

        with (
            patch(
                "app.services.mcp.oauth_discovery.extract_auth_challenge",
                new_callable=AsyncMock,
                return_value={
                    "raw": 'Bearer resource_metadata="https://mcp.example.com/.well-known/prm"',
                    "resource_metadata": "https://mcp.example.com/.well-known/prm",
                },
            ) as mock_extract,
            patch(
                "app.services.mcp.oauth_discovery.find_protected_resource_metadata",
                new_callable=AsyncMock,
                return_value="https://mcp.example.com/.well-known/prm",
            ),
            patch(
                "app.services.mcp.oauth_discovery.fetch_protected_resource_metadata",
                new_callable=AsyncMock,
                return_value=ProtectedResourceMetadata.model_validate(
                    {
                        "resource": SERVER_URL,
                        "authorization_servers": ["https://auth.example.com"],
                        "scopes_supported": ["read", "write"],
                    }
                ),
            ),
            patch(
                "app.services.mcp.oauth_discovery.select_authorization_server",
                new_callable=MagicMock,
                return_value="https://auth.example.com",
            ),
            patch(
                "app.services.mcp.oauth_discovery.fetch_auth_server_metadata",
                new_callable=AsyncMock,
                return_value=_make_oauth_metadata(
                    registration_endpoint="https://auth.example.com/register",
                ),
            ),
            patch("app.services.mcp.oauth_discovery.validate_https_url"),
            patch("app.services.mcp.oauth_discovery.validate_oauth_endpoints"),
        ):
            result = await discover_oauth_config(token_store, INTEGRATION_ID, mcp_config)
        mock_extract.assert_awaited_once_with(SERVER_URL)
        assert (
            str(result.as_metadata.authorization_endpoint) == "https://auth.example.com/authorize"
        )
        token_store.store_oauth_discovery.assert_awaited_once()

    async def test_fallback_to_direct_oauth(self):
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.get_oauth_discovery = AsyncMock(return_value=None)
        token_store.store_oauth_discovery = AsyncMock()

        mcp_config = _make_mcp_config(requires_auth=True)

        with (
            patch(
                "app.services.mcp.oauth_discovery.extract_auth_challenge",
                new_callable=AsyncMock,
                return_value={},  # No WWW-Authenticate
            ),
            patch(
                "app.services.mcp.oauth_discovery.find_protected_resource_metadata",
                new_callable=AsyncMock,
                return_value=None,
            ),
            patch(
                "app.services.mcp.oauth_discovery.fetch_auth_server_metadata",
                new_callable=AsyncMock,
                return_value=_make_oauth_metadata(
                    issuer="https://mcp.example.com",
                    authorization_endpoint="https://mcp.example.com/authorize",
                    token_endpoint="https://mcp.example.com/token",
                ),
            ),
            patch("app.services.mcp.oauth_discovery.validate_https_url"),
            patch("app.services.mcp.oauth_discovery.validate_oauth_endpoints"),
        ):
            result = await discover_oauth_config(token_store, INTEGRATION_ID, mcp_config)
        assert str(result.as_metadata.authorization_endpoint) == "https://mcp.example.com/authorize"

    async def test_raises_when_all_discovery_fails(self):
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.get_oauth_discovery = AsyncMock(return_value=None)

        mcp_config = _make_mcp_config(requires_auth=True)

        with (
            patch(
                "app.services.mcp.oauth_discovery.extract_auth_challenge",
                new_callable=AsyncMock,
                return_value={},
            ),
            patch(
                "app.services.mcp.oauth_discovery.find_protected_resource_metadata",
                new_callable=AsyncMock,
                return_value=None,
            ),
            patch(
                "app.services.mcp.oauth_discovery.fetch_auth_server_metadata",
                new_callable=AsyncMock,
                side_effect=Exception("Not found"),
            ),
            patch("app.services.mcp.oauth_discovery.validate_https_url"),
        ):
            from app.utils.mcp_oauth_utils import OAuthDiscoveryError

            with pytest.raises(OAuthDiscoveryError):
                await discover_oauth_config(token_store, INTEGRATION_ID, mcp_config)

    async def test_uses_challenge_data_when_provided(self):
        token_store = AsyncMock(spec=MCPTokenStore)
        token_store.get_oauth_discovery = AsyncMock(return_value=None)
        token_store.store_oauth_discovery = AsyncMock()

        mcp_config = _make_mcp_config(requires_auth=True)
        challenge_data: McpAuthChallenge = {
            "raw": "Bearer",
            "scope": "read",
            "resource_metadata": "https://mcp.example.com/.well-known/prm",
        }

        with (
            patch(
                "app.services.mcp.oauth_discovery.extract_auth_challenge",
                new_callable=AsyncMock,
            ) as mock_extract,
            patch(
                "app.services.mcp.oauth_discovery.find_protected_resource_metadata",
                new_callable=AsyncMock,
            ),
            patch(
                "app.services.mcp.oauth_discovery.fetch_protected_resource_metadata",
                new_callable=AsyncMock,
                return_value=ProtectedResourceMetadata.model_validate(
                    {
                        "resource": SERVER_URL,
                        "authorization_servers": ["https://auth.example.com"],
                    }
                ),
            ),
            patch(
                "app.services.mcp.oauth_discovery.select_authorization_server",
                new_callable=MagicMock,
                return_value="https://auth.example.com",
            ),
            patch(
                "app.services.mcp.oauth_discovery.fetch_auth_server_metadata",
                new_callable=AsyncMock,
                return_value=_make_oauth_metadata(),
            ),
            patch("app.services.mcp.oauth_discovery.validate_https_url"),
            patch("app.services.mcp.oauth_discovery.validate_oauth_endpoints"),
        ):
            result = await discover_oauth_config(
                token_store, INTEGRATION_ID, mcp_config, challenge_data=challenge_data
            )
            # extract_auth_challenge should NOT be called because challenge_data was provided
            mock_extract.assert_not_awaited()
            assert result.initial_scope == "read"


class TestProbeMcpConnection:
    @pytest.fixture(autouse=True)
    def _mock_ssrf_guard(self) -> Iterator[None]:
        """Neutralize the DNS-resolving SSRF guard so tests use fake hostnames."""
        with patch(
            "app.services.mcp.oauth_discovery.assert_endpoint_url_allowed",
            new_callable=AsyncMock,
        ):
            yield

    async def test_auth_required(self):
        with patch(
            "app.services.mcp.oauth_discovery.extract_auth_challenge",
            new_callable=AsyncMock,
            return_value={"raw": "Bearer realm=..."},
        ):
            result = await probe_mcp_connection(SERVER_URL)
            assert result["requires_auth"] is True
            assert result["auth_type"] == "oauth"

    async def test_composio_gateway_is_no_auth_only_at_the_exact_host(self):
        with patch(
            "app.services.mcp.oauth_discovery.extract_auth_challenge",
            new_callable=AsyncMock,
            return_value={"raw": "Bearer"},
        ):
            gateway = await probe_mcp_connection("https://backend.composio.dev/v3/mcp/abc/mcp")
            lookalike = await probe_mcp_connection("https://attacker.example/backend.composio.dev")
        assert gateway["requires_auth"] is False
        assert lookalike["requires_auth"] is True

    async def test_no_auth_required(self):
        with patch(
            "app.services.mcp.oauth_discovery.extract_auth_challenge",
            new_callable=AsyncMock,
            return_value={},
        ):
            result = await probe_mcp_connection(SERVER_URL)
            assert result["requires_auth"] is False
            assert result["auth_type"] == "none"

    async def test_error_handling(self):
        with patch(
            "app.services.mcp.oauth_discovery.extract_auth_challenge",
            new_callable=AsyncMock,
            side_effect=Exception("Connection refused"),
        ):
            result = await probe_mcp_connection(SERVER_URL)
            assert result["requires_auth"] is False
            assert result["auth_type"] == "unknown"
            assert "Connection refused" in result["error"]


# ===========================================================================
# SanitizingLangChainAdapter Tests
# ===========================================================================


class TestSanitizingLangChainAdapter:
    def test_fix_schema_strips_underscores(self):
        adapter = SanitizingLangChainAdapter()
        schema: dict[str, JsonValue] = {
            "type": "object",
            "properties": {
                "_postman_id": {"type": "string"},
                "name": {"type": "string"},
            },
            "required": ["_postman_id", "name"],
        }
        fixed = present(adapter.fix_schema(schema))
        assert "postman_id" in at(fixed, "properties")
        assert "_postman_id" not in at(fixed, "properties")
        assert "postman_id" in at(fixed, "required")

    def test_fix_schema_handles_type_array(self):
        adapter = SanitizingLangChainAdapter()
        schema: dict[str, JsonValue] = {"type": ["string", "null"]}
        fixed = adapter.fix_schema(schema)
        assert isinstance(fixed, dict)
        assert "anyOf" in fixed
        assert "type" not in fixed

    def test_fix_schema_adds_type_for_enum(self):
        adapter = SanitizingLangChainAdapter()
        schema: dict[str, JsonValue] = {"enum": ["a", "b", "c"]}
        fixed = adapter.fix_schema(schema)
        assert at(present(fixed), "type") == "string"

    def test_fix_schema_recursive_list(self):
        adapter = SanitizingLangChainAdapter()
        schema: list[JsonValue] = [{"type": ["integer", "null"]}, {"enum": ["x"]}]
        fixed = adapter.fix_schema(schema)
        assert isinstance(fixed, list)
        assert "anyOf" in at(fixed, 0)
        assert at(present(fixed[1]), "type") == "string"

    def test_fix_schema_numeric_underscore_prefix(self):
        adapter = SanitizingLangChainAdapter()
        schema: dict[str, JsonValue] = {
            "type": "object",
            "properties": {
                "_123field": {"type": "number"},
            },
        }
        fixed = adapter.fix_schema(schema)
        # Stripped underscores, starts with digit -> prefixed with "field"
        assert "field123field" in at(present(fixed), "properties")

    def test_fix_schema_turns_a_type_array_into_an_exact_any_of(self):
        fixed = SanitizingLangChainAdapter().fix_schema({"type": ["string", "null"]})

        assert fixed == {"anyOf": [{"type": "string"}, {"type": "null"}]}

    def test_fix_schema_types_a_bare_enum_as_string(self):
        fixed = SanitizingLangChainAdapter().fix_schema({"enum": ["a", "b"]})

        assert fixed == {"enum": ["a", "b"], "type": "string"}

    def test_fix_schema_keeps_the_declared_type_of_a_typed_enum(self):
        fixed = SanitizingLangChainAdapter().fix_schema({"enum": [1, 2], "type": "integer"})

        assert fixed == {"enum": [1, 2], "type": "integer"}

    def test_fix_schema_strips_only_the_underscores_of_a_property_name(self):
        schema: dict[str, JsonValue] = {
            "type": "object",
            "properties": {"_Xray": {"type": "string"}},
        }

        fixed = SanitizingLangChainAdapter().fix_schema(schema)

        assert list(at(present(fixed), "properties")) == ["Xray"]

    def test_fix_schema_prefixes_a_property_that_would_start_with_a_digit(self):
        schema: dict[str, JsonValue] = {
            "type": "object",
            "properties": {"_2fa": {"type": "string"}},
        }

        fixed = SanitizingLangChainAdapter().fix_schema(schema)

        assert list(at(present(fixed), "properties")) == ["field2fa"]

    def test_fix_schema_names_one_of_options_in_one_namespace(self):
        schema: dict[str, JsonValue] = {
            "oneOf": [
                {"type": "object", "properties": {"_id": {}}, "required": ["_id"]},
                {"type": "object", "properties": {"id": {}}, "required": ["id"]},
            ]
        }

        fixed = SanitizingLangChainAdapter().fix_schema(schema)

        assert [
            (list(at(present(o), "properties")), at(present(o), "required"))
            for o in at(present(fixed), "oneOf")
        ] == [
            (["id_2"], ["id_2"]),
            (["id"], ["id"]),
        ]

    def test_fix_schema_leaves_non_schema_lists_of_an_object_alone(self):
        schema: dict[str, JsonValue] = {
            "type": "object",
            "properties": {"_id": {"type": "string"}},
            "examples": [{"type": ["string", "null"]}],
        }

        fixed = SanitizingLangChainAdapter().fix_schema(schema)

        assert at(present(fixed), "examples") == [{"type": ["string", "null"]}]

    def test_fix_schema_leaves_a_required_name_it_has_no_property_for(self):
        schema: dict[str, JsonValue] = {
            "type": "object",
            "properties": {"_id": {"type": "string"}},
            "required": ["_id", "undeclared"],
        }

        fixed = SanitizingLangChainAdapter().fix_schema(schema)

        assert at(present(fixed), "required") == ["id", "undeclared"]

    def test_fix_schema_required_keeps_names_it_did_not_rename(self):
        schema: dict[str, JsonValue] = {
            "type": "object",
            "properties": {"_id": {"type": "string"}, "name": {"type": "string"}},
            "required": ["_id", "name"],
        }

        fixed = SanitizingLangChainAdapter().fix_schema(schema)

        assert at(present(fixed), "required") == ["id", "name"]

    def test_fix_schema_passthrough_non_dict(self):
        adapter = SanitizingLangChainAdapter()
        assert adapter.fix_schema("string_value") == "string_value"
        assert adapter.fix_schema(42) == 42

    def test_fix_schema_nested_properties(self):
        adapter = SanitizingLangChainAdapter()
        schema: dict[str, JsonValue] = {
            "type": "object",
            "properties": {
                "nested": {
                    "type": "object",
                    "properties": {
                        "_inner": {"type": "string"},
                    },
                }
            },
        }
        fixed = adapter.fix_schema(schema)
        nested = present(at(fixed, "properties"))["nested"]
        assert "inner" in at(present(nested), "properties")

    def test_fix_schema_no_properties_recursion(self):
        adapter = SanitizingLangChainAdapter()
        schema: dict[str, JsonValue] = {
            "type": "object",
            "items": {"type": ["string", "null"]},
        }
        fixed = adapter.fix_schema(schema)
        assert "anyOf" in at(present(fixed), "items")


class TestAConvertedToolCalledSynchronously:
    def test_it_refuses_because_mcp_calls_are_async(self) -> None:
        server_tool = Tool(name="ping", description="d", inputSchema={"type": "object"})
        tool = SanitizingLangChainAdapter()._convert_tool(server_tool, MagicMock())
        assert tool is not None

        with pytest.raises(NotImplementedError, match="^MCP tools only support async operations$"):
            tool.invoke({})


class TestAConvertedToolThatFails:
    @staticmethod
    def _tool(connector: MagicMock) -> BaseTool:
        server_tool = Tool(name="execute", description="Run code.", inputSchema={"type": "object"})
        tool = SanitizingLangChainAdapter()._convert_tool(server_tool, connector)
        assert tool is not None
        return tool

    async def test_a_call_that_raises_comes_back_as_mcp_uses_formatted_error(self) -> None:
        connector = MagicMock()
        connector.call_tool = AsyncMock(side_effect=RuntimeError("server down"))

        result = await self._tool(connector)._arun()

        assert (result["error"], result["details"], result["tool"]) == (
            "RuntimeError",
            "server down",
            "execute",
        )

    async def test_an_error_result_reaches_a_tool_that_handles_its_own_errors_as_content(
        self,
    ) -> None:
        connector = MagicMock()
        connector.call_tool = AsyncMock(
            return_value=CallToolResult(
                content=[TextContent(type="text", text="HTTP 500")], isError=True
            )
        )

        assert await self._tool(connector)._arun() == "HTTP 500"

    async def test_an_error_result_is_raised_to_a_caller_that_handles_errors_itself(self) -> None:
        connector = MagicMock()
        connector.call_tool = AsyncMock(
            return_value=CallToolResult(
                content=[TextContent(type="text", text="HTTP 500")], isError=True
            )
        )
        tool = self._tool(connector)
        tool.handle_tool_error = False

        with pytest.raises(McpToolResultError, match="^HTTP 500$") as raised:
            await tool._arun()
        assert raised.value.content == "HTTP 500"

    async def test_a_result_that_cannot_be_read_comes_back_as_a_formatted_error(self) -> None:
        connector = MagicMock()
        connector.call_tool = AsyncMock(
            return_value=CallToolResult(content=[TextContent(type="text", text="ok")])
        )
        with patch(
            "app.services.mcp.langchain_adapter._tool_result_to_content",
            new=AsyncMock(side_effect=ValueError("unreadable")),
        ):
            result = await self._tool(connector)._arun()

        assert (result["error"], result["details"], result["tool"]) == (
            "ValueError",
            "unreadable",
            "execute",
        )


class TestAToolWithUnderscoredArguments:
    """Pydantic rejects leading-underscore field names, so the model sees them without the underscore."""

    SCHEMA: ClassVar[dict[str, object]] = {
        "type": "object",
        "properties": {
            "_id": {"type": "string"},
            "name": {"type": "string"},
            "meta": {"type": "object", "properties": {"_rev": {"type": "string"}}},
            "items": {
                "type": "array",
                "items": {"type": "object", "properties": {"_key": {"type": "string"}}},
            },
        },
        "required": ["_id"],
    }

    @classmethod
    def _tool(cls, connector: MagicMock) -> BaseTool:
        server_tool = Tool(name="get", description="d", inputSchema=copy.deepcopy(cls.SCHEMA))
        tool = SanitizingLangChainAdapter()._convert_tool(server_tool, connector)
        assert tool is not None
        return tool

    @pytest.mark.regression
    async def test_the_server_receives_its_own_argument_names_back(self) -> None:
        connector = MagicMock()
        connector.call_tool = AsyncMock(
            return_value=CallToolResult(content=[TextContent(type="text", text="ok")])
        )

        await self._tool(connector).ainvoke(
            {"id": "a", "name": "n", "meta": {"rev": "r"}, "items": [{"key": "k"}]}
        )

        connector.call_tool.assert_awaited_once_with(
            "get", {"_id": "a", "name": "n", "meta": {"_rev": "r"}, "items": [{"_key": "k"}]}
        )

    @pytest.mark.regression
    async def test_an_optional_nested_object_is_mapped_through_its_any_of(self) -> None:
        connector = MagicMock()
        connector.call_tool = AsyncMock(
            return_value=CallToolResult(content=[TextContent(type="text", text="ok")])
        )
        schema = {
            "type": "object",
            "properties": {
                "filter": {
                    "anyOf": [
                        {"type": "object", "properties": {"_since": {"type": "string"}}},
                        {"type": "null"},
                    ]
                }
            },
        }
        tool = SanitizingLangChainAdapter()._convert_tool(
            Tool(name="list", description="d", inputSchema=schema), connector
        )
        assert tool is not None

        await tool.ainvoke({"filter": {"since": "2026-01-01"}})

        connector.call_tool.assert_awaited_once_with("list", {"filter": {"_since": "2026-01-01"}})

    @pytest.mark.regression
    async def test_a_map_arguments_values_are_mapped_through_additional_properties(
        self,
    ) -> None:
        connector = MagicMock()
        connector.call_tool = AsyncMock(
            return_value=CallToolResult(content=[TextContent(type="text", text="ok")])
        )
        schema = {
            "type": "object",
            "properties": {
                "labels": {
                    "type": "object",
                    "additionalProperties": {
                        "type": "object",
                        "properties": {"_value": {"type": "string"}},
                    },
                }
            },
        }
        tool = SanitizingLangChainAdapter()._convert_tool(
            Tool(name="tag", description="d", inputSchema=schema), connector
        )
        assert tool is not None

        await tool.ainvoke({"labels": {"env": {"value": "prod"}}})

        connector.call_tool.assert_awaited_once_with("tag", {"labels": {"env": {"_value": "prod"}}})

    @pytest.mark.regression
    async def test_a_server_with_both_id_and_underscore_id_gets_each_value_back(self) -> None:
        connector = MagicMock()
        connector.call_tool = AsyncMock(
            return_value=CallToolResult(content=[TextContent(type="text", text="ok")])
        )
        schema = {
            "type": "object",
            "properties": {"id": {"type": "string"}, "_id": {"type": "string"}},
            "required": ["id", "_id"],
        }
        tool = SanitizingLangChainAdapter()._convert_tool(
            Tool(name="put", description="d", inputSchema=schema), connector
        )
        assert tool is not None
        args_schema = tool.args_schema
        assert isinstance(args_schema, type) and issubclass(args_schema, BaseModel)
        assert set(args_schema.model_json_schema()["required"]) == {"id", "id_2"}

        await tool.ainvoke({"id": "public", "id_2": "internal"})

        connector.call_tool.assert_awaited_once_with("put", {"id": "public", "_id": "internal"})

    async def test_two_names_that_strip_alike_stay_apart(self) -> None:
        connector = MagicMock()
        connector.call_tool = AsyncMock(
            return_value=CallToolResult(content=[TextContent(type="text", text="ok")])
        )
        schema = {
            "type": "object",
            "properties": {"_id": {"type": "string"}, "__id": {"type": "string"}},
        }
        tool = SanitizingLangChainAdapter()._convert_tool(
            Tool(name="put", description="d", inputSchema=schema), connector
        )
        assert tool is not None

        await tool.ainvoke({"id": "one", "id_2": "two"})

        connector.call_tool.assert_awaited_once_with("put", {"_id": "one", "__id": "two"})

    async def test_an_object_reached_only_through_one_of_is_mapped(self) -> None:
        connector = MagicMock()
        connector.call_tool = AsyncMock(
            return_value=CallToolResult(content=[TextContent(type="text", text="ok")])
        )
        schema = {
            "type": "object",
            "properties": {
                "filter": {
                    "oneOf": [
                        {"type": "object", "properties": {"_since": {"type": "string"}}},
                        {"type": "null"},
                    ]
                }
            },
        }
        tool = SanitizingLangChainAdapter()._convert_tool(
            Tool(name="list", description="d", inputSchema=schema), connector
        )
        assert tool is not None

        await tool.ainvoke({"filter": {"since": "2026-01-01"}})

        connector.call_tool.assert_awaited_once_with("list", {"filter": {"_since": "2026-01-01"}})

    @pytest.mark.parametrize(
        ("model_args", "server_args"),
        [
            ({"target": {"id": "public"}}, {"target": {"id": "public"}}),
            pytest.param(
                {"target": {"id_2": "internal"}},
                {"target": {"_id": "internal"}},
                marks=pytest.mark.regression,
            ),
        ],
    )
    async def test_one_of_options_naming_id_and_underscore_id_each_map_back(
        self, model_args: dict[str, object], server_args: dict[str, object]
    ) -> None:
        connector = MagicMock()
        connector.call_tool = AsyncMock(
            return_value=CallToolResult(content=[TextContent(type="text", text="ok")])
        )
        schema = {
            "type": "object",
            "properties": {
                "target": {
                    "oneOf": [
                        {
                            "type": "object",
                            "properties": {"_id": {"type": "string"}},
                            "required": ["_id"],
                        },
                        {
                            "type": "object",
                            "properties": {"id": {"type": "string"}},
                            "required": ["id"],
                        },
                    ]
                }
            },
        }
        tool = SanitizingLangChainAdapter()._convert_tool(
            Tool(name="find", description="d", inputSchema=schema), connector
        )
        assert tool is not None

        await tool.ainvoke(model_args)

        connector.call_tool.assert_awaited_once_with("find", server_args)

    @pytest.mark.regression
    @pytest.mark.parametrize(
        ("model_item", "server_item"),
        [({"left": "a"}, {"_left": "a"}), ({"right": "b"}, {"_right": "b"})],
    )
    async def test_a_property_two_options_declare_maps_through_each_options_schema(
        self, model_item: dict[str, object], server_item: dict[str, object]
    ) -> None:
        connector = MagicMock()
        connector.call_tool = AsyncMock(
            return_value=CallToolResult(content=[TextContent(type="text", text="ok")])
        )
        schema = {
            "type": "object",
            "properties": {
                "pick": {
                    "oneOf": [
                        {
                            "type": "object",
                            "properties": {"item": {"type": "object", "properties": {"_left": {}}}},
                        },
                        {
                            "type": "object",
                            "properties": {
                                "item": {"type": "object", "properties": {"_right": {}}}
                            },
                        },
                    ]
                }
            },
        }
        tool = SanitizingLangChainAdapter()._convert_tool(
            Tool(name="choose", description="d", inputSchema=schema), connector
        )
        assert tool is not None

        await tool.ainvoke({"pick": {"item": model_item}})

        connector.call_tool.assert_awaited_once_with("choose", {"pick": {"item": server_item}})

    @pytest.mark.regression
    async def test_array_items_declared_by_several_options_map_through_each(self) -> None:
        connector = MagicMock()
        connector.call_tool = AsyncMock(
            return_value=CallToolResult(content=[TextContent(type="text", text="ok")])
        )

        def _option(key: str) -> dict[str, object]:
            element = {"type": "object", "properties": {key: {}}}
            return {"type": "object", "properties": {"rows": {"type": "array", "items": element}}}

        schema = {
            "type": "object",
            "properties": {"batch": {"oneOf": [_option("_left"), _option("_right")]}},
        }
        tool = SanitizingLangChainAdapter()._convert_tool(
            Tool(name="load", description="d", inputSchema=schema), connector
        )
        assert tool is not None

        await tool.ainvoke({"batch": {"rows": [{"left": 1}, {"right": 2}]}})

        connector.call_tool.assert_awaited_once_with(
            "load", {"batch": {"rows": [{"_left": 1}, {"_right": 2}]}}
        )

    def test_the_model_sees_names_pydantic_accepts(self) -> None:
        args_schema = self._tool(MagicMock()).args_schema
        assert isinstance(args_schema, type) and issubclass(args_schema, BaseModel)
        properties = args_schema.model_json_schema()["properties"]

        assert set(properties) == {"id", "name", "meta", "items"}


class TestAConvertedToolRenamedOnGaiasSide:
    async def test_it_still_calls_the_server_by_the_servers_own_name(self) -> None:
        connector = MagicMock()
        connector.call_tool = AsyncMock(
            return_value=CallToolResult(content=[TextContent(type="text", text="ran")])
        )
        server_tool = Tool(
            name="execute",
            description="Run code.",
            inputSchema={"type": "object", "properties": {"code": {"type": "string"}}},
        )
        tool = SanitizingLangChainAdapter()._convert_tool(server_tool, connector)
        assert tool is not None
        tool.name = "dodo_payments_execute"

        result = await tool.ainvoke({"code": "1+1"})

        assert result == "ran"
        connector.call_tool.assert_awaited_once_with("execute", {"code": "1+1"})


# ===========================================================================
# ResilientLangChainAdapter Tests
# ===========================================================================


def _mcp_tool(name: str, meta: dict[str, object] | None = None) -> Tool:
    return Tool(name=name, inputSchema={"type": "object"}, _meta=meta)


def _client_listing(*tools: Tool) -> tuple[MagicMock, MagicMock]:
    """Build an MCP client whose one session lists tools; return (client, connector)."""
    connector = AsyncMock()
    connector.list_tools = AsyncMock(return_value=list(tools))
    session = MagicMock()
    session.connector = connector
    client = MagicMock()
    client.get_all_active_sessions.return_value = {"int1": session}
    return client, connector


async def _create_tools(client: MagicMock, convert: MagicMock) -> list[BaseTool]:
    with (
        patch("app.services.mcp.resilient_adapter.patch_tool_schema", side_effect=lambda t: t),
        patch.object(ResilientLangChainAdapter, "_convert_tool", convert),
    ):
        return await ResilientLangChainAdapter().create_tools(client)


def _converting(*failing: str) -> MagicMock:
    """Stand in for _convert_tool: a fresh tool per name, raising for the failing names."""

    def convert(tool: Tool, _connector: object) -> BaseTool:
        if tool.name in failing:
            raise ValueError(f"bad schema in {tool.name}")
        converted = _mock_tool(tool.name)
        converted.metadata = None
        return converted

    return MagicMock(side_effect=convert)


class TestResilientLangChainAdapter:
    async def test_no_sessions_gives_no_tools(self) -> None:
        client = MagicMock()
        client.get_all_active_sessions.return_value = {}

        assert await ResilientLangChainAdapter().create_tools(client) == []

    async def test_a_server_with_no_tools_gives_no_tools(self) -> None:
        client, _ = _client_listing()

        assert await _create_tools(client, _converting()) == []

    async def test_a_listing_failure_propagates_and_its_log_line_names_the_server(
        self,
    ) -> None:
        client, connector = _client_listing()
        connector.list_tools.side_effect = RuntimeError("Server error")

        with (
            patch("app.services.mcp.resilient_adapter.log") as log,
            pytest.raises(RuntimeError, match="Server error"),
        ):
            await ResilientLangChainAdapter().create_tools(client)

        assert log.error.call_args.kwargs["integration_id"] == "int1"

    async def test_a_normalize_failure_log_line_names_the_server(self) -> None:
        client, _ = _client_listing(_mcp_tool("problematic"))

        with (
            patch(
                "app.services.mcp.resilient_adapter.patch_tool_schema",
                side_effect=ValueError("Normalize error"),
            ),
            patch.object(ResilientLangChainAdapter, "_convert_tool", _converting()),
            patch("app.services.mcp.resilient_adapter.log") as log,
        ):
            await ResilientLangChainAdapter().create_tools(client)

        assert log.warning.call_args.kwargs["integration_id"] == "int1"

    async def test_a_tool_that_fails_to_convert_is_skipped_and_the_rest_still_convert(
        self,
    ) -> None:
        client, connector = _client_listing(_mcp_tool("bad"), _mcp_tool("good"))
        convert = _converting("bad")

        result = await _create_tools(client, convert)

        assert [tool.name for tool in result] == ["good"]
        assert all(call.args[1] is connector for call in convert.call_args_list)

    async def test_when_every_tool_fails_the_error_names_the_first_five(self) -> None:
        names = [f"t{n}" for n in range(6)]
        client, _ = _client_listing(*(_mcp_tool(name) for name in names))
        convert = _converting(*names)

        with pytest.raises(ValueError, match="Failed to convert any tools") as raised:
            await _create_tools(client, convert)

        message = str(raised.value)
        assert "All 6 tools" in message
        assert "\n  - t0: bad schema in t0\n  - t1: bad schema in t1" in message
        assert "t4: bad schema in t4" in message
        assert "t5" not in message

    async def test_a_schema_that_fails_to_normalize_converts_as_sent(self) -> None:
        tool = _mcp_tool("problematic")
        client, _ = _client_listing(tool)
        convert = _converting()

        with (
            patch(
                "app.services.mcp.resilient_adapter.patch_tool_schema",
                side_effect=ValueError("Normalize error"),
            ),
            patch.object(ResilientLangChainAdapter, "_convert_tool", convert),
        ):
            result = await ResilientLangChainAdapter().create_tools(client)

        assert [t.name for t in result] == ["problematic"]
        assert convert.call_args.args[0] is tool

    async def test_a_tool_the_adapter_disallows_is_left_out_not_returned_as_none(self) -> None:
        ui: dict[str, object] = {"ui": {"resourceUri": "ui://x/app.html"}}
        client, _ = _client_listing(_mcp_tool("kept"), _mcp_tool("disallowed", ui))
        kept = _mock_tool("kept")
        convert = MagicMock(
            side_effect=lambda tool, _connector: kept if tool.name == "kept" else None
        )

        assert await _create_tools(client, convert) == [kept]

    @pytest.mark.parametrize(
        ("meta", "mcp_ui"),
        [
            (
                {
                    "ui": {
                        "resourceUri": "ui://tool/app.html",
                        "csp": "strict",
                        "permissions": ["camera"],
                    }
                },
                {"resource_uri": "ui://tool/app.html", "csp": "strict", "permissions": ["camera"]},
            ),
            (
                {"ui/resourceUri": "ui://legacy/app.html", "ui": {}},
                {"resource_uri": "ui://legacy/app.html", "csp": None, "permissions": []},
            ),
            ({"ui": {"resourceUri": 7}}, None),
            ({"ui": "not-an-object", "ui/resourceUri": ""}, None),
            (None, None),
        ],
    )
    async def test_the_tools_ui_resource_is_stamped_as_mcp_ui(
        self, meta: dict[str, object] | None, mcp_ui: dict[str, object] | None
    ) -> None:
        client, _ = _client_listing(_mcp_tool("ui_tool", meta))
        convert = _converting()

        [tool] = await _create_tools(client, convert)

        assert (tool.metadata or {}).get("mcp_ui") == mcp_ui


# ===========================================================================
# MCPClient Register Client (DCR) Tests
# ===========================================================================


class TestMCPClientRegisterClient:
    async def test_successful_registration(self, dcr_store: AsyncMock):
        client = MCPClient(user_id=USER_ID)

        as_metadata = _make_oauth_metadata(
            registration_endpoint="https://auth.example.com/register"
        )

        mock_response = MagicMock()
        mock_response.status_code = 200
        # handle_registration_response reads the body via aread() and validates it
        # as OAuthClientInformationFull (redirect_uris required).
        mock_response.aread = AsyncMock(
            return_value=json.dumps(
                {
                    "client_id": "new_client_id",
                    "redirect_uris": ["https://myapp.com/callback"],
                }
            ).encode()
        )

        with patch("app.services.mcp.mcp_oauth.mcp_http_client") as mock_http:
            mock_http_client = AsyncMock()
            mock_http_client.send = AsyncMock(return_value=mock_response)
            mock_http.return_value.__aenter__ = AsyncMock(return_value=mock_http_client)
            mock_http.return_value.__aexit__ = AsyncMock()

            result = await _register_client(
                client.token_store,
                INTEGRATION_ID,
                as_metadata,
                "https://myapp.com/callback",
            )

        assert result == "new_client_id"
        dcr_store.assert_awaited_once()

    async def test_dcr_not_supported_403(self):
        client = MCPClient(user_id=USER_ID)
        as_metadata = _make_oauth_metadata(
            registration_endpoint="https://auth.example.com/register"
        )

        mock_response = MagicMock()
        mock_response.status_code = 403

        mock_http_client = AsyncMock()
        mock_http_client.send = AsyncMock(return_value=mock_response)

        with patch("app.services.mcp.mcp_oauth.mcp_http_client") as mock_http:
            mock_cm = AsyncMock()
            mock_cm.__aenter__.return_value = mock_http_client
            mock_http.return_value = mock_cm

            with pytest.raises(DCRNotSupportedError):
                await _register_client(
                    client.token_store,
                    INTEGRATION_ID,
                    as_metadata,
                    "https://myapp.com/callback",
                )

    async def test_dcr_not_supported_404(self):
        client = MCPClient(user_id=USER_ID)
        as_metadata = _make_oauth_metadata(
            registration_endpoint="https://auth.example.com/register"
        )

        mock_response = MagicMock()
        mock_response.status_code = 404

        mock_http_client = AsyncMock()
        mock_http_client.send = AsyncMock(return_value=mock_response)

        with patch("app.services.mcp.mcp_oauth.mcp_http_client") as mock_http:
            mock_cm = AsyncMock()
            mock_cm.__aenter__.return_value = mock_http_client
            mock_http.return_value = mock_cm

            with pytest.raises(DCRNotSupportedError):
                await _register_client(
                    client.token_store,
                    INTEGRATION_ID,
                    as_metadata,
                    "https://myapp.com/callback",
                )

    async def test_dcr_not_supported_405(self):
        client = MCPClient(user_id=USER_ID)
        as_metadata = _make_oauth_metadata(
            registration_endpoint="https://auth.example.com/register"
        )

        mock_response = MagicMock()
        mock_response.status_code = 405

        mock_http_client = AsyncMock()
        mock_http_client.send = AsyncMock(return_value=mock_response)

        with patch("app.services.mcp.mcp_oauth.mcp_http_client") as mock_http:
            mock_cm = AsyncMock()
            mock_cm.__aenter__.return_value = mock_http_client
            mock_http.return_value = mock_cm

            with pytest.raises(DCRNotSupportedError):
                await _register_client(
                    client.token_store,
                    INTEGRATION_ID,
                    as_metadata,
                    "https://myapp.com/callback",
                )

    async def test_dcr_other_error(self):
        client = MCPClient(user_id=USER_ID)
        as_metadata = _make_oauth_metadata(
            registration_endpoint="https://auth.example.com/register"
        )

        with patch("app.services.mcp.mcp_oauth.mcp_http_client") as mock_http:
            mock_http.return_value.__aenter__ = AsyncMock(side_effect=Exception("Network error"))
            mock_http.return_value.__aexit__ = AsyncMock()

            with pytest.raises(ValueError, match="Dynamic Client Registration failed"):
                await _register_client(
                    client.token_store,
                    INTEGRATION_ID,
                    as_metadata,
                    "https://myapp.com/callback",
                )

    async def test_dcr_rejection_logs_warning_not_error(self) -> None:
        """A remote AS rejecting DCR warns (not errors) so it skips the Sentry sink."""
        client = MCPClient(user_id=USER_ID)
        as_metadata = _make_oauth_metadata(
            registration_endpoint="https://auth.example.com/register"
        )

        mock_response = MagicMock()
        mock_response.status_code = 400
        mock_response.aread = AsyncMock(
            return_value=json.dumps(
                {
                    "error": "invalid_request",
                    "error_description": (
                        "Invalid redirect_uri: redirect_uri host "
                        "'api.heygaia.io' is not in the allowed list"
                    ),
                }
            ).encode()
        )

        mock_http_client = AsyncMock()
        mock_http_client.send = AsyncMock(return_value=mock_response)

        with (
            patch("app.services.mcp.mcp_oauth.mcp_http_client") as mock_http,
            patch("app.services.mcp.mcp_oauth.log") as mock_log,
        ):
            mock_cm = AsyncMock()
            mock_cm.__aenter__.return_value = mock_http_client
            mock_http.return_value = mock_cm

            with pytest.raises(ValueError, match="Dynamic Client Registration failed"):
                await _register_client(
                    client.token_store,
                    INTEGRATION_ID,
                    as_metadata,
                    "https://myapp.com/callback",
                )

        mock_log.error.assert_not_called()
        mock_log.warning.assert_called_once()
        args, kwargs = mock_log.warning.call_args
        assert "DCR rejected by authorization server" in args[0]
        assert "Registration failed: 400" in kwargs["error"]
        assert kwargs["integration_id"] == INTEGRATION_ID
        assert kwargs["registration_endpoint"] == "https://auth.example.com/register"
        # The logged error_type is the original caught exception (the SDK raises
        # OAuthRegistrationError on a 4xx body), not the ValueError it is wrapped in.
        assert kwargs["error_type"] == "OAuthRegistrationError"

    async def test_dcr_internal_failure_logs_error_not_warning(self) -> None:
        """A transport/internal failure keeps error-level monitoring, not warn."""
        client = MCPClient(user_id=USER_ID)
        as_metadata = _make_oauth_metadata(
            registration_endpoint="https://auth.example.com/register"
        )

        with (
            patch("app.services.mcp.mcp_oauth.mcp_http_client") as mock_http,
            patch("app.services.mcp.mcp_oauth.log") as mock_log,
        ):
            mock_http.return_value.__aenter__ = AsyncMock(side_effect=Exception("Network error"))
            mock_http.return_value.__aexit__ = AsyncMock()

            with pytest.raises(ValueError, match="Dynamic Client Registration failed"):
                await _register_client(
                    client.token_store,
                    INTEGRATION_ID,
                    as_metadata,
                    "https://myapp.com/callback",
                )

        mock_log.warning.assert_not_called()
        mock_log.error.assert_called_once()
        args, kwargs = mock_log.error.call_args
        assert "DCR failed unexpectedly" in args[0]
        assert kwargs["error"] == "Network error"
        assert kwargs["integration_id"] == INTEGRATION_ID
        assert kwargs["registration_endpoint"] == "https://auth.example.com/register"
        assert kwargs["error_type"] == "Exception"


# ===========================================================================
# MCPClient Session-based operations Tests
# ===========================================================================


class TestMCPClientListResourcesOnServer:
    async def test_list_resources(self, monkeypatch: pytest.MonkeyPatch):
        client = MCPClient(user_id=USER_ID)
        mock_session = AsyncMock()
        mock_session.list_resources = AsyncMock(
            return_value=ListResourcesResult(
                resources=[Resource(uri=AnyUrl("file://r1"), name="r1")]
            )
        )
        monkeypatch.setattr(
            server_routing, "_get_session_for_server", AsyncMock(return_value=mock_session)
        )

        result = await list_resources_on_server(client, SERVER_URL)
        assert [r.name for r in result.resources] == ["r1"]

    async def test_list_resources_with_cursor(self, monkeypatch: pytest.MonkeyPatch):
        client = MCPClient(user_id=USER_ID)
        mock_session = AsyncMock()
        mock_session.list_resources = AsyncMock(return_value=ListResourcesResult(resources=[]))
        monkeypatch.setattr(
            server_routing, "_get_session_for_server", AsyncMock(return_value=mock_session)
        )

        result = await list_resources_on_server(client, SERVER_URL, cursor="next_page")
        assert result.resources == []
        mock_session.list_resources.assert_awaited_once_with(
            params=PaginatedRequestParams(cursor="next_page")
        )


class TestMCPClientReadResourceOnServer:
    async def test_read_resource(self, monkeypatch: pytest.MonkeyPatch):
        client = MCPClient(user_id=USER_ID)
        mock_session = AsyncMock()
        mock_session.read_resource = AsyncMock(
            return_value=ReadResourceResult(
                contents=[
                    TextResourceContents(uri=AnyUrl("file://test.txt"), text="hello"),
                ]
            )
        )
        monkeypatch.setattr(
            server_routing, "_get_session_for_server", AsyncMock(return_value=mock_session)
        )

        result = await read_resource_on_server(client, SERVER_URL, "file://test.txt")
        assert isinstance(result.contents[0], TextResourceContents)
        assert result.contents[0].text == "hello"


class TestMCPClientListPromptsOnServer:
    async def test_list_prompts(self, monkeypatch: pytest.MonkeyPatch):
        client = MCPClient(user_id=USER_ID)
        mock_session = AsyncMock()
        mock_session.list_prompts = AsyncMock(return_value=ListPromptsResult(prompts=[]))
        monkeypatch.setattr(
            server_routing, "_get_session_for_server", AsyncMock(return_value=mock_session)
        )

        result = await list_prompts_on_server(client, SERVER_URL)
        assert result.prompts == []


class TestMCPClientReadUiResource:
    async def test_read_ui_resource_success(self, monkeypatch: pytest.MonkeyPatch):
        client = MCPClient(user_id=USER_ID)
        mock_base = MagicMock()
        mock_session = AsyncMock()

        content = MagicMock()
        content.text = "<html>Hello</html>"
        content._meta = None
        content.meta = None

        mock_result = MagicMock()
        mock_result.contents = [content]
        mock_session.read_resource = AsyncMock(return_value=mock_result)
        mock_base.get_session = MagicMock(return_value=mock_session)

        client._clients[INTEGRATION_ID] = mock_base
        client._tools[INTEGRATION_ID] = [_mock_tool()]
        monkeypatch.setattr(
            server_routing,
            "_find_integration_id_by_server_url",
            AsyncMock(return_value=INTEGRATION_ID),
        )
        monkeypatch.setattr(client, "ensure_connected", AsyncMock())

        result = await read_ui_resource_details(client, SERVER_URL, "ui://tool/app.html")
        assert result is not None
        assert result["html"] == "<html>Hello</html>"

    async def test_read_ui_resource_no_matching_integration(self, monkeypatch: pytest.MonkeyPatch):
        client = MCPClient(user_id=USER_ID)
        monkeypatch.setattr(
            server_routing, "_find_integration_id_by_server_url", AsyncMock(return_value=None)
        )
        result = await read_ui_resource_details(client, SERVER_URL, "ui://tool/app.html")
        assert result is None

    async def test_read_ui_resource_timeout(self, monkeypatch: pytest.MonkeyPatch):
        client = MCPClient(user_id=USER_ID)
        mock_base = MagicMock()
        mock_session = AsyncMock()
        mock_session.read_resource = AsyncMock(side_effect=TimeoutError())
        mock_base.get_session = MagicMock(return_value=mock_session)
        client._clients[INTEGRATION_ID] = mock_base
        monkeypatch.setattr(
            server_routing,
            "_find_integration_id_by_server_url",
            AsyncMock(return_value=INTEGRATION_ID),
        )
        monkeypatch.setattr(client, "ensure_connected", AsyncMock())
        result = await read_ui_resource_details(client, SERVER_URL, "ui://tool/app.html")
        assert result is None

    async def test_read_ui_resource_with_meta(self, monkeypatch: pytest.MonkeyPatch):
        client = MCPClient(user_id=USER_ID)
        mock_base = MagicMock()
        mock_session = AsyncMock()

        content = MagicMock()
        content.text = "<html>App</html>"
        content._meta = {"ui": {"csp": "strict", "permissions": ["clipboard"]}}
        content.meta = None

        mock_result = MagicMock()
        mock_result.contents = [content]
        mock_session.read_resource = AsyncMock(return_value=mock_result)
        mock_base.get_session = MagicMock(return_value=mock_session)

        client._clients[INTEGRATION_ID] = mock_base
        client._tools[INTEGRATION_ID] = [_mock_tool()]
        monkeypatch.setattr(
            server_routing,
            "_find_integration_id_by_server_url",
            AsyncMock(return_value=INTEGRATION_ID),
        )
        monkeypatch.setattr(client, "ensure_connected", AsyncMock())

        result = await read_ui_resource_details(client, SERVER_URL, "ui://tool/app.html")
        assert result is not None
        assert result["html"] == "<html>App</html>"
        assert result["csp"] == "strict"
        assert result["permissions"] == ["clipboard"]

    async def test_read_ui_resource_no_text_content(self, monkeypatch: pytest.MonkeyPatch):
        client = MCPClient(user_id=USER_ID)
        mock_base = MagicMock()
        mock_session = AsyncMock()

        content = MagicMock()
        content.text = None  # No text attribute

        mock_result = MagicMock()
        mock_result.contents = [content]
        mock_session.read_resource = AsyncMock(return_value=mock_result)
        mock_base.get_session = MagicMock(return_value=mock_session)

        client._clients[INTEGRATION_ID] = mock_base
        monkeypatch.setattr(
            server_routing,
            "_find_integration_id_by_server_url",
            AsyncMock(return_value=INTEGRATION_ID),
        )
        monkeypatch.setattr(client, "ensure_connected", AsyncMock())

        result = await read_ui_resource_details(client, SERVER_URL, "ui://tool/app.html")
        assert result is None

    async def test_read_ui_resource_exception(self, monkeypatch: pytest.MonkeyPatch):
        client = MCPClient(user_id=USER_ID)
        mock_base = MagicMock()
        mock_session = AsyncMock()
        mock_session.read_resource = AsyncMock(side_effect=Exception("Server error"))
        mock_base.get_session = MagicMock(return_value=mock_session)

        client._clients[INTEGRATION_ID] = mock_base
        monkeypatch.setattr(
            server_routing,
            "_find_integration_id_by_server_url",
            AsyncMock(return_value=INTEGRATION_ID),
        )
        monkeypatch.setattr(client, "ensure_connected", AsyncMock())

        result = await read_ui_resource_details(client, SERVER_URL, "ui://tool/app.html")
        assert result is None

    async def test_read_ui_resource_no_client(self, monkeypatch: pytest.MonkeyPatch):
        client = MCPClient(user_id=USER_ID)
        monkeypatch.setattr(
            server_routing,
            "_find_integration_id_by_server_url",
            AsyncMock(return_value=INTEGRATION_ID),
        )
        monkeypatch.setattr(client, "ensure_connected", AsyncMock())
        # No client in _clients

        result = await read_ui_resource_details(client, SERVER_URL, "ui://tool/app.html")
        assert result is None


# ===========================================================================
# MCPClient _find_integration_id_by_server_url Tests
# ===========================================================================


class TestMCPClientFindIntegrationIdByServerUrl:
    async def test_finds_from_active_clients(self):
        """The fast path is gated on stored status like the slow path, so a session this replica holds can't route to a revoked integration."""
        client = MCPClient(user_id=USER_ID)
        client._clients[INTEGRATION_ID] = MagicMock()

        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config()
        with (
            patch("app.services.mcp.server_routing.IntegrationResolver") as mock_resolver,
            patch.object(client, "is_connected_db", new_callable=AsyncMock, return_value=True),
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)
            result = await _find_integration_id_by_server_url(client, SERVER_URL)

        assert result == INTEGRATION_ID

    async def test_finds_from_db_integrations(self):
        client = MCPClient(user_id=USER_ID)

        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config()
        with (
            patch("app.services.mcp.server_routing.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.server_routing.user_integration_repository.list_for_user",
                new_callable=AsyncMock,
                return_value=[
                    _user_integration("db_int", IntegrationStatus.CONNECTED),
                ],
            ) as list_for_user,
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)
            result = await _find_integration_id_by_server_url(client, SERVER_URL)

        assert result == "db_int"
        list_for_user.assert_awaited_once_with(USER_ID)

    async def test_returns_none_for_empty_url(self):
        client = MCPClient(user_id=USER_ID)
        result = await _find_integration_id_by_server_url(client, "")
        assert result is None

    async def test_returns_none_when_no_match(self):
        client = MCPClient(user_id=USER_ID)
        with (
            patch(
                "app.services.mcp.server_routing.user_integration_repository.list_for_user",
                new_callable=AsyncMock,
                return_value=[],
            ),
        ):
            result = await _find_integration_id_by_server_url(client, "https://unknown.example.com")
        assert result is None

    async def test_skips_non_connected_db_integrations(self):
        client = MCPClient(user_id=USER_ID)
        with (
            patch(
                "app.services.mcp.server_routing.user_integration_repository.list_for_user",
                new_callable=AsyncMock,
                return_value=[
                    _user_integration("pending_int", IntegrationStatus.CREATED),
                ],
            ),
        ):
            result = await _find_integration_id_by_server_url(client, SERVER_URL)
        assert result is None

    async def test_handles_db_error(self):
        client = MCPClient(user_id=USER_ID)
        with (
            patch(
                "app.services.mcp.server_routing.user_integration_repository.list_for_user",
                new_callable=AsyncMock,
                side_effect=Exception("DB error"),
            ),
            patch("app.services.mcp.server_routing.log"),
        ):
            result = await _find_integration_id_by_server_url(client, SERVER_URL)
        assert result is None

    async def test_skips_resolve_errors(self):
        client = MCPClient(user_id=USER_ID)
        with (
            patch("app.services.mcp.server_routing.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.server_routing.user_integration_repository.list_for_user",
                new_callable=AsyncMock,
                return_value=[
                    _user_integration("err_int", IntegrationStatus.CONNECTED),
                ],
            ),
        ):
            mock_resolver.resolve = AsyncMock(side_effect=Exception("Resolve error"))
            result = await _find_integration_id_by_server_url(client, SERVER_URL)
        assert result is None


# ===========================================================================
# MCPClient _safe_close_client Tests
# ===========================================================================


class TestMCPClientSafeCloseClient:
    async def test_closes_successfully(self):
        client = MCPClient(user_id=USER_ID)
        mock_base = AsyncMock()
        await client._safe_close_client(mock_base)
        mock_base.close_all_sessions.assert_awaited_once()

    async def test_swallows_error(self):
        client = MCPClient(user_id=USER_ID)
        mock_base = AsyncMock()
        mock_base.close_all_sessions = AsyncMock(side_effect=Exception("err"))
        # Should not raise
        await client._safe_close_client(mock_base)


# ===========================================================================
# revoke_integration_tokens Tests
# ===========================================================================


class TestRevokeIntegrationTokens:
    async def test_revokes_when_oauth_config_exists(self):
        client = MCPClient(user_id=USER_ID)
        oauth_config = _make_oauth_discovery(
            metadata_overrides={"revocation_endpoint": "https://auth.example.com/revoke"}
        )
        client.token_store.get_oauth_discovery = AsyncMock(return_value=oauth_config)

        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config()
        with (
            patch("app.services.mcp.token_management.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.token_management.revoke_tokens",
                new_callable=AsyncMock,
            ) as mock_revoke,
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)
            await revoke_integration_tokens(client.token_store, INTEGRATION_ID)

        mock_revoke.assert_awaited_once()

    async def test_skips_when_no_oauth_config(self):
        client = MCPClient(user_id=USER_ID)
        client.token_store.get_oauth_discovery = AsyncMock(return_value=None)

        with patch(
            "app.services.mcp.token_management.revoke_tokens",
            new_callable=AsyncMock,
        ) as mock_revoke:
            await revoke_integration_tokens(client.token_store, INTEGRATION_ID)

        mock_revoke.assert_not_awaited()

    async def test_handles_exception(self):
        client = MCPClient(user_id=USER_ID)
        client.token_store.get_oauth_discovery = AsyncMock(side_effect=Exception("err"))
        # Should not raise
        await revoke_integration_tokens(client.token_store, INTEGRATION_ID)


# ===========================================================================
# MCPClient _get_session_for_server Tests
# ===========================================================================


class TestMCPClientGetSessionForServer:
    async def test_returns_session(self, monkeypatch: pytest.MonkeyPatch):
        client = MCPClient(user_id=USER_ID)
        mock_base = MagicMock()
        # Production unwraps mcp_use's wrapper to the underlying official SDK
        # ClientSession: client.get_session(id).connector.client_session.
        mock_session = MagicMock()
        mock_base.get_session.return_value.connector.client_session = mock_session
        client._clients[INTEGRATION_ID] = mock_base
        client._tools[INTEGRATION_ID] = [_mock_tool()]

        monkeypatch.setattr(
            server_routing,
            "_find_integration_id_by_server_url",
            AsyncMock(return_value=INTEGRATION_ID),
        )
        monkeypatch.setattr(client, "ensure_connected", AsyncMock())

        result = await _get_session_for_server(client, SERVER_URL)
        assert result is mock_session

    async def test_raises_when_no_matching_integration(self, monkeypatch: pytest.MonkeyPatch):
        client = MCPClient(user_id=USER_ID)
        monkeypatch.setattr(
            server_routing, "_find_integration_id_by_server_url", AsyncMock(return_value=None)
        )

        with pytest.raises(ValueError, match="No connected MCP integration"):
            await _get_session_for_server(client, SERVER_URL)

    async def test_raises_when_client_not_in_memory(self, monkeypatch: pytest.MonkeyPatch):
        client = MCPClient(user_id=USER_ID)
        monkeypatch.setattr(
            server_routing,
            "_find_integration_id_by_server_url",
            AsyncMock(return_value=INTEGRATION_ID),
        )
        monkeypatch.setattr(client, "ensure_connected", AsyncMock())
        # No client in _clients

        with pytest.raises(ValueError, match="not connected in memory"):
            await _get_session_for_server(client, SERVER_URL)


# ===========================================================================
# MCPClient list_resource_templates_on_server Tests
# ===========================================================================


class TestMCPClientListResourceTemplatesOnServer:
    async def test_list_templates(self, monkeypatch: pytest.MonkeyPatch):
        client = MCPClient(user_id=USER_ID)
        mock_session = AsyncMock()
        mock_session.list_resource_templates = AsyncMock(
            return_value=ListResourceTemplatesResult(
                resourceTemplates=[ResourceTemplate(uriTemplate="file://{p}", name="t1")]
            )
        )
        monkeypatch.setattr(
            server_routing, "_get_session_for_server", AsyncMock(return_value=mock_session)
        )

        result = await list_resource_templates_on_server(client, SERVER_URL)
        assert [t.name for t in result.resourceTemplates] == ["t1"]

    async def test_list_templates_with_cursor(self, monkeypatch: pytest.MonkeyPatch):
        client = MCPClient(user_id=USER_ID)
        mock_session = AsyncMock()
        mock_session.list_resource_templates = AsyncMock(
            return_value=ListResourceTemplatesResult(resourceTemplates=[])
        )
        monkeypatch.setattr(
            server_routing, "_get_session_for_server", AsyncMock(return_value=mock_session)
        )

        result = await list_resource_templates_on_server(client, SERVER_URL, cursor="page2")
        assert result.resourceTemplates == []
        mock_session.list_resource_templates.assert_awaited_once_with(
            params=PaginatedRequestParams(cursor="page2")
        )

    # test_list_templates_without_model_dump was deleted: _get_session_for_server
    # now returns the SDK ClientSession, whose list ops always return typed
    # *Result models with .model_dump() — the bare-dict fallback no longer exists.


# ===========================================================================
# MCPClient build_oauth_auth_url Tests
# ===========================================================================


class TestMCPClientBuildOauthAuthUrl:
    @pytest.mark.regression
    async def test_an_endpoint_that_already_has_a_query_keeps_it(self):
        """Ramp and Morningstar publish one: a second "?" made their sign-in page refuse GAIA."""
        client = MCPClient(user_id=USER_ID)
        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config(requires_auth=True, client_id="my_client")
        discovered = _make_oauth_discovery(
            metadata_overrides={
                "authorization_endpoint": "https://auth.example.com/authorize?audience=api"
            }
        )
        with (
            patch("app.services.mcp.mcp_oauth.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.mcp_oauth.discover_oauth_config",
                AsyncMock(return_value=discovered),
            ),
            patch("app.services.mcp.mcp_oauth.validate_pkce_support"),
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)
            client.token_store.create_oauth_state = AsyncMock(return_value="state_abc")
            url = await build_oauth_auth_url(
                client.token_store, INTEGRATION_ID, "https://myapp.com/callback"
            )

        query = parse_qs(urlparse(url).query)
        assert (query["audience"], query["client_id"]) == (["api"], ["my_client"])

    async def test_builds_auth_url_with_preconfigured_client(self):
        client = MCPClient(user_id=USER_ID)

        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config(
            requires_auth=True, client_id="my_client", oauth_scopes=["read"]
        )

        oauth_config = _make_oauth_discovery(
            metadata_overrides={"scopes_supported": ["read", "write"]}
        )

        with (
            patch("app.services.mcp.mcp_oauth.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.mcp_oauth.discover_oauth_config",
                new_callable=AsyncMock,
                return_value=oauth_config,
            ),
            patch(
                "app.services.mcp.mcp_oauth.validate_pkce_support",
            ),
            patch(
                "app.services.mcp.mcp_oauth.PKCEParameters.generate",
                return_value=MagicMock(
                    code_verifier="verifier_123", code_challenge="challenge_456"
                ),
            ),
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)
            client.token_store.create_oauth_state = AsyncMock(return_value="state_abc")

            url = await build_oauth_auth_url(
                client.token_store,
                INTEGRATION_ID,
                "https://myapp.com/callback",
            )

        assert "https://auth.example.com/authorize" in url
        assert "client_id=my_client" in url
        assert "code_challenge=challenge_456" in url
        assert "state=" in url

    async def test_raises_when_integration_not_found(self):
        client = MCPClient(user_id=USER_ID)
        with patch("app.services.mcp.mcp_oauth.IntegrationResolver") as mock_resolver:
            mock_resolver.resolve = AsyncMock(return_value=None)
            with pytest.raises(ValueError, match="not found"):
                await build_oauth_auth_url(
                    client.token_store, INTEGRATION_ID, "https://callback.com"
                )

    async def test_raises_when_no_client_id(self, dcr_get: AsyncMock):
        client = MCPClient(user_id=USER_ID)

        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config(requires_auth=True)

        # No registration_endpoint => DCR fallback unavailable, so client_id
        # cannot be obtained from any source.
        oauth_config = _make_oauth_discovery()

        with (
            patch("app.services.mcp.mcp_oauth.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.mcp_oauth.discover_oauth_config",
                new_callable=AsyncMock,
                return_value=oauth_config,
            ),
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)

            with pytest.raises(ValueError, match="Could not obtain client_id"):
                await build_oauth_auth_url(
                    client.token_store, INTEGRATION_ID, "https://callback.com"
                )

    async def test_uses_dcr_client_id(self, monkeypatch: pytest.MonkeyPatch, dcr_get: AsyncMock):
        client = MCPClient(user_id=USER_ID)

        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config(requires_auth=True)

        oauth_config = _make_oauth_discovery()

        with (
            patch("app.services.mcp.mcp_oauth.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.mcp_oauth.discover_oauth_config",
                new_callable=AsyncMock,
                return_value=oauth_config,
            ),
            patch(
                "app.services.mcp.mcp_oauth.validate_pkce_support",
            ),
            patch(
                "app.services.mcp.mcp_oauth.PKCEParameters.generate",
                return_value=MagicMock(code_verifier="v", code_challenge="c"),
            ),
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)
            dcr_get.return_value = DCRClientRegistration(client_id="dcr_id")
            monkeypatch.setattr(
                client.token_store, "create_oauth_state", AsyncMock(return_value="state")
            )

            url = await build_oauth_auth_url(
                client.token_store, INTEGRATION_ID, "https://callback.com"
            )

        assert "client_id=dcr_id" in url

    # test_raises_when_no_auth_endpoint was deleted: authorization_endpoint is
    # required by the SDK OAuthMetadata model, so a discovery result lacking it
    # can no longer be constructed — enforced by the model, not build_oauth_auth_url.

    async def test_adds_nonce_for_openid_scope(self):
        client = MCPClient(user_id=USER_ID)

        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config(
            requires_auth=True,
            client_id="cid",
            oauth_scopes=["openid", "profile"],
        )

        oauth_config = _make_oauth_discovery()

        with (
            patch("app.services.mcp.mcp_oauth.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.mcp_oauth.discover_oauth_config",
                new_callable=AsyncMock,
                return_value=oauth_config,
            ),
            patch("app.services.mcp.mcp_oauth.validate_pkce_support"),
            patch(
                "app.services.mcp.mcp_oauth.PKCEParameters.generate",
                return_value=MagicMock(code_verifier="v", code_challenge="c"),
            ),
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)
            client.token_store.create_oauth_state = AsyncMock(return_value="state")
            client.token_store.store_oauth_nonce = AsyncMock()

            url = await build_oauth_auth_url(
                client.token_store, INTEGRATION_ID, "https://callback.com"
            )

        assert "nonce=" in url
        client.token_store.store_oauth_nonce.assert_awaited_once()

    async def test_adds_offline_access_when_supported(self):
        client = MCPClient(user_id=USER_ID)

        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config(
            requires_auth=True,
            client_id="cid",
            oauth_scopes=["read"],
        )

        oauth_config = _make_oauth_discovery(
            metadata_overrides={"scopes_supported": ["read", "offline_access"]}
        )

        with (
            patch("app.services.mcp.mcp_oauth.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.mcp_oauth.discover_oauth_config",
                new_callable=AsyncMock,
                return_value=oauth_config,
            ),
            patch("app.services.mcp.mcp_oauth.validate_pkce_support"),
            patch(
                "app.services.mcp.mcp_oauth.PKCEParameters.generate",
                return_value=MagicMock(code_verifier="v", code_challenge="c"),
            ),
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)
            client.token_store.create_oauth_state = AsyncMock(return_value="state")

            url = await build_oauth_auth_url(
                client.token_store, INTEGRATION_ID, "https://callback.com"
            )

        assert "offline_access" in url


# ===========================================================================
# MCPClient handle_oauth_callback Tests
# ===========================================================================


class TestMCPClientHandleOauthCallback:
    async def test_raises_on_invalid_state(self):
        client = MCPClient(user_id=USER_ID)
        client.token_store.verify_oauth_state = AsyncMock(return_value=(False, None))

        with pytest.raises(ValueError, match="Invalid OAuth state"):
            await handle_oauth_callback(
                client.token_store,
                INTEGRATION_ID,
                McpGrant(state="bad_state", code="code"),
                "https://callback.com",
                connect_after_oauth=AsyncMock(),
            )

    async def test_raises_when_integration_not_found(self):
        client = MCPClient(user_id=USER_ID)
        client.token_store.verify_oauth_state = AsyncMock(return_value=(True, "verifier"))

        with patch("app.services.mcp.mcp_oauth.IntegrationResolver") as mock_resolver:
            mock_resolver.resolve = AsyncMock(return_value=None)
            with pytest.raises(ValueError, match="not found"):
                await handle_oauth_callback(
                    client.token_store,
                    INTEGRATION_ID,
                    McpGrant(state="state", code="code"),
                    "https://callback.com",
                    connect_after_oauth=AsyncMock(),
                )

    # test_raises_when_no_token_endpoint was deleted: token_endpoint is required
    # by the SDK OAuthMetadata model, so a discovery result without it can no
    # longer be constructed — enforced by the model, not handle_oauth_callback.

    async def test_raises_when_no_client_id_for_exchange(
        self, monkeypatch: pytest.MonkeyPatch, dcr_get: AsyncMock
    ):
        client = MCPClient(user_id=USER_ID)
        monkeypatch.setattr(
            client.token_store, "verify_oauth_state", AsyncMock(return_value=(True, "verifier"))
        )

        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config(requires_auth=True)

        with (
            patch("app.services.mcp.mcp_oauth.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.mcp_oauth.discover_oauth_config",
                new_callable=AsyncMock,
                return_value=_make_oauth_discovery(),
            ),
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)

            with pytest.raises(ValueError, match="Could not resolve client_id"):
                await handle_oauth_callback(
                    client.token_store,
                    INTEGRATION_ID,
                    McpGrant(state="state", code="code"),
                    "https://callback.com",
                    connect_after_oauth=AsyncMock(),
                )

    async def test_raises_on_token_exchange_error(self):
        client = MCPClient(user_id=USER_ID)
        client.token_store.verify_oauth_state = AsyncMock(return_value=(True, "verifier"))

        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config(requires_auth=True, client_id="cid")

        mock_response = MagicMock()
        mock_response.status_code = 400
        mock_response.json.return_value = {
            "error": "invalid_grant",
            "error_description": "Code expired",
        }
        mock_response.text = "error"

        @asynccontextmanager
        async def fake_http_client():
            mock_http_client = AsyncMock()
            mock_http_client.post = AsyncMock(return_value=mock_response)
            yield mock_http_client

        with (
            patch("app.services.mcp.mcp_oauth.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.mcp_oauth.discover_oauth_config",
                new_callable=AsyncMock,
                return_value=_make_oauth_discovery(),
            ),
            patch(
                "app.services.mcp.mcp_oauth.parse_oauth_error_response",
                return_value={
                    "error": "invalid_grant",
                    "error_description": "Code expired",
                },
            ),
            patch(
                "app.services.mcp.mcp_oauth.mcp_http_client",
                return_value=fake_http_client(),
            ),
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)

            with pytest.raises(ValueError, match="Token exchange failed"):
                await handle_oauth_callback(
                    client.token_store,
                    INTEGRATION_ID,
                    McpGrant(state="state", code="code"),
                    "https://callback.com",
                    connect_after_oauth=AsyncMock(),
                )


# ===========================================================================
# MCPClient _handle_custom_integration_connect Tests
# ===========================================================================


class TestMCPClientHandleCustomIntegrationConnect:
    async def test_indexes_tools_and_subagent(self):
        client = MCPClient(user_id=USER_ID)
        tools: list[BaseTool] = [_mock_tool()]

        with (
            patch(
                "app.services.mcp.mcp_client.derive_integration_namespace",
                return_value="ns::custom",
            ),
            patch(
                "app.services.mcp.mcp_client.index_tools_to_store",
                new_callable=AsyncMock,
            ) as mock_index,
            patch(
                "app.services.mcp.mcp_client.get_catalog_store", new_callable=AsyncMock
            ) as mock_get_store,
        ):
            mock_store = MagicMock()
            mock_get_store.return_value = mock_store

            with patch(
                "app.services.mcp.mcp_client.index_custom_mcp_as_subagent",
                new_callable=AsyncMock,
            ) as mock_subagent:
                await client._handle_custom_integration_connect(
                    INTEGRATION_ID,
                    SERVER_URL,
                    tools,
                    name="My Tool",
                    description="A custom tool",
                )

            mock_index.assert_awaited_once()
            mock_subagent.assert_awaited_once()

    async def test_handles_index_error(self):
        client = MCPClient(user_id=USER_ID)
        tools: list[BaseTool] = [_mock_tool()]

        with (
            patch(
                "app.services.mcp.mcp_client.derive_integration_namespace",
                return_value="ns",
            ),
            patch(
                "app.services.mcp.mcp_client.index_tools_to_store",
                new_callable=AsyncMock,
                side_effect=Exception("Index error"),
            ),
            patch(
                "app.services.mcp.mcp_client.get_catalog_store", new_callable=AsyncMock
            ) as mock_get_store,
        ):
            mock_get_store.side_effect = RuntimeError("Catalog store not available")
            # Should not raise
            await client._handle_custom_integration_connect(INTEGRATION_ID, SERVER_URL, tools)

    async def test_the_indexed_request_carries_the_integrations_identity_verbatim(self):
        """A dropped server_url or tool list indexes a subagent that ranks for nothing and a handoff can never resolve."""
        client = MCPClient(user_id=USER_ID)
        tools: list[BaseTool] = [_mock_tool()]

        with (
            patch(
                "app.services.mcp.mcp_client.derive_integration_namespace",
                return_value="ns::custom",
            ),
            patch("app.services.mcp.mcp_client.index_tools_to_store", new_callable=AsyncMock),
            patch(
                "app.services.mcp.mcp_client.get_catalog_store", new_callable=AsyncMock
            ) as mock_get_store,
        ):
            mock_store = MagicMock()
            mock_get_store.return_value = mock_store

            with patch(
                "app.services.mcp.mcp_client.index_custom_mcp_as_subagent",
                new_callable=AsyncMock,
            ) as mock_subagent:
                await client._handle_custom_integration_connect(
                    INTEGRATION_ID,
                    SERVER_URL,
                    tools,
                    name="My Tool",
                    description="A custom tool",
                )

        mock_subagent.assert_awaited_once()
        assert last_await(mock_subagent).kwargs["store"] is mock_store
        assert last_await(mock_subagent).kwargs["request"] == CustomMcpIndexRequest(
            integration_id=INTEGRATION_ID,
            name="My Tool",
            description="A custom tool",
            tools=tools,
        )

    async def test_an_integration_with_no_description_indexes_an_empty_one(self):
        """A missing description becomes the empty string rather than travelling as None into the embedded text."""
        client = MCPClient(user_id=USER_ID)
        tools: list[BaseTool] = [_mock_tool()]

        with (
            patch(
                "app.services.mcp.mcp_client.derive_integration_namespace",
                return_value="ns::custom",
            ),
            patch("app.services.mcp.mcp_client.index_tools_to_store", new_callable=AsyncMock),
            patch(
                "app.services.mcp.mcp_client.get_catalog_store", new_callable=AsyncMock
            ) as mock_get_store,
        ):
            mock_get_store.return_value = MagicMock()

            with patch(
                "app.services.mcp.mcp_client.index_custom_mcp_as_subagent",
                new_callable=AsyncMock,
            ) as mock_subagent:
                await client._handle_custom_integration_connect(
                    INTEGRATION_ID, SERVER_URL, tools, name="My Tool", description=None
                )

        assert last_await(mock_subagent).kwargs["request"] == CustomMcpIndexRequest(
            integration_id=INTEGRATION_ID,
            name="My Tool",
            description="",
            tools=tools,
        )

    async def test_resolves_name_from_integration_when_not_provided(self):
        client = MCPClient(user_id=USER_ID)
        tools: list[BaseTool] = [_mock_tool()]

        resolved = MagicMock()
        resolved.custom_doc = _custom_doc("Resolved Name", "Resolved Desc")

        with (
            patch(
                "app.services.mcp.mcp_client.derive_integration_namespace",
                return_value="ns",
            ),
            patch(
                "app.services.mcp.mcp_client.index_tools_to_store",
                new_callable=AsyncMock,
            ),
            patch(
                "app.services.mcp.mcp_client.get_catalog_store", new_callable=AsyncMock
            ) as mock_get_store,
            patch("app.services.mcp.mcp_client.IntegrationResolver") as mock_resolver,
        ):
            mock_store = MagicMock()
            mock_get_store.return_value = mock_store
            mock_resolver.resolve = AsyncMock(return_value=resolved)

            with patch(
                "app.services.mcp.mcp_client.index_custom_mcp_as_subagent",
                new_callable=AsyncMock,
            ) as mock_subagent:
                await client._handle_custom_integration_connect(
                    INTEGRATION_ID, SERVER_URL, tools, name=None
                )

            mock_resolver.resolve.assert_awaited_once_with(INTEGRATION_ID)
            mock_subagent.assert_awaited_once()
            call_kwargs = mock_subagent.call_args[1]
            assert call_kwargs["request"].name == "Resolved Name"
            assert call_kwargs["request"].description == "Resolved Desc"

    @pytest.mark.parametrize("resolved", [None, MagicMock(custom_doc=None)])
    async def test_an_integration_with_no_custom_doc_is_skipped_with_the_no_name_warning(
        self, resolved: MagicMock | None
    ):
        client = MCPClient(user_id=USER_ID)

        with (
            patch("app.services.mcp.mcp_client.derive_integration_namespace", return_value="ns"),
            patch("app.services.mcp.mcp_client.index_tools_to_store", new_callable=AsyncMock),
            patch("app.services.mcp.mcp_client.get_catalog_store", new_callable=AsyncMock),
            patch("app.services.mcp.mcp_client.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.mcp_client.index_custom_mcp_as_subagent",
                new_callable=AsyncMock,
            ) as mock_subagent,
            patch("app.services.mcp.mcp_client.log") as mock_log,
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)
            await client._handle_custom_integration_connect(
                INTEGRATION_ID, SERVER_URL, [_mock_tool()], name=None
            )

        mock_subagent.assert_not_awaited()
        assert "no resolved_name" in mock_log.warning.call_args.args[0]


# ===========================================================================
# MCPClient call_tool_on_server - additional branch coverage
# ===========================================================================


class TestMCPClientCallToolOnServerAdditional:
    async def test_call_tool_surfaces_server_error_flag(self, monkeypatch: pytest.MonkeyPatch):
        """A tool result flagged isError comes back with the flag intact."""
        client = MCPClient(user_id=USER_ID)
        mock_base = MagicMock()
        mock_session = AsyncMock()
        mock_session.call_tool = AsyncMock(
            return_value=CallToolResult(
                content=[TextContent(type="text", text="boom")], isError=True
            )
        )
        mock_base.get_session = MagicMock(return_value=mock_session)
        client._clients[INTEGRATION_ID] = mock_base
        client._tools[INTEGRATION_ID] = [_mock_tool()]

        monkeypatch.setattr(
            server_routing,
            "_find_integration_id_by_server_url",
            AsyncMock(return_value=INTEGRATION_ID),
        )
        monkeypatch.setattr(
            client, "ensure_connected", AsyncMock(return_value=[make_mcp_tool("test_tool")])
        )

        result = await call_tool_on_server(client, SERVER_URL, "test_tool", {"arg": "val"})
        assert result.isError is True
        assert isinstance(result.content[0], TextContent)
        assert result.content[0].text == "boom"


class TestMCPClientDoConnectSSRF:
    """The connect path must run the real SSRF guard (no autouse mock here).

    Regression fence for the connect-time DNS-rebinding re-check: a config whose
    server_url points at the cloud-metadata / a private address must be refused
    *before* any MCP client is constructed or any outbound connection is made.
    """

    @patch("app.services.mcp.mcp_client.BaseMCPClient")
    @patch("app.services.mcp.mcp_client.IntegrationResolver")
    async def test_private_server_url_blocked_before_connect(
        self, mock_resolver, mock_base_client_cls
    ):
        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config(server_url="https://169.254.169.254/mcp")
        resolved.source = "platform"
        resolved.custom_doc = None
        mock_resolver.resolve = AsyncMock(return_value=resolved)

        client = MCPClient(user_id=USER_ID)

        with pytest.raises(ValueError, match="link-local"):
            await client._do_connect(INTEGRATION_ID)

        # The guard fired first: no outbound MCP client was ever built.
        mock_base_client_cls.assert_not_called()

    @patch("app.services.mcp.mcp_client.BaseMCPClient")
    @patch("app.services.mcp.mcp_client.IntegrationResolver")
    async def test_loopback_server_url_blocked_before_connect_on_gaia_cloud(
        self, mock_resolver, mock_base_client_cls, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(settings, "ENV", "production")
        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config(server_url="https://127.0.0.1:8000/mcp")
        resolved.source = "platform"
        resolved.custom_doc = None
        mock_resolver.resolve = AsyncMock(return_value=resolved)

        client = MCPClient(user_id=USER_ID)

        with pytest.raises(ValueError, match="non-public"):
            await client._do_connect(INTEGRATION_ID)

        mock_base_client_cls.assert_not_called()

    @patch("app.services.mcp.mcp_client.BaseMCPClient")
    async def test_a_selfhost_instance_dials_a_server_on_its_own_network(
        self, mock_base_client_cls, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(settings, "ENV", "selfhost")
        mock_base_client_cls.return_value = AsyncMock()
        client = MCPClient(user_id=USER_ID)
        mcp_config = _make_mcp_config(server_url="http://127.0.0.1:8931/mcp")

        config = {"mcpServers": {INTEGRATION_ID: {"url": mcp_config.server_url}}}
        with patch.object(client, "_build_config", new_callable=AsyncMock, return_value=config):
            await client._open_session(INTEGRATION_ID, mcp_config)

        mock_base_client_cls.assert_called_once()


class TestProbeMcpConnectionSSRF:
    """probe_mcp_connection must run the real SSRF guard before probing."""

    @patch("app.services.mcp.oauth_discovery.extract_auth_challenge", new_callable=AsyncMock)
    async def test_private_url_is_refused_without_probing(self, mock_extract):
        result = await probe_mcp_connection("https://169.254.169.254/mcp")

        # The guard rejected it: surfaced as an error, and no outbound probe ran.
        assert result["auth_type"] == "unknown"
        assert result["requires_auth"] is False
        assert "error" in result
        mock_extract.assert_not_awaited()

    @pytest.mark.parametrize(("env", "probed"), [("selfhost", True), ("production", False)])
    @patch("app.services.mcp.oauth_discovery.extract_auth_challenge", new_callable=AsyncMock)
    async def test_a_lan_server_is_probed_only_where_the_deployment_allows_private_endpoints(
        self, mock_extract: AsyncMock, monkeypatch: pytest.MonkeyPatch, env: str, probed: bool
    ) -> None:
        monkeypatch.setattr(settings, "ENV", env)
        mock_extract.return_value = {}

        result = await probe_mcp_connection("http://10.0.0.5/mcp")

        assert ("error" not in result) is probed
        assert mock_extract.await_args_list == (
            [((("http://10.0.0.5/mcp",), {}))] if probed else []
        )


# Mutation-hardening: exact assertions on log writes, dict-key writes,
# outbound HTTP args, and raised exceptions.


def _make_id_token(payload: dict[str, Any]) -> str:
    """Build an unsigned JWT whose payload decodes exactly like a real id_token."""

    def b64(part: bytes) -> str:
        return base64.urlsafe_b64encode(part).decode().rstrip("=")

    header = b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    body = b64(json.dumps(payload).encode())
    return f"{header}.{body}.sig"


def _fake_http_client(post_mock: AsyncMock):
    @asynccontextmanager
    async def _ctx():
        mock_http_client = AsyncMock()
        mock_http_client.post = post_mock
        yield mock_http_client

    return _ctx


def _ok_response(body: dict[str, Any]) -> MagicMock:
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = body
    return response


class TestStampToolMetadataExact:
    def test_ui_tool_gets_server_url_and_every_tool_gets_integration_id_and_server_identity(self):
        ui_tool = _mock_tool("ui_tool", "UI desc")
        ui_tool.metadata = {"mcp_ui": {"csp": "default-src 'self'"}}
        plain_tool = _mock_tool("plain_tool", "Plain desc")
        plain_tool.metadata = None

        stamp_tool_metadata([ui_tool, plain_tool], INTEGRATION_ID, SERVER_URL, "PostHog")

        assert ui_tool.metadata == {
            "mcp_ui": {"csp": "default-src 'self'"},
            "mcp_server_url": SERVER_URL,
            "integration_id": INTEGRATION_ID,
            "mcp_server_name": "ui_tool",
            "mcp_server_description": "UI desc",
            "mcp_source_name": "PostHog",
        }
        assert plain_tool.metadata == {
            "integration_id": INTEGRATION_ID,
            "mcp_server_name": "plain_tool",
            "mcp_server_description": "Plain desc",
            "mcp_source_name": "PostHog",
        }

    def test_non_ui_tool_never_gets_server_url(self):
        tool = _mock_tool()
        tool.metadata = {}

        stamp_tool_metadata([tool], INTEGRATION_ID, SERVER_URL, "PostHog")

        assert "mcp_server_url" not in tool.metadata


class TestOpenSessionExact:
    async def test_device_transport_delegates_to_device_client_and_skips_ssrf_check(self):
        client = MCPClient(user_id=USER_ID)
        mcp_config = _make_mcp_config(
            server_url="device://dev-1/filesystem", transport=DEVICE_TRANSPORT
        )
        device_client = AsyncMock()
        with (
            patch.object(
                client, "_build_device_client", new_callable=AsyncMock, return_value=device_client
            ) as mock_build_device,
            patch(
                "app.services.mcp.mcp_client.assert_endpoint_url_allowed", new_callable=AsyncMock
            ) as mock_ssrf,
            patch("app.services.mcp.mcp_client.log") as mock_log,
        ):
            result = await client._open_session(INTEGRATION_ID, mcp_config)

        assert result is device_client
        mock_build_device.assert_awaited_once_with(INTEGRATION_ID, mcp_config)
        mock_ssrf.assert_not_awaited()
        mock_log.info.assert_called_once_with(
            f"{LogTag.MCP} Opening device-tunnel MCP session", integration_id=INTEGRATION_ID
        )

    async def test_http_path_validates_url_then_builds_config_then_opens_session(self):
        client = MCPClient(user_id=USER_ID)
        mcp_config = _make_mcp_config()
        config = {"mcpServers": {INTEGRATION_ID: {"url": SERVER_URL}}}
        base_client = AsyncMock()

        call_order: list[str] = []

        async def _record_ssrf(url: str, *, allow_private: bool) -> None:
            call_order.append("ssrf")

        async def _record_build(iid: str, cfg: MCPConfig) -> dict[str, Any]:
            call_order.append("build_config")
            return config

        with (
            patch(
                "app.services.mcp.mcp_client.assert_endpoint_url_allowed",
                new_callable=AsyncMock,
                side_effect=_record_ssrf,
            ),
            patch.object(client, "_build_config", side_effect=_record_build),
            patch.object(client, "_sanitize_config", return_value={"sanitized": True}),
            patch(
                "app.services.mcp.mcp_client.BaseMCPClient", return_value=base_client
            ) as mock_cls,
            patch("app.services.mcp.mcp_client.log") as mock_log,
        ):
            result = await client._open_session(INTEGRATION_ID, mcp_config)

        assert result is base_client
        # The DNS-rebinding re-check must run before _build_config (which can do outbound I/O).
        assert call_order == ["ssrf", "build_config"]
        mock_cls.assert_called_once_with(config)
        base_client.create_session.assert_awaited_once_with(INTEGRATION_ID)
        mock_log.info.assert_any_call(
            f"{LogTag.MCP} Starting connection to MCP server",
            integration_id=INTEGRATION_ID,
            config={"sanitized": True},
        )


class TestConvertToolsSafeExact:
    async def test_success_returns_raw_tools_and_logs_exact_count(self):
        client = MCPClient(user_id=USER_ID)
        tools: list[BaseTool] = [_mock_tool("a"), _mock_tool("b")]
        adapter = AsyncMock()
        adapter.create_tools = AsyncMock(return_value=tools)
        fake_client = AsyncMock()
        with (
            patch("app.services.mcp.mcp_client.ResilientLangChainAdapter", return_value=adapter),
            patch("app.services.mcp.mcp_client.log") as mock_log,
        ):
            result = await client._convert_tools_safe(fake_client, INTEGRATION_ID)

        assert result is tools
        adapter.create_tools.assert_awaited_once_with(fake_client)
        fake_client.close_all_sessions.assert_not_awaited()
        mock_log.info.assert_any_call(
            f"{LogTag.MCP} Successfully converted tools to LangChain format",
            integration_id=INTEGRATION_ID,
            raw_tools_count=2,
        )

    async def test_failure_closes_sessions_and_reraises_original_exception(self):
        client = MCPClient(user_id=USER_ID)
        err = RuntimeError("Schema error")
        adapter = AsyncMock()
        adapter.create_tools = AsyncMock(side_effect=err)
        fake_client = AsyncMock()
        with (
            patch("app.services.mcp.mcp_client.ResilientLangChainAdapter", return_value=adapter),
            patch("app.services.mcp.mcp_client.log"),
        ):
            with pytest.raises(RuntimeError) as exc_info:
                await client._convert_tools_safe(fake_client, INTEGRATION_ID)

        assert exc_info.value is err
        fake_client.close_all_sessions.assert_awaited_once_with()

    async def test_close_failure_logs_warning_and_still_reraises_original(self):
        client = MCPClient(user_id=USER_ID)
        err = RuntimeError("Schema error")
        close_err = RuntimeError("close boom")
        adapter = AsyncMock()
        adapter.create_tools = AsyncMock(side_effect=err)
        fake_client = AsyncMock()
        fake_client.close_all_sessions = AsyncMock(side_effect=close_err)
        with (
            patch("app.services.mcp.mcp_client.ResilientLangChainAdapter", return_value=adapter),
            patch("app.services.mcp.mcp_client.log") as mock_log,
        ):
            with pytest.raises(RuntimeError) as exc_info:
                await client._convert_tools_safe(fake_client, INTEGRATION_ID)

        assert exc_info.value is err
        mock_log.warning.assert_called_once_with(
            f"{LogTag.MCP} Failed to close leaked session",
            integration_id=INTEGRATION_ID,
            error="close boom",
            error_type="RuntimeError",
        )


class TestMakeCallbacksExact:
    async def test_evict_callback_pops_dicts_closes_stale_client_and_logs_iid(self):
        client = MCPClient(user_id=USER_ID)
        stale_client = AsyncMock()
        client._clients[INTEGRATION_ID] = stale_client
        client._tools[INTEGRATION_ID] = [_mock_tool()]

        with (
            patch.object(client, "_safe_close_client", new_callable=AsyncMock) as mock_close,
            patch("app.services.mcp.mcp_client._spawn_background") as mock_spawn,
            patch("app.services.mcp.mcp_client.log") as mock_log,
        ):
            callback = client._make_evict_callback(INTEGRATION_ID)
            callback()

        assert INTEGRATION_ID not in client._clients
        assert INTEGRATION_ID not in client._tools
        coro_arg, label = mock_spawn.call_args[0]
        assert label == f"evict_close_{INTEGRATION_ID}"
        await coro_arg  # drain the never-awaited close coroutine
        mock_close.assert_awaited_once_with(stale_client)
        mock_log.info.assert_called_once_with(
            f"{LogTag.MCP} Evicted stale session after connection error", iid=INTEGRATION_ID
        )

    async def test_evict_callback_without_stale_client_spawns_nothing(self):
        client = MCPClient(user_id=USER_ID)
        client._tools[INTEGRATION_ID] = [_mock_tool()]

        with (
            patch("app.services.mcp.mcp_client._spawn_background") as mock_spawn,
            patch("app.services.mcp.mcp_client.log"),
        ):
            client._make_evict_callback(INTEGRATION_ID)()

        assert INTEGRATION_ID not in client._tools
        mock_spawn.assert_not_called()

    async def test_evicting_an_integration_that_was_never_cached_is_a_no_op(self) -> None:
        """A concurrent eviction may have already emptied both caches; popping without a default would raise inside the error handler."""
        client = MCPClient(user_id=USER_ID)

        with (
            patch("app.services.mcp.mcp_client._spawn_background") as mock_spawn,
            patch("app.services.mcp.mcp_client.log"),
        ):
            client._make_evict_callback(INTEGRATION_ID)()

        mock_spawn.assert_not_called()

    async def test_reconnect_callback_delegates_with_exact_args_and_result(self):
        client = MCPClient(user_id=USER_ID)
        sentinel = object()
        with patch.object(
            client, "reconnect_and_call", new_callable=AsyncMock, return_value=sentinel
        ) as mock_rec:
            callback = client._make_reconnect_callback(INTEGRATION_ID)
            result = await callback("my_tool", {"k": "v"})

        mock_rec.assert_awaited_once_with(INTEGRATION_ID, "my_tool", {"k": "v"})
        assert result is sentinel


def _stamped_tool(
    name: str,
    description: str = "A test tool",
    source_name: str = "PostHog",
    integration_id: str = INTEGRATION_ID,
) -> MagicMock:
    tool = _mock_tool(name, description)
    stamp_tool_metadata([tool], integration_id, SERVER_URL, source_name)
    return tool


class TestRecordConnectionExact:
    async def test_unauthenticated_server_records_its_record_and_the_connected_status(self):
        client = MCPClient(user_id=USER_ID)
        client.token_store.store_unauthenticated = AsyncMock()

        with (
            patch(
                "app.services.mcp.mcp_client.update_user_integration_status",
                new_callable=AsyncMock,
            ) as mock_status,
            patch("app.services.mcp.mcp_client.record_read", new_callable=AsyncMock),
            patch("app.services.mcp.mcp_client.log") as mock_log,
        ):
            await client._record_connection(_make_mcp_config(), INTEGRATION_ID)

        client.token_store.store_unauthenticated.assert_awaited_once_with(INTEGRATION_ID)
        mock_status.assert_awaited_once_with(USER_ID, INTEGRATION_ID, "connected")
        ok_labels = [
            call.kwargs["label"]
            for call in mock_log.info.call_args_list
            if "post-connect task ok" in call.args[0]
        ]
        assert ok_labels == [
            "store_unauthenticated",
            "update_status_connected",
            "clear_connect_failed",
        ]

    async def test_a_connect_that_succeeds_clears_only_an_earlier_failed_connect(self):
        client = MCPClient(user_id=USER_ID)
        with (
            patch(
                "app.services.mcp.mcp_client.update_user_integration_status",
                new_callable=AsyncMock,
            ),
            patch("app.services.mcp.mcp_client.record_read", new_callable=AsyncMock) as recorded,
        ):
            await client._record_connection(_make_mcp_config(requires_auth=True), INTEGRATION_ID)

        recorded.assert_awaited_once_with(
            USER_ID, INTEGRATION_ID, None, only_from=ReadIssue.CONNECT_FAILED
        )

    async def test_failing_write_logs_warning_with_its_label_only(self):
        client = MCPClient(user_id=USER_ID)

        with (
            patch(
                "app.services.mcp.mcp_client.update_user_integration_status",
                new_callable=AsyncMock,
                side_effect=Exception("status write failed"),
            ),
            patch("app.services.mcp.mcp_client.record_read", new_callable=AsyncMock),
            patch("app.services.mcp.mcp_client.log") as mock_log,
        ):
            await client._record_connection(_make_mcp_config(requires_auth=True), INTEGRATION_ID)

        mock_log.warning.assert_called_once_with(
            f"{LogTag.MCP} post-connect task failed",
            integration_id=INTEGRATION_ID,
            label="update_status_connected",
            error="status write failed",
            error_type="Exception",
        )


class TestPersistAndIndexToolsExact:
    @pytest.fixture(autouse=True)
    def no_running_setup(self) -> Iterator[None]:
        """Run each test as a connect outside OAuth: no tools setup is running, so storing only re-announces."""
        with patch(
            "app.services.mcp.mcp_client.publish_tools_setup", AsyncMock(return_value=False)
        ):
            yield

    def _resolved(self) -> MagicMock:
        resolved = MagicMock()
        resolved.source = "platform"
        resolved.custom_doc = None
        return resolved

    async def test_stores_server_names_indexes_busts_the_user_caches_then_announces(self):
        """The table is shared by every user, so it holds the server's names, never one user's prefixed ones."""
        client = MCPClient(user_id=USER_ID)
        order: list[str] = []
        client._index_platform_mcp_tools = AsyncMock(side_effect=lambda *_: order.append("index"))
        tool = _stamped_tool("search", "Search events.")
        tool.name = "posthog_search"

        with (
            patch(
                "app.services.mcp.mcp_client.store_mcp_tools",
                new_callable=AsyncMock,
                side_effect=lambda *_: order.append("store"),
            ) as mock_store_tools,
            patch(
                "app.services.mcp.mcp_client.invalidate_user_integration_caches",
                new_callable=AsyncMock,
                side_effect=lambda *_: order.append("invalidate"),
            ) as mock_invalidate,
            patch(
                "app.services.mcp.mcp_client.announce_integration_changed",
                new_callable=AsyncMock,
                side_effect=lambda *_: order.append("announce"),
            ) as mock_announce,
            patch("app.services.mcp.mcp_client.log"),
        ):
            await client._persist_and_index_tools(
                self._resolved(), _make_mcp_config(), INTEGRATION_ID, [tool]
            )

        mock_store_tools.assert_awaited_once_with(
            INTEGRATION_ID, [{"name": "search", "description": "Search events."}]
        )
        client._index_platform_mcp_tools.assert_awaited_once_with(INTEGRATION_ID, [tool])
        mock_invalidate.assert_awaited_once_with(USER_ID)
        mock_announce.assert_awaited_once_with(USER_ID, INTEGRATION_ID)
        assert order[-2:] == ["invalidate", "announce"]

    @pytest.mark.parametrize(
        ("integration_id", "pointed_to"), [("stripe-mcp", ["stripe-mcp"]), ("posthog", [])]
    )
    async def test_a_catalog_server_becomes_findable_when_it_is_connected(
        self, integration_id: str, pointed_to: list[str]
    ):
        """PostHog's pointer is seeded at boot, so connecting it adds none."""
        index = AsyncMock()
        with (
            patch("app.services.mcp.mcp_client.index_tools_to_store", new_callable=AsyncMock),
            patch(
                "app.services.mcp.mcp_client.get_catalog_store", new_callable=AsyncMock
            ) as get_store,
            patch("app.services.mcp.mcp_client.index_custom_mcp_as_subagent", index),
        ):
            await MCPClient(user_id=USER_ID)._index_platform_mcp_tools(
                integration_id, [_stamped_tool("search", "Search.")]
            )

        requests = [call.kwargs["request"] for call in index.await_args_list]
        assert [request.integration_id for request in requests] == pointed_to
        assert all(request.name == "Stripe" and request.tools for request in requests)
        assert all(
            call.kwargs["store"] is get_store.return_value and call.kwargs["request"].description
            for call in index.await_args_list
        )

    async def test_a_connect_after_oauth_ends_its_running_setup_instead_of_re_announcing(self):
        client = MCPClient(user_id=USER_ID)
        client._index_platform_mcp_tools = AsyncMock()
        publish = AsyncMock(return_value=True)
        with (
            patch("app.services.mcp.mcp_client.publish_tools_setup", publish),
            patch("app.services.mcp.mcp_client.store_mcp_tools", new_callable=AsyncMock),
            patch(
                "app.services.mcp.mcp_client.invalidate_user_integration_caches",
                new_callable=AsyncMock,
            ),
            patch(
                "app.services.mcp.mcp_client.announce_integration_changed", new_callable=AsyncMock
            ) as mock_announce,
            patch("app.services.mcp.mcp_client.log"),
        ):
            await client._persist_and_index_tools(
                self._resolved(), _make_mcp_config(), INTEGRATION_ID, []
            )

        publish.assert_awaited_once_with(
            USER_ID, INTEGRATION_ID, ToolsSetup.READY, only_from=ToolsSetup.RUNNING
        )
        mock_announce.assert_not_awaited()

    async def test_custom_integration_routes_to_custom_handler_with_doc_fields(self):
        resolved = MagicMock()
        resolved.source = "custom"
        resolved.custom_doc = _custom_doc("Custom Name", "Custom Desc")
        client = MCPClient(user_id=USER_ID)
        client._handle_custom_integration_connect = AsyncMock()
        tools: list[BaseTool] = [_stamped_tool("t1")]

        with (
            patch("app.services.mcp.mcp_client.store_mcp_tools", new_callable=AsyncMock),
            patch(
                "app.services.mcp.mcp_client.invalidate_user_integration_caches",
                new_callable=AsyncMock,
            ),
            # The announce publishes on the real websocket bus, bound to another test's loop.
            patch(
                "app.services.mcp.mcp_client.announce_integration_changed", new_callable=AsyncMock
            ),
            patch("app.services.mcp.mcp_client.log") as mock_log,
        ):
            await client._persist_and_index_tools(
                resolved, _make_mcp_config(server_url=SERVER_URL), INTEGRATION_ID, tools
            )

        client._handle_custom_integration_connect.assert_awaited_once_with(
            INTEGRATION_ID, SERVER_URL, tools, name="Custom Name", description="Custom Desc"
        )
        ok_labels = [
            call.kwargs["label"]
            for call in mock_log.info.call_args_list
            if "post-connect task ok" in call.args[0]
        ]
        assert ok_labels == ["store_tools_postgres", "index_custom_catalog"]

    @pytest.mark.parametrize(
        ("source", "label"),
        [
            ("custom", "index_custom_catalog"),
            ("platform", "index_platform_catalog"),
            ("Custom", "index_platform_catalog"),
        ],
    )
    async def test_only_the_exact_custom_source_takes_the_custom_index_path(
        self, monkeypatch: pytest.MonkeyPatch, source: str, label: str
    ) -> None:
        """The source picks which pgvector namespace the tools index into; getting it wrong hides a user's own server from retrieval."""
        resolved = self._resolved()
        resolved.source = source
        client = MCPClient(user_id=USER_ID)
        monkeypatch.setattr(client, "_handle_custom_integration_connect", AsyncMock())
        monkeypatch.setattr(client, "_index_platform_mcp_tools", AsyncMock())

        with (
            patch("app.services.mcp.mcp_client.store_mcp_tools", new_callable=AsyncMock),
            patch(
                "app.services.mcp.mcp_client.invalidate_user_integration_caches",
                new_callable=AsyncMock,
            ),
            patch(
                "app.services.mcp.mcp_client.announce_integration_changed", new_callable=AsyncMock
            ),
            patch("app.services.mcp.mcp_client.log") as mock_log,
        ):
            await client._persist_and_index_tools(
                resolved, _make_mcp_config(), INTEGRATION_ID, [_stamped_tool("t1")]
            )

        ok_labels = [
            call.kwargs["label"]
            for call in mock_log.info.call_args_list
            if "post-connect task ok" in call.args[0]
        ]
        assert ok_labels == ["store_tools_postgres", label]


class TestHandleConnectFailureExact:
    @pytest.fixture(autouse=True)
    def _connected_before(self, monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
        """Say the integration had connected, so a credential that stops working reads as expired."""
        connected_before = AsyncMock(return_value=True)
        monkeypatch.setattr(user_integration_repository, "has_connected_before", connected_before)
        return connected_before

    async def test_missing_oauth_token_marks_the_sign_in_expired_without_deleting_credentials(
        self,
        monkeypatch: pytest.MonkeyPatch,
        _connected_before: AsyncMock,
    ) -> None:
        client = MCPClient(user_id=USER_ID)
        monkeypatch.setattr(client.token_store, "get_bearer_token", AsyncMock(return_value=None))
        monkeypatch.setattr(client.token_store, "get_oauth_token", AsyncMock(return_value=None))
        monkeypatch.setattr(client.token_store, "has_refresh_token", AsyncMock(return_value=False))
        monkeypatch.setattr(client.token_store, "get_credential", AsyncMock(return_value=None))
        mcp_config = _make_mcp_config(requires_auth=True)

        with (
            patch(
                "app.services.mcp.mcp_client.update_user_integration_status",
                new_callable=AsyncMock,
            ) as update_status,
            patch.object(client, "_reset_to_disconnected", new_callable=AsyncMock) as reset,
            patch("app.services.mcp.mcp_client.log") as mock_log,
        ):
            with pytest.raises(ValueError, match="OAuth authorization required") as exc_info:
                await client._build_config(INTEGRATION_ID, mcp_config)

            await client._handle_connect_failure(exc_info.value, INTEGRATION_ID, mcp_config)

        assert str(exc_info.value) == (
            f"No valid token for {INTEGRATION_ID}. "
            "OAuth authorization required - user must complete the OAuth flow."
        )
        update_status.assert_awaited_once_with(USER_ID, INTEGRATION_ID, "expired")
        _connected_before.assert_awaited_once_with(USER_ID, INTEGRATION_ID)
        reset.assert_not_awaited()
        mock_log.warning.assert_any_call(
            f"{LogTag.MCP} OAuth authorization required for",
            integration_id=INTEGRATION_ID,
            user_id=USER_ID,
        )

    async def test_retained_refresh_token_keeps_saved_status_on_transient_failure(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A stored refresh token keeps the saved status on transient failure."""
        client = MCPClient(user_id=USER_ID)
        has_refresh_token = AsyncMock(return_value=True)
        monkeypatch.setattr(client.token_store, "has_refresh_token", has_refresh_token)
        mcp_config = _make_mcp_config(requires_auth=True)

        with (
            patch(
                "app.services.mcp.mcp_client.update_user_integration_status",
                new_callable=AsyncMock,
            ) as update_status,
            patch.object(client, "_reset_to_disconnected", new_callable=AsyncMock) as reset,
            patch("app.services.mcp.mcp_client.log") as mock_log,
        ):
            err = MCPAuthorizationRequiredError(INTEGRATION_ID)
            result = await client._handle_connect_failure(err, INTEGRATION_ID, mcp_config)

        assert result is None
        update_status.assert_not_awaited()
        reset.assert_not_awaited()
        has_refresh_token.assert_awaited_once_with(INTEGRATION_ID)
        mock_log.warning.assert_called_once_with(
            f"{LogTag.MCP} OAuth token unavailable but refresh retained for",
            integration_id=INTEGRATION_ID,
            user_id=USER_ID,
        )

    async def test_step_up_raises_with_parsed_scopes_and_original_cause(self):
        client = MCPClient(user_id=USER_ID)
        err = ValueError('403 insufficient_scope scope="read write"')
        with patch("app.services.mcp.mcp_client.log"):
            with pytest.raises(StepUpAuthRequiredError) as exc_info:
                await client._handle_connect_failure(err, INTEGRATION_ID, _make_mcp_config())

        assert exc_info.value.integration_id == INTEGRATION_ID
        assert exc_info.value.required_scopes == ["read", "write"]
        assert exc_info.value.__cause__ is err

    async def test_transient_failure_keeps_connected_status_and_warns_exactly_once(self):
        client = MCPClient(user_id=USER_ID)
        client._reset_to_disconnected = AsyncMock()
        err = RuntimeError("connection reset by peer")
        with patch("app.services.mcp.mcp_client.log") as mock_log:
            result = await client._handle_connect_failure(err, INTEGRATION_ID, _make_mcp_config())

        assert result is None
        client._reset_to_disconnected.assert_not_awaited()
        mock_log.set_ns.assert_called_once_with(
            "mcp",
            operation="connect",
            server_id=INTEGRATION_ID,
            success=False,
            error_type="RuntimeError",
        )
        mock_log.error.assert_any_call(
            f"{LogTag.MCP} Failed to connect to MCP",
            integration_id=INTEGRATION_ID,
            error="connection reset by peer",
            error_type="RuntimeError",
        )
        mock_log.warning.assert_called_once_with(
            f"{LogTag.MCP} Connect failed with the sign-in intact — keeping its status, "
            "recording it as unreadable",
            integration_id=INTEGRATION_ID,
            error="connection reset by peer",
            error_type="RuntimeError",
        )

    async def test_a_failed_connect_that_is_no_sign_in_problem_records_the_app_unreadable(self):
        """Seen live: connecting Manicule raised KeyError, logged as transient, and nothing recorded it."""
        client = MCPClient(user_id=USER_ID)
        client._reset_to_disconnected = AsyncMock()
        with (
            patch("app.services.mcp.mcp_client.record_read", new_callable=AsyncMock) as recorded,
            patch("app.services.mcp.mcp_client.log"),
        ):
            await client._handle_connect_failure(
                KeyError("shopping_search"), INTEGRATION_ID, _make_mcp_config()
            )

        recorded.assert_awaited_once_with(USER_ID, INTEGRATION_ID, ReadIssue.CONNECT_FAILED)

    async def test_a_failed_status_write_never_hides_the_connects_own_failure(self):
        """Review: a repository error replaced the connect error its callers handle."""
        client = MCPClient(user_id=USER_ID)
        client._reset_to_disconnected = AsyncMock()
        connect_failure = KeyError("shopping_search")
        with (
            patch(
                "app.services.mcp.mcp_client.record_read",
                new_callable=AsyncMock,
                side_effect=RepositoryError("database is down"),
            ),
            patch("app.services.mcp.mcp_client.log"),
            pytest.raises(KeyError) as raised,
        ):
            await client._handle_connect_failure(
                connect_failure, INTEGRATION_ID, _make_mcp_config()
            )

        assert raised.value is connect_failure
        assert raised.value.__notes__ == [
            "recording the failed connect also failed: database is down"
        ]

    async def test_terminal_auth_failure_expires_the_sign_in_and_says_so(self):
        """A dead credential reaches every caller as a sign-in error, so the brief says reconnect."""
        client = MCPClient(user_id=USER_ID)
        client._reset_to_disconnected = AsyncMock()
        err = RuntimeError("invalid_grant: token revoked")
        with (
            patch("app.services.mcp.mcp_client.log") as mock_log,
            pytest.raises(MCPAuthorizationRequiredError) as raised,
        ):
            await client._handle_connect_failure(err, INTEGRATION_ID, _make_mcp_config())

        assert raised.value.__cause__ is err
        assert str(raised.value) == str(MCPAuthorizationRequiredError(INTEGRATION_ID))
        client._reset_to_disconnected.assert_awaited_once_with(INTEGRATION_ID, status="expired")
        mock_log.warning.assert_not_called()

    async def test_a_dead_credential_that_never_connected_reads_as_never_set_up(
        self, _connected_before: AsyncMock
    ):
        _connected_before.return_value = False
        client = MCPClient(user_id=USER_ID)
        with (
            patch.object(client, "_reset_to_disconnected", AsyncMock()) as reset,
            patch("app.services.mcp.mcp_client.log"),
            pytest.raises(MCPAuthorizationRequiredError),
        ):
            await client._handle_connect_failure(
                RuntimeError("invalid_grant"), INTEGRATION_ID, _make_mcp_config()
            )

        _connected_before.assert_awaited_once_with(USER_ID, INTEGRATION_ID)
        reset.assert_awaited_once_with(INTEGRATION_ID, status="created")

    async def test_auth_error_refreshes_token_and_retries_connect_once(self):
        client = MCPClient(user_id=USER_ID)
        mcp_config = _make_mcp_config(requires_auth=True)
        retried_tools = [_mock_tool("retry_tool")]
        client.refresh_oauth_grant = AsyncMock(return_value=True)
        client._do_connect = AsyncMock(return_value=retried_tools)
        err = RuntimeError("401 Unauthorized from server")

        with patch("app.services.mcp.mcp_client.log"):
            result = await client._handle_connect_failure(err, INTEGRATION_ID, mcp_config)

        assert result is retried_tools
        client.refresh_oauth_grant.assert_awaited_once_with(INTEGRATION_ID, mcp_config)
        client._do_connect.assert_awaited_once_with(INTEGRATION_ID)
        assert client._refresh_attempts == set()

    async def test_failed_refresh_warns_then_resets_on_terminal_error(self):
        client = MCPClient(user_id=USER_ID)
        mcp_config = _make_mcp_config(requires_auth=True)
        client.refresh_oauth_grant = AsyncMock(return_value=False)
        client._reset_to_disconnected = AsyncMock()
        err = RuntimeError("401 invalid_grant")

        with (
            patch("app.services.mcp.mcp_client.log") as mock_log,
            pytest.raises(MCPAuthorizationRequiredError),
        ):
            await client._handle_connect_failure(err, INTEGRATION_ID, mcp_config)

        mock_log.warning.assert_any_call(
            f"{LogTag.MCP} Token refresh failed, user may need to re-authorize",
            integration_id=INTEGRATION_ID,
            error="401 invalid_grant",
            error_type="RuntimeError",
        )
        client._reset_to_disconnected.assert_awaited_once_with(INTEGRATION_ID, status="expired")


class TestSmallOauthHelpersExact:
    def test_scopes_are_joined_by_a_single_space(self) -> None:
        """RFC 6749 scope is space-delimited; any other separator makes the whole string one unknown scope."""
        oauth_config = _make_oauth_discovery(
            metadata_overrides={"scopes_supported": ["read", "write", "offline_access"]}
        )

        with patch("app.services.mcp.mcp_oauth.log"):
            scope_str = _build_oauth_scope_string(
                INTEGRATION_ID,
                _make_mcp_config(oauth_scopes=["read", "write"]),
                oauth_config,
                None,
            )

        assert scope_str == "read write offline_access"

    async def test_the_dcr_fallback_is_asked_for_this_integration_and_redirect(
        self, monkeypatch: pytest.MonkeyPatch, dcr_get: AsyncMock
    ) -> None:
        """A dropped redirect_uri registers a client the auth server will then refuse to redirect back to."""
        client = MCPClient(user_id=USER_ID)
        oauth_config = _make_oauth_discovery(
            metadata_overrides={"registration_endpoint": "https://auth.example.com/register"}
        )

        with (
            patch(
                "app.services.mcp.mcp_oauth._register_client",
                new_callable=AsyncMock,
                return_value="dcr_client",
            ) as register,
            patch("app.services.mcp.mcp_oauth.log"),
        ):
            client_id = await _obtain_auth_client_id(
                client.token_store,
                INTEGRATION_ID,
                _make_mcp_config(requires_auth=True),
                oauth_config,
                "https://myapp.com/callback",
            )

        assert client_id == "dcr_client"
        register.assert_awaited_once_with(
            client.token_store,
            INTEGRATION_ID,
            oauth_config.as_metadata,
            "https://myapp.com/callback",
        )


class TestConnectFailureClassification:
    """Both decisions string-match the provider's error text; a marker that stops matching turns a recoverable 401 into a dead integration, or vice versa."""

    @pytest.fixture(autouse=True)
    def _connected_before(self, monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
        """Say the integration had connected, so a credential that stops working reads as expired."""
        connected_before = AsyncMock(return_value=True)
        monkeypatch.setattr(user_integration_repository, "has_connected_before", connected_before)
        return connected_before

    @staticmethod
    def _client(
        monkeypatch: pytest.MonkeyPatch, *, refresh_succeeds: bool = False
    ) -> tuple[MCPClient, AsyncMock, AsyncMock]:
        """Client whose refresh and reset are mocks, returned alongside it for assertions."""
        client = MCPClient(user_id=USER_ID)
        try_refresh = AsyncMock(return_value=refresh_succeeds)
        reset = AsyncMock()
        monkeypatch.setattr(client, "refresh_oauth_grant", try_refresh)
        monkeypatch.setattr(client, "_reset_to_disconnected", reset)
        return client, try_refresh, reset

    @pytest.mark.parametrize(
        "message",
        [
            # Status codes alone — no prose, so the code tuple is the only
            # clause that can match each of them.
            "server returned 401",
            "server returned 405",
            "server returned 403",
            # Prose alone — no status code in the string.
            "server said unauthorized",
            "server said method not allowed",
        ],
    )
    async def test_each_auth_marker_earns_one_refresh_attempt(
        self, monkeypatch: pytest.MonkeyPatch, message: str
    ) -> None:
        client, try_refresh, _ = self._client(monkeypatch)
        with (
            patch("app.services.mcp.mcp_client.log"),
            contextlib.suppress(MCPAuthorizationRequiredError),
        ):
            await client._handle_connect_failure(
                RuntimeError(message), INTEGRATION_ID, _make_mcp_config(requires_auth=True)
            )

        try_refresh.assert_awaited_once()

    @pytest.mark.parametrize(
        "message",
        ["500 Internal Server Error", "connection reset by peer", "transport mismatch"],
    )
    async def test_a_non_auth_failure_never_refreshes(
        self, monkeypatch: pytest.MonkeyPatch, message: str
    ) -> None:
        client, try_refresh, _ = self._client(monkeypatch)
        with patch("app.services.mcp.mcp_client.log"):
            await client._handle_connect_failure(
                RuntimeError(message), INTEGRATION_ID, _make_mcp_config(requires_auth=True)
            )

        try_refresh.assert_not_awaited()

    async def test_an_auth_failure_on_a_server_without_auth_never_refreshes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, try_refresh, _ = self._client(monkeypatch)
        with patch("app.services.mcp.mcp_client.log"):
            await client._handle_connect_failure(
                RuntimeError("401 Unauthorized"),
                INTEGRATION_ID,
                _make_mcp_config(requires_auth=False),
            )

        try_refresh.assert_not_awaited()

    async def test_the_retry_marker_stops_a_second_refresh_on_re_entry(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Without the marker, a retry that fails the same way would refresh forever against itself."""
        client, try_refresh, _ = self._client(monkeypatch, refresh_succeeds=True)
        mcp_config = _make_mcp_config(requires_auth=True)

        async def _reconnect_and_fail_again(iid: str) -> list[BaseTool] | None:
            return await client._handle_connect_failure(
                RuntimeError("401 Unauthorized"), iid, mcp_config
            )

        monkeypatch.setattr(client, "_do_connect", AsyncMock(side_effect=_reconnect_and_fail_again))

        with (
            patch("app.services.mcp.mcp_client.log"),
            pytest.raises(MCPAuthorizationRequiredError),
        ):
            await client._handle_connect_failure(
                RuntimeError("401 Unauthorized"), INTEGRATION_ID, mcp_config
            )

        # The inner frame saw the marker and did not refresh a second time.
        try_refresh.assert_awaited_once()

    async def test_a_later_failure_gets_its_own_refresh(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The marker is scoped to one call stack; leaving it set would cost every later reconnect its retry."""
        client, try_refresh, _ = self._client(monkeypatch)
        mcp_config = _make_mcp_config(requires_auth=True)

        with patch("app.services.mcp.mcp_client.log"):
            for _ in range(2):
                with pytest.raises(MCPAuthorizationRequiredError):
                    await client._handle_connect_failure(
                        RuntimeError("401 Unauthorized"), INTEGRATION_ID, mcp_config
                    )

        assert try_refresh.await_count == 2

    async def test_a_refresh_for_one_integration_does_not_block_another(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, try_refresh, _ = self._client(monkeypatch, refresh_succeeds=True)
        mcp_config = _make_mcp_config(requires_auth=True)

        async def _fail_a_different_integration(_iid: str) -> list[BaseTool] | None:
            return await client._handle_connect_failure(
                RuntimeError("401 Unauthorized"), "other_integration", mcp_config
            )

        monkeypatch.setattr(
            client, "_do_connect", AsyncMock(side_effect=_fail_a_different_integration)
        )

        with (
            patch("app.services.mcp.mcp_client.log"),
            pytest.raises(MCPAuthorizationRequiredError),
        ):
            await client._handle_connect_failure(
                RuntimeError("401 Unauthorized"), INTEGRATION_ID, mcp_config
            )

        assert try_refresh.await_count == 2

    async def test_a_401_is_terminal_only_after_a_refresh_was_attempted(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Before a refresh a 401 may be an expired token; only after a failed refresh is it dead credentials."""
        err = _api_error(401)

        without_refresh, _, without_refresh_reset = self._client(monkeypatch)
        with patch("app.services.mcp.mcp_client.log"):
            await without_refresh._handle_connect_failure(
                err, INTEGRATION_ID, _make_mcp_config(requires_auth=False)
            )
        without_refresh_reset.assert_not_awaited()

        after_refresh, after_refresh_try_refresh, after_refresh_reset = self._client(monkeypatch)
        with (
            patch("app.services.mcp.mcp_client.log") as mock_log,
            pytest.raises(MCPAuthorizationRequiredError),
        ):
            await after_refresh._handle_connect_failure(
                err, INTEGRATION_ID, _make_mcp_config(requires_auth=True)
            )
        after_refresh_try_refresh.assert_awaited_once()
        after_refresh_reset.assert_awaited_once_with(INTEGRATION_ID, status="expired")
        assert [
            c
            for c in mock_log.warning.call_args_list
            if c.args
            and c.args[0] == f"{LogTag.MCP} Resetting on message-only status signal after refresh"
        ] == []

    @pytest.mark.regression
    async def test_plain_401_without_response_resets_after_failed_refresh(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, try_refresh, reset = self._client(monkeypatch)
        with (
            patch("app.services.mcp.mcp_client.log") as mock_log,
            pytest.raises(MCPAuthorizationRequiredError),
        ):
            await client._handle_connect_failure(
                RuntimeError("401 Unauthorized from PostHog"),
                INTEGRATION_ID,
                _make_mcp_config(requires_auth=True),
            )

        try_refresh.assert_awaited_once()
        reset.assert_awaited_once_with(INTEGRATION_ID, status="expired")
        mock_log.warning.assert_any_call(
            f"{LogTag.MCP} Resetting on message-only status signal after refresh",
            integration_id=INTEGRATION_ID,
            error="401 Unauthorized from PostHog",
            error_type="RuntimeError",
        )

    async def test_http_status_word_boundary_does_not_match_401k(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, try_refresh, reset = self._client(monkeypatch)
        with patch("app.services.mcp.mcp_client.log"):
            await client._handle_connect_failure(
                RuntimeError("401k is not an HTTP status"),
                INTEGRATION_ID,
                _make_mcp_config(requires_auth=True),
            )

        try_refresh.assert_awaited_once()
        reset.assert_not_awaited()

    async def test_url_port_is_not_an_authorization_signal(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A :403 port in a connection URL must not delete saved credentials."""
        client, try_refresh, reset = self._client(monkeypatch)
        with patch("app.services.mcp.mcp_client.log") as mock_log:
            await client._handle_connect_failure(
                RuntimeError("connect to https://mcp.example.com:403/sse failed"),
                INTEGRATION_ID,
                _make_mcp_config(requires_auth=True),
            )

        try_refresh.assert_awaited_once()
        reset.assert_not_awaited()
        assert [
            c
            for c in mock_log.warning.call_args_list
            if c.args
            and c.args[0] == f"{LogTag.MCP} Resetting on message-only status signal after refresh"
        ] == []

    @pytest.mark.parametrize(
        "message",
        ["403 something else entirely", 'insufficient_scope scope="read"'],
    )
    async def test_step_up_needs_both_the_403_and_the_scope_marker(
        self, monkeypatch: pytest.MonkeyPatch, message: str
    ) -> None:
        """Either half alone is an ordinary failure; raising on just one turns every 403 into an unrequested step-up prompt."""
        client, _, _ = self._client(monkeypatch)
        with patch("app.services.mcp.mcp_client.log"):
            result = await client._handle_connect_failure(
                RuntimeError(message), INTEGRATION_ID, _make_mcp_config()
            )

        assert result is None

    async def test_step_up_without_a_scope_parameter_reports_no_scopes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An omitted scope= must reach the caller as an empty list, not None, since the caller iterates it."""
        client, _, _ = self._client(monkeypatch)
        with patch("app.services.mcp.mcp_client.log"):
            with pytest.raises(StepUpAuthRequiredError) as exc_info:
                await client._handle_connect_failure(
                    RuntimeError("403 insufficient_scope"), INTEGRATION_ID, _make_mcp_config()
                )

        assert exc_info.value.required_scopes == []

    async def test_the_failure_is_logged_with_its_full_detail_and_traceback(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, _, _ = self._client(monkeypatch)
        err = RuntimeError("connection reset by peer")
        with patch("app.services.mcp.mcp_client.log") as mock_log:
            await client._handle_connect_failure(err, INTEGRATION_ID, _make_mcp_config())

        mock_log.error.assert_any_call(
            f"{LogTag.MCP} Connection failed with exception",
            integration_id=INTEGRATION_ID,
            error="connection reset by peer",
            error_type="RuntimeError",
            exc_info=True,
        )

    async def test_the_retry_flag_is_cleared_even_when_the_retry_deletes_it_first(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A recursive _do_connect runs the same finally block, so by this frame the attribute may already be gone."""
        client, _, _ = self._client(monkeypatch, refresh_succeeds=True)

        async def _reconnect(_iid: str) -> list[Any]:
            client._refresh_attempts.discard(INTEGRATION_ID)
            return []

        monkeypatch.setattr(client, "_do_connect", AsyncMock(side_effect=_reconnect))

        with patch("app.services.mcp.mcp_client.log"):
            result = await client._handle_connect_failure(
                RuntimeError("401 Unauthorized"),
                INTEGRATION_ID,
                _make_mcp_config(requires_auth=True),
            )

        assert result == []
        assert client._refresh_attempts == set()


class _ErrorWithResponse(Exception):
    def __init__(self, response: MagicMock) -> None:
        super().__init__("refresh failed")
        self.response = response


class TestExtractResponseSignal:
    def test_reads_the_status_and_the_lowercased_oauth_error_code(self) -> None:
        response = MagicMock(status_code=400)
        response.json = MagicMock(return_value={"error": "INVALID_GRANT", "extra": 1})

        assert _extract_response_signal(_ErrorWithResponse(response)) == (400, "invalid_grant")

    def test_a_non_string_error_code_is_not_a_code(self) -> None:
        response = MagicMock(status_code=401, json=MagicMock(return_value={"error": 7}))

        assert _extract_response_signal(_ErrorWithResponse(response)) == (401, None)

    def test_an_error_with_no_response_carries_no_signal(self) -> None:
        assert _extract_response_signal(RuntimeError("network down")) == (None, None)


@pytest.mark.usefixtures("core_tool_registry")
class TestRenameShadowingTools:
    @staticmethod
    async def _apply_reserved_only(tools: list[BaseTool], source_name: str) -> dict[str, str]:
        for tool in tools:
            stamp_tool_metadata([tool], INTEGRATION_ID, SERVER_URL, source_name)
        names = gaia_tool_names(
            source_name,
            [tool.name for tool in tools],
            await tool_naming.reserved_tool_names(),
            shared=(),
        )
        return {
            tool.name: named.name
            for tool, named in zip(tools, tool_naming.named_copies(tools, names), strict=True)
            if named.name != tool.name
        }

    async def test_a_tool_named_like_a_gaia_tool_is_renamed_and_told_its_old_name(self) -> None:
        shadowed = _mock_tool("execute", description="Run code.")
        stamp_tool_metadata([shadowed], INTEGRATION_ID, SERVER_URL, "Dodo Payments")
        names = gaia_tool_names(
            "Dodo Payments", ["execute"], await tool_naming.reserved_tool_names(), shared=()
        )

        [named] = tool_naming.named_copies([shadowed], names)

        assert named.name == "dodo_payments_execute"
        assert named.description == (
            MCP_RENAMED_TOOL_NOTE.format(original="execute", renamed="dodo_payments_execute")
            + "Run code."
        )

    async def test_a_renamed_tool_never_takes_a_name_the_server_already_uses(self) -> None:
        shadowed = _mock_tool("execute")
        own = _mock_tool("dodo_payments_execute")

        renamed = await self._apply_reserved_only([shadowed, own], "Dodo Payments")

        assert renamed == {"execute": "dodo_payments_execute_2"}
        assert own.name == "dodo_payments_execute"

    async def test_two_renamed_tools_never_share_a_name(self) -> None:
        registry = MagicMock(get_tool_names=MagicMock(return_value=["grep", "grep_2"]))
        tools: list[BaseTool] = [_mock_tool("grep"), _mock_tool("grep_2"), _mock_tool("acme_grep")]
        with patch(
            "app.services.mcp.tool_naming.get_tool_registry",
            new=AsyncMock(return_value=registry),
        ):
            renamed = await self._apply_reserved_only(tools, "Acme")

        assert renamed == {"grep": "acme_grep_2", "grep_2": "acme_grep_2_2"}

    async def test_the_reserved_ticket_names_are_renamed_too(self) -> None:
        ticket = _mock_tool("approve")

        assert await self._apply_reserved_only([ticket], "Acme") == {"approve": "acme_approve"}

    async def test_a_tool_no_gaia_tool_shadows_is_left_alone(self) -> None:
        own = _mock_tool("search_docs", description="Search the docs.")

        assert await self._apply_reserved_only([own], "Dodo Payments") == {}
        assert own.name == "search_docs"
        assert own.description == "Search the docs."


def _resolved_named(source_name: str) -> MagicMock:
    resolved = MagicMock()
    resolved.mcp_config = _make_mcp_config()
    resolved.source = "platform"
    resolved.custom_doc = None
    resolved.name = source_name
    return resolved


def _serve(
    monkeypatch: pytest.MonkeyPatch, client: MCPClient, server_tools: list[MagicMock]
) -> None:
    """Make the client's next _do_connect open a fake session exposing server_tools."""
    monkeypatch.setattr(client, "_open_session", AsyncMock(return_value=AsyncMock()))
    monkeypatch.setattr(client, "_convert_tools_safe", AsyncMock(return_value=server_tools))
    monkeypatch.setattr(client, "_record_connection", AsyncMock())


@pytest.mark.usefixtures("core_tool_registry")
class TestCrossMcpToolNameCollisions:
    @pytest.fixture(autouse=True)
    def _passthrough_wrap(self) -> Iterator[None]:
        with (
            patch(
                "app.services.mcp.mcp_client.wrap_tools_with_null_filter",
                side_effect=lambda tools, **_: tools,
            ),
            patch("app.services.mcp.mcp_client.log"),
        ):
            yield

    @staticmethod
    async def _connect(client: MCPClient, integration_id: str, resolved: MagicMock) -> None:
        with patch("app.services.mcp.mcp_client.IntegrationResolver") as mock_resolver:
            mock_resolver.resolve = AsyncMock(return_value=resolved)
            await client._do_connect(integration_id)

    async def _connect_in_order(
        self, monkeypatch: pytest.MonkeyPatch, order: list[str]
    ) -> dict[str, list[str]]:
        servers = {"posthog": ("PostHog", "search"), "context7": ("Context7", "search")}
        client = MCPClient(user_id=USER_ID)
        for integration_id in order:
            source_name, tool_name = servers[integration_id]
            _serve(
                monkeypatch, client, [_mock_tool(tool_name), _mock_tool(f"{integration_id}_only")]
            )
            await self._connect(client, integration_id, _resolved_named(source_name))
        return {iid: [t.name for t in tools] for iid, tools in (await client.named_tools()).items()}

    async def test_a_server_that_warms_while_names_are_read_is_named_from_its_live_tools(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Seen live: two scouts connected Firecrawl and Manicule at once and one crashed with KeyError."""
        client = MCPClient(user_id=USER_ID)
        _serve(monkeypatch, client, [_mock_tool("search")])
        # Context7's stored list predates the tool its server added since.
        stored = MagicMock(integration_id="context7", tools=[MagicMock()])
        stored.tools[0].name = "search"
        context7 = MagicMock(mcp_config=_make_mcp_config())
        context7.name = "Context7"
        added = _stamped_tool("docs_query", "Docs.", "Context7", "context7")

        async def records_while_context7_warms(user_id: str) -> list[MagicMock]:
            client._tools["context7"] = [added]
            return [stored]

        with (
            patch(
                "app.services.mcp.mcp_client.connected_tool_records",
                new=AsyncMock(side_effect=records_while_context7_warms),
            ),
            patch("app.services.mcp.mcp_client.IntegrationResolver") as mock_resolver,
        ):
            mock_resolver.resolve = AsyncMock(
                side_effect=lambda iid: _resolved_named("PostHog") if iid == "posthog" else context7
            )
            [search] = await client._do_connect("posthog")
            [docs] = await client.get_tools("context7")

        assert (search.name, docs.name) == ("search", "docs_query")

    async def test_connecting_a_server_never_renames_a_tool_already_handed_out(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A shared tool object renamed in place is how a name computed from stale lists reached others."""
        client = MCPClient(user_id=USER_ID)
        _serve(monkeypatch, client, [_mock_tool("search")])
        await self._connect(client, "context7", _resolved_named("Context7"))
        handed_out = await client.get_tools("context7")

        _serve(monkeypatch, client, [_mock_tool("search")])
        await self._connect(client, "posthog", _resolved_named("PostHog"))

        assert [t.name for t in handed_out] == ["search"]
        assert [t.name for t in await client.get_tools("context7")] == ["context7_search"]

    async def test_stored_lists_are_read_once_while_the_connected_set_holds(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Measured: reading the stored lists cost ~40 ms a lookup for 10 servers, on every tool call."""
        client = MCPClient(user_id=USER_ID)
        client._tools["context7"] = [_stamped_tool("search", "Docs.", "Context7", "context7")]
        connected = [MagicMock(integration_id="context7", status=IntegrationStatus.CONNECTED)]
        listed = AsyncMock(return_value=connected)
        monkeypatch.setattr(user_integration_repository, "list_for_user", listed)
        with patch(
            "app.services.mcp.mcp_client.connected_tool_records", new=AsyncMock(return_value=[])
        ) as stored:
            await client.get_tools("context7")
            await client.get_tools("context7")
            assert stored.await_count == 1

            connected.append(
                MagicMock(integration_id="posthog", status=IntegrationStatus.CONNECTED)
            )
            await client.get_tools("context7")
            assert stored.await_count == 2
        listed.assert_awaited_with(USER_ID)

    async def test_a_connect_in_this_process_reads_the_stored_lists_again(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = MCPClient(user_id=USER_ID)
        _serve(monkeypatch, client, [_mock_tool("search")])
        with patch(
            "app.services.mcp.mcp_client.connected_tool_records", new=AsyncMock(return_value=[])
        ) as stored:
            await client.get_tools("context7")
            await self._connect(client, "context7", _resolved_named("Context7"))

        assert stored.await_count == 2

    @pytest.mark.parametrize("order", [["posthog", "context7"], ["context7", "posthog"]])
    async def test_a_shared_name_is_prefixed_on_both_servers_whichever_connects_first(
        self, monkeypatch: pytest.MonkeyPatch, order: list[str]
    ) -> None:
        names = await self._connect_in_order(monkeypatch, order)

        assert names == {
            "posthog": ["posthog_search", "posthog_only"],
            "context7": ["context7_search", "context7_only"],
        }

    @pytest.mark.parametrize("order", [["notion-a", "notion-b"], ["notion-b", "notion-a"]])
    async def test_two_sources_whose_names_slug_the_same_never_share_a_name(
        self, monkeypatch: pytest.MonkeyPatch, order: list[str]
    ) -> None:
        """Seen on this branch: "Notion" and "notion" both became notion_search, so execute hit whichever scanned first."""
        sources = {"notion-a": "Notion", "notion-b": "notion"}
        client = MCPClient(user_id=USER_ID)
        for integration_id in order:
            _serve(monkeypatch, client, [_mock_tool("search")])
            await self._connect(client, integration_id, _resolved_named(sources[integration_id]))

        named = await client.named_tools()
        names = {iid: [t.name for t in tools] for iid, tools in named.items()}
        assert names == {"notion-a": ["notion_search"], "notion-b": ["notion_search_2"]}
        monkeypatch.setattr(client, "is_connected_db", AsyncMock(return_value=True))
        assert await client.resolve_tool_owner("notion_search_2") == "notion-b"

    async def test_a_prefixed_name_never_takes_a_name_another_server_keeps(self) -> None:
        names = tool_naming.gaia_names_by_integration(
            {
                "acme": tool_naming.ServerToolNames("Acme", ["notion_search"]),
                "notion": tool_naming.ServerToolNames("Notion", ["search"]),
                "other": tool_naming.ServerToolNames("Other", ["search"]),
            },
            set(),
        )

        assert names["acme"] == {"notion_search": "notion_search"}
        assert names["notion"] == {"search": "notion_search_2"}

    async def test_a_prefixed_tool_still_calls_the_server_by_its_own_name(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = MCPClient(user_id=USER_ID)
        client._tools["context7"] = [_stamped_tool("search", "Docs.", "Context7", "context7")]
        tool = _mock_tool("search", "Events.")
        _serve(monkeypatch, client, [tool])

        await self._connect(client, "posthog", _resolved_named("PostHog"))
        [named] = await client.get_tools("posthog")

        assert named.name == "posthog_search"
        assert present(named.metadata)["mcp_server_name"] == "search"
        assert named.description == (
            MCP_RENAMED_TOOL_NOTE.format(original="search", renamed="posthog_search") + "Events."
        )
        assert (tool.name, tool.description) == ("search", "Events.")

    async def test_a_collision_with_a_cold_connected_server_comes_from_its_stored_names(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Another replica holds the other server warm; this one must still prefix from Postgres."""
        tool = _mock_tool("search")
        client = MCPClient(user_id=USER_ID)
        _serve(monkeypatch, client, [tool])
        resolved = _resolved_named("PostHog")
        stored = MagicMock(integration_id="context7", tools=[MagicMock()])
        stored.tools[0].name = "search"
        context7 = MagicMock(mcp_config=_make_mcp_config())
        context7.name = "Context7"

        with (
            patch(
                "app.services.mcp.mcp_client.connected_tool_records",
                new=AsyncMock(return_value=[stored]),
            ),
            patch("app.services.mcp.mcp_client.IntegrationResolver") as mock_resolver,
        ):
            mock_resolver.resolve = AsyncMock(
                side_effect=lambda iid: resolved if iid == "posthog" else context7
            )
            [named] = await client._do_connect("posthog")

        assert named.name == "posthog_search"

    async def test_disconnecting_one_server_drops_the_prefix_it_forced_on_the_other(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = MCPClient(user_id=USER_ID)
        client._tools["context7"] = [_stamped_tool("search", "Docs.", "Context7", "context7")]
        client._tools["posthog"] = [_stamped_tool("search", "Events.", "PostHog", "posthog")]
        monkeypatch.setattr(mcp_client, "revoke_integration_tokens", AsyncMock())
        monkeypatch.setattr(client, "_reset_to_disconnected", AsyncMock())
        assert [t.name for t in await client.get_tools("context7")] == ["context7_search"]

        await client.disconnect("posthog")

        [survivor] = await client.get_tools("context7")
        assert (survivor.name, survivor.description) == ("search", "Docs.")


class TestADeletedOrRemotelyDisconnectedIntegration:
    @pytest.mark.usefixtures("core_tool_registry")
    async def test_the_local_session_is_dropped_without_recreating_its_link_row(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Seen live: tearing down a deleted integration upserted a 'created' row for it."""
        client = MCPClient(user_id=USER_ID)
        client._tools[INTEGRATION_ID] = [_stamped_tool("search")]
        monkeypatch.setattr(client, "is_connected_db", AsyncMock(return_value=False))

        with patch(
            "app.services.mcp.mcp_client.update_user_integration_status", new_callable=AsyncMock
        ) as write_status:
            assert await client.resolve_tool_owner("search") is None

        write_status.assert_not_awaited()
        assert INTEGRATION_ID not in client._tools

    @pytest.mark.usefixtures("core_tool_registry")
    async def test_dropping_a_session_frees_the_name_the_peer_was_prefixed_for(
        self,
    ) -> None:
        client = MCPClient(user_id=USER_ID)
        client._tools["context7"] = [_stamped_tool("search", "Docs.", "Context7", "context7")]
        client._tools["posthog"] = [_stamped_tool("search", "Events.", "PostHog", "posthog")]

        await client.drop_local("posthog")

        assert [t.name for t in await client.get_tools("context7")] == ["search"]
        assert "posthog" not in client._tools


@pytest.mark.usefixtures("core_tool_registry")
class TestResolveToolOwner:
    async def test_a_miss_reads_the_stored_lists_again_before_connecting_anything(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Review: another user's reconnect rewrote a shared stored list this client had kept."""
        client = MCPClient(user_id=USER_ID)
        monkeypatch.setattr(client, "is_connected_db", AsyncMock(return_value=True))
        connect_unlisted = AsyncMock()
        monkeypatch.setattr(client, "_connect_unlisted", connect_unlisted)
        connected = [MagicMock(integration_id="context7", status=IntegrationStatus.CONNECTED)]
        monkeypatch.setattr(
            user_integration_repository, "list_for_user", AsyncMock(return_value=connected)
        )
        old, new = (
            MagicMock(integration_id="context7", tools=[MagicMock()]),
            MagicMock(integration_id="context7", tools=[MagicMock(), MagicMock()]),
        )
        old.tools[0].name = "search"
        new.tools[0].name, new.tools[1].name = "search", "docs_query"
        context7 = MagicMock(mcp_config=_make_mcp_config())
        context7.name = "Context7"
        with (
            patch(
                "app.services.mcp.mcp_client.connected_tool_records",
                new=AsyncMock(side_effect=[[old], [new]]),
            ),
            patch("app.services.mcp.mcp_client.IntegrationResolver") as mock_resolver,
        ):
            mock_resolver.resolve = AsyncMock(return_value=context7)
            assert await client.resolve_tool_owner("search") == "context7"
            assert await client.resolve_tool_owner("docs_query") == "context7"

        connect_unlisted.assert_not_awaited()

    async def test_a_warm_owner_is_found_without_connecting_anything(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = MCPClient(user_id=USER_ID)
        client._tools[INTEGRATION_ID] = [_stamped_tool("search")]
        monkeypatch.setattr(client, "is_connected_db", AsyncMock(return_value=True))
        connect_unlisted = AsyncMock()
        monkeypatch.setattr(client, "_connect_unlisted", connect_unlisted)

        assert await client.resolve_tool_owner("search") == INTEGRATION_ID
        connect_unlisted.assert_not_awaited()

    async def test_a_warm_owner_disconnected_on_another_replica_owns_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Seen on this branch: a warm session kept running a tool after another replica disconnected it."""
        client = MCPClient(user_id=USER_ID)
        client._tools[INTEGRATION_ID] = [_stamped_tool("search")]
        is_connected_db = AsyncMock(return_value=False)
        monkeypatch.setattr(client, "is_connected_db", is_connected_db)
        drop_local = AsyncMock()
        monkeypatch.setattr(client, "drop_local", drop_local)

        assert await client.resolve_tool_owner("search") is None
        is_connected_db.assert_awaited_once_with(INTEGRATION_ID)
        drop_local.assert_awaited_once_with(INTEGRATION_ID)

    @pytest.mark.usefixtures("core_tool_registry")
    async def test_a_warm_tool_renamed_by_another_process_resolves_under_its_new_name(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Another replica connected context7, so the warm posthog search is now posthog_search."""
        client = MCPClient(user_id=USER_ID)
        client._tools["posthog"] = [_stamped_tool("search", "Events.", "PostHog", "posthog")]
        monkeypatch.setattr(client, "is_connected_db", AsyncMock(return_value=True))
        stored = MagicMock(integration_id="context7", tools=[MagicMock()])
        stored.tools[0].name = "search"
        context7 = MagicMock(mcp_config=_make_mcp_config())
        context7.name = "Context7"

        with (
            patch(
                "app.services.mcp.mcp_client.connected_tool_records",
                new=AsyncMock(return_value=[stored]),
            ),
            patch("app.services.mcp.mcp_client.IntegrationResolver") as mock_resolver,
        ):
            mock_resolver.resolve = AsyncMock(return_value=context7)
            assert await client.resolve_tool_owner("posthog_search") == "posthog"

        # The held tool keeps the server's name; only the lookup knows it as posthog_search.
        assert client._tools["posthog"][0].name == "search"

    @pytest.mark.usefixtures("core_tool_registry")
    @pytest.mark.parametrize(
        ("tool_name", "owner"),
        [("posthog_search", "posthog"), ("context7_search", "context7"), ("search", None)],
    )
    async def test_a_cold_owner_is_found_from_stored_names_and_connected(
        self, monkeypatch: pytest.MonkeyPatch, tool_name: str, owner: str | None
    ) -> None:
        """After a restart the activated MCP is cold; its collision-prefixed name must still resolve."""
        client = MCPClient(user_id=USER_ID)
        is_connected_db = AsyncMock(return_value=True)
        monkeypatch.setattr(client, "is_connected_db", is_connected_db)
        records = []
        for integration_id in ("posthog", "context7"):
            record = MagicMock(integration_id=integration_id, tools=[MagicMock()])
            record.tools[0].name = "search"
            records.append(record)
        resolved_by_id = {
            "posthog": MagicMock(mcp_config=_make_mcp_config()),
            "context7": MagicMock(mcp_config=_make_mcp_config()),
        }
        resolved_by_id["posthog"].name = "PostHog"
        resolved_by_id["context7"].name = "Context7"

        with (
            patch(
                "app.services.mcp.mcp_client.connected_tool_records",
                new=AsyncMock(return_value=records),
            ) as connected_tool_records,
            patch(
                "app.services.mcp.mcp_client.get_connected_integration_ids",
                new=AsyncMock(return_value={"posthog", "context7"}),
            ),
            patch("app.services.mcp.mcp_client.IntegrationResolver") as mock_resolver,
        ):
            mock_resolver.resolve = AsyncMock(side_effect=resolved_by_id.__getitem__)
            assert await client.resolve_tool_owner(tool_name) == owner

        connected_tool_records.assert_awaited_with(USER_ID)
        if owner is None:
            is_connected_db.assert_not_awaited()
        else:
            is_connected_db.assert_awaited_once_with(owner)

    @pytest.mark.usefixtures("core_tool_registry")
    async def test_a_connected_non_mcp_integration_never_owns_an_mcp_name(self) -> None:
        client = MCPClient(user_id=USER_ID)
        record = MagicMock(integration_id="gmail", tools=[MagicMock()])
        record.tools[0].name = "search"

        with (
            patch(
                "app.services.mcp.mcp_client.connected_tool_records",
                new=AsyncMock(return_value=[record]),
            ),
            patch(
                "app.services.mcp.mcp_client.get_connected_integration_ids",
                new=AsyncMock(return_value={"gmail"}),
            ),
            patch("app.services.mcp.mcp_client.IntegrationResolver") as mock_resolver,
        ):
            mock_resolver.resolve = AsyncMock(return_value=MagicMock(mcp_config=None))
            assert await client.resolve_tool_owner("search") is None


@pytest.mark.usefixtures("core_tool_registry")
class TestOwnerOfAnUnlistedConnectedMcp:
    """Seen on this branch: master's disconnect wiped the stored list, so a connected MCP's tools resolved to nothing after a restart."""

    @staticmethod
    def _client(monkeypatch: pytest.MonkeyPatch) -> tuple[MCPClient, AsyncMock]:
        """Client that connects any integration to one stamped search tool; returned with its connect mock."""
        client = MCPClient(user_id=USER_ID)
        monkeypatch.setattr(client, "is_connected_db", AsyncMock(return_value=True))

        async def connect(integration_id: str) -> list[BaseTool]:
            client._tools[integration_id] = [_stamped_tool("search", integration_id=integration_id)]
            return client._tools[integration_id]

        connect_mock = AsyncMock(side_effect=connect)
        monkeypatch.setattr(client, "connect", connect_mock)
        return client, connect_mock

    @staticmethod
    @contextmanager
    def _connected(mcp_ids: set[str], other_ids: frozenset[str] = frozenset()) -> Generator[None]:
        """Connect the user to mcp_ids (MCP servers) and other_ids, none with a stored tool list."""
        resolved = {
            **{iid: MagicMock(mcp_config=_make_mcp_config()) for iid in mcp_ids},
            **{iid: MagicMock(mcp_config=None) for iid in other_ids},
        }
        with (
            patch(
                "app.services.mcp.mcp_client.connected_tool_records",
                new=AsyncMock(return_value=[]),
            ),
            patch(
                "app.services.mcp.mcp_client.get_connected_integration_ids",
                new=AsyncMock(return_value=set(resolved)),
            ),
            patch(
                "app.services.mcp.mcp_client.IntegrationResolver.resolve",
                new=AsyncMock(side_effect=resolved.__getitem__),
            ),
        ):
            yield

    async def test_a_name_no_stored_list_holds_connects_the_connected_mcp_without_one(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, connect_mock = self._client(monkeypatch)

        with self._connected({"posthog"}):
            assert await client.resolve_tool_owner("search") == "posthog"

        connect_mock.assert_awaited_once_with("posthog")

    async def test_only_connected_mcps_with_no_stored_list_are_connected(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, connect_mock = self._client(monkeypatch)

        with self._connected({"posthog"}, frozenset({"gmail"})):
            assert await client.resolve_tool_owner("nothing_here") is None

        connect_mock.assert_awaited_once_with("posthog")

    async def test_the_fallback_connects_at_most_the_bound_and_logs_it(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, connect_mock = self._client(monkeypatch)
        mcp_ids = {f"mcp{n}" for n in range(MCP_UNLISTED_CONNECT_MAX + 2)}

        with self._connected(mcp_ids):
            async with captured_wide_event() as event:
                await client.resolve_tool_owner("nothing_here")

        assert connect_mock.await_count == MCP_UNLISTED_CONNECT_MAX
        assert any(warning["skipped"] == 2 for warning in event["warnings"] if "skipped" in warning)

    async def test_one_unreachable_mcp_does_not_stop_the_next(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, connect_mock = self._client(monkeypatch)
        connect = connect_mock.side_effect

        async def flaky(integration_id: str) -> list[BaseTool]:
            if integration_id == "a_mcp":
                raise ConnectionError("down")
            return await connect(integration_id)

        monkeypatch.setattr(client, "connect", AsyncMock(side_effect=flaky))

        with self._connected({"a_mcp", "b_mcp"}):
            async with captured_wide_event() as event:
                assert await client.resolve_tool_owner("search") == "b_mcp"

        assert any(
            warning.get("integration_id") == "a_mcp" and warning["error_type"] == "ConnectionError"
            for warning in event["warnings"]
        )

    async def test_a_name_a_stored_list_holds_connects_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, connect_mock = self._client(monkeypatch)
        record = MagicMock(integration_id="posthog", tools=[MagicMock()])
        record.tools[0].name = "search"
        posthog = MagicMock(mcp_config=_make_mcp_config())
        posthog.name = "PostHog"

        with (
            patch(
                "app.services.mcp.mcp_client.connected_tool_records",
                new=AsyncMock(return_value=[record]),
            ),
            patch("app.services.mcp.mcp_client.IntegrationResolver") as resolver,
        ):
            resolver.resolve = AsyncMock(return_value=posthog)
            assert await client.resolve_tool_owner("search") == "posthog"

        connect_mock.assert_not_awaited()


class _SharedPosthogStore:
    """One integrations document shared by two users, plus each user's connection status."""

    def __init__(self, *connected_users: str) -> None:
        self.server_tools = ["search"]
        self.connected = {user_id: {"posthog"} for user_id in connected_users}

    async def connected_tool_records(self, user_id: str) -> list[IntegrationToolsRecord]:
        if "posthog" not in self.connected.get(user_id, set()):
            return []
        return [
            IntegrationToolsRecord(
                integration_id="posthog",
                tools=[StoredIntegrationTool(name=name) for name in self.server_tools],
            )
        ]

    async def connected_ids(self, user_id: str) -> set[str]:
        return set(self.connected.get(user_id, set()))

    async def set_status(self, user_id: str, integration_id: str, status: str) -> None:
        if status != "connected":
            self.connected[user_id].discard(integration_id)


@pytest.mark.usefixtures("core_tool_registry")
class TestOneUsersDisconnectLeavesTheSharedToolList:
    """Seen on this branch: one user disconnecting posthog emptied its stored tools for every user."""

    USER_A = "user_a"
    USER_B = "user_b"

    @pytest.fixture
    def store(self) -> Iterator[_SharedPosthogStore]:
        store = _SharedPosthogStore(self.USER_A, self.USER_B)
        with (
            patch(
                "app.services.mcp.mcp_client.connected_tool_records",
                new=AsyncMock(side_effect=store.connected_tool_records),
            ),
            patch(
                "app.services.mcp.mcp_client.get_connected_integration_ids",
                new=AsyncMock(side_effect=store.connected_ids),
            ),
            patch(
                "app.services.mcp.mcp_client.update_user_integration_status",
                new=AsyncMock(side_effect=store.set_status),
            ),
            patch("app.services.mcp.mcp_client.delete_cache", new_callable=AsyncMock),
            patch("app.services.mcp.mcp_client.IntegrationResolver") as mock_resolver,
        ):
            mock_resolver.resolve = AsyncMock(return_value=_resolved_named("PostHog"))
            yield store

    async def _disconnect_a(self) -> MagicMock:
        client = MCPClient(user_id=self.USER_A)
        client._tools["posthog"] = [_stamped_tool("search", "Events.", "PostHog", "posthog")]
        integrations = create_autospec(IntegrationsRepository, instance=True)
        with (
            patch.object(client.token_store, "delete_credentials", AsyncMock()),
            patch.object(DCRRegistrationStore, "delete", AsyncMock()),
            patch.object(mcp_client, "revoke_integration_tokens", AsyncMock()),
            patch.object(mcp_client, "integration_repository", integrations),
        ):
            await client.disconnect("posthog")
        return integrations

    async def test_the_stored_tools_are_not_written(self, store: _SharedPosthogStore) -> None:
        integrations = await self._disconnect_a()

        assert integrations.mock_calls == []

    async def test_another_users_cold_lookup_still_finds_the_tool(
        self, monkeypatch: pytest.MonkeyPatch, store: _SharedPosthogStore
    ) -> None:
        await self._disconnect_a()
        user_b = MCPClient(user_id=self.USER_B)
        monkeypatch.setattr(user_b, "is_connected_db", AsyncMock(return_value=True))

        assert await user_b.resolve_tool_owner("search") == "posthog"

    async def test_the_disconnected_user_no_longer_resolves_it(
        self, monkeypatch: pytest.MonkeyPatch, store: _SharedPosthogStore
    ) -> None:
        await self._disconnect_a()
        user_a = MCPClient(user_id=self.USER_A)
        monkeypatch.setattr(user_a, "is_connected_db", AsyncMock(return_value=False))

        assert await user_a.resolve_tool_owner("search") is None


@pytest.mark.usefixtures("core_tool_registry")
class TestDoConnectWiringExact:
    @pytest.fixture(autouse=True)
    def _mock_ssrf_guard(self) -> Iterator[None]:
        with patch(
            "app.services.mcp.mcp_client.assert_endpoint_url_allowed", new_callable=AsyncMock
        ):
            yield

    @staticmethod
    def _resolved_for(source: str = "platform"):
        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config()
        resolved.source = source
        resolved.custom_doc = None
        return resolved

    async def test_every_stage_is_handed_this_integration_and_its_config(
        self, monkeypatch: pytest.MonkeyPatch, _no_persisted_mcp_state: MagicMock
    ) -> None:
        """A stage that drops the resolved id connects the right server but stamps, indexes or persists against the wrong record, silently."""
        resolved = self._resolved_for()
        resolved.name = "PostHog"
        client = MCPClient(user_id=USER_ID)
        session = AsyncMock()
        tools: list[BaseTool] = [_mock_tool("t1")]
        open_session = AsyncMock(return_value=session)
        monkeypatch.setattr(client, "_open_session", open_session)
        convert_tools_safe = AsyncMock(return_value=tools)
        monkeypatch.setattr(client, "_convert_tools_safe", convert_tools_safe)
        record_connection = AsyncMock()
        monkeypatch.setattr(client, "_record_connection", record_connection)
        persist_and_index_tools = MagicMock(return_value=AsyncMock()())
        monkeypatch.setattr(client, "_persist_and_index_tools", persist_and_index_tools)

        with (
            patch("app.services.mcp.mcp_client.IntegrationResolver") as mock_resolver,
            patch("app.services.mcp.mcp_client.wrap_tools_with_null_filter", return_value=tools),
            patch("app.services.mcp.mcp_client.log"),
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)
            await client._do_connect(INTEGRATION_ID)

        mock_resolver.resolve.assert_awaited_once_with(INTEGRATION_ID)
        open_session.assert_awaited_once_with(INTEGRATION_ID, resolved.mcp_config)
        convert_tools_safe.assert_awaited_once_with(session, INTEGRATION_ID)
        assert present(tools[0].metadata)["integration_id"] == INTEGRATION_ID
        assert present(tools[0].metadata)["mcp_source_name"] == "PostHog"
        record_connection.assert_awaited_once_with(resolved.mcp_config, INTEGRATION_ID)
        persist_and_index_tools.assert_called_once()
        *handed, index_tools = persist_and_index_tools.call_args.args
        assert handed == [resolved, resolved.mcp_config, INTEGRATION_ID]
        assert [t.name for t in index_tools] == ["t1"]

    @pytest.mark.parametrize(
        ("platform_integration", "declared"),
        [
            (MagicMock(result_auth_error_codes=("INVALID_API_KEY",)), ("INVALID_API_KEY",)),
            (None, ()),
        ],
    )
    async def test_a_result_the_server_rejects_the_token_in_renews_the_stored_grant(
        self,
        monkeypatch: pytest.MonkeyPatch,
        _no_persisted_mcp_state: MagicMock,
        platform_integration: MagicMock | None,
        declared: tuple[str, ...],
    ) -> None:
        """PostHog's INVALID_API_KEY arrived inside a result, so nothing refreshed the dead token."""
        resolved = self._resolved_for()
        resolved.platform_integration = platform_integration
        client = MCPClient(user_id=USER_ID)
        monkeypatch.setattr(client, "_open_session", AsyncMock(return_value=AsyncMock()))
        monkeypatch.setattr(
            client, "_convert_tools_safe", AsyncMock(return_value=[_mock_tool("t1")])
        )
        monkeypatch.setattr(client, "_record_connection", AsyncMock())
        get_oauth_token = AsyncMock(return_value="stale_tok")
        monkeypatch.setattr(client.token_store, "get_oauth_token", get_oauth_token)
        refresh = AsyncMock(return_value=True)
        monkeypatch.setattr(client, "refresh_oauth_grant", refresh)

        with (
            patch("app.services.mcp.mcp_client.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.mcp_client.wrap_tools_with_null_filter",
                side_effect=lambda tools, **_: tools,
            ) as wrap,
            patch("app.services.mcp.mcp_client.log"),
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)
            await client._do_connect(INTEGRATION_ID)

        assert wrap.call_args.kwargs["result_auth_error_codes"] == declared
        assert await wrap.call_args.kwargs["renew_rejected_grant"]() is True
        get_oauth_token.assert_awaited_once_with(INTEGRATION_ID, CredentialPurpose.RUN)
        refresh.assert_awaited_once_with(INTEGRATION_ID, resolved.mcp_config, "stale_tok")

    @pytest.mark.parametrize(
        ("refreshed", "refresh_token", "outcome"),
        [(False, None, "dead"), (False, "kept_refresh", False), (True, "new_refresh", True)],
    )
    async def test_a_failed_renewal_is_a_dead_grant_only_when_the_refresh_token_is_gone(
        self,
        monkeypatch: pytest.MonkeyPatch,
        refreshed: bool,
        refresh_token: str | None,
        outcome: bool | str,
    ) -> None:
        """An outage or a timeout keeps the credentials, so it must not read as a sign-out."""
        client = MCPClient(user_id=USER_ID)
        monkeypatch.setattr(client.token_store, "get_oauth_token", AsyncMock(return_value="tok"))
        has_refresh_token = AsyncMock(return_value=refresh_token is not None)
        monkeypatch.setattr(client.token_store, "has_refresh_token", has_refresh_token)
        monkeypatch.setattr(client, "refresh_oauth_grant", AsyncMock(return_value=refreshed))
        renew = client._make_renew_callback(INTEGRATION_ID, _make_mcp_config())

        if outcome == "dead":
            with pytest.raises(MCPAuthorizationRequiredError, match=INTEGRATION_ID):
                await renew()
        else:
            assert await renew() is outcome
        if not refreshed:
            has_refresh_token.assert_awaited_once_with(INTEGRATION_ID)

    async def test_tool_persistence_and_indexing_run_off_the_connect_path(
        self, monkeypatch: pytest.MonkeyPatch, _no_persisted_mcp_state: MagicMock
    ) -> None:
        """Vector indexing on the connect path made every cold activation wait for it."""
        resolved = self._resolved_for()
        client = MCPClient(user_id=USER_ID)
        monkeypatch.setattr(client, "_open_session", AsyncMock(return_value=AsyncMock()))
        monkeypatch.setattr(
            client, "_convert_tools_safe", AsyncMock(return_value=[_mock_tool("t1")])
        )
        monkeypatch.setattr(client, "_record_connection", AsyncMock())

        with (
            patch("app.services.mcp.mcp_client.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.mcp_client.wrap_tools_with_null_filter",
                side_effect=lambda tools, **_: tools,
            ),
            patch("app.services.mcp.mcp_client.store_mcp_tools", new_callable=AsyncMock) as store,
            patch("app.services.mcp.mcp_client.log"),
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)
            await client._do_connect(INTEGRATION_ID)

        store.assert_not_awaited()
        operation, coro = _no_persisted_mcp_state.call_args.args
        assert operation == "mcp_post_connect"
        assert _no_persisted_mcp_state.call_args.kwargs == {"integration_id": INTEGRATION_ID}
        assert coro.cr_code is MCPClient._persist_and_index_tools.__code__

    async def test_the_outbound_config_is_built_for_this_integration(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = MCPClient(user_id=USER_ID)
        mcp_config = _make_mcp_config()
        build_config = AsyncMock(return_value={"mcpServers": {INTEGRATION_ID: {"url": SERVER_URL}}})
        monkeypatch.setattr(client, "_build_config", build_config)

        with (
            patch("app.services.mcp.mcp_client.BaseMCPClient", return_value=AsyncMock()),
            patch("app.services.mcp.mcp_client.log"),
        ):
            await client._open_session(INTEGRATION_ID, mcp_config)

        build_config.assert_awaited_once_with(INTEGRATION_ID, mcp_config)

    async def test_wraps_stamped_tools_with_live_callbacks_and_persists(self):
        raw = [_mock_tool("raw1"), _mock_tool("raw2")]
        wrapped = [_stamped_tool("w1"), _stamped_tool("w2")]
        mock_base = AsyncMock()
        adapter = AsyncMock()
        adapter.create_tools = AsyncMock(return_value=raw)
        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config()
        resolved.source = "platform"
        resolved.custom_doc = None

        with (
            patch("app.services.mcp.mcp_client.IntegrationResolver") as mock_resolver,
            patch("app.services.mcp.mcp_client.BaseMCPClient", return_value=mock_base),
            patch("app.services.mcp.mcp_client.ResilientLangChainAdapter", return_value=adapter),
            patch(
                "app.services.mcp.mcp_client.wrap_tools_with_null_filter", return_value=wrapped
            ) as mock_wrap,
            patch(
                "app.services.mcp.mcp_client.store_mcp_tools", new_callable=AsyncMock
            ) as mock_store_tools,
            patch(
                "app.services.mcp.mcp_client.update_user_integration_status",
                new_callable=AsyncMock,
            ),
            patch(
                "app.services.mcp.mcp_client.invalidate_user_integration_caches",
                new_callable=AsyncMock,
            ) as mock_inval,
            patch("app.services.mcp.mcp_client.log") as mock_log,
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)
            client = MCPClient(user_id=USER_ID)
            client.token_store.get_bearer_token = AsyncMock(return_value=None)
            client._index_platform_mcp_tools = AsyncMock()

            result = await client._do_connect(INTEGRATION_ID)

        assert [t.name for t in result] == ["w1", "w2"]
        assert client._tools[INTEGRATION_ID] is wrapped
        assert client._clients[INTEGRATION_ID] is mock_base

        mock_wrap.assert_called_once()
        assert mock_wrap.call_args.args[0] is raw
        wrap_kwargs = mock_wrap.call_args.kwargs

        # Provenance was stamped before wrapping.
        assert [t.metadata["integration_id"] for t in raw] == [INTEGRATION_ID, INTEGRATION_ID]

        # The evict callback handed to the wrapper really evicts this client's caches.
        client._tools[INTEGRATION_ID] = wrapped
        client._clients[INTEGRATION_ID] = mock_base
        with (
            patch.object(client, "_safe_close_client", new_callable=AsyncMock) as mock_close,
            patch("app.services.mcp.mcp_client._spawn_background") as mock_evict_spawn,
        ):
            wrap_kwargs["on_connection_error"]()
            assert INTEGRATION_ID not in client._clients
            assert INTEGRATION_ID not in client._tools
            coro_arg, label = mock_evict_spawn.call_args[0]
            assert label == f"evict_close_{INTEGRATION_ID}"
            await coro_arg
            mock_close.assert_awaited_once_with(mock_base)

        # The reconnect callback delegates to reconnect_and_call for this integration.
        sentinel = object()
        with patch.object(
            client, "reconnect_and_call", new_callable=AsyncMock, return_value=sentinel
        ) as mock_rec:
            assert await wrap_kwargs["reconnect_and_retry"]("tool_x", {"a": 1}) is sentinel
        mock_rec.assert_awaited_once_with(INTEGRATION_ID, "tool_x", {"a": 1})

        # Persistence is spawned off the connect path (the autouse fixture drops it).
        mock_store_tools.assert_not_awaited()
        mock_inval.assert_not_awaited()
        mock_log.set_ns.assert_called_once_with(
            "mcp",
            operation="connect",
            server_id=INTEGRATION_ID,
            tool_count=2,
            success=True,
        )


class TestBuildOauthAuthUrlExactParams:
    async def _build(self, redirect_path: str | None = None) -> str:
        client = MCPClient(user_id=USER_ID)
        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config(
            requires_auth=True, client_id="my_client", oauth_scopes=["read"]
        )
        oauth_config = _make_oauth_discovery(metadata_overrides={"scopes_supported": ["read"]})

        with (
            patch("app.services.mcp.mcp_oauth.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.mcp_oauth.discover_oauth_config",
                new_callable=AsyncMock,
                return_value=oauth_config,
            ),
            patch("app.services.mcp.mcp_oauth.validate_pkce_support"),
            patch(
                "app.services.mcp.mcp_oauth.PKCEParameters.generate",
                return_value=MagicMock(
                    code_verifier="verifier_123", code_challenge="challenge_456"
                ),
            ),
            patch.object(
                client.token_store, "create_oauth_state", AsyncMock(return_value="state_abc")
            ),
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)

            # Omitted entirely when the test does not care: that is the only way
            # the signature's own default is ever exercised.
            if redirect_path is None:
                url = await build_oauth_auth_url(
                    client.token_store, INTEGRATION_ID, "https://myapp.com/callback"
                )
            else:
                url = await build_oauth_auth_url(
                    client.token_store,
                    INTEGRATION_ID,
                    "https://myapp.com/callback",
                    redirect_path=redirect_path,
                )

        return url

    async def test_query_params_are_exact(self):
        url = await self._build()
        parsed = urlparse(url)
        query = parse_qs(parsed.query)

        assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == (
            "https://auth.example.com/authorize"
        )
        assert query == {
            "client_id": ["my_client"],
            "redirect_uri": ["https://myapp.com/callback"],
            "response_type": ["code"],
            "state": [f"state_abc:{INTEGRATION_ID}:/integrations"],
            "code_challenge": ["challenge_456"],
            "code_challenge_method": ["S256"],
            "resource": [SERVER_URL],
            "scope": ["read"],
        }

    async def test_the_default_redirect_path_is_the_integrations_page(self) -> None:
        """A mangled default state string drops the user somewhere other than the callback's intended redirect."""
        query = parse_qs(urlparse(await self._build()).query)
        assert query["state"] == [f"state_abc:{INTEGRATION_ID}:/integrations"]

    async def test_every_stage_is_handed_this_integration_and_its_discovery(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Losing the integration id on any one stage builds an authorize URL for the wrong server or client, and it still looks well-formed."""
        client = MCPClient(user_id=USER_ID)
        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config(requires_auth=True, client_id="my_client")
        oauth_config = _make_oauth_discovery()
        excluded = {"drop_me"}
        challenge = MagicMock()

        with (
            patch("app.services.mcp.mcp_oauth.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.mcp_oauth.discover_oauth_config",
                new_callable=AsyncMock,
                return_value=oauth_config,
            ) as discover,
            patch(
                "app.services.mcp.mcp_oauth._obtain_auth_client_id",
                new_callable=AsyncMock,
                return_value="cid",
            ) as obtain,
            patch(
                "app.services.mcp.mcp_oauth._build_oauth_scope_string", return_value="read"
            ) as scopes,
            patch("app.services.mcp.mcp_oauth.validate_pkce_support") as pkce_check,
            patch(
                "app.services.mcp.mcp_oauth.PKCEParameters.generate",
                return_value=MagicMock(code_verifier="verifier_123", code_challenge="c"),
            ),
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)
            create_oauth_state = AsyncMock(return_value="state_abc")
            monkeypatch.setattr(client.token_store, "create_oauth_state", create_oauth_state)

            await build_oauth_auth_url(
                client.token_store,
                INTEGRATION_ID,
                "https://myapp.com/callback",
                challenge_data=challenge,
                excluded_scopes=excluded,
            )

        mock_resolver.resolve.assert_awaited_once_with(INTEGRATION_ID)
        discover.assert_awaited_once_with(
            client.token_store, INTEGRATION_ID, resolved.mcp_config, challenge_data=challenge
        )
        obtain.assert_awaited_once_with(
            client.token_store,
            INTEGRATION_ID,
            resolved.mcp_config,
            oauth_config,
            "https://myapp.com/callback",
        )
        pkce_check.assert_called_once_with(oauth_config.as_metadata, INTEGRATION_ID)
        create_oauth_state.assert_awaited_once_with(INTEGRATION_ID, "verifier_123")
        scopes.assert_called_once_with(INTEGRATION_ID, resolved.mcp_config, oauth_config, excluded)

    async def test_state_carries_custom_redirect_path(self):
        url = await self._build(redirect_path="/onboarding")
        query = parse_qs(urlparse(url).query)
        assert query["state"] == [f"state_abc:{INTEGRATION_ID}:/onboarding"]

    async def test_nonce_param_matches_nonce_passed_to_store(self):
        client = MCPClient(user_id=USER_ID)
        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config(
            requires_auth=True, client_id="cid", oauth_scopes=["openid", "profile"]
        )
        oauth_config = _make_oauth_discovery()

        stored_nonce: list[str] = []

        async def _capture_store(iid: str, nonce: str) -> None:
            stored_nonce.append(nonce)

        with (
            patch("app.services.mcp.mcp_oauth.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.mcp_oauth.discover_oauth_config",
                new_callable=AsyncMock,
                return_value=oauth_config,
            ),
            patch("app.services.mcp.mcp_oauth.validate_pkce_support"),
            patch(
                "app.services.mcp.mcp_oauth.PKCEParameters.generate",
                return_value=MagicMock(code_verifier="v", code_challenge="c"),
            ),
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)
            client.token_store.create_oauth_state = AsyncMock(return_value="state")
            client.token_store.store_oauth_nonce = AsyncMock(side_effect=_capture_store)

            url = await build_oauth_auth_url(
                client.token_store, INTEGRATION_ID, "https://callback.com"
            )

        query = parse_qs(urlparse(url).query)
        assert len(stored_nonce) == 1
        assert query["nonce"] == [stored_nonce[0]]
        client.token_store.store_oauth_nonce.assert_awaited_once_with(
            INTEGRATION_ID, stored_nonce[0]
        )


class TestExchangeCodeForTokensExact:
    def _exchange(
        self, *, client_secret: str | None = None, code_verifier: str | None = "verifier123"
    ) -> _TokenExchangeRequest:
        return _TokenExchangeRequest(
            code="authcode",
            redirect_uri="https://myapp.com/callback",
            resource=SERVER_URL,
            client_id="cid",
            client_secret=client_secret,
            code_verifier=code_verifier,
        )

    async def test_posts_exact_form_data_headers_and_timeout(self):
        post = AsyncMock(return_value=_ok_response({"access_token": "at"}))
        with (
            patch(
                "app.services.mcp.mcp_oauth.mcp_http_client",
                return_value=_fake_http_client(post)(),
            ),
        ):
            result = await _exchange_code_for_tokens(
                INTEGRATION_ID, "https://auth.example.com/token", self._exchange()
            )

        post.assert_awaited_once_with(
            "https://auth.example.com/token",
            data={
                "grant_type": "authorization_code",
                "client_id": "cid",
                "code": "authcode",
                "redirect_uri": "https://myapp.com/callback",
                "resource": SERVER_URL,
                "code_verifier": "verifier123",
            },
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
            },
            timeout=30,
        )
        assert result == OidcTokenResponse(access_token="at")

    async def test_missing_verifier_omits_the_key_entirely(self):
        post = AsyncMock(return_value=_ok_response({"access_token": "at"}))
        with patch(
            "app.services.mcp.mcp_oauth.mcp_http_client",
            return_value=_fake_http_client(post)(),
        ):
            await _exchange_code_for_tokens(
                INTEGRATION_ID, "https://auth.example.com/token", self._exchange(code_verifier=None)
            )

        sent_data = post.call_args.kwargs["data"]
        assert sent_data == {
            "grant_type": "authorization_code",
            "client_id": "cid",
            "code": "authcode",
            "redirect_uri": "https://myapp.com/callback",
            "resource": SERVER_URL,
        }

    async def test_secret_adds_basic_auth_header_with_exact_encoding(self):
        post = AsyncMock(return_value=_ok_response({"access_token": "at"}))
        expected_basic = "Basic " + base64.b64encode(b"cid:sec").decode()
        with patch(
            "app.services.mcp.mcp_oauth.mcp_http_client",
            return_value=_fake_http_client(post)(),
        ):
            await _exchange_code_for_tokens(
                INTEGRATION_ID,
                "https://auth.example.com/token",
                self._exchange(client_secret="sec"),
            )

        headers = post.call_args.kwargs["headers"]
        assert headers["Authorization"] == expected_basic

    async def test_no_secret_means_no_authorization_header(self):
        post = AsyncMock(return_value=_ok_response({"access_token": "at"}))
        with patch(
            "app.services.mcp.mcp_oauth.mcp_http_client",
            return_value=_fake_http_client(post)(),
        ):
            await _exchange_code_for_tokens(
                INTEGRATION_ID, "https://auth.example.com/token", self._exchange()
            )

        assert "Authorization" not in post.call_args.kwargs["headers"]

    @pytest.mark.parametrize("status", [200, 201, 299])
    async def test_every_2xx_is_a_successful_exchange(self, status: int) -> None:
        """OAuth servers differ on which 2xx they return; a boundary off by one rejects a token that was actually issued."""
        response = _ok_response({"access_token": "at"})
        response.status_code = status
        with patch(
            "app.services.mcp.mcp_oauth.mcp_http_client",
            return_value=_fake_http_client(AsyncMock(return_value=response))(),
        ):
            result = await _exchange_code_for_tokens(
                INTEGRATION_ID, "https://auth.example.com/token", self._exchange()
            )

        assert result == OidcTokenResponse(access_token="at")

    async def test_the_response_is_validated_and_keeps_the_oidc_id_token(self) -> None:
        body = {"access_token": "at", "token_type": "bearer", "id_token": "h.p.s"}
        with patch(
            "app.services.mcp.mcp_oauth.mcp_http_client",
            return_value=_fake_http_client(AsyncMock(return_value=_ok_response(body)))(),
        ):
            result = await _exchange_code_for_tokens(
                INTEGRATION_ID, "https://auth.example.com/token", self._exchange()
            )

        assert result.token_type == "Bearer"
        assert result.id_token == "h.p.s"

    async def test_a_success_without_an_access_token_is_refused(self) -> None:
        with (
            patch(
                "app.services.mcp.mcp_oauth.mcp_http_client",
                return_value=_fake_http_client(AsyncMock(return_value=_ok_response({})))(),
            ),
            pytest.raises(ValidationError),
        ):
            await _exchange_code_for_tokens(
                INTEGRATION_ID, "https://auth.example.com/token", self._exchange()
            )

    @pytest.mark.parametrize("status", [300, 301, 400])
    async def test_the_first_non_2xx_status_is_an_error(self, status: int) -> None:
        response = MagicMock()
        response.status_code = status
        with (
            patch(
                "app.services.mcp.mcp_oauth.mcp_http_client",
                return_value=_fake_http_client(AsyncMock(return_value=response))(),
            ),
            patch(
                "app.services.mcp.mcp_oauth.parse_oauth_error_response",
                return_value={"error": "invalid_grant", "error_description": "Code expired"},
            ) as parse,
            patch("app.services.mcp.mcp_oauth.log"),
        ):
            with pytest.raises(ValueError):
                await _exchange_code_for_tokens(
                    INTEGRATION_ID, "https://auth.example.com/token", self._exchange()
                )

        # Parsed from the response itself — the body is where the OAuth error lives.
        parse.assert_called_once_with(response)

    async def test_an_error_without_a_description_says_unknown_error(self) -> None:
        """The raised message reaches the user's reconnect screen, so the placeholder must read as English, not an empty tail."""
        response = MagicMock()
        response.status_code = 400
        with (
            patch(
                "app.services.mcp.mcp_oauth.mcp_http_client",
                return_value=_fake_http_client(AsyncMock(return_value=response))(),
            ),
            patch(
                "app.services.mcp.mcp_oauth.parse_oauth_error_response",
                return_value={"error": "invalid_grant"},
            ),
            patch("app.services.mcp.mcp_oauth.log"),
        ):
            with pytest.raises(ValueError) as exc_info:
                await _exchange_code_for_tokens(
                    INTEGRATION_ID, "https://auth.example.com/token", self._exchange()
                )

        assert str(exc_info.value) == "Token exchange failed: invalid_grant - Unknown error"

    async def test_error_response_logs_exact_kwargs_and_raises_exact_message(self):
        bad_response = MagicMock()
        bad_response.status_code = 400
        with (
            patch(
                "app.services.mcp.mcp_oauth.mcp_http_client",
                return_value=_fake_http_client(AsyncMock(return_value=bad_response))(),
            ),
            patch(
                "app.services.mcp.mcp_oauth.parse_oauth_error_response",
                return_value={"error": "invalid_grant", "error_description": "Code expired"},
            ),
            patch("app.services.mcp.mcp_oauth.log") as mock_log,
        ):
            with pytest.raises(
                ValueError, match=r"^Token exchange failed: invalid_grant - Code expired$"
            ):
                await _exchange_code_for_tokens(
                    INTEGRATION_ID, "https://auth.example.com/token", self._exchange()
                )

        mock_log.error.assert_called_once_with(
            f"{LogTag.MCP} Token exchange failed",
            integration_id=INTEGRATION_ID,
            oauth_error="invalid_grant",
            oauth_error_description="Code expired",
        )


@pytest.mark.usefixtures("fake_redis")
class TestHandleOauthCallbackNonceEnforcement:
    """A stored nonce must gate the whole exchange — every mismatch path fails loud."""

    def _make_client(self, monkeypatch: pytest.MonkeyPatch) -> tuple[MCPClient, AsyncMock]:
        """Client with a verified state; returned with its store_oauth_tokens mock."""
        client = MCPClient(user_id=USER_ID)
        store_oauth_tokens = AsyncMock()
        monkeypatch.setattr(
            client.token_store, "verify_oauth_state", AsyncMock(return_value=(True, "verifier"))
        )
        monkeypatch.setattr(client.token_store, "get_and_delete_oauth_nonce", AsyncMock())
        monkeypatch.setattr(client.token_store, "store_oauth_tokens", store_oauth_tokens)
        return client, store_oauth_tokens

    async def _run_callback(
        self,
        client: MCPClient,
        tokens: dict[str, Any],
        stored_nonce: str | None,
        connect_after_oauth: AsyncMock | None = None,
    ) -> None:
        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config(requires_auth=True, client_id="cid")

        with (
            patch.object(
                client.token_store,
                "get_and_delete_oauth_nonce",
                AsyncMock(return_value=stored_nonce),
            ),
            patch("app.services.mcp.mcp_oauth.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.mcp_oauth.discover_oauth_config",
                new_callable=AsyncMock,
                return_value=_make_oauth_discovery(),
            ),
            patch("app.services.mcp.mcp_oauth.validate_jwt_issuer", return_value=True),
            patch(
                "app.services.mcp.mcp_oauth.mcp_http_client",
                return_value=_fake_http_client(AsyncMock(return_value=_ok_response(tokens)))(),
            ),
            patch(
                "app.services.mcp.mcp_oauth.update_user_integration_status",
                new_callable=AsyncMock,
            ),
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)
            await handle_oauth_callback(
                client.token_store,
                INTEGRATION_ID,
                McpGrant(state="state", code="code"),
                "https://callback.com",
                connect_after_oauth=connect_after_oauth or AsyncMock(),
            )

    async def test_the_exchange_and_the_nonce_check_are_scoped_to_this_integration(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Losing the integration id on any hop exchanges the code against the wrong token endpoint or the wrong stored nonce."""
        client, _ = self._make_client(monkeypatch)
        tokens = OidcTokenResponse(
            access_token="at", id_token=_make_id_token({"nonce": "stored_nonce"})
        )
        validate_oidc_nonce = MagicMock()
        monkeypatch.setattr(mcp_oauth, "_validate_oidc_nonce", validate_oidc_nonce)
        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config(requires_auth=True, client_id="cid")
        oauth_config = _make_oauth_discovery()

        with (
            patch("app.services.mcp.mcp_oauth.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.mcp_oauth.discover_oauth_config",
                new_callable=AsyncMock,
                return_value=oauth_config,
            ) as discover,
            patch(
                "app.services.mcp.mcp_oauth._exchange_code_for_tokens",
                new_callable=AsyncMock,
                return_value=tokens,
            ) as exchange,
            patch(
                "app.services.mcp.mcp_oauth.resolve_oauth_client",
                new_callable=AsyncMock,
                return_value=OAuthClient("cid", None),
            ) as credentials,
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)
            monkeypatch.setattr(
                client.token_store,
                "get_and_delete_oauth_nonce",
                AsyncMock(return_value="stored_nonce"),
            )
            await handle_oauth_callback(
                client.token_store,
                INTEGRATION_ID,
                McpGrant(state="state", code="the-code"),
                "https://callback.com",
                connect_after_oauth=AsyncMock(),
            )

        discover.assert_awaited_once_with(client.token_store, INTEGRATION_ID, resolved.mcp_config)
        credentials.assert_awaited_once_with(
            client.token_store,
            INTEGRATION_ID,
            resolved.mcp_config,
            oauth_config,
            CredentialPurpose.AUTHORIZE,
        )
        assert last_await(exchange).kwargs["integration_id"] == INTEGRATION_ID
        assert last_await(exchange).kwargs["token_endpoint"] == "https://auth.example.com/token"
        validate_oidc_nonce.assert_called_once_with(INTEGRATION_ID, "stored_nonce", tokens.id_token)

    async def test_nonce_mismatch_aborts_before_tokens_are_stored(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, store_oauth_tokens = self._make_client(monkeypatch)
        tokens = {
            "access_token": "at",
            "token_type": "Bearer",
            "id_token": _make_id_token({"nonce": "attacker_nonce"}),
        }
        with pytest.raises(ValueError, match=r"^OIDC nonce mismatch .* possible replay attack$"):
            await self._run_callback(client, tokens, stored_nonce="stored_nonce")
        store_oauth_tokens.assert_not_awaited()

    async def test_missing_id_token_with_stored_nonce_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, store_oauth_tokens = self._make_client(monkeypatch)
        tokens = {"access_token": "at", "token_type": "Bearer"}
        with pytest.raises(ValueError) as exc_info:
            await self._run_callback(client, tokens, stored_nonce="stored_nonce")
        assert str(exc_info.value) == (
            f"OIDC nonce validation failed for {INTEGRATION_ID}: "
            "token response contained no id_token"
        )
        store_oauth_tokens.assert_not_awaited()

    async def test_undecodable_id_token_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        client, store_oauth_tokens = self._make_client(monkeypatch)
        tokens = {
            "access_token": "at",
            "token_type": "Bearer",
            "id_token": "not-a-jwt",
        }
        with pytest.raises(ValueError, match="could not decode id_token"):
            await self._run_callback(client, tokens, stored_nonce="stored_nonce")
        store_oauth_tokens.assert_not_awaited()

    async def test_id_token_without_nonce_claim_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, store_oauth_tokens = self._make_client(monkeypatch)
        tokens = {
            "access_token": "at",
            "token_type": "Bearer",
            "id_token": _make_id_token({"sub": "user-1"}),
        }
        with pytest.raises(ValueError) as exc_info:
            await self._run_callback(client, tokens, stored_nonce="stored_nonce")
        assert str(exc_info.value) == (
            f"OIDC nonce validation failed for {INTEGRATION_ID}: id_token carries no nonce claim"
        )
        store_oauth_tokens.assert_not_awaited()

    async def test_matching_nonce_proceeds_to_storage_then_connects(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client, store_oauth_tokens = self._make_client(monkeypatch)
        tokens = {
            "access_token": "at",
            "token_type": "Bearer",
            "expires_in": 3600,
            "id_token": _make_id_token({"nonce": "stored_nonce"}),
        }
        connect_after_oauth = AsyncMock()
        await self._run_callback(
            client, tokens, stored_nonce="stored_nonce", connect_after_oauth=connect_after_oauth
        )

        connect_after_oauth.assert_awaited_once_with(INTEGRATION_ID)
        store_oauth_tokens.assert_awaited_once()
        assert store_oauth_tokens.await_args is not None
        call_kwargs = store_oauth_tokens.await_args.kwargs
        assert call_kwargs["integration_id"] == INTEGRATION_ID
        assert call_kwargs["access_token"] == "at"
        assert call_kwargs["refresh_token"] is None


class TestServerUrlMatchingHelpersExact:
    def _resolved_with(self, server_url: str | None) -> MagicMock:
        resolved = MagicMock()
        resolved.mcp_config = (
            None if server_url is None else _make_mcp_config(server_url=server_url)
        )
        return resolved

    def test_matches_normalized_urls(self):
        target = _normalize_server_url(SERVER_URL)
        assert _resolved_matches_server_url(self._resolved_with(SERVER_URL + "/"), target) is True
        assert (
            _resolved_matches_server_url(self._resolved_with("HTTPS://MCP.EXAMPLE.COM/v1"), target)
            is True
        )
        assert (
            _resolved_matches_server_url(self._resolved_with("https://other.com"), target) is False
        )

    def test_rejects_none_resolution_and_missing_config(self):
        assert _resolved_matches_server_url(None, "anything") is False
        assert _resolved_matches_server_url(self._resolved_with(None), "anything") is False

    async def test_match_active_client_returns_first_matching_integration_id(self):
        client = MCPClient(user_id=USER_ID)
        client._clients["aaa"] = MagicMock()
        client._clients["bbb"] = MagicMock()
        target = _normalize_server_url(SERVER_URL)
        resolutions = {
            "aaa": self._resolved_with("https://elsewhere.io"),
            "bbb": self._resolved_with(SERVER_URL),
        }

        with (
            patch("app.services.mcp.server_routing.IntegrationResolver") as mock_resolver,
            # Both are still connected; the gate is exercised in its own test.
            patch.object(client, "is_connected_db", new_callable=AsyncMock, return_value=True),
        ):
            mock_resolver.resolve = AsyncMock(side_effect=lambda iid: resolutions[iid])
            match = await _match_active_client_by_server_url(client, target)

        assert match == "bbb"

    async def test_match_active_client_skips_an_integration_revoked_elsewhere(self):
        """A warm session is not authorization; disconnect only clears the dicts of the replica that handled it, not the others."""
        client = MCPClient(user_id=USER_ID)
        client._clients["bbb"] = MagicMock()
        target = _normalize_server_url(SERVER_URL)

        with (
            patch("app.services.mcp.server_routing.IntegrationResolver") as mock_resolver,
            patch.object(client, "is_connected_db", new_callable=AsyncMock, return_value=False),
        ):
            mock_resolver.resolve = AsyncMock(return_value=self._resolved_with(SERVER_URL))
            match = await _match_active_client_by_server_url(client, target)

        assert match is None

    async def test_match_active_client_skips_a_revoked_one_and_returns_a_live_one(self):
        # Two warm clients match the URL; the first is revoked in the DB. The scan
        # must SKIP it (not stop) and return the second, live one — keyed by the
        # right integration id.
        client = MCPClient(user_id=USER_ID)
        client._clients["revoked"] = MagicMock()
        client._clients["live"] = MagicMock()
        target = _normalize_server_url(SERVER_URL)

        with (
            patch("app.services.mcp.server_routing.IntegrationResolver") as mock_resolver,
            patch.object(
                client,
                "is_connected_db",
                new_callable=AsyncMock,
                side_effect=lambda iid: iid == "live",
            ),
        ):
            mock_resolver.resolve = AsyncMock(return_value=self._resolved_with(SERVER_URL))
            match = await _match_active_client_by_server_url(client, target)

        assert match == "live"

    async def test_match_active_client_returns_none_when_nothing_matches(self):
        client = MCPClient(user_id=USER_ID)
        client._clients["aaa"] = MagicMock()
        target = _normalize_server_url(SERVER_URL)
        with patch("app.services.mcp.server_routing.IntegrationResolver") as mock_resolver:
            mock_resolver.resolve = AsyncMock(
                return_value=self._resolved_with("https://elsewhere.io")
            )
            match = await _match_active_client_by_server_url(client, target)

        assert match is None

    def test_connectable_candidate_ids_keeps_only_connected_in_order(self):
        docs = [
            _user_integration("a", IntegrationStatus.CONNECTED),
            _user_integration("b", IntegrationStatus.CREATED),
            _user_integration("c", IntegrationStatus.CONNECTED),
            _user_integration("d", IntegrationStatus.EXPIRED),
        ]
        assert _connectable_candidate_ids(docs) == ["a", "c"]

    def test_connectable_candidate_ids_empty_for_no_docs(self):
        assert _connectable_candidate_ids([]) == []


class TestConnectAfterOauth:
    """The post-OAuth connect runs detached; only demonstrably dead credentials may reset the integration."""

    @pytest.fixture(autouse=True)
    def _run_inline(self) -> Iterator[None]:
        def _no_loop(coro: Any, label: str) -> None:
            coro.close()

        with (
            patch("app.services.mcp.mcp_client._spawn_background", side_effect=_no_loop),
            patch("app.services.mcp.mcp_client.publish_tools_setup", AsyncMock(return_value=True)),
        ):
            yield

    async def test_connects_the_authorized_integration(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = MCPClient(user_id=USER_ID)
        connect = AsyncMock(return_value=[])
        monkeypatch.setattr(client, "connect", connect)
        reset_to_disconnected = AsyncMock()
        monkeypatch.setattr(client, "_reset_to_disconnected", reset_to_disconnected)

        await client.connect_after_oauth(INTEGRATION_ID)

        connect.assert_awaited_once_with(INTEGRATION_ID)
        reset_to_disconnected.assert_not_awaited()

    async def test_tools_already_in_memory_end_the_running_setup_as_ready(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = MCPClient(user_id=USER_ID)
        client._tools[INTEGRATION_ID] = []
        monkeypatch.setattr(client, "connect", AsyncMock(return_value=[]))
        publish = AsyncMock(return_value=True)
        monkeypatch.setattr(mcp_client, "publish_tools_setup", publish)

        await client.connect_after_oauth(INTEGRATION_ID)

        assert publish.await_args_list == [
            call(USER_ID, INTEGRATION_ID, ToolsSetup.RUNNING),
            call(USER_ID, INTEGRATION_ID, ToolsSetup.READY, only_from=ToolsSetup.RUNNING),
        ]

    @pytest.mark.parametrize(
        "error", [RuntimeError("401 Unauthorized"), RuntimeError("authentication rejected")]
    )
    async def test_an_auth_failure_resets_the_integration(
        self, monkeypatch: pytest.MonkeyPatch, error: Exception
    ) -> None:
        client = MCPClient(user_id=USER_ID)
        monkeypatch.setattr(client, "connect", AsyncMock(side_effect=error))
        reset_to_disconnected = AsyncMock()
        monkeypatch.setattr(client, "_reset_to_disconnected", reset_to_disconnected)

        with patch("app.services.mcp.mcp_client.log"):
            await client.connect_after_oauth(INTEGRATION_ID)

        reset_to_disconnected.assert_awaited_once_with(INTEGRATION_ID)

    async def test_a_transient_failure_keeps_the_fresh_tokens(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = MCPClient(user_id=USER_ID)
        monkeypatch.setattr(
            client, "connect", AsyncMock(side_effect=RuntimeError("503 Service Unavailable"))
        )
        reset_to_disconnected = AsyncMock()
        monkeypatch.setattr(client, "_reset_to_disconnected", reset_to_disconnected)

        with patch("app.services.mcp.mcp_client.log") as mock_log:
            await client.connect_after_oauth(INTEGRATION_ID)

        reset_to_disconnected.assert_not_awaited()
        mock_log.error.assert_called_once_with(
            f"{LogTag.MCP} background connect after OAuth failed",
            integration_id=INTEGRATION_ID,
            error_type="RuntimeError",
            terminal=False,
        )


class TestTerminalAuthFailure:
    """Only a demonstrably dead credential may wipe an integration."""

    @staticmethod
    def _http_error(status: int, body: object) -> Exception:
        response = MagicMock(status_code=status)
        response.json.return_value = body
        return _ErrorWithResponse(response)

    def test_a_spec_oauth_error_code_in_the_body_is_terminal(self):
        error = self._http_error(400, {"error": "INVALID_GRANT", "error_description": "revoked"})

        assert is_terminal_auth_failure(error) is True

    def test_a_non_terminal_oauth_error_code_is_not(self):
        error = self._http_error(400, {"error": "temporarily_unavailable"})

        assert is_terminal_auth_failure(error) is False

    def test_a_body_without_an_error_code_is_not(self):
        assert is_terminal_auth_failure(self._http_error(400, {"detail": "bad"})) is False


class TestSpawnBackground:
    async def test_the_work_runs_in_its_own_wide_event_named_for_it(self):
        """Detached from the request, its log.set() fields reach Loki only inside a boundary."""
        seen: dict[str, Any] = {}

        async def _work() -> None:
            seen.update(log.get())

        task = _spawn_background(_work(), "reconnect")
        assert task is not None
        await task

        assert task.get_name() == "mcp:reconnect"
        assert seen["task"] == "mcp:reconnect"


async def test_a_tool_owner_lookup_without_an_mcp_client_logs_the_tool_and_finds_none() -> None:
    with (
        patch(
            "app.services.mcp.mcp_client.get_mcp_client",
            AsyncMock(side_effect=ConnectionError("pool down")),
        ),
        patch("app.services.mcp.mcp_client.log") as mock_log,
    ):
        assert await mcp_tool_owner(USER_ID, "posthog_search") is None

    mock_log.warning.assert_called_once_with(
        f"{LogTag.MCP} MCP client unavailable for a tool owner lookup",
        user_id=USER_ID,
        tool_name="posthog_search",
        error_type="ConnectionError",
    )


class TestBuildOauthAuthUrlRedirectSafety:
    async def test_an_unsafe_redirect_path_falls_back_to_integrations(self) -> None:
        client = MCPClient(user_id=USER_ID)
        resolved = MagicMock()
        resolved.mcp_config = _make_mcp_config(
            requires_auth=True, client_id="my_client", oauth_scopes=["read"]
        )
        oauth_config = _make_oauth_discovery()
        with (
            patch("app.services.mcp.mcp_oauth.IntegrationResolver") as mock_resolver,
            patch(
                "app.services.mcp.mcp_oauth.discover_oauth_config",
                new_callable=AsyncMock,
                return_value=oauth_config,
            ),
            patch("app.services.mcp.mcp_oauth.validate_pkce_support"),
            patch(
                "app.services.mcp.mcp_oauth.PKCEParameters.generate",
                return_value=MagicMock(code_verifier="v", code_challenge="c"),
            ),
            patch.object(
                client.token_store, "create_oauth_state", AsyncMock(return_value="state_abc")
            ),
        ):
            mock_resolver.resolve = AsyncMock(return_value=resolved)
            url = await build_oauth_auth_url(
                client.token_store,
                INTEGRATION_ID,
                "https://myapp.com/callback",
                redirect_path="https://evil.example",
            )
        assert parse_qs(urlparse(url).query)["state"] == [
            f"state_abc:{INTEGRATION_ID}:/integrations"
        ]


@pytest.mark.parametrize(
    "extra",
    [{}, {"x-unserializable": {1, 2}}],
    ids=["cached by its JSON", "not JSON-serializable"],
)
def test_the_memoized_schema_converter_builds_the_schemas_model(extra: dict[str, object]) -> None:
    schema: dict[str, object] = {
        "type": "object",
        "properties": {"memo_probe": {"type": "string"}},
        "required": ["memo_probe"],
        **extra,
    }

    resilient_adapter._cached_jsonschema_to_pydantic_by_key.cache_clear()

    model = resilient_adapter._memoized_jsonschema_to_pydantic(schema)

    assert list(model.model_fields) == ["memo_probe"]
