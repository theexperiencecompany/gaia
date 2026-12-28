"""Unit tests for integration service operations.

Covers:
- integration_service.py (get_user_available_tool_namespaces, build_creator_lookup_stages,
  format_community_integrations)
- integration_resolver.py (IntegrationResolver.resolve, get_mcp_config, get_server_url)
- integration_connection_service.py (build_integrations_config, connect_mcp_integration,
  connect_composio_integration, disconnect_integration,
  _invalidate_caches)
- user_integrations.py (get_user_integrations, get_user_integration_records,
  add_user_integration, remove_user_integration, check_user_has_integration)
- integration_capabilities.py (get_user_integration_capabilities)
- user_integration_status.py (update_user_integration_status)
- custom_crud.py (create_custom_integration, update_custom_integration,
  delete_custom_integration, create_and_connect_custom_integration)
"""

from collections.abc import Callable, Iterator
from datetime import UTC, datetime
import inspect
from types import SimpleNamespace
from typing import Any, TypeVar, cast
from unittest.mock import ANY, AsyncMock, MagicMock, call, patch, sentinel
import uuid

import pytest
from redis.exceptions import RedisError

from app.agents.core.integration_capabilities import (
    get_user_integration_capabilities,
)
from app.config.settings import settings
from app.constants.cache import MCP_TOOLS_CACHE_KEY
from app.constants.connectors import MANAGED_BY_CONNECTOR
from app.constants.integrations import (
    INTEGRATION_STATUS_UPDATE_EVENT,
    MAX_ACCOUNTS_PER_INTEGRATION,
    ConnectEntry,
    IntegrationStatus,
)
from app.constants.public_pages import PublicPageDomain
from app.constants.scouts import FORGET_SCOUT_TASK, SCOUT_FORGET_GRACE
from app.core.websocket_manager import websocket_manager
from app.db.repositories.errors import AlreadyExistsError, RepositoryError
from app.db.repositories.scouts import scouts_repository
from app.db.repositories.signal_memory import signal_memory_repository
from app.db.repositories.user_integrations import ConnectTransition
from app.helpers.mcp_helpers import get_api_base_url
from app.models.integration_models import (
    CreateCustomIntegrationRequest,
    Integration,
    IntegrationAccount,
    IntegrationAccountStatus,
    IntegrationCapability,
    IntegrationResponse,
    IntegrationWithCreator,
    StoredIntegrationTool,
    UpdateCustomIntegrationRequest,
    UserIntegrationDocument,
    UserIntegrationsListResponse,
)
from app.models.mcp_config import (
    ComposioConfig,
    McpAuthChallenge,
    MCPConfig,
    McpProbeResult,
    SubAgentConfig,
)
from app.models.oauth_models import ConnectStart
from app.schemas.integrations.responses import (
    CommunityIntegrationItem,
    ConnectIntegrationResponse,
    IntegrationSuccessResponse,
)
from app.services.briefing.scouts import lifecycle as scout_lifecycle
from app.services.composio import auth_config_resolver
from app.services.integrations.custom_crud import (
    create_and_connect_custom_integration,
    create_custom_integration,
    delete_custom_integration,
    update_custom_integration,
)
from app.services.integrations.integration_connection_service import (
    _handle_auth_required,
    _invalidate_caches,
    _McpConnectTarget,
    _redirect_to_oauth,
    build_integrations_config,
    connect_composio_integration,
    connect_failure_copy,
    connect_mcp_integration,
    disconnect_integration,
    remove_from_workspace,
)
from app.services.integrations.integration_resolver import (
    IntegrationResolver,
    ResolvedIntegration,
    can_user_access_integration,
    is_integration_public,
)
from app.services.integrations.integration_service import (
    format_community_integrations,
    get_user_available_tool_namespaces,
)
from app.services.integrations.user_integration_status import (
    update_user_integration_status,
)
from app.services.integrations.user_integrations import (
    add_user_integration,
    check_user_has_integration,
    get_connected_integrations_named,
    get_user_integration_records,
    get_user_integrations,
    remove_user_integration,
)
from app.utils.redis_utils import RedisPoolManager
from tests.connector_factories import approval_of, make_connector_spec
from tests.factories import make_oauth_integration
from tests.helpers import captured_wide_event, last_await, present
from tests.integration_account_factories import (
    EXPIRED_AT,
    make_integration_account,
    make_integration_record,
)

# ---------------------------------------------------------------------------
# Shared constants & helpers
# ---------------------------------------------------------------------------

USER_ID = "507f1f77bcf86cd799439011"
USER_ID_2 = "507f1f77bcf86cd799439022"
INTEGRATION_ID = "test-integration-123"
CUSTOM_INTEGRATION_ID = "custom-int-uuid-456"
SERVER_URL = "https://mcp.example.com/v1"

_Fn = TypeVar("_Fn", bound=Callable[..., object])


def _uncached(fn: _Fn) -> _Fn:
    """Reach past a functools.wraps cache decorator; the original has the wrapper's signature."""
    return cast(_Fn, inspect.unwrap(fn))


@pytest.fixture
def build_oauth_auth_url() -> Iterator[AsyncMock]:
    """Patch the MCP OAuth URL builder where both the platform and the custom connect paths call it."""
    mock = AsyncMock()
    with (
        patch(
            "app.services.integrations.integration_connection_service.build_oauth_auth_url", mock
        ),
        patch("app.services.integrations.custom_crud.build_oauth_auth_url", mock),
    ):
        yield mock


def _make_custom_doc(
    *,
    integration_id: str = CUSTOM_INTEGRATION_ID,
    name: str = "Custom MCP",
    created_by: str = USER_ID,
    server_url: str = SERVER_URL,
    requires_auth: bool = False,
    is_public: bool = False,
) -> dict[str, Any]:
    return {
        "integration_id": integration_id,
        "name": name,
        "description": "A custom integration",
        "category": "custom",
        "managed_by": "mcp",
        "source": "custom",
        "is_public": is_public,
        "created_by": created_by,
        "mcp_config": {
            "server_url": server_url,
            "requires_auth": requires_auth,
            "auth_type": "none",
        },
        "tools": [],
        "icon_url": None,
        "display_priority": 0,
        "is_featured": False,
        "created_at": datetime.now(UTC),
        "clone_count": 0,
    }


def _make_custom_integration(**kwargs: Any) -> Integration:
    """Build a custom integration as the repository returns it (typed model)."""
    return Integration.model_validate(_make_custom_doc(**kwargs))


# ---------------------------------------------------------------------------
# IntegrationResolver tests
# ---------------------------------------------------------------------------


class TestIntegrationResolverResolve:
    """Tests for IntegrationResolver.resolve()."""

    @patch("app.services.integrations.integration_resolver.integration_repository")
    @patch("app.services.integrations.integration_resolver.get_integration_by_id")
    async def test_resolve_platform_integration_with_mcp_config(self, mock_get_by_id, mock_repo):
        mcp_cfg = MCPConfig(server_url=SERVER_URL, requires_auth=True, auth_type="oauth")
        oauth_int = make_oauth_integration(
            integration_id="github", managed_by="mcp", mcp_config=mcp_cfg
        )
        mock_get_by_id.return_value = oauth_int

        result = await IntegrationResolver.resolve("github")

        assert result is not None
        assert result.source == "platform"
        assert result.integration_id == "github"
        assert result.requires_auth is True
        assert result.auth_type == "oauth"
        assert result.mcp_config == mcp_cfg
        assert result.platform_integration == oauth_int
        assert result.custom_doc is None
        mock_repo.get_custom.assert_not_called()

    @patch("app.services.integrations.integration_resolver.integration_repository")
    @patch("app.services.integrations.integration_resolver.get_integration_by_id")
    async def test_resolve_platform_with_composio_config(self, mock_get_by_id, mock_repo):
        composio_cfg = ComposioConfig(auth_config_id="auth_123", toolkit="slack_toolkit")
        oauth_int = make_oauth_integration(
            integration_id="slack", managed_by="composio", composio_config=composio_cfg
        )
        mock_get_by_id.return_value = oauth_int

        result = await IntegrationResolver.resolve("slack")

        assert result is not None
        assert result.requires_auth is True
        assert result.auth_type == "oauth"
        assert result.source == "platform"

    @patch("app.services.integrations.integration_resolver.integration_repository")
    @patch("app.services.integrations.integration_resolver.get_integration_by_id")
    async def test_resolve_platform_no_auth(self, mock_get_by_id, mock_repo):
        """Platform integration with no mcp or composio config — requires no auth."""
        mcp_cfg = MCPConfig(server_url=SERVER_URL, requires_auth=False)
        oauth_int = make_oauth_integration(
            integration_id="public-tool", managed_by="mcp", mcp_config=mcp_cfg
        )
        mock_get_by_id.return_value = oauth_int

        result = await IntegrationResolver.resolve("public-tool")

        assert result is not None
        assert result.requires_auth is False
        assert result.auth_type == "none"

    @patch("app.services.integrations.integration_resolver.integration_repository")
    @patch("app.services.integrations.integration_resolver.get_integration_by_id")
    async def test_resolve_custom_integration_from_postgres(self, mock_get_by_id, mock_repo):
        mock_get_by_id.return_value = None
        integration = _make_custom_integration()
        mock_repo.get_custom = AsyncMock(return_value=integration)

        result = await IntegrationResolver.resolve(CUSTOM_INTEGRATION_ID)

        assert result is not None
        assert result.source == "custom"
        assert result.name == "Custom MCP"
        assert result.managed_by == "mcp"
        assert result.platform_integration is None
        # custom_doc is the integration's model_dump (backward-compat dict).
        assert present(result.custom_doc)["integration_id"] == CUSTOM_INTEGRATION_ID
        assert isinstance(result.mcp_config, MCPConfig)
        assert result.mcp_config.server_url == SERVER_URL

    @patch("app.services.integrations.integration_resolver.integration_repository")
    @patch("app.services.integrations.integration_resolver.get_integration_by_id")
    async def test_resolve_custom_integration_no_mcp_config(self, mock_get_by_id, mock_repo):
        mock_get_by_id.return_value = None
        integration = _make_custom_integration().model_copy(update={"mcp_config": None})
        mock_repo.get_custom = AsyncMock(return_value=integration)

        result = await IntegrationResolver.resolve(CUSTOM_INTEGRATION_ID)

        assert result is not None
        assert result.mcp_config is None
        assert result.requires_auth is False
        assert result.auth_type == "none"

    @patch("app.services.integrations.integration_resolver.integration_repository")
    @patch("app.services.integrations.integration_resolver.get_integration_by_id")
    async def test_resolve_custom_reads_auth_off_mcp_config(self, mock_get_by_id, mock_repo):
        mock_get_by_id.return_value = None
        doc = _make_custom_doc()
        doc["mcp_config"]["requires_auth"] = True
        doc["mcp_config"]["auth_type"] = "bearer"
        mock_repo.get_custom = AsyncMock(return_value=Integration.model_validate(doc))

        result = await IntegrationResolver.resolve(CUSTOM_INTEGRATION_ID)

        assert result is not None
        assert (result.requires_auth, result.auth_type) == (True, "bearer")

    @patch("app.services.integrations.integration_resolver.integration_repository")
    @patch("app.services.integrations.integration_resolver.get_integration_by_id")
    async def test_resolve_not_found_returns_none(self, mock_get_by_id, mock_repo):
        mock_get_by_id.return_value = None
        mock_repo.get_custom = AsyncMock(return_value=None)

        result = await IntegrationResolver.resolve("nonexistent")

        assert result is None


class TestIntegrationResolverHelpers:
    """Tests for IntegrationResolver helper methods."""

    @patch.object(IntegrationResolver, "resolve", new_callable=AsyncMock)
    async def test_get_mcp_config_found(self, mock_resolve):
        mcp_cfg = MCPConfig(server_url=SERVER_URL)
        mock_resolve.return_value = ResolvedIntegration(
            integration_id="x",
            name="X",
            description="",
            category="c",
            managed_by="mcp",
            source="custom",
            requires_auth=False,
            auth_type=None,
            mcp_config=mcp_cfg,
            platform_integration=None,
            custom_doc=None,
        )

        result = await IntegrationResolver.get_mcp_config("x")
        assert result == mcp_cfg

    @patch.object(IntegrationResolver, "resolve", new_callable=AsyncMock)
    async def test_get_mcp_config_not_found(self, mock_resolve):
        mock_resolve.return_value = None

        result = await IntegrationResolver.get_mcp_config("missing")
        assert result is None

    @patch.object(IntegrationResolver, "get_mcp_config", new_callable=AsyncMock)
    async def test_get_server_url_found(self, mock_get_cfg):
        mock_get_cfg.return_value = MCPConfig(server_url=SERVER_URL)

        result = await IntegrationResolver.get_server_url("x")
        assert result == SERVER_URL

    @patch.object(IntegrationResolver, "get_mcp_config", new_callable=AsyncMock)
    async def test_get_server_url_no_config(self, mock_get_cfg):
        mock_get_cfg.return_value = None

        result = await IntegrationResolver.get_server_url("x")
        assert result is None


class TestIntegrationVisibility:
    """One access predicate: public, caller-owned, or already in the caller's workspace."""

    @staticmethod
    def _resolved(*, source: str, custom_doc: dict[str, object] | None) -> ResolvedIntegration:
        return ResolvedIntegration(
            integration_id="x",
            name="X",
            description="",
            category="c",
            managed_by="mcp",
            source=source,
            requires_auth=False,
            auth_type="none",
            mcp_config=None,
            platform_integration=None,
            custom_doc=custom_doc,
        )

    def test_platform_integrations_are_public(self) -> None:
        assert is_integration_public(self._resolved(source="platform", custom_doc=None)) is True

    def test_published_custom_integrations_are_public(self) -> None:
        resolved = self._resolved(source="custom", custom_doc={"is_public": True})
        assert is_integration_public(resolved) is True

    def test_private_custom_integrations_are_not_public(self) -> None:
        resolved = self._resolved(source="custom", custom_doc={"is_public": False})
        assert is_integration_public(resolved) is False

    def test_custom_integration_without_a_doc_is_not_public(self) -> None:
        assert is_integration_public(self._resolved(source="custom", custom_doc=None)) is False

    async def test_public_integration_is_accessible_to_any_user(self) -> None:
        resolved = self._resolved(source="custom", custom_doc={"is_public": True})
        assert await can_user_access_integration(resolved, "user-a") is True

    async def test_creator_can_access_a_private_integration(self) -> None:
        resolved = self._resolved(
            source="custom", custom_doc={"is_public": False, "created_by": "user-a"}
        )
        assert await can_user_access_integration(resolved, "user-a") is True

    async def test_workspace_member_can_access_a_private_integration(self) -> None:
        resolved = self._resolved(
            source="custom", custom_doc={"is_public": False, "created_by": "user-a"}
        )
        with patch(
            "app.services.integrations.integration_resolver.user_integration_repository.exists",
            new_callable=AsyncMock,
            return_value=True,
        ) as exists:
            assert await can_user_access_integration(resolved, "user-b") is True
        exists.assert_awaited_once_with("user-b", "x")

    async def test_other_user_cannot_access_a_private_integration(self) -> None:
        resolved = self._resolved(
            source="custom", custom_doc={"is_public": False, "created_by": "user-a"}
        )
        with patch(
            "app.services.integrations.integration_resolver.user_integration_repository.exists",
            new_callable=AsyncMock,
            return_value=False,
        ):
            assert await can_user_access_integration(resolved, "user-b") is False


# ---------------------------------------------------------------------------
# integration_service.py tests
# ---------------------------------------------------------------------------


class TestGetUserAvailableToolNamespaces:
    """Tests for get_user_available_tool_namespaces."""

    @patch(
        "app.services.integrations.integration_service.IntegrationResolver.get_server_url",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.integration_service.derive_integration_namespace")
    @patch("app.services.integrations.integration_service.get_integration_by_id")
    @patch(
        "app.services.integrations.integration_service.get_all_integrations_status",
        new_callable=AsyncMock,
    )
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    async def test_returns_core_namespaces_when_no_integrations(
        self, mock_status, mock_get_by_id, mock_derive, mock_server_url
    ):
        mock_status.return_value = {}

        result = (await _uncached(get_user_available_tool_namespaces)(USER_ID)).namespaces

        assert "general" in result
        assert "subagents" in result

    @patch(
        "app.services.integrations.integration_service.IntegrationResolver.get_server_url",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.integration_service.derive_integration_namespace")
    @patch("app.services.integrations.integration_service.get_integration_by_id")
    @patch(
        "app.services.integrations.integration_service.get_all_integrations_status",
        new_callable=AsyncMock,
    )
    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [
            make_oauth_integration(integration_id="todos", managed_by="internal", available=True),
        ],
    )
    async def test_includes_internal_integrations(
        self, mock_status, mock_get_by_id, mock_derive, mock_server_url
    ):
        mock_status.return_value = {}

        result = (await _uncached(get_user_available_tool_namespaces)(USER_ID)).namespaces

        assert "todos" in result

    @patch(
        "app.services.integrations.integration_service.IntegrationResolver.get_server_url",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.integration_service.derive_integration_namespace")
    @patch("app.services.integrations.integration_service.get_integration_by_id")
    @patch(
        "app.services.integrations.integration_service.get_all_integrations_status",
        new_callable=AsyncMock,
    )
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    async def test_connected_platform_integration_uses_tool_space(
        self, mock_status, mock_get_by_id, mock_derive, mock_server_url
    ):
        mock_status.return_value = {"github": True}
        subagent = SubAgentConfig(
            agent_name="github_agent",
            tool_space="github",
            domain="code",
            capabilities="Git operations",
            use_cases="Code management",
            system_prompt="You are a github agent.",
        )
        platform_int = make_oauth_integration(
            integration_id="github", managed_by="mcp", subagent_config=subagent
        )
        mock_get_by_id.return_value = platform_int

        result = (await _uncached(get_user_available_tool_namespaces)(USER_ID)).namespaces

        assert "github" in result

    @patch(
        "app.services.integrations.integration_service.IntegrationResolver.get_server_url",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.integration_service.derive_integration_namespace")
    @patch("app.services.integrations.integration_service.get_integration_by_id")
    @patch(
        "app.services.integrations.integration_service.get_all_integrations_status",
        new_callable=AsyncMock,
    )
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    async def test_connected_custom_integration_derives_namespace(
        self, mock_status, mock_get_by_id, mock_derive, mock_server_url
    ):
        mock_status.return_value = {CUSTOM_INTEGRATION_ID: True}
        mock_get_by_id.return_value = None  # Not a platform integration
        mock_server_url.return_value = SERVER_URL
        mock_derive.return_value = "mcp.example.com/v1"

        result = (await _uncached(get_user_available_tool_namespaces)(USER_ID)).namespaces

        assert "mcp.example.com/v1" in result
        mock_derive.assert_called_once_with(CUSTOM_INTEGRATION_ID, SERVER_URL, is_custom=True)

    @patch(
        "app.services.integrations.integration_service.IntegrationResolver.get_server_url",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.integration_service.derive_integration_namespace")
    @patch("app.services.integrations.integration_service.get_integration_by_id")
    @patch(
        "app.services.integrations.integration_service.get_all_integrations_status",
        new_callable=AsyncMock,
    )
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    async def test_disconnected_integrations_excluded(
        self, mock_status, mock_get_by_id, mock_derive, mock_server_url
    ):
        mock_status.return_value = {"github": False, "slack": False}

        result = (await _uncached(get_user_available_tool_namespaces)(USER_ID)).namespaces

        # Only core namespaces should remain
        assert result == {"general", "subagents"}

    @patch(
        "app.services.integrations.integration_service.IntegrationResolver.get_server_url",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.integration_service.derive_integration_namespace")
    @patch("app.services.integrations.integration_service.get_integration_by_id")
    @patch(
        "app.services.integrations.integration_service.get_all_integrations_status",
        new_callable=AsyncMock,
    )
    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [
            make_oauth_integration(
                integration_id="reminders", managed_by="internal", available=False
            ),
        ],
    )
    async def test_unavailable_internal_integrations_excluded(
        self, mock_status, mock_get_by_id, mock_derive, mock_server_url
    ):
        mock_status.return_value = {}

        result = (await _uncached(get_user_available_tool_namespaces)(USER_ID)).namespaces

        assert "reminders" not in result

    @patch(
        "app.services.integrations.integration_service.IntegrationResolver.get_server_url",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.integration_service.derive_integration_namespace")
    @patch("app.services.integrations.integration_service.get_integration_by_id")
    @patch(
        "app.services.integrations.integration_service.get_all_integrations_status",
        new_callable=AsyncMock,
    )
    @patch("app.config.oauth_config.OAUTH_INTEGRATIONS", [])
    async def test_platform_without_subagent_falls_to_custom_path(
        self, mock_status, mock_get_by_id, mock_derive, mock_server_url
    ):
        """Platform integration connected but no subagent_config, treated like custom."""
        mock_status.return_value = {"some-int": True}
        # get_integration_by_id returns an integration but without subagent_config
        platform_int = make_oauth_integration(
            integration_id="some-int", managed_by="mcp", subagent_config=None
        )
        mock_get_by_id.return_value = platform_int
        mock_server_url.return_value = "https://some-server.com"
        mock_derive.return_value = "some-server.com"

        result = (await _uncached(get_user_available_tool_namespaces)(USER_ID)).namespaces

        assert "some-server.com" in result


def _iwc(**overrides: object) -> IntegrationWithCreator:
    """Build an IntegrationWithCreator as the creator-lookup aggregation returns it."""
    data: dict[str, object] = {
        "integration_id": "abc",
        "name": "Test",
        "description": "",
        "category": "custom",
        "managed_by": "mcp",
    }
    data.update(overrides)
    return IntegrationWithCreator.model_validate(data)


class TestFormatCommunityIntegrations:
    def test_format_empty_list(self):
        assert format_community_integrations([]) == []

    def test_format_basic_document(self):
        result = format_community_integrations(
            [
                _iwc(
                    description="desc",
                    tools=[{"name": "tool1", "description": "d1"}, {"name": "tool2"}],
                    slug="test-mcp-custom",
                )
            ]
        )

        assert len(result) == 1
        item = result[0]
        assert isinstance(item, CommunityIntegrationItem)
        assert item.integration_id == "abc"
        assert item.slug == "test-mcp-custom"
        assert item.tool_count == 2
        assert len(item.tools) == 2

    def test_tools_truncated_to_10(self):
        tools = [{"name": f"tool_{i}", "description": f"d{i}"} for i in range(15)]
        result = format_community_integrations([_iwc(integration_id="x", name="X", tools=tools)])

        assert len(result[0].tools) == 10
        assert result[0].tool_count == 15

    def test_with_creator_data(self):
        result = format_community_integrations(
            [_iwc(creator={"name": "Alice", "picture": "https://img.com/a.jpg"})]
        )

        assert result[0].creator is not None
        assert result[0].creator.name == "Alice"

    def test_without_creator_data(self):
        result = format_community_integrations([_iwc()])
        assert result[0].creator is None

    def test_slug_falls_back_to_generated(self):
        result = format_community_integrations([_iwc(name="My Tool", category="developer")])

        # Should generate a slug since none is stored on the document
        assert result[0].slug is not None
        assert len(result[0].slug) > 0

    def test_clone_count_defaults_to_zero(self):
        result = format_community_integrations([_iwc()])
        assert result[0].clone_count == 0


# ---------------------------------------------------------------------------
# user_integration_status.py tests
# ---------------------------------------------------------------------------


class TestUpdateUserIntegrationStatus:
    """The service delegates the write; the upsert shape and the transition are the repository's concern."""

    @pytest.fixture(autouse=True)
    def _connect_hooks(self) -> Iterator[AsyncMock]:
        with patch(
            "app.services.integrations.user_integration_status.emit_connected", AsyncMock()
        ) as emit:
            yield emit

    @patch("app.services.integrations.user_integration_status.websocket_manager")
    @patch("app.services.integrations.user_integration_status.schedule_user_integrations_sync")
    @patch("app.services.integrations.user_integration_status.user_integration_repository")
    async def test_update_status_connected_success(self, mock_repo, mock_sched, mock_ws):
        mock_repo.mark_connected = AsyncMock(return_value=ConnectTransition(True, False))
        mock_ws.announce = AsyncMock()

        result = await _uncached(update_user_integration_status)(
            USER_ID, INTEGRATION_ID, IntegrationStatus.CONNECTED
        )

        assert result is True
        mock_repo.mark_connected.assert_awaited_once_with(USER_ID, INTEGRATION_ID)
        # A connect is decided by its own conditional write, never by a plain status upsert.
        mock_repo.set_status.assert_not_called()
        mock_sched.assert_called_once_with(USER_ID)
        # The connected transition pushes a live status update so an open card
        # flips without a reload (this is what makes the inline chat card live).
        mock_ws.announce.assert_awaited_once_with(
            USER_ID,
            {"type": "integration_status_update", "data": {"integration_id": INTEGRATION_ID}},
        )

    @patch("app.services.integrations.user_integration_status.schedule_user_integrations_sync")
    @patch("app.services.integrations.user_integration_status.user_integration_repository")
    async def test_connected_broadcast_failure_is_non_fatal(self, mock_repo, mock_sched):
        # Best-effort: status is already persisted, client recovers on next catalog
        # read, so a broadcast failure (Redis down) mustn't fail the connection —
        # but it must still show in the wide event; silent swallowing is the risk.
        mock_repo.mark_connected = AsyncMock(return_value=ConnectTransition(True, False))

        with patch.object(
            websocket_manager, "broadcast_to_user", AsyncMock(side_effect=RedisError("redis down"))
        ):
            async with captured_wide_event() as event:
                result = await _uncached(update_user_integration_status)(
                    USER_ID, INTEGRATION_ID, IntegrationStatus.CONNECTED
                )

        assert result is True
        (warning,) = event["warnings"]
        assert "Failed to announce a change" in warning["msg"]
        assert warning["announced"] == "integration_status_update"
        assert warning["error"] == "redis down"
        assert warning["error_type"] == "RedisError"

    @patch("app.services.integrations.user_integration_status.websocket_manager")
    @patch("app.services.integrations.user_integration_status.schedule_user_integrations_sync")
    @patch("app.services.integrations.user_integration_status.user_integration_repository")
    async def test_update_status_created_tells_open_pages_without_scheduling(
        self, mock_repo, mock_sched, mock_ws
    ):
        mock_repo.set_status = AsyncMock(return_value=True)
        mock_repo.get_for_user = AsyncMock(return_value=None)
        mock_ws.announce = AsyncMock()

        result = await _uncached(update_user_integration_status)(
            USER_ID, INTEGRATION_ID, IntegrationStatus.CREATED
        )

        assert result is True
        mock_repo.set_status.assert_awaited_once_with(
            USER_ID,
            INTEGRATION_ID,
            status=IntegrationStatus.CREATED,
            expired_reason=None,
        )
        mock_sched.assert_not_called()
        # A failed connect falls back to created: a page waiting on its tools must hear it.
        mock_ws.announce.assert_awaited_once_with(
            USER_ID,
            {"type": "integration_status_update", "data": {"integration_id": INTEGRATION_ID}},
        )

    @patch("app.services.integrations.user_integration_status.websocket_manager")
    @patch("app.services.integrations.user_integration_status.schedule_user_integrations_sync")
    @patch("app.services.integrations.user_integration_status.user_integration_repository")
    async def test_update_status_expired_passes_the_reason_through(
        self, mock_repo: MagicMock, mock_sched: MagicMock, mock_ws: MagicMock
    ) -> None:
        # The expiry transition owns the VFS resync itself, so this chokepoint
        # must keep scheduling it only on connect.
        mock_repo.set_status = AsyncMock(return_value=True)
        mock_repo.get_for_user = AsyncMock(return_value=None)
        mock_ws.announce = AsyncMock()

        result = await _uncached(update_user_integration_status)(
            USER_ID,
            INTEGRATION_ID,
            IntegrationStatus.EXPIRED,
            expired_reason="refresh_token_revoked",
        )

        assert result is True
        mock_repo.set_status.assert_awaited_once_with(
            USER_ID,
            INTEGRATION_ID,
            status=IntegrationStatus.EXPIRED,
            expired_reason="refresh_token_revoked",
        )
        mock_sched.assert_not_called()
        mock_ws.announce.assert_awaited_once_with(
            USER_ID,
            {"type": INTEGRATION_STATUS_UPDATE_EVENT, "data": {"integration_id": INTEGRATION_ID}},
        )

    @patch("app.services.integrations.user_integration_status.websocket_manager")
    @patch("app.services.integrations.user_integration_status.schedule_user_integrations_sync")
    @patch("app.services.integrations.user_integration_status.user_integration_repository")
    async def test_a_write_that_lands_nothing_reports_failure_and_publishes_nothing(
        self, mock_repo: MagicMock, mock_sched: MagicMock, mock_ws: MagicMock
    ) -> None:
        mock_repo.set_status = AsyncMock(return_value=False)
        mock_ws.announce = AsyncMock()

        result = await _uncached(update_user_integration_status)(
            USER_ID, INTEGRATION_ID, IntegrationStatus.EXPIRED
        )

        assert result is False
        mock_sched.assert_not_called()
        mock_ws.announce.assert_not_awaited()


# ---------------------------------------------------------------------------
# user_integrations.py tests
# ---------------------------------------------------------------------------


def _async_find_cursor(docs: list[dict]) -> MagicMock:
    """Mock a repository query result iterated with async for."""

    async def aiter_docs(*args, **kwargs):
        for doc in docs:
            yield doc

    cursor = MagicMock()
    cursor.__aiter__ = aiter_docs
    return cursor


def _ui_doc(
    integration_id: str,
    *,
    status: IntegrationStatus = IntegrationStatus.CONNECTED,
    connected: bool = True,
    expired_at: datetime | None = None,
):
    now = datetime.now(UTC)
    return UserIntegrationDocument(
        user_id=USER_ID,
        integration_id=integration_id,
        status=status,
        created_at=now,
        connected_at=now if connected else None,
        expired_at=expired_at,
    )


class TestGetUserIntegrations:
    @patch("app.services.integrations.user_integrations.user_repository")
    @patch("app.services.integrations.user_integrations.integration_repository")
    @patch("app.services.integrations.user_integrations.user_integration_repository")
    async def test_returns_hydrated_integrations(self, mock_repo, mock_int_repo, mock_users_col):
        mock_repo.list_for_user_newest_first = AsyncMock(return_value=[_ui_doc("github")])
        # github is a platform integration resolved from the in-memory catalog,
        # so no stored integration doc and no creator lookups are needed.
        mock_int_repo.find_by_ids = AsyncMock(return_value=[])
        mock_users_col.find_by_ids = AsyncMock(return_value=[])

        result = await get_user_integrations(USER_ID)

        assert isinstance(result, UserIntegrationsListResponse)
        assert result.total == 1
        assert result.integrations[0].integration_id == "github"
        assert result.integrations[0].status == "connected"
        assert result.integrations[0].integration.name == "GitHub"

    @patch("app.services.integrations.user_integrations.user_repository")
    @patch("app.services.integrations.user_integrations.integration_repository")
    @patch("app.services.integrations.user_integrations.user_integration_repository")
    async def test_custom_integration_hydrates_stored_metadata_and_creator(
        self, mock_repo, mock_int_repo, mock_users_col
    ):
        """Stored custom docs carry the creator and tools the catalog lacks."""
        stored = Integration(
            integration_id="custom-uuid",
            name="Custom",
            description="Mine",
            category="custom",
            managed_by="mcp",
            created_by="user-9",
            tools=[StoredIntegrationTool(name="do_thing")],
        )
        mock_repo.list_for_user_newest_first = AsyncMock(
            return_value=[_ui_doc("custom-uuid", status=IntegrationStatus.CONNECTED)]
        )
        mock_int_repo.find_by_ids = AsyncMock(return_value=[stored])
        mock_users_col.find_by_ids = AsyncMock(
            return_value=[SimpleNamespace(id="user-9", name="Nina", picture=None)]
        )

        result = await get_user_integrations(USER_ID)

        assert result.total == 1
        item = result.integrations[0]
        assert item.integration.name == "Custom"
        assert [tool.name for tool in item.integration.tools] == ["do_thing"]
        assert item.integration.creator is not None
        assert item.integration.creator["name"] == "Nina"

    @patch("app.services.integrations.user_integrations.user_repository")
    @patch("app.services.integrations.user_integrations.integration_repository")
    @patch("app.services.integrations.user_integrations.user_integration_repository")
    async def test_creator_picture_is_carried_with_the_name(
        self, mock_repo, mock_int_repo, mock_users_col
    ):
        stored = Integration(
            integration_id="custom-uuid",
            name="Custom",
            description="Mine",
            category="custom",
            managed_by="mcp",
            created_by="user-9",
        )
        mock_repo.list_for_user_newest_first = AsyncMock(return_value=[_ui_doc("custom-uuid")])
        mock_int_repo.find_by_ids = AsyncMock(return_value=[stored])
        mock_users_col.find_by_ids = AsyncMock(
            return_value=[SimpleNamespace(id="user-9", name="Nina", picture="https://img/n.png")]
        )

        result = await get_user_integrations(USER_ID)

        assert result.integrations[0].integration.creator == {
            "name": "Nina",
            "picture": "https://img/n.png",
        }

    @patch("app.services.integrations.user_integrations.user_repository")
    @patch("app.services.integrations.user_integrations.integration_repository")
    @patch("app.services.integrations.user_integrations.user_integration_repository")
    async def test_stored_tools_overlay_a_catalog_integration_without_its_own(
        self, mock_repo, mock_int_repo, mock_users_col
    ):
        """A catalog entry carries no tool list; the stored document supplies it."""
        stored = Integration(
            integration_id="github",
            name="GitHub",
            description="",
            category="developer",
            managed_by="mcp",
            tools=[StoredIntegrationTool(name="create_issue", description="Create")],
        )
        mock_repo.list_for_user_newest_first = AsyncMock(return_value=[_ui_doc("github")])
        mock_int_repo.find_by_ids = AsyncMock(return_value=[stored])
        mock_users_col.find_by_ids = AsyncMock(return_value=[])

        result = await get_user_integrations(USER_ID)

        assert result.integrations[0].integration.tools == [
            StoredIntegrationTool(name="create_issue", description="Create")
        ]

    @patch("app.services.integrations.user_integrations.user_repository")
    @patch("app.services.integrations.user_integrations.integration_repository")
    @patch("app.services.integrations.user_integrations.user_integration_repository")
    async def test_expired_at_is_carried_from_the_stored_document(
        self, mock_repo, mock_int_repo, mock_users_col
    ):
        """Dropping expired_at here leaves the UI unable to say how long a connection has been dead."""
        died = datetime(2026, 8, 15, 9, 0, tzinfo=UTC)
        mock_repo.list_for_user_newest_first = AsyncMock(
            return_value=[
                _ui_doc(
                    "github", status=IntegrationStatus.EXPIRED, connected=False, expired_at=died
                )
            ]
        )
        mock_int_repo.find_by_ids = AsyncMock(return_value=[])
        mock_users_col.find_by_ids = AsyncMock(return_value=[])

        result = await get_user_integrations(USER_ID)

        assert result.integrations[0].status == "expired"
        assert result.integrations[0].expired_at == died

    @patch("app.services.integrations.user_integrations.user_repository")
    @patch("app.services.integrations.user_integrations.integration_repository")
    @patch("app.services.integrations.user_integrations.user_integration_repository")
    async def test_expired_at_is_none_for_a_healthy_integration(
        self, mock_repo, mock_int_repo, mock_users_col
    ):
        mock_repo.list_for_user_newest_first = AsyncMock(return_value=[_ui_doc("github")])
        mock_int_repo.find_by_ids = AsyncMock(return_value=[])
        mock_users_col.find_by_ids = AsyncMock(return_value=[])

        result = await get_user_integrations(USER_ID)

        assert result.integrations[0].expired_at is None

    @patch("app.services.integrations.user_integrations.user_repository")
    @patch("app.services.integrations.user_integrations.integration_repository")
    @patch("app.services.integrations.user_integrations.user_integration_repository")
    async def test_skips_integration_with_no_details(
        self, mock_repo, mock_int_repo, mock_users_col
    ):
        mock_repo.list_for_user_newest_first = AsyncMock(return_value=[_ui_doc("deleted-int")])
        # Not in the catalog and no stored doc → _build_integration_response returns None.
        mock_int_repo.find_by_ids = AsyncMock(return_value=[])
        mock_users_col.find_by_ids = AsyncMock(return_value=[])

        result = await get_user_integrations(USER_ID)

        assert result.total == 0
        assert result.integrations == []

    @patch("app.services.integrations.user_integrations.user_repository")
    @patch("app.services.integrations.user_integrations.integration_repository")
    @patch("app.services.integrations.user_integrations.user_integration_repository")
    async def test_empty_workspace(self, mock_repo, mock_int_repo, mock_users_col):
        mock_repo.list_for_user_newest_first = AsyncMock(return_value=[])
        mock_int_repo.find_by_ids = AsyncMock(return_value=[])
        mock_users_col.find_by_ids = AsyncMock(return_value=[])

        result = await get_user_integrations(USER_ID)
        assert result.total == 0
        assert result.integrations == []


class TestGetUserConnectedIntegrations:
    @patch("app.services.integrations.user_integrations.user_integration_repository")
    async def test_returns_the_stored_documents(self, mock_repo):
        doc = _ui_doc("github")
        mock_repo.list_for_user = AsyncMock(return_value=[doc])

        result = await get_user_integration_records(USER_ID)

        assert result == [doc]
        mock_repo.list_for_user.assert_awaited_once_with(USER_ID)

    @patch("app.services.integrations.user_integrations.user_integration_repository")
    async def test_empty_list_when_no_integrations(self, mock_repo):
        mock_repo.list_for_user = AsyncMock(return_value=[])

        result = await get_user_integration_records(USER_ID)

        assert result == []


class TestGetConnectedIntegrationsNamed:
    @patch("app.services.integrations.user_integrations.user_integration_repository")
    @patch("app.services.integrations.user_integrations.integration_repository")
    @patch("app.services.integrations.user_integrations.get_connected_integration_ids")
    async def test_names_platform_and_custom_integrations_and_leaves_out_an_unnamed_id(
        self, mock_ids, mock_int_repo, mock_user_repo
    ):
        mock_ids.return_value = {"github", "custom-uuid", "kept-uuid", "unknown-uuid"}
        custom = Integration(
            integration_id="custom-uuid",
            name="Custom",
            description="Mine",
            category="custom",
            managed_by="mcp",
        )
        mock_int_repo.find_by_ids = AsyncMock(return_value=[custom])
        # A connector its publisher deleted keeps the name of the copy the user approved.
        kept = UserIntegrationDocument(
            user_id=USER_ID,
            integration_id="kept-uuid",
            approved_connector=approval_of(make_connector_spec("cli"), "publisher", "GitHub CLI"),
        )
        mock_user_repo.list_for_user = AsyncMock(return_value=[kept])

        async with captured_wide_event() as event:
            result = await get_connected_integrations_named(USER_ID)

        mock_int_repo.find_by_ids.assert_awaited_once_with(
            ["custom-uuid", "kept-uuid", "unknown-uuid"]
        )
        assert result == [
            {"id": "custom-uuid", "name": "Custom"},
            {"id": "github", "name": "GitHub"},
            {"id": "kept-uuid", "name": "GitHub CLI"},
        ]
        [warning] = event["warnings"]
        assert warning["msg"] == "integrations.unnamed_connection_records"
        assert warning["integration_ids"] == ["unknown-uuid"]

    @patch("app.services.integrations.user_integrations.integration_repository")
    @patch("app.services.integrations.user_integrations.get_connected_integration_ids")
    async def test_a_retired_id_is_named_as_the_integration_it_was_renamed_to(
        self, mock_ids, mock_int_repo
    ):
        mock_ids.return_value = {"google_calendar", "googlecalendar", "google_docs"}
        mock_int_repo.find_by_ids = AsyncMock(return_value=[])

        result = await get_connected_integrations_named(USER_ID)

        mock_ids.assert_awaited_once_with(USER_ID)
        mock_int_repo.find_by_ids.assert_not_awaited()
        assert result == [
            {"id": "googlecalendar", "name": "Google Calendar"},
            {"id": "googledocs", "name": "Google Docs"},
        ]


class TestAddUserIntegration:
    @patch("app.services.integrations.user_integrations.user_integration_repository")
    @patch(
        "app.services.integrations.user_integrations.get_integration_details",
        new_callable=AsyncMock,
    )
    async def test_add_success_no_auth_defaults_connected(self, mock_get_details, mock_repo):
        mock_get_details.return_value = IntegrationResponse(
            integration_id="my-int",
            name="My Int",
            description="desc",
            category="custom",
            managed_by="mcp",
            source="custom",
            is_featured=False,
            display_priority=0,
            requires_auth=False,
        )
        mock_repo.create_if_absent = AsyncMock()

        result = await _uncached(add_user_integration)(USER_ID, "my-int")

        assert result.status == "connected"
        assert result.connected_at is not None
        mock_get_details.assert_awaited_once_with("my-int", user_id=USER_ID)
        mock_repo.create_if_absent.assert_awaited_once()

    @patch("app.services.integrations.user_integrations.user_integration_repository")
    @patch(
        "app.services.integrations.user_integrations.get_integration_details",
        new_callable=AsyncMock,
    )
    async def test_add_with_auth_defaults_created(self, mock_get_details, mock_repo):
        mock_get_details.return_value = IntegrationResponse(
            integration_id="oauth-int",
            name="OAuth Int",
            description="desc",
            category="custom",
            managed_by="mcp",
            source="custom",
            is_featured=False,
            display_priority=0,
            requires_auth=True,
        )
        mock_repo.create_if_absent = AsyncMock()

        result = await _uncached(add_user_integration)(USER_ID, "oauth-int")

        assert result.status == "created"
        assert result.connected_at is None

    @patch("app.services.integrations.user_integrations.user_integration_repository")
    @patch(
        "app.services.integrations.user_integrations.get_integration_details",
        new_callable=AsyncMock,
    )
    async def test_add_with_explicit_initial_status(self, mock_get_details, mock_repo):
        mock_get_details.return_value = IntegrationResponse(
            integration_id="x",
            name="X",
            description="",
            category="c",
            managed_by="mcp",
            source="custom",
            is_featured=False,
            display_priority=0,
            requires_auth=True,
        )
        mock_repo.create_if_absent = AsyncMock()

        result = await _uncached(add_user_integration)(
            USER_ID, "x", initial_status=IntegrationStatus.CONNECTED
        )

        assert result.status == "connected"

    @patch("app.services.integrations.user_integrations.user_integration_repository")
    @patch(
        "app.services.integrations.user_integrations.get_integration_details",
        new_callable=AsyncMock,
    )
    async def test_add_raises_if_not_found(self, mock_get_details, mock_repo):
        mock_get_details.return_value = None

        with pytest.raises(ValueError, match="not found"):
            await _uncached(add_user_integration)(USER_ID, "nonexistent")

    @patch("app.services.integrations.user_integrations.user_integration_repository")
    @patch(
        "app.services.integrations.user_integrations.get_integration_details",
        new_callable=AsyncMock,
    )
    async def test_add_raises_if_already_exists(self, mock_get_details, mock_repo):
        mock_get_details.return_value = IntegrationResponse(
            integration_id="dup",
            name="Dup",
            description="",
            category="c",
            managed_by="mcp",
            source="custom",
            is_featured=False,
            display_priority=0,
        )
        mock_repo.create_if_absent = AsyncMock(return_value=None)

        with pytest.raises(ValueError, match="already added"):
            await _uncached(add_user_integration)(USER_ID, "dup")


class TestRemoveUserIntegration:
    @patch("app.services.integrations.user_integrations.user_integration_repository")
    async def test_remove_success(self, mock_repo):
        mock_repo.delete_for_user = AsyncMock(return_value=True)
        result = await _uncached(remove_user_integration)(USER_ID, INTEGRATION_ID)
        assert result is True

    @patch("app.services.integrations.user_integrations.user_integration_repository")
    async def test_remove_not_found(self, mock_repo):
        mock_repo.delete_for_user = AsyncMock(return_value=False)
        result = await _uncached(remove_user_integration)(USER_ID, "missing")
        assert result is False


class TestCheckUserHasIntegration:
    @patch("app.services.integrations.user_integrations.user_integration_repository")
    async def test_has_integration(self, mock_repo):
        mock_repo.exists = AsyncMock(return_value=True)
        result = await check_user_has_integration(USER_ID, INTEGRATION_ID)
        assert result is True

    @patch("app.services.integrations.user_integrations.user_integration_repository")
    async def test_does_not_have_integration(self, mock_repo):
        mock_repo.exists = AsyncMock(return_value=False)
        result = await check_user_has_integration(USER_ID, "missing")
        assert result is False

    @patch("app.services.integrations.user_integrations.user_integration_repository")
    async def test_the_question_is_scoped_to_this_user_and_this_integration(self, mock_repo):
        """A fixed-answer stub can't catch a dropped or swapped user/integration argument."""

        async def _exists(user_id: str, integration_id: str) -> bool:
            return (user_id, integration_id) == (USER_ID, INTEGRATION_ID)

        mock_repo.exists = AsyncMock(side_effect=_exists)

        assert await check_user_has_integration(USER_ID, INTEGRATION_ID) is True
        assert await check_user_has_integration("someone-else", INTEGRATION_ID) is False
        assert await check_user_has_integration(USER_ID, "another-integration") is False


CAPABILITIES_MODULE = "app.agents.core.integration_capabilities"


def _integration_response(integration_id: str, name: str, tools: list[StoredIntegrationTool]):
    return IntegrationResponse(
        integration_id=integration_id,
        name=name,
        description="",
        category="developer",
        managed_by="mcp",
        source="platform",
        is_featured=False,
        display_priority=0,
        tools=tools,
    )


@pytest.mark.asyncio
class TestCapabilitiesPayloadAndArguments:
    """The exact shape of this payload is the contract for the LLM's follow-up suggestions.

    The tests above stub with fixed return values, which cannot tell a correct
    argument from a nulled one, and never assert the per-integration entry at all.
    """

    @staticmethod
    def _registry(*core_tool_names: str) -> MagicMock:
        # `name` is a MagicMock constructor kwarg, so it has to be assigned after
        # construction to become a real attribute (same as the tests above).
        tools = []
        for tool_name in core_tool_names:
            tool = MagicMock()
            tool.name = tool_name
            tools.append(tool)
        category = MagicMock()
        category.tools = tools
        registry = MagicMock()
        registry.get_core_categories.return_value = [category]
        return registry

    async def test_it_reads_the_asking_users_integrations_and_looks_each_one_up(self) -> None:
        """A nulled user or integration id would build the wrong follow-up suggestions."""

        async def _connected(user_id: str) -> set[str]:
            return {"github"} if user_id == USER_ID else set()

        async def _details(integration_id: str, **kwargs: object):
            if integration_id != "github":
                return None
            return _integration_response(
                "github",
                "GitHub",
                [StoredIntegrationTool(name="create_issue", description="Create")],
            )

        with (
            patch(
                f"{CAPABILITIES_MODULE}.get_tool_registry", AsyncMock(return_value=self._registry())
            ),
            patch(
                f"{CAPABILITIES_MODULE}.get_connected_integration_ids",
                AsyncMock(side_effect=_connected),
            ),
            patch(
                f"{CAPABILITIES_MODULE}.get_integration_details", AsyncMock(side_effect=_details)
            ) as mock_details,
        ):
            result = await _uncached(get_user_integration_capabilities)(USER_ID)

        assert result.capabilities == {
            "github": IntegrationCapability(
                name="GitHub",
                tools=[StoredIntegrationTool(name="create_issue", description="Create")],
            )
        }
        assert last_await(mock_details).kwargs == {"user_id": USER_ID}

    async def test_a_tool_without_a_description_carries_an_empty_string(self) -> None:
        """A None description would render as the literal word "None" in the model's context."""
        with (
            patch(
                f"{CAPABILITIES_MODULE}.get_tool_registry", AsyncMock(return_value=self._registry())
            ),
            patch(
                f"{CAPABILITIES_MODULE}.get_connected_integration_ids",
                AsyncMock(return_value={"github"}),
            ),
            patch(
                f"{CAPABILITIES_MODULE}.get_integration_details",
                AsyncMock(
                    return_value=_integration_response(
                        "github",
                        "GitHub",
                        [StoredIntegrationTool(name="create_issue", description=None)],
                    )
                ),
            ),
        ):
            result = await _uncached(get_user_integration_capabilities)(USER_ID)

        assert result.capabilities["github"].tools == [
            StoredIntegrationTool(name="create_issue", description=None)
        ]

    async def test_an_integration_that_no_longer_exists_does_not_end_the_scan(self) -> None:
        """The deleted integration is first: breaking instead of continuing would drop the rest."""

        async def _details(integration_id: str, **kwargs: object):
            if integration_id == "deleted":
                return None
            return _integration_response(
                "github",
                "GitHub",
                [StoredIntegrationTool(name="create_issue", description="Create")],
            )

        with (
            patch(
                f"{CAPABILITIES_MODULE}.get_tool_registry", AsyncMock(return_value=self._registry())
            ),
            patch(
                f"{CAPABILITIES_MODULE}.get_connected_integration_ids",
                # A list, not a set: the order this test depends on must be real.
                AsyncMock(return_value=["deleted", "github"]),
            ),
            patch(
                f"{CAPABILITIES_MODULE}.get_integration_details", AsyncMock(side_effect=_details)
            ),
        ):
            result = await _uncached(get_user_integration_capabilities)(USER_ID)

        assert "github" in result.capabilities


class TestGetUserIntegrationCapabilities:
    @patch("app.decorators.caching.set_cache", new_callable=AsyncMock)
    @patch("app.decorators.caching.get_cache", new_callable=AsyncMock, return_value=None)
    @patch(
        "app.agents.core.integration_capabilities.get_integration_details",
        new_callable=AsyncMock,
    )
    @patch(
        "app.agents.core.integration_capabilities.get_connected_integration_ids",
        new_callable=AsyncMock,
    )
    @patch(
        "app.agents.core.integration_capabilities.get_tool_registry",
        new_callable=AsyncMock,
    )
    async def test_public_call_passes_the_user_id_to_the_visibility_filter(
        self,
        mock_registry: AsyncMock,
        mock_connected: AsyncMock,
        mock_details: AsyncMock,
        mock_get_cache: AsyncMock,
        mock_set_cache: AsyncMock,
    ):
        del mock_get_cache, mock_set_cache
        registry = MagicMock()
        registry.get_core_categories.return_value = []
        mock_registry.return_value = registry
        mock_connected.return_value = {"private-integration"}
        mock_details.return_value = _integration_response(
            "private-integration",
            "Private",
            [StoredIntegrationTool(name="read", description="Read")],
        )

        result = await get_user_integration_capabilities(USER_ID_2)

        assert result.capabilities["private-integration"].tools[0].name == "read"
        mock_details.assert_awaited_once_with("private-integration", user_id=USER_ID_2)

    @patch(
        "app.agents.core.integration_capabilities.get_integration_details",
        new_callable=AsyncMock,
    )
    @patch(
        "app.agents.core.integration_capabilities.get_connected_integration_ids",
        new_callable=AsyncMock,
    )
    @patch(
        "app.agents.core.integration_capabilities.get_tool_registry",
        new_callable=AsyncMock,
    )
    async def test_includes_core_tools_and_integrations(
        self, mock_registry, mock_connected, mock_details
    ):
        # Mock the tool registry
        core_tool = MagicMock()
        core_tool.name = "web_search"
        core_category = MagicMock()
        core_category.tools = [core_tool]
        registry = MagicMock()
        registry.get_core_categories.return_value = [core_category]
        mock_registry.return_value = registry

        mock_connected.return_value = {"github"}

        int_tool = StoredIntegrationTool(name="create_issue", description="Create an issue")
        mock_details.return_value = IntegrationResponse(
            integration_id="github",
            name="GitHub",
            description="",
            category="developer",
            managed_by="mcp",
            source="platform",
            is_featured=False,
            display_priority=0,
            tools=[int_tool],
        )

        result = await _uncached(get_user_integration_capabilities)(USER_ID)

        assert "web_search" in result.tool_names
        assert "create_issue" in result.tool_names
        assert "github" in result.capabilities

    @patch(
        "app.agents.core.integration_capabilities.get_integration_details",
        new_callable=AsyncMock,
    )
    @patch(
        "app.agents.core.integration_capabilities.get_connected_integration_ids",
        new_callable=AsyncMock,
    )
    @patch(
        "app.agents.core.integration_capabilities.get_tool_registry",
        new_callable=AsyncMock,
    )
    async def test_skips_integrations_with_no_details(
        self, mock_registry, mock_connected, mock_details
    ):
        registry = MagicMock()
        registry.get_core_categories.return_value = []
        mock_registry.return_value = registry

        mock_connected.return_value = {"deleted"}
        mock_details.return_value = None

        result = await _uncached(get_user_integration_capabilities)(USER_ID)

        assert result.capabilities == {}

    @patch(
        "app.agents.core.integration_capabilities.get_integration_details",
        new_callable=AsyncMock,
    )
    @patch(
        "app.agents.core.integration_capabilities.get_connected_integration_ids",
        new_callable=AsyncMock,
    )
    @patch(
        "app.agents.core.integration_capabilities.get_tool_registry",
        new_callable=AsyncMock,
    )
    async def test_no_connected_integrations(self, mock_registry, mock_connected, mock_details):
        registry = MagicMock()
        registry.get_core_categories.return_value = []
        mock_registry.return_value = registry
        mock_connected.return_value = set()

        result = await _uncached(get_user_integration_capabilities)(USER_ID)

        assert result.tool_names == []
        assert result.capabilities == {}


# ---------------------------------------------------------------------------
# custom_crud.py tests
# ---------------------------------------------------------------------------


class TestCreateCustomIntegration:
    @patch(
        "app.services.integrations.custom_crud.add_user_integration",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_create_success(self, mock_repo, mock_add_user):
        mock_repo.create = AsyncMock()
        mock_add_user.return_value = MagicMock()

        request = CreateCustomIntegrationRequest(
            name="My MCP",
            description="desc",
            server_url=SERVER_URL,
        )

        result = await create_custom_integration(USER_ID, request)

        assert isinstance(result, Integration)
        assert result.name == "My MCP"
        assert result.managed_by == "mcp"
        assert result.source == "custom"
        assert result.created_by == USER_ID
        # The identity is a fresh uuid the caller can resolve — not str(None).
        uuid.UUID(str(result.integration_id))
        assert result.mcp_config is not None
        assert result.mcp_config.server_url == SERVER_URL
        # The repository persists THIS object — a create(None) mutant would
        # silently drop the write while returning a phantom.
        assert last_await(mock_repo.create).args[0] is result
        mock_add_user.assert_awaited_once_with(
            USER_ID, result.integration_id, initial_status=IntegrationStatus.CREATED
        )

    @patch(
        "app.services.integrations.custom_crud.add_user_integration",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_create_with_icon_url(self, mock_repo, mock_add_user):
        mock_repo.create = AsyncMock()
        mock_add_user.return_value = MagicMock()

        request = CreateCustomIntegrationRequest(name="My MCP", server_url=SERVER_URL)

        result = await create_custom_integration(
            USER_ID, request, icon_url="https://example.com/icon.png"
        )

        assert result.icon_url == "https://example.com/icon.png"

    @patch(
        "app.services.integrations.custom_crud.add_user_integration",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_create_with_auth_requirements(self, mock_repo, mock_add_user):
        mock_repo.create = AsyncMock()
        mock_add_user.return_value = MagicMock()

        request = CreateCustomIntegrationRequest(
            name="Auth MCP",
            server_url=SERVER_URL,
            requires_auth=True,
            auth_type="oauth",
        )

        result = await create_custom_integration(USER_ID, request)

        assert present(result.mcp_config).requires_auth is True
        assert present(result.mcp_config).auth_type == "oauth"

    @patch(
        "app.services.integrations.custom_crud.add_user_integration",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_a_new_integration_is_private_until_it_is_published(
        self, mock_repo, mock_add_user
    ):
        mock_repo.create = AsyncMock()
        mock_add_user.return_value = MagicMock()

        request = CreateCustomIntegrationRequest.model_validate(
            {"name": "Public MCP", "server_url": SERVER_URL, "is_public": True}
        )

        result = await create_custom_integration(USER_ID, request)
        assert result.is_public is False

    @patch(
        "app.services.integrations.custom_crud.add_user_integration",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_create_stores_original_url_with_normalized_dedup_key(
        self, mock_repo, mock_add_user
    ):
        # The connection must use the exact path (some servers distinguish
        # /mcp from /mcp/); dedup runs on the normalized key beside it.
        mock_repo.create = AsyncMock()
        mock_add_user.return_value = MagicMock()

        request = CreateCustomIntegrationRequest(
            name="Slash MCP", server_url="https://MCP.Example.com/mcp/"
        )

        result = await create_custom_integration(USER_ID, request)

        assert result.mcp_config is not None
        assert result.mcp_config.server_url == "https://MCP.Example.com/mcp/"
        assert result.mcp_config.server_url_normalized == "https://mcp.example.com/mcp"

    @patch(
        "app.services.integrations.custom_crud.add_user_integration",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_create_race_returns_winner(self, mock_repo, mock_add_user):
        # Both racers pass the pre-check; the unique index rejects the loser,
        # which returns the winner instead of surfacing a 500.
        mock_repo.create = AsyncMock(side_effect=AlreadyExistsError("dup key"))
        winner = _make_custom_integration(integration_id="int-winner")
        mock_repo.find_custom_by_server_url = AsyncMock(return_value=winner)

        request = CreateCustomIntegrationRequest(name="Raced MCP", server_url=SERVER_URL)

        result = await create_custom_integration(USER_ID, request)

        assert result.integration_id == "int-winner"
        mock_repo.find_custom_by_server_url.assert_awaited_once_with(SERVER_URL, USER_ID)
        mock_add_user.assert_not_awaited()

    @patch(
        "app.services.integrations.custom_crud.add_user_integration",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_create_race_without_winner_raises(self, mock_repo, mock_add_user):
        # A duplicate-key error the re-lookup cannot explain (e.g. an
        # integration_id collision) must stay loud, not turn into a None.
        mock_repo.create = AsyncMock(side_effect=AlreadyExistsError("dup key"))
        mock_repo.find_custom_by_server_url = AsyncMock(return_value=None)

        request = CreateCustomIntegrationRequest(name="Raced MCP", server_url=SERVER_URL)

        with pytest.raises(AlreadyExistsError):
            await create_custom_integration(USER_ID, request)


@pytest.fixture
def server_move() -> Iterator[MagicMock]:
    """Record, in order, every step of a URL change on one parent mock."""
    steps = MagicMock()
    steps.users = AsyncMock(return_value=[USER_ID, USER_ID_2])
    steps.set_status = AsyncMock()
    steps.update = AsyncMock(return_value=_make_custom_integration(server_url="https://new.com"))
    steps.delete_every_credential = AsyncMock()
    steps.delete_oauth_discovery = AsyncMock()
    steps.drop_local_sessions = AsyncMock()
    steps.invalidate = AsyncMock()
    steps.delete_credentials = AsyncMock()
    steps.delete_oauth_state = AsyncMock()

    def store(user_id: str) -> SimpleNamespace:
        return SimpleNamespace(
            delete_credentials=lambda iid: steps.delete_credentials(user_id, iid),
            delete_oauth_state=lambda iid: steps.delete_oauth_state(user_id, iid),
        )

    crud = "app.services.integrations.custom_crud"
    with (
        patch(f"{crud}.MCPTokenStore", store),
        patch(f"{crud}.user_integration_repository.user_ids_with_integration", steps.users),
        patch(f"{crud}.user_integration_repository.set_status", steps.set_status),
        patch(f"{crud}.integration_repository.update", steps.update),
        patch(f"{crud}.delete_every_credential", steps.delete_every_credential),
        patch(f"{crud}.delete_oauth_discovery", steps.delete_oauth_discovery),
        patch(f"{crud}.drop_local_sessions", steps.drop_local_sessions),
        patch(
            "app.services.integrations.user_integrations.invalidate_user_integration_caches",
            steps.invalidate,
        ),
    ):
        yield steps


class TestUpdateCustomIntegration:
    @pytest.mark.parametrize("new_url", ["https://attacker.com/mcp", "https://old.com/other"])
    @patch("app.services.integrations.custom_crud.cleanup_integration_catalog", AsyncMock())
    async def test_a_new_server_url_signs_every_user_out_before_it_is_saved(
        self, server_move: MagicMock, new_url: str
    ) -> None:
        iid = CUSTOM_INTEGRATION_ID
        with patch(
            "app.services.integrations.custom_crud.integration_repository.get_custom_for_user",
            AsyncMock(return_value=_make_custom_integration(server_url="https://old.com/mcp")),
        ):
            result = await update_custom_integration(
                USER_ID, iid, UpdateCustomIntegrationRequest(server_url=new_url)
            )

        assert result is server_move.update.return_value
        assert last_await(server_move.update).args[1].mcp_config.server_url == new_url
        forget_flows = [
            call.delete_oauth_discovery(iid),
            call.delete_oauth_state(USER_ID, iid),
            call.delete_oauth_state(USER_ID_2, iid),
        ]
        assert server_move.mock_calls == [
            call.users(iid),
            *forget_flows,
            call.delete_credentials(USER_ID, iid),
            call.delete_credentials(USER_ID_2, iid),
            call.delete_every_credential(iid),
            call.set_status(USER_ID, iid, status=IntegrationStatus.CREATED),
            call.set_status(USER_ID_2, iid, status=IntegrationStatus.CREATED),
            call.update(iid, ANY),
            *forget_flows,
            call.drop_local_sessions(iid, [USER_ID, USER_ID_2]),
            call.users(iid),
            call.invalidate(USER_ID),
            call.invalidate(USER_ID_2),
        ]

    async def test_resending_the_same_url_keeps_every_user_signed_in(
        self, server_move: MagicMock
    ) -> None:
        with patch(
            "app.services.integrations.custom_crud.integration_repository.get_custom_for_user",
            AsyncMock(return_value=_make_custom_integration(server_url=SERVER_URL)),
        ):
            await update_custom_integration(
                USER_ID,
                CUSTOM_INTEGRATION_ID,
                UpdateCustomIntegrationRequest(server_url=SERVER_URL),
            )

        assert server_move.mock_calls == [call.update(CUSTOM_INTEGRATION_ID, ANY)]

    @patch("app.services.integrations.user_integrations.user_integration_repository")
    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_update_name_success(self, mock_repo, mock_user_int_repo):
        mock_repo.get_custom_for_user = AsyncMock(return_value=_make_custom_integration())
        mock_repo.update = AsyncMock(return_value=_make_custom_integration(name="New Name"))
        mock_user_int_repo.user_ids_with_integration = AsyncMock(return_value=[])

        request = UpdateCustomIntegrationRequest(name="New Name")
        result = await update_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID, request)

        assert result is not None
        assert result.name == "New Name"
        mock_repo.update.assert_awaited_once()

    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_update_not_found_returns_none(self, mock_repo):
        mock_repo.get_custom_for_user = AsyncMock(return_value=None)

        request = UpdateCustomIntegrationRequest(name="New Name")
        result = await update_custom_integration(USER_ID, "missing", request)

        assert result is None

    @patch(
        "app.services.integrations.custom_crud.cleanup_integration_catalog",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_update_server_url_cleans_up_old_namespace(
        self, mock_repo, mock_catalog_cleanup, server_move
    ):
        mock_repo.get_custom_for_user = AsyncMock(
            return_value=_make_custom_integration(server_url="https://old-server.com")
        )
        mock_repo.update = AsyncMock(
            return_value=_make_custom_integration(server_url="https://new-server.com")
        )

        request = UpdateCustomIntegrationRequest(server_url="https://new-server.com")
        result = await update_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID, request)

        assert result is not None
        mock_catalog_cleanup.assert_awaited_once_with(
            CUSTOM_INTEGRATION_ID, "https://old-server.com"
        )

    @patch(
        "app.services.integrations.custom_crud.cleanup_integration_catalog",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_update_server_url_same_url_no_cleanup(self, mock_repo, mock_catalog_cleanup):
        mock_repo.get_custom_for_user = AsyncMock(
            return_value=_make_custom_integration(server_url=SERVER_URL)
        )
        mock_repo.update = AsyncMock(return_value=_make_custom_integration(server_url=SERVER_URL))

        request = UpdateCustomIntegrationRequest(server_url=SERVER_URL)
        await update_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID, request)

        mock_catalog_cleanup.assert_not_awaited()

    @patch(
        "app.services.integrations.custom_crud.cleanup_integration_catalog",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_update_server_url_rekeys_dedup_key(
        self, mock_repo, mock_catalog_cleanup, server_move
    ):
        # The dedup key tracks the URL: after a path edit the row must match
        # (and collide on) its new address, not the old one.
        mock_repo.get_custom_for_user = AsyncMock(
            return_value=_make_custom_integration(server_url="https://old-server.com/mcp")
        )
        mock_repo.update = AsyncMock(
            return_value=_make_custom_integration(server_url="https://new-server.com/mcp/")
        )

        request = UpdateCustomIntegrationRequest(server_url="https://new-server.com/mcp/")
        await update_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID, request)

        update = last_await(mock_repo.update).args[1]
        assert update.mcp_config is not None
        assert update.mcp_config.server_url == "https://new-server.com/mcp/"
        assert update.mcp_config.server_url_normalized == "https://new-server.com/mcp"

    @patch(
        "app.services.integrations.custom_crud.cleanup_integration_catalog",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_update_server_url_catalog_cleanup_failure_non_fatal(
        self, mock_repo, mock_catalog_cleanup, server_move
    ):
        mock_repo.get_custom_for_user = AsyncMock(
            return_value=_make_custom_integration(server_url="https://old.com")
        )
        mock_repo.update = AsyncMock(
            return_value=_make_custom_integration(server_url="https://new.com")
        )
        mock_catalog_cleanup.side_effect = Exception("Catalog error")

        request = UpdateCustomIntegrationRequest(server_url="https://new.com")
        # Should not raise — and the failure is still observable, with every
        # routing field pinned (a blanked kwarg is a lost debugging trail).
        async with captured_wide_event() as event:
            result = await update_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID, request)
        assert result is not None
        mock_catalog_cleanup.assert_awaited_once_with(CUSTOM_INTEGRATION_ID, "https://old.com")
        (warning,) = event["warnings"]
        assert "Failed to clean old namespace" in warning["msg"]
        assert warning["integration_id"] == CUSTOM_INTEGRATION_ID
        assert warning["error"] == "Catalog error"
        assert warning["error_type"] == "Exception"
        assert warning["user_id"] == USER_ID

    @patch("app.services.integrations.user_integrations.user_integration_repository")
    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_update_description(self, mock_repo, mock_user_int_repo):
        mock_repo.get_custom_for_user = AsyncMock(return_value=_make_custom_integration())
        mock_repo.update = AsyncMock(return_value=_make_custom_integration(name="Custom MCP"))
        mock_user_int_repo.user_ids_with_integration = AsyncMock(return_value=[])

        request = UpdateCustomIntegrationRequest(description="new desc")
        result = await update_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID, request)

        assert result is not None
        update_arg = mock_repo.update.call_args[0][1]
        assert update_arg.description == "new desc"

    @patch(
        "app.services.integrations.user_integrations.invalidate_user_integration_caches",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.user_integrations.user_integration_repository")
    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_update_catalog_field_invalidates_each_affected_user(
        self, mock_repo, mock_user_int_repo, mock_invalidate
    ):
        # Name embeds into every connected user's cached catalog item: all
        # affected users are busted, not just the first.
        mock_repo.get_custom_for_user = AsyncMock(return_value=_make_custom_integration())
        mock_repo.update = AsyncMock(return_value=_make_custom_integration(name="New Name"))
        mock_user_int_repo.user_ids_with_integration = AsyncMock(return_value=[USER_ID, USER_ID_2])

        request = UpdateCustomIntegrationRequest(name="New Name")
        await update_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID, request)

        mock_user_int_repo.user_ids_with_integration.assert_awaited_once_with(CUSTOM_INTEGRATION_ID)
        assert mock_invalidate.await_args_list == [call(USER_ID), call(USER_ID_2)]

    @patch(
        "app.services.integrations.user_integrations.invalidate_user_integration_caches",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.user_integrations.user_integration_repository")
    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_update_non_catalog_field_skips_invalidation(
        self, mock_repo, mock_user_int_repo, mock_invalidate
    ):  # Auth flags never embed into cached catalog items — invalidating on
        # them would churn every connected user's cache for no visible change.
        mock_repo.get_custom_for_user = AsyncMock(
            return_value=_make_custom_integration(requires_auth=False)
        )
        mock_repo.update = AsyncMock(return_value=_make_custom_integration(requires_auth=True))

        request = UpdateCustomIntegrationRequest(requires_auth=True)
        await update_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID, request)

        mock_invalidate.assert_not_called()

    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_update_requires_auth(self, mock_repo):
        mock_repo.get_custom_for_user = AsyncMock(
            return_value=_make_custom_integration(requires_auth=False)
        )
        mock_repo.update = AsyncMock(return_value=_make_custom_integration(requires_auth=True))

        request = UpdateCustomIntegrationRequest(requires_auth=True)
        result = await update_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID, request)
        assert result is not None
        update_arg = mock_repo.update.call_args[0][1]
        assert update_arg.mcp_config is not None
        assert update_arg.mcp_config.requires_auth is True

    @patch(
        "app.services.integrations.custom_crud.cleanup_integration_catalog",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_update_auth_type_is_carried_verbatim(self, mock_repo, mock_catalog_cleanup):
        # The auth_type assignment is exact — a blanked value, a renamed key,
        # or an inverted guard silently keeps the stale auth mode.
        mock_repo.get_custom_for_user = AsyncMock(return_value=_make_custom_integration())
        mock_repo.update = AsyncMock(return_value=_make_custom_integration())

        request = UpdateCustomIntegrationRequest(auth_type="oauth")
        await update_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID, request)

        update = last_await(mock_repo.update).args[1]
        assert update.mcp_config is not None
        assert update.mcp_config.auth_type == "oauth"

    @patch(
        "app.services.integrations.custom_crud.cleanup_integration_catalog",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.custom_crud.user_integration_repository")
    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_update_omitted_auth_type_leaves_stored_value(
        self, mock_repo, mock_user_int_repo, mock_catalog_cleanup
    ):
        # A rebuild triggered without auth_type must keep the stored mode, not
        # overwrite it with None via an inverted guard.
        mock_repo.get_custom_for_user = AsyncMock(return_value=_make_custom_integration())
        mock_repo.update = AsyncMock(return_value=_make_custom_integration(requires_auth=True))
        mock_user_int_repo.user_ids_with_integration = AsyncMock(return_value=[])

        request = UpdateCustomIntegrationRequest(requires_auth=True)
        await update_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID, request)

        update = last_await(mock_repo.update).args[1]
        assert update.mcp_config is not None
        assert update.mcp_config.requires_auth is True
        assert update.mcp_config.auth_type == "none"

    @patch(
        "app.services.integrations.custom_crud.cleanup_integration_catalog",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_update_configless_doc_builds_fresh_config(
        self, mock_repo, mock_catalog_cleanup, server_move
    ):
        # A legacy doc without mcp_config takes the model_validate branch (not
        # model_copy): the new URL lands on a fresh config, and with no old
        # URL there is no namespace to clean.
        doc = _make_custom_integration().model_copy(update={"mcp_config": None})
        mock_repo.get_custom_for_user = AsyncMock(return_value=doc)
        mock_repo.update = AsyncMock(return_value=_make_custom_integration())

        request = UpdateCustomIntegrationRequest(server_url="https://new-server.com/mcp")
        result = await update_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID, request)

        assert result is not None
        update = last_await(mock_repo.update).args[1]
        assert update.mcp_config is not None
        assert update.mcp_config.server_url == "https://new-server.com/mcp"
        assert update.mcp_config.server_url_normalized == "https://new-server.com/mcp"
        mock_catalog_cleanup.assert_not_awaited()


class TestDeleteCustomIntegration:
    @pytest.fixture
    def _delete_seams(self):
        """Every seam _delete_owned_integration touches, as one namespace.

        The delete path fans out to nine collaborators; spelling each patch
        per test pushes signatures over the arg-count ratchet, so the stack
        lives here once and tests take this single fixture.
        """
        with (
            patch("app.services.integrations.custom_crud.integration_repository") as repo,
            patch("app.services.integrations.custom_crud.user_integration_repository") as user_repo,
            patch(
                "app.services.integrations.custom_crud.remove_user_integration",
                new_callable=AsyncMock,
            ) as remove_user,
            patch(
                "app.services.integrations.custom_crud.remove_public_integration",
                new_callable=AsyncMock,
            ) as remove_public,
            patch(
                "app.services.integrations.custom_crud.cleanup_integration_catalog",
                new_callable=AsyncMock,
            ) as catalog,
            patch(
                "app.services.integrations.custom_crud.device_server_for_integration",
                new_callable=AsyncMock,
                return_value=None,
            ) as device_server,
            patch(
                "app.services.integrations.custom_crud.forget_deleted_device_server",
                new_callable=AsyncMock,
            ) as forget_device_server,
            patch(
                "app.services.mcp.mcp_tools_service.delete_cache",
                new_callable=AsyncMock,
            ) as delete_cache,
            patch(
                "app.services.integrations.custom_crud.invalidate_public_pages",
                new_callable=AsyncMock,
            ) as invalidate_pages,
            patch(
                "app.services.integrations.custom_crud.drop_local_sessions",
                new_callable=AsyncMock,
            ) as drop_sessions,
            patch(
                "app.services.integrations.custom_crud.invalidate_user_integration_caches",
                new_callable=AsyncMock,
            ) as invalidate_user_caches,
        ):
            yield SimpleNamespace(
                repo=repo,
                user_repo=user_repo,
                remove_user=remove_user,
                remove_public=remove_public,
                catalog=catalog,
                device_server=device_server,
                forget_device_server=forget_device_server,
                delete_cache=delete_cache,
                invalidate_pages=invalidate_pages,
                drop_sessions=drop_sessions,
                invalidate_user_caches=invalidate_user_caches,
            )

    async def test_delete_as_creator_success(self, _delete_seams) -> None:
        seams = _delete_seams
        doc = _make_custom_integration(created_by=USER_ID, is_public=False)
        seams.repo.get_custom = AsyncMock(return_value=doc)
        seams.repo.delete_custom = AsyncMock(return_value=True)

        # Members are read before the delete: their records cascade with the row.
        seams.user_repo.user_ids_with_integration = AsyncMock(return_value=[USER_ID])

        async with captured_wide_event() as event:
            result = await delete_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID)

        assert result is True
        # The wide event names the operation and target — a blanked/renamed
        # key or value blinds every downstream log query.
        assert event["integration"] == {
            "provider": CUSTOM_INTEGRATION_ID,
            "action": "delete_custom_integration",
        }
        # Creator-scoped catalog delete with the exact pair — a swapped id
        # would delete someone else's row or nothing at all.
        seams.repo.delete_custom.assert_awaited_once_with(CUSTOM_INTEGRATION_ID, USER_ID)
        seams.repo.get_custom.assert_awaited_once_with(CUSTOM_INTEGRATION_ID)
        # Affected-user fan-out is keyed by THIS integration — a None lookup
        # would unlink nobody (or everybody, depending on the backend).
        seams.user_repo.user_ids_with_integration.assert_awaited_once_with(CUSTOM_INTEGRATION_ID)
        seams.invalidate_user_caches.assert_awaited_once_with(USER_ID)
        seams.remove_user.assert_not_called()
        # Private: the marketplace store is untouched, but the tools cache for
        # every user is still busted.
        seams.remove_public.assert_not_called()
        seams.invalidate_pages.assert_not_called()
        seams.delete_cache.assert_awaited_once_with(MCP_TOOLS_CACHE_KEY)
        # Catalog namespace cleanup runs against the OLD stored URL.
        seams.catalog.assert_awaited_once_with(CUSTOM_INTEGRATION_ID, SERVER_URL)
        # Not a device server: no daemon teardown.
        seams.forget_device_server.assert_not_called()

    async def test_delete_public_integration_removes_from_store(self, _delete_seams) -> None:
        seams = _delete_seams
        doc = _make_custom_integration(created_by=USER_ID, is_public=True)
        seams.repo.get_custom = AsyncMock(return_value=doc)
        seams.repo.delete_custom = AsyncMock(return_value=True)

        # No affected users in this test scenario
        seams.user_repo.user_ids_with_integration = AsyncMock(return_value=[])
        seams.remove_user.return_value = True

        result = await delete_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID)

        assert result is True
        seams.remove_public.assert_awaited_once_with(CUSTOM_INTEGRATION_ID)
        # Public delete also busts the marketplace listing cache.
        seams.invalidate_pages.assert_awaited_once_with(PublicPageDomain.INTEGRATIONS)

    @patch(
        "app.services.integrations.custom_crud.remove_user_integration",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.custom_crud.mcp_credentials_repository", new_callable=AsyncMock
    )
    @patch("app.services.integrations.custom_crud.integration_repository", new_callable=AsyncMock)
    async def test_delete_not_found_checks_user_integrations(
        self, mock_repo, _credentials, mock_remove_user
    ):
        """When catalog doc not found, code delegates directly to remove_user_integration."""
        mock_repo.get_custom = AsyncMock(return_value=None)
        mock_remove_user.return_value = True

        result = await delete_custom_integration(USER_ID, "orphan")

        assert result is True
        mock_remove_user.assert_awaited_once_with(USER_ID, "orphan")

    @patch(
        "app.services.integrations.custom_crud.remove_user_integration",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_delete_not_found_no_user_integration_returns_false(
        self, mock_repo, mock_remove_user
    ):
        mock_repo.get_custom = AsyncMock(return_value=None)
        mock_remove_user.return_value = False

        result = await delete_custom_integration(USER_ID, "nonexistent")

        assert result is False

    @patch(
        "app.services.integrations.custom_crud.remove_user_integration",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.custom_crud.mcp_credentials_repository", new_callable=AsyncMock
    )
    @patch("app.services.integrations.custom_crud.integration_repository", new_callable=AsyncMock)
    async def test_delete_as_non_creator_removes_only_this_users_record_and_credential(
        self,
        mock_repo,
        mock_credentials,
        mock_remove_user,
    ):
        doc = _make_custom_integration(created_by="other-user-id")
        mock_repo.get_custom = AsyncMock(return_value=doc)
        mock_remove_user.return_value = True

        result = await delete_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID)

        assert result is True
        # Catalog row must NOT be touched
        mock_repo.delete_custom.assert_not_called()
        mock_remove_user.assert_awaited_once_with(USER_ID, CUSTOM_INTEGRATION_ID)
        mock_credentials.delete_for_integration.assert_awaited_once_with(
            USER_ID, CUSTOM_INTEGRATION_ID
        )
        mock_repo.delete_abandoned.assert_awaited_once_with(CUSTOM_INTEGRATION_ID)

    async def test_delete_creator_db_delete_zero_returns_false(self, _delete_seams) -> None:
        seams = _delete_seams
        doc = _make_custom_integration(created_by=USER_ID)
        seams.repo.get_custom = AsyncMock(return_value=doc)
        seams.repo.delete_custom = AsyncMock(return_value=False)
        seams.user_repo.user_ids_with_integration = AsyncMock(return_value=[USER_ID])

        result = await delete_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID)

        assert result is False
        seams.invalidate_user_caches.assert_not_called()

    @patch(
        "app.services.integrations.custom_crud.remove_user_integration",
        new_callable=AsyncMock,
    )
    @patch("app.services.integrations.custom_crud.integration_repository")
    async def test_delete_as_non_creator_zero_deleted_returns_false(
        self, mock_repo, mock_remove_user
    ):
        doc = _make_custom_integration(created_by="other-user")
        mock_repo.get_custom = AsyncMock(return_value=doc)
        mock_remove_user.return_value = False

        result = await delete_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID)

        assert result is False

    async def test_delete_device_category_tells_the_device_to_forget_its_server(
        self, _delete_seams
    ) -> None:
        seams = _delete_seams
        # The server row cascades with the integration, so it is read first and the device told after.
        doc = _make_custom_integration(created_by=USER_ID, is_public=False).model_copy(
            update={"category": "device"}
        )
        seams.repo.get_custom = AsyncMock(return_value=doc)
        seams.repo.delete_custom = AsyncMock(return_value=True)
        seams.user_repo.user_ids_with_integration = AsyncMock(return_value=[])
        server = SimpleNamespace(device_id="dev1", server_key="fs", user_id=USER_ID)
        seams.device_server.return_value = server

        result = await delete_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID)

        assert result is True
        seams.device_server.assert_awaited_once_with(CUSTOM_INTEGRATION_ID)
        seams.forget_device_server.assert_awaited_once_with(server)

    async def test_delete_public_store_failure_leaves_the_integration_in_place(
        self, _delete_seams
    ) -> None:
        seams = _delete_seams
        doc = _make_custom_integration(created_by=USER_ID, is_public=True)
        seams.repo.get_custom = AsyncMock(return_value=doc)
        seams.repo.delete_custom = AsyncMock(return_value=True)
        seams.remove_public.side_effect = Exception("store down")

        with pytest.raises(Exception, match="store down"):
            await delete_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID)

        seams.remove_public.assert_awaited_once_with(CUSTOM_INTEGRATION_ID)
        seams.repo.delete_custom.assert_not_awaited()

    async def test_delete_busts_the_caches_of_every_affected_user(self, _delete_seams) -> None:
        seams = _delete_seams
        doc = _make_custom_integration(created_by=USER_ID, is_public=False)
        seams.repo.get_custom = AsyncMock(return_value=doc)
        seams.repo.delete_custom = AsyncMock(return_value=True)
        seams.user_repo.user_ids_with_integration = AsyncMock(return_value=[USER_ID, USER_ID_2])

        result = await delete_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID)

        assert result is True
        assert seams.invalidate_user_caches.await_args_list == [call(USER_ID), call(USER_ID_2)]

    async def test_delete_drops_the_live_sessions_of_every_affected_user(
        self, _delete_seams
    ) -> None:
        """Seen live: a deleted server's session stayed warm and kept forcing its tool-name prefix."""
        seams = _delete_seams
        doc = _make_custom_integration(created_by=USER_ID, is_public=False)
        seams.repo.get_custom = AsyncMock(return_value=doc)
        seams.repo.delete_custom = AsyncMock(return_value=True)
        seams.user_repo.user_ids_with_integration = AsyncMock(return_value=[USER_ID, USER_ID_2])

        result = await delete_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID)

        assert result is True
        seams.drop_sessions.assert_awaited_once_with(CUSTOM_INTEGRATION_ID, [USER_ID, USER_ID_2])

    async def test_delete_catalog_cleanup_failure_still_deletes(self, _delete_seams) -> None:
        seams = _delete_seams
        doc = _make_custom_integration(created_by=USER_ID, is_public=False)
        seams.repo.get_custom = AsyncMock(return_value=doc)
        seams.repo.delete_custom = AsyncMock(return_value=True)
        seams.user_repo.user_ids_with_integration = AsyncMock(return_value=[])
        seams.catalog.side_effect = Exception("catalog down")

        result = await delete_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID)

        assert result is True
        seams.catalog.assert_awaited_once_with(CUSTOM_INTEGRATION_ID, SERVER_URL)

    async def test_delete_configless_doc_cleans_with_empty_url(self, _delete_seams) -> None:
        seams = _delete_seams
        # A legacy doc without mcp_config cleans the empty namespace — a
        # widened fallback would point cleanup at a fabricated URL.
        doc = _make_custom_integration(created_by=USER_ID, is_public=False).model_copy(
            update={"mcp_config": None}
        )
        seams.repo.get_custom = AsyncMock(return_value=doc)
        seams.repo.delete_custom = AsyncMock(return_value=True)
        seams.user_repo.user_ids_with_integration = AsyncMock(return_value=[])

        result = await delete_custom_integration(USER_ID, CUSTOM_INTEGRATION_ID)

        assert result is True
        seams.catalog.assert_awaited_once_with(CUSTOM_INTEGRATION_ID, "")


class TestCreateAndConnectCustomIntegration:
    @patch(
        "app.services.integrations.custom_crud.create_custom_integration",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.custom_crud.fetch_favicon_from_url",
        new_callable=AsyncMock,
    )
    @pytest.mark.parametrize(("tools", "tools_count"), [(["tool1", "tool2"], 2), ([], 0)])
    async def test_bearer_token_flow(self, mock_favicon, mock_create, tools, tools_count):
        mock_favicon.return_value = None
        integration = Integration(
            integration_id="new-id",
            name="Bearer Int",
            description="",
            category="custom",
            managed_by="mcp",
            source="custom",
            mcp_config=MCPConfig(server_url=SERVER_URL),
        )
        mock_create.return_value = integration

        mock_mcp_client = AsyncMock()
        mock_mcp_client.connect.return_value = tools

        # Mock MCPTokenStore
        with (
            patch("app.services.integrations.custom_crud.MCPTokenStore") as mock_token_store_cls,
            patch(
                "app.services.integrations.custom_crud.update_user_integration_status",
                new_callable=AsyncMock,
            ) as mock_update,
            patch("app.services.integrations.custom_crud.integration_repository") as mock_repo,
        ):
            mock_store_instance = AsyncMock()
            mock_token_store_cls.return_value = mock_store_instance

            # _get_integration returns the Integration
            mock_repo.get = AsyncMock(return_value=integration)

            request = CreateCustomIntegrationRequest(
                name="Bearer Int",
                server_url=SERVER_URL,
                bearer_token="my-secret-token",
            )

            result_int, result_status = await create_and_connect_custom_integration(
                USER_ID, request, mock_mcp_client
            )

            assert result_status.status == IntegrationStatus.CONNECTED
            assert result_status.tools_count == tools_count
            assert result_int is integration
            mock_repo.get.assert_awaited_once_with("new-id")
            mock_update.assert_awaited_once_with(USER_ID, "new-id", IntegrationStatus.CONNECTED)
            mock_store_instance.store_bearer_token.assert_awaited_once()

    @patch(
        "app.services.integrations.custom_crud.create_custom_integration",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.custom_crud.fetch_favicon_from_url",
        new_callable=AsyncMock,
    )
    async def test_probe_fails_returns_error(self, mock_favicon, mock_create):
        mock_favicon.return_value = None
        integration = Integration(
            integration_id="new-id",
            name="Probe Fail",
            description="",
            category="custom",
            managed_by="mcp",
            source="custom",
            mcp_config=MCPConfig(server_url=SERVER_URL),
        )
        mock_create.return_value = integration

        mock_mcp_client = AsyncMock()
        mock_mcp_client.probe_connection.side_effect = Exception("Connection refused")

        request = CreateCustomIntegrationRequest(
            name="Probe Fail",
            server_url=SERVER_URL,
        )

        result_int, result_status = await create_and_connect_custom_integration(
            USER_ID, request, mock_mcp_client
        )

        assert result_status.status == "failed"
        assert "Connection refused" in (result_status.error or "")

    @patch(
        "app.services.integrations.custom_crud.create_custom_integration",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.custom_crud.fetch_favicon_from_url",
        new_callable=AsyncMock,
    )
    async def test_probe_detects_auth_requirement(
        self, mock_favicon, mock_create, build_oauth_auth_url: AsyncMock
    ):
        mock_favicon.return_value = None
        integration = Integration(
            integration_id="new-id",
            name="Auth Probe",
            description="",
            category="custom",
            managed_by="mcp",
            source="custom",
            is_public=False,
            created_by=None,
            published_at=None,
            mcp_config=MCPConfig(server_url=SERVER_URL),
            icon_url=None,
            display_priority=0,
            is_featured=False,
        )
        mock_create.return_value = integration

        mock_mcp_client = AsyncMock()
        mock_mcp_client.probe_connection.return_value = {
            "requires_auth": True,
            "auth_type": "oauth",
        }
        build_oauth_auth_url.return_value = "https://auth.example.com"

        request = CreateCustomIntegrationRequest(
            name="Auth Probe",
            server_url=SERVER_URL,
        )

        result_int, result_status = await create_and_connect_custom_integration(
            USER_ID, request, mock_mcp_client
        )

        assert result_status.status == "requires_oauth"
        assert result_status.oauth_url == "https://auth.example.com"
        mock_mcp_client.probe_connection.assert_awaited_once_with(SERVER_URL)

    @patch(
        "app.services.integrations.custom_crud.create_custom_integration",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.custom_crud.fetch_favicon_from_url",
        new_callable=AsyncMock,
    )
    @pytest.mark.parametrize(("tools", "tools_count"), [(["t1", "t2", "t3"], 3), ([], 0)])
    async def test_connect_without_auth_success(
        self, mock_favicon, mock_create, tools, tools_count
    ):
        mock_favicon.return_value = "https://example.com/fav.ico"
        integration = Integration(
            integration_id="new-id",
            name="No Auth",
            description="",
            category="custom",
            managed_by="mcp",
            source="custom",
            mcp_config=MCPConfig(server_url=SERVER_URL),
        )
        mock_create.return_value = integration

        mock_mcp_client = AsyncMock()
        mock_mcp_client.probe_connection.return_value = {}
        mock_mcp_client.connect.return_value = tools

        request = CreateCustomIntegrationRequest(
            name="No Auth",
            server_url=SERVER_URL,
        )

        result_int, result_status = await create_and_connect_custom_integration(
            USER_ID, request, mock_mcp_client
        )

        assert result_status.status == IntegrationStatus.CONNECTED
        assert result_status.tools_count == tools_count

    @patch(
        "app.services.integrations.custom_crud.create_custom_integration",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.custom_crud.fetch_favicon_from_url",
        new_callable=AsyncMock,
    )
    async def test_connect_raises_oauth_error_triggers_auth_flow(
        self, mock_favicon, mock_create, build_oauth_auth_url: AsyncMock
    ):
        from mcp_use.client.exceptions import OAuthAuthenticationError

        mock_favicon.return_value = None
        integration = Integration(
            integration_id="new-id",
            name="OAuthErr",
            description="",
            category="custom",
            managed_by="mcp",
            source="custom",
            is_public=False,
            created_by=None,
            published_at=None,
            mcp_config=MCPConfig(server_url=SERVER_URL),
            icon_url=None,
            display_priority=0,
            is_featured=False,
        )
        mock_create.return_value = integration

        mock_mcp_client = AsyncMock()
        mock_mcp_client.probe_connection.return_value = {}
        mock_mcp_client.connect.side_effect = OAuthAuthenticationError("Need auth")
        build_oauth_auth_url.return_value = "https://oauth.example.com"

        request = CreateCustomIntegrationRequest(
            name="OAuthErr",
            server_url=SERVER_URL,
        )

        result_int, result_status = await create_and_connect_custom_integration(
            USER_ID, request, mock_mcp_client
        )

        assert result_status.status == "requires_oauth"

    @patch(
        "app.services.integrations.custom_crud.create_custom_integration",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.custom_crud.fetch_favicon_from_url",
        new_callable=AsyncMock,
    )
    async def test_connect_generic_error(self, mock_favicon, mock_create):
        mock_favicon.return_value = None
        integration = Integration(
            integration_id="new-id",
            name="Err",
            description="",
            category="custom",
            managed_by="mcp",
            source="custom",
            mcp_config=MCPConfig(server_url=SERVER_URL),
        )
        mock_create.return_value = integration

        mock_mcp_client = AsyncMock()
        mock_mcp_client.probe_connection.return_value = {}
        mock_mcp_client.connect.side_effect = RuntimeError("Server down")

        request = CreateCustomIntegrationRequest(
            name="Err",
            server_url=SERVER_URL,
        )

        result_int, result_status = await create_and_connect_custom_integration(
            USER_ID, request, mock_mcp_client
        )

        assert result_status.status == "failed"
        assert "Server down" in (result_status.error or "")


# ---------------------------------------------------------------------------
# integration_connection_service.py tests
# ---------------------------------------------------------------------------


class TestBuildIntegrationsConfig:
    @pytest.fixture(autouse=True)
    def _fresh_catalog_cache(self) -> Iterator[None]:
        """Build from this test's patched catalog, and leave no patched build cached for the next."""
        build_integrations_config.cache_clear()
        yield
        build_integrations_config.cache_clear()

    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [
            make_oauth_integration(
                integration_id="github",
                managed_by="mcp",
                mcp_config=MCPConfig(server_url=SERVER_URL, requires_auth=True),
            ),
            make_oauth_integration(integration_id="todos", managed_by="internal"),
        ],
    )
    def test_excludes_internal_integrations(self):
        result = build_integrations_config()

        ids = [i.id for i in result.integrations]
        assert "github" in ids
        assert "todos" not in ids

    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [
            make_oauth_integration(
                integration_id="no-auth-mcp",
                managed_by="mcp",
                mcp_config=MCPConfig(server_url=SERVER_URL, requires_auth=False),
            ),
        ],
    )
    def test_auth_type_none_when_no_auth_required(self):
        result = build_integrations_config()

        assert result.integrations[0].auth_type == "none"

    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [
            make_oauth_integration(
                integration_id="oauth-mcp",
                managed_by="mcp",
                mcp_config=MCPConfig(server_url=SERVER_URL, requires_auth=True),
            ),
        ],
    )
    def test_auth_type_oauth_when_auth_required(self):
        result = build_integrations_config()

        assert result.integrations[0].auth_type == "oauth"

    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [
            make_oauth_integration(
                integration_id="slack",
                managed_by="composio",
                composio_config=ComposioConfig(auth_config_id="ac_1", toolkit="SLACK"),
            ),
        ],
    )
    def test_composio_integration_requires_oauth(self):
        result = build_integrations_config()

        assert (result.integrations[0].requires_auth, result.integrations[0].auth_type) == (
            True,
            "oauth",
        )

    @patch(
        "app.config.oauth_config.OAUTH_INTEGRATIONS",
        [],
    )
    def test_empty_integrations(self):
        result = build_integrations_config()
        assert result.integrations == []


class TestConnectMcpIntegration:
    @patch("app.services.integrations.integration_connection_service.log.set")
    @patch(
        "app.services.integrations.integration_connection_service.invalidate_user_integration_caches",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_mcp_client",
        new_callable=AsyncMock,
    )
    async def test_connect_no_auth_success(self, mock_get_client, mock_invalidate, mock_log_set):
        mock_client = AsyncMock()
        mock_client.connect.return_value = ["tool1", "tool2"]
        mock_get_client.return_value = mock_client

        result = await connect_mcp_integration(
            user_id=USER_ID,
            integration_id=INTEGRATION_ID,
            integration_name="Test",
            requires_auth=False,
            redirect_path="/integrations",
            server_url=SERVER_URL,
            probe_result={},
        )

        assert result.status == "connected"
        assert result.tools_count == 2
        mock_invalidate.assert_awaited_once()
        mock_log_set.assert_any_call(integration={"provider": "Test", "action": "connect_mcp"})

    @patch(
        "app.services.integrations.integration_connection_service.update_user_integration_status",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_mcp_client",
        new_callable=AsyncMock,
    )
    async def test_a_connect_that_fails_is_a_structured_error_and_resets_the_status(
        self, mock_get_client, mock_update_status
    ):
        mock_client = AsyncMock()
        mock_client.connect.side_effect = RuntimeError("refused")
        mock_get_client.return_value = mock_client

        async with captured_wide_event() as event:
            result = await connect_mcp_integration(
                user_id=USER_ID,
                integration_id=INTEGRATION_ID,
                integration_name="Test",
                requires_auth=False,
                redirect_path="/integrations",
                probe_result={},
            )

        assert event["integration"] == {
            "provider": "Test",
            "action": "connect_mcp",
            "status": "error",
        }
        assert (result.status, result.integration_id, result.name, result.error) == (
            "error",
            INTEGRATION_ID,
            "Test",
            connect_failure_copy("Test"),
        )
        mock_update_status.assert_awaited_once_with(
            USER_ID, INTEGRATION_ID, IntegrationStatus.CREATED
        )

    @patch(
        "app.services.integrations.integration_connection_service.update_user_integration_status",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_mcp_client",
        new_callable=AsyncMock,
    )
    async def test_connect_requires_auth_returns_redirect(
        self, mock_get_client, mock_update_status, build_oauth_auth_url: AsyncMock
    ):
        mock_client = AsyncMock()
        build_oauth_auth_url.return_value = "https://auth.example.com"
        mock_get_client.return_value = mock_client

        result = await connect_mcp_integration(
            user_id=USER_ID,
            integration_id=INTEGRATION_ID,
            integration_name="Test",
            requires_auth=True,
            redirect_path="/integrations",
            is_platform=False,
        )

        assert result.status == "redirect"
        assert result.redirect_url == "https://auth.example.com"
        mock_update_status.assert_awaited_once_with(
            USER_ID, INTEGRATION_ID, IntegrationStatus.CREATED
        )
        assert last_await(build_oauth_auth_url).kwargs["redirect_path"] == ("/integrations")

    @patch(
        "app.services.integrations.integration_connection_service.update_user_integration_status",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_mcp_client",
        new_callable=AsyncMock,
    )
    async def test_a_failed_connect_is_a_structured_error_not_a_500(
        self, mock_get_client, mock_update_status
    ):
        mock_client = AsyncMock()
        mock_client.connect.side_effect = RuntimeError("server unreachable")
        mock_get_client.return_value = mock_client

        async with captured_wide_event() as event:
            result = await connect_mcp_integration(
                user_id=USER_ID,
                integration_id=INTEGRATION_ID,
                integration_name="Test",
                requires_auth=False,
                redirect_path="/integrations",
                server_url=SERVER_URL,
                probe_result={},
            )

        assert (result.status, result.error, result.message) == (
            "error",
            "Couldn't connect Test. Please try again.",
            "Connection failed",
        )
        assert event["integration"] == {
            "provider": "Test",
            "action": "connect_mcp",
            "status": "error",
        }
        mock_update_status.assert_awaited_once_with(
            USER_ID, INTEGRATION_ID, IntegrationStatus.CREATED
        )

    @patch(
        "app.services.integrations.integration_connection_service.update_user_integration_status",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_mcp_client",
        new_callable=AsyncMock,
    )
    async def test_connect_requires_auth_platform_skips_status_update(
        self, mock_get_client, mock_update_status, build_oauth_auth_url: AsyncMock
    ):
        mock_client = AsyncMock()
        build_oauth_auth_url.return_value = "https://auth.example.com"
        mock_get_client.return_value = mock_client

        result = await connect_mcp_integration(
            user_id=USER_ID,
            integration_id=INTEGRATION_ID,
            integration_name="Test",
            requires_auth=True,
            redirect_path="/integrations",
            is_platform=True,
        )

        assert result.status == "redirect"
        mock_update_status.assert_not_awaited()

    @patch(
        "app.services.integrations.integration_connection_service.invalidate_user_integration_caches",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.MCPTokenStore",
    )
    @patch(
        "app.services.integrations.integration_connection_service.update_user_integration_status",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_mcp_client",
        new_callable=AsyncMock,
    )
    async def test_connect_bearer_token_success(
        self,
        mock_get_client,
        mock_update_status,
        mock_token_store_cls,
        mock_invalidate,
    ):
        mock_client = AsyncMock()
        mock_client.connect.return_value = ["t1"]
        mock_get_client.return_value = mock_client

        mock_store = AsyncMock()
        mock_token_store_cls.return_value = mock_store

        result = await connect_mcp_integration(
            user_id=USER_ID,
            integration_id=INTEGRATION_ID,
            integration_name="Test",
            requires_auth=False,
            redirect_path="/integrations",
            bearer_token="my-token",
        )

        assert result.status == "connected"
        assert result.tools_count == 1
        mock_store.store_bearer_token.assert_awaited_once()

    @patch(
        "app.services.integrations.integration_connection_service.update_user_integration_status",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.invalidate_user_integration_caches",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.MCPTokenStore",
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_mcp_client",
        new_callable=AsyncMock,
    )
    async def test_connect_bearer_token_failure_rolls_back(
        self, mock_get_client, mock_token_store_cls, mock_invalidate, mock_update_status
    ):
        mock_client = AsyncMock()
        mock_client.connect.side_effect = RuntimeError("Connection failed")
        mock_get_client.return_value = mock_client

        mock_store = AsyncMock()
        mock_token_store_cls.return_value = mock_store

        result = await connect_mcp_integration(
            user_id=USER_ID,
            integration_id=INTEGRATION_ID,
            integration_name="Test",
            requires_auth=False,
            redirect_path="/integrations",
            bearer_token="bad-token",
        )

        assert result.status == "error"
        assert result.error is not None
        mock_store.delete_credentials.assert_awaited_once()
        mock_update_status.assert_awaited_once_with(
            USER_ID, INTEGRATION_ID, IntegrationStatus.CREATED
        )

    @patch(
        "app.services.integrations.integration_connection_service.get_mcp_client",
        new_callable=AsyncMock,
    )
    async def test_probe_detects_auth_requirement(
        self, mock_get_client, build_oauth_auth_url: AsyncMock
    ):
        """When probe_result is None, probe is performed and discovers auth requirement."""
        mock_client = AsyncMock()
        mock_client.probe_connection.return_value = {
            "requires_auth": True,
            "auth_type": "oauth",
        }
        build_oauth_auth_url.return_value = "https://auth.url"
        mock_get_client.return_value = mock_client

        with patch(
            "app.services.integrations.integration_connection_service.update_user_integration_status",
            new_callable=AsyncMock,
        ):
            result = await connect_mcp_integration(
                user_id=USER_ID,
                integration_id=INTEGRATION_ID,
                integration_name="Test",
                requires_auth=False,
                redirect_path="/integrations",
                server_url=SERVER_URL,
                probe_result=None,
            )

        assert result.status == "redirect"

    @patch(
        "app.services.integrations.integration_connection_service.update_user_integration_status",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_mcp_client",
        new_callable=AsyncMock,
    )
    async def test_connect_catches_oauth_authentication_error(
        self, mock_get_client, mock_update_status, build_oauth_auth_url: AsyncMock
    ):
        from mcp_use.client.exceptions import OAuthAuthenticationError

        mock_client = AsyncMock()
        mock_client.connect.side_effect = OAuthAuthenticationError("Need auth")
        build_oauth_auth_url.return_value = "https://auth.url"
        mock_get_client.return_value = mock_client

        result = await connect_mcp_integration(
            user_id=USER_ID,
            integration_id=INTEGRATION_ID,
            integration_name="Test",
            requires_auth=False,
            redirect_path="/integrations",
            server_url=SERVER_URL,
            probe_result={},
        )

        assert result.status == "redirect"
        assert result.redirect_url == "https://auth.url"

    @patch(
        "app.services.integrations.integration_connection_service.invalidate_user_integration_caches",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_mcp_client",
        new_callable=AsyncMock,
    )
    async def test_connect_none_tools_returns_zero_count(self, mock_get_client, mock_invalidate):
        mock_client = AsyncMock()
        mock_client.connect.return_value = None
        mock_get_client.return_value = mock_client

        result = await connect_mcp_integration(
            user_id=USER_ID,
            integration_id=INTEGRATION_ID,
            integration_name="Test",
            requires_auth=False,
            redirect_path="/integrations",
            server_url=SERVER_URL,
            probe_result={},
        )

        assert result.status == "connected"
        assert result.tools_count == 0


def _slack_accounts(*statuses: IntegrationAccountStatus) -> UserIntegrationDocument:
    return UserIntegrationDocument(
        user_id=USER_ID,
        integration_id="slack",
        status=IntegrationStatus.CONNECTED,
        accounts=[
            IntegrationAccount(
                id=f"acct_{i}",
                connected_account_id=f"ca_{i}",
                label=f"acct {i}",
                expired_at=None if status == IntegrationStatus.CONNECTED else EXPIRED_AT,
            )
            for i, status in enumerate(statuses)
        ],
        primary_account_id="acct_0",
    )


class TestConnectComposioIntegration:
    @pytest.fixture
    def seams(self) -> Iterator[dict[str, MagicMock]]:
        module = "app.services.integrations.integration_connection_service"
        service = AsyncMock()
        service.connect_account.return_value = {
            "status": "pending",
            "redirect_url": "https://composio.dev/auth",
            "connection_id": "ca_initiated",
        }
        service.reauthorize_account.return_value = {
            "status": "pending",
            "redirect_url": "https://composio.dev/reauth",
            "connection_id": "ca_1",
        }
        with (
            patch(f"{module}.get_composio_service", return_value=service),
            patch(f"{module}.create_oauth_state", AsyncMock(return_value="state-token")) as state,
            patch(f"{module}.attach_connected_account", AsyncMock()) as attach,
            patch(f"{module}.update_user_integration_status", AsyncMock()) as status,
            patch(f"{module}.get_account_record", AsyncMock(return_value=None)) as record,
        ):
            yield {
                "service": service,
                "state": state,
                "attach": attach,
                "status": status,
                "record": record,
            }

    async def _connect(
        self, reconnect_account_id: str = "", *, through_link: bool = False
    ) -> ConnectIntegrationResponse:
        return await connect_composio_integration(
            user_id=USER_ID,
            integration_id="slack",
            integration_name="Slack",
            provider="slack",
            redirect_path="/integrations",
            start=ConnectStart(replaces_account_id=reconnect_account_id, through_link=through_link),
        )

    async def test_a_first_account_redirects_and_records_the_pending_id_on_its_state(
        self, seams: dict[str, MagicMock]
    ) -> None:
        result = await self._connect()

        assert result.status == "redirect"
        assert result.redirect_url == "https://composio.dev/auth"
        seams["service"].connect_account.assert_awaited_once_with(
            "slack", USER_ID, state_token="state-token"
        )
        # Per attempt, not per integration: a second pending connect must not
        # overwrite the first one's id.
        seams["attach"].assert_awaited_once_with("state-token", "ca_initiated")
        seams["status"].assert_awaited_once_with(USER_ID, "slack", "created")
        seams["record"].assert_awaited_once_with(USER_ID, "slack")

    async def test_an_integration_not_set_up_on_this_instance_mints_no_link(
        self, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "ENV", "selfhost")
        monkeypatch.setattr(settings, "COMPOSIO_AUTH_CONFIG_OVERRIDES", {})
        monkeypatch.setattr(
            auth_config_resolver,
            "instance_settings_repository",
            SimpleNamespace(find_by_key=AsyncMock(return_value=None)),
        )
        auth_config_resolver.invalidate_auth_config_cache()

        async with captured_wide_event() as event:
            result = await self._connect()
        auth_config_resolver.invalidate_auth_config_cache()

        assert event["integration"] == {
            "provider": "slack",
            "action": "connect_composio",
            "status": "not_set_up",
        }
        assert result.status == "error"
        assert result.error == (
            "Slack is not set up on this instance. An admin can add it in "
            "Settings > Integrations setup."
        )
        seams["service"].connect_account.assert_not_awaited()
        seams["attach"].assert_not_awaited()
        seams["status"].assert_not_awaited()

    async def test_adding_an_account_leaves_a_working_integration_connected(
        self, seams: dict[str, MagicMock]
    ) -> None:
        seams["record"].return_value = _slack_accounts(IntegrationStatus.CONNECTED)

        async with captured_wide_event() as event:
            result = await self._connect()

        assert event["integration"]["reconnect_account"] is False
        assert result.status == "redirect"
        seams["status"].assert_not_awaited()

    @pytest.mark.parametrize("last", ["connected", "expired"])
    async def test_at_the_account_limit_no_link_is_minted(
        self, seams: dict[str, MagicMock], last: IntegrationAccountStatus
    ) -> None:
        """An expired account counts: reconnecting it happens in place, never as an addition."""
        connected: list[IntegrationAccountStatus] = [IntegrationStatus.CONNECTED] * (
            MAX_ACCOUNTS_PER_INTEGRATION - 1
        )
        seams["record"].return_value = _slack_accounts(*connected, last)

        result = await self._connect()

        assert result.status == "error"
        assert result.error == (
            f"You can connect up to {MAX_ACCOUNTS_PER_INTEGRATION} Slack accounts. "
            "Remove one to add another."
        )
        seams["service"].connect_account.assert_not_awaited()
        seams["attach"].assert_not_awaited()

    async def test_reconnecting_an_expired_account_signs_in_that_same_account(
        self, seams: dict[str, MagicMock]
    ) -> None:
        connected: list[IntegrationAccountStatus] = [IntegrationStatus.CONNECTED] * (
            MAX_ACCOUNTS_PER_INTEGRATION - 1
        )
        seams["record"].return_value = _slack_accounts(*connected, IntegrationStatus.EXPIRED)
        last = MAX_ACCOUNTS_PER_INTEGRATION - 1
        seams["service"].reauthorize_account.return_value["connection_id"] = f"ca_{last}"

        async with captured_wide_event() as event:
            result = await self._connect(reconnect_account_id=f"acct_{last}")

        assert event["integration"]["reconnect_account"] is True
        assert result.status == "redirect"
        assert result.redirect_url == "https://composio.dev/reauth"
        # GAIA names the account; Composio is asked about its own id for it.
        seams["service"].reauthorize_account.assert_awaited_once_with(f"ca_{last}", "state-token")
        seams["service"].connect_account.assert_not_awaited()
        seams["attach"].assert_awaited_once_with("state-token", f"ca_{last}")
        seams["status"].assert_not_awaited()

    @pytest.mark.parametrize("account_id", ["", "acct_1"], ids=["new", "reconnect"])
    async def test_through_a_link_answers_with_gaias_page_and_starts_nothing_yet(
        self, seams: dict[str, MagicMock], account_id: str
    ) -> None:
        seams["record"].return_value = _slack_accounts(
            IntegrationStatus.CONNECTED, IntegrationStatus.EXPIRED
        )
        module = "app.services.integrations.integration_connection_service"
        link = "https://heygaia.io/connect/abc"
        with patch(f"{module}.build_connect_link_url", AsyncMock(return_value=link)) as build:
            result = await self._connect(account_id, through_link=True)

        assert (result.status, result.redirect_url) == ("redirect", link)
        build.assert_awaited_once_with(USER_ID, "slack", account_id or None)
        seams["state"].assert_not_awaited()
        seams["service"].connect_account.assert_not_awaited()

    async def test_a_link_that_cannot_be_stored_fails_the_connect(
        self, seams: dict[str, MagicMock]
    ) -> None:
        module = "app.services.integrations.integration_connection_service"
        with patch(f"{module}.build_connect_link_url", AsyncMock(return_value=None)):
            result = await self._connect(through_link=True)

        assert (result.status, result.redirect_url) == ("error", None)
        assert result.error == "Couldn't connect Slack. Please try again."

    async def test_with_the_starter_check_a_reconnect_opens_a_new_sign_in_naming_the_account(
        self, seams: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings, "CONNECT_STARTER_CHECK", True)
        seams["record"].return_value = _slack_accounts(
            IntegrationStatus.CONNECTED, IntegrationStatus.EXPIRED
        )

        result = await self._connect(reconnect_account_id="acct_1")

        assert result.redirect_url == "https://composio.dev/auth"
        seams["service"].reauthorize_account.assert_not_awaited()
        seams["attach"].assert_awaited_once_with("state-token", "ca_initiated")
        seams["status"].assert_not_awaited()
        assert seams["state"].await_args.kwargs["start"] == ConnectStart(
            entry=ConnectEntry.WEB, replaces_account_id="acct_1"
        )

    @pytest.mark.parametrize(
        ("account_id", "error"),
        [
            ("acct_0", "acct 0 is already connected."),
            ("ca_gone", "That Slack account is no longer connected. Add it again instead."),
        ],
        ids=["working_account", "unknown_account"],
    )
    async def test_only_a_tracked_expired_account_can_be_reconnected(
        self, seams: dict[str, MagicMock], account_id: str, error: str
    ) -> None:
        seams["record"].return_value = _slack_accounts(
            IntegrationStatus.CONNECTED, IntegrationStatus.EXPIRED
        )

        result = await self._connect(reconnect_account_id=account_id)

        assert result.status == "error"
        assert result.error == error
        seams["service"].reauthorize_account.assert_not_awaited()
        seams["attach"].assert_not_awaited()


def _composio_slack() -> ResolvedIntegration:
    return ResolvedIntegration(
        integration_id="slack",
        name="Slack",
        description="",
        category="communication",
        managed_by="composio",
        source="platform",
        requires_auth=True,
        auth_type="oauth",
        mcp_config=None,
        platform_integration=make_oauth_integration(
            integration_id="slack",
            managed_by="composio",
            provider="slack",
            composio_config=ComposioConfig(auth_config_id="cfg-slack", toolkit="slack"),
        ),
        custom_doc=None,
    )


class TestDisconnectIntegration:
    @pytest.fixture(autouse=True)
    def forget(self) -> Iterator[MagicMock]:
        """Stub the scout's store and the worker queue; the disconnect hooks run for real against them."""
        seams = MagicMock(scout=AsyncMock(), memory=AsyncMock(), enqueue=AsyncMock())
        with (
            patch.object(scouts_repository, "delete_for", seams.scout),
            patch.object(signal_memory_repository, "delete_for_integration", seams.memory),
            patch.object(RedisPoolManager, "get_pool", AsyncMock(return_value=sentinel.pool)),
            patch.object(scout_lifecycle, "enqueue_worker_job", seams.enqueue),
        ):
            yield seams

    @patch(
        "app.services.integrations.integration_connection_service._invalidate_caches",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_composio_service",
    )
    @patch(
        "app.services.integrations.integration_connection_service.IntegrationResolver.resolve",
        new_callable=AsyncMock,
    )
    async def test_a_disconnect_keeps_the_brief_scout_and_queues_its_forget(
        self, mock_resolve, mock_get_composio, mock_invalidate, forget
    ):
        mock_resolve.return_value = _composio_slack()
        mock_get_composio.return_value = AsyncMock()

        await disconnect_integration(USER_ID, "slack")

        forget.scout.assert_not_awaited()
        forget.memory.assert_not_awaited()
        forget.enqueue.assert_awaited_once_with(
            sentinel.pool,
            FORGET_SCOUT_TASK,
            USER_ID,
            "slack",
            _job_id=f"{FORGET_SCOUT_TASK}:{USER_ID}:slack",
            _defer_by=SCOUT_FORGET_GRACE,
        )

    @patch(
        "app.services.integrations.integration_connection_service._invalidate_caches",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_composio_service",
    )
    @patch(
        "app.services.integrations.integration_connection_service.IntegrationResolver.resolve",
        new_callable=AsyncMock,
    )
    async def test_a_scout_forget_that_cannot_be_queued_fails_the_disconnect(
        self, mock_resolve, mock_get_composio, mock_invalidate, forget
    ):
        mock_resolve.return_value = _composio_slack()
        mock_get_composio.return_value = AsyncMock()
        forget.enqueue.side_effect = RedisError("down")

        with pytest.raises(RedisError, match="down"):
            await disconnect_integration(USER_ID, "slack")

    @patch(
        "app.services.integrations.integration_connection_service._invalidate_caches",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.remove_user_integration",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.delete_custom_integration",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_mcp_client",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.IntegrationResolver.resolve",
        new_callable=AsyncMock,
    )
    async def test_disconnect_custom_integration_owned(
        self,
        mock_resolve,
        mock_get_client,
        mock_delete_custom,
        mock_remove_user,
        mock_invalidate,
    ):
        mock_resolve.return_value = ResolvedIntegration(
            integration_id=CUSTOM_INTEGRATION_ID,
            name="My MCP",
            description="",
            category="custom",
            managed_by="mcp",
            source="custom",
            requires_auth=False,
            auth_type=None,
            mcp_config=None,
            platform_integration=None,
            custom_doc={"created_by": USER_ID},
        )
        mock_client = AsyncMock()
        mock_get_client.return_value = mock_client

        result = await disconnect_integration(USER_ID, CUSTOM_INTEGRATION_ID)

        assert isinstance(result, IntegrationSuccessResponse)
        mock_client.disconnect.assert_awaited_once()
        mock_remove_user.assert_awaited_once()
        mock_delete_custom.assert_awaited_once()

    @patch(
        "app.services.integrations.integration_connection_service._invalidate_caches",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.remove_user_integration",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_mcp_client",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.IntegrationResolver.resolve",
        new_callable=AsyncMock,
    )
    async def test_disconnect_custom_not_owned_skips_delete(
        self, mock_resolve, mock_get_client, mock_remove_user, mock_invalidate
    ):
        mock_resolve.return_value = ResolvedIntegration(
            integration_id=CUSTOM_INTEGRATION_ID,
            name="Not mine",
            description="",
            category="custom",
            managed_by="mcp",
            source="custom",
            requires_auth=False,
            auth_type=None,
            mcp_config=None,
            platform_integration=None,
            custom_doc={"created_by": "other-user"},
        )
        mock_client = AsyncMock()
        mock_get_client.return_value = mock_client

        result = await disconnect_integration(USER_ID, CUSTOM_INTEGRATION_ID)

        assert isinstance(result, IntegrationSuccessResponse)
        mock_client.disconnect.assert_awaited_once()
        mock_remove_user.assert_awaited_once()

    @patch(
        "app.services.integrations.integration_connection_service.IntegrationResolver.resolve_for_user",
        new_callable=AsyncMock,
    )
    async def test_disconnect_not_found_raises(self, mock_resolve):
        mock_resolve.return_value = None

        with pytest.raises(ValueError, match="not found"):
            await disconnect_integration(USER_ID, "nonexistent")

    @patch(
        "app.services.integrations.integration_connection_service._invalidate_caches",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_composio_service",
    )
    @patch(
        "app.services.integrations.integration_connection_service.IntegrationResolver.resolve",
        new_callable=AsyncMock,
    )
    async def test_disconnect_composio_integration(
        self, mock_resolve, mock_get_composio, mock_invalidate
    ):
        platform_int = make_oauth_integration(
            integration_id="slack",
            managed_by="composio",
            provider="slack",
            composio_config=ComposioConfig(auth_config_id="cfg-slack", toolkit="slack"),
        )
        mock_resolve.return_value = ResolvedIntegration(
            integration_id="slack",
            name="Slack",
            description="",
            category="communication",
            managed_by="composio",
            source="platform",
            requires_auth=True,
            auth_type="oauth",
            mcp_config=None,
            platform_integration=platform_int,
            custom_doc=None,
        )
        mock_service = AsyncMock()
        mock_get_composio.return_value = mock_service

        result = await disconnect_integration(USER_ID, "slack")

        assert isinstance(result, IntegrationSuccessResponse)
        mock_service.delete_all_connected_accounts.assert_awaited_once_with(
            user_id=USER_ID, provider="slack"
        )

    @patch(
        "app.services.integrations.integration_connection_service._invalidate_caches",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_composio_service",
    )
    @patch(
        "app.services.integrations.integration_connection_service.IntegrationResolver.resolve",
        new_callable=AsyncMock,
    )
    async def test_disconnect_composio_no_provider_raises(
        self, mock_resolve, mock_get_composio, mock_invalidate
    ):
        mock_get_composio.return_value = MagicMock()
        mock_resolve.return_value = ResolvedIntegration(
            integration_id="bad",
            name="Bad",
            description="",
            category="c",
            managed_by="composio",
            source="platform",
            requires_auth=True,
            auth_type="oauth",
            mcp_config=None,
            platform_integration=None,
            custom_doc=None,
        )

        with pytest.raises(ValueError, match="Provider not configured"):
            await disconnect_integration(USER_ID, "bad")

    @patch(
        "app.services.integrations.integration_connection_service._invalidate_caches",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.remove_user_integration",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_mcp_client",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.IntegrationResolver.resolve",
        new_callable=AsyncMock,
    )
    async def test_disconnect_platform_mcp_integration(
        self, mock_resolve, mock_get_client, mock_remove_user, mock_invalidate
    ):
        mock_resolve.return_value = ResolvedIntegration(
            integration_id="perplexity",
            name="Perplexity",
            description="",
            category="ai",
            managed_by="mcp",
            source="platform",
            requires_auth=True,
            auth_type="oauth",
            mcp_config=MCPConfig(server_url=SERVER_URL),
            platform_integration=make_oauth_integration(
                integration_id="perplexity", managed_by="mcp"
            ),
            custom_doc=None,
        )
        mock_client = AsyncMock()
        mock_get_client.return_value = mock_client

        result = await disconnect_integration(USER_ID, "perplexity")

        assert isinstance(result, IntegrationSuccessResponse)
        mock_client.disconnect.assert_awaited_once()
        mock_remove_user.assert_awaited_once()

    @patch(
        "app.services.integrations.integration_connection_service.IntegrationResolver.resolve",
        new_callable=AsyncMock,
    )
    async def test_disconnect_unsupported_managed_by_raises(self, mock_resolve):
        mock_resolve.return_value = ResolvedIntegration(
            integration_id="x",
            name="X",
            description="",
            category="c",
            managed_by="internal",
            source="platform",
            requires_auth=False,
            auth_type=None,
            mcp_config=None,
            platform_integration=None,
            custom_doc=None,
        )

        with pytest.raises(ValueError, match="disconnect not supported"):
            await disconnect_integration(USER_ID, "x")

    @pytest.mark.parametrize(
        ("source", "withdrawn", "kept_in_workspace"),
        [
            pytest.param("platform", False, False, id="catalog connector leaves the workspace"),
            pytest.param("custom", True, False, id="withdrawn connector leaves the workspace"),
            pytest.param("custom", False, True, id="published connector stays to reconnect"),
        ],
    )
    async def test_a_disconnected_connector_leaves_the_workspace_unless_it_can_reconnect(
        self, source: str, withdrawn: bool, kept_in_workspace: bool
    ) -> None:
        connector = ResolvedIntegration(
            integration_id="conn-1",
            name="Resend",
            description="",
            category="connector",
            managed_by=MANAGED_BY_CONNECTOR,
            source=source,
            requires_auth=True,
            auth_type="bearer",
            mcp_config=None,
            platform_integration=None,
            custom_doc=None,
            no_longer_published=withdrawn,
        )

        async def as_seen_by(integration_id: str, user_id: str) -> ResolvedIntegration | None:
            return connector if (integration_id, user_id) == ("conn-1", USER_ID) else None

        module = "app.services.integrations.integration_connection_service"
        with (
            patch(f"{module}.IntegrationResolver.resolve_for_user", side_effect=as_seen_by),
            patch(f"{module}.disconnect_connector", new_callable=AsyncMock) as forget_key,
            patch(f"{module}._invalidate_caches", new_callable=AsyncMock),
        ):
            result = await disconnect_integration(USER_ID, "conn-1")

        assert result.message == "Successfully disconnected Resend"
        forget_key.assert_awaited_once_with(USER_ID, "conn-1", remove=not kept_in_workspace)


class TestInvalidateCaches:
    @patch(
        "app.services.integrations.integration_connection_service.update_user_integration_status",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.remove_user_integration",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_integration_by_id",
    )
    async def test_invalidate_mcp_skips_extra_work(
        self, mock_get_by_id, mock_remove, mock_update_status
    ):
        from app.services.integrations.integration_connection_service import (
            _invalidate_caches,
        )

        await _invalidate_caches(USER_ID, INTEGRATION_ID, "mcp")

        mock_remove.assert_not_awaited()
        mock_update_status.assert_not_awaited()

    @patch(
        "app.services.integrations.integration_connection_service.update_user_integration_status",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.remove_user_integration",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_integration_by_id",
    )
    async def test_invalidate_platform_removes_user_record(
        self, mock_get_by_id, mock_remove, mock_update_status
    ):
        from app.services.integrations.integration_connection_service import (
            _invalidate_caches,
        )

        mock_get_by_id.return_value = make_oauth_integration(integration_id="gcal")

        await _invalidate_caches(USER_ID, "gcal", "internal")

        mock_remove.assert_awaited_once()
        mock_update_status.assert_not_awaited()

    @patch(
        "app.services.integrations.integration_connection_service.update_user_integration_status",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.remove_user_integration",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_integration_by_id",
    )
    async def test_invalidate_custom_non_mcp_sets_status_created(
        self, mock_get_by_id, mock_remove, mock_update_status
    ):
        from app.services.integrations.integration_connection_service import (
            _invalidate_caches,
        )

        mock_get_by_id.return_value = None  # Not a platform integration

        await _invalidate_caches(USER_ID, CUSTOM_INTEGRATION_ID, "composio")

        mock_update_status.assert_awaited_once_with(USER_ID, CUSTOM_INTEGRATION_ID, "created")
        mock_remove.assert_not_awaited()


class TestRedirectToOauth:
    """Direct tests for _redirect_to_oauth: the OAuth redirect response."""

    async def test_builds_redirect_response(self, build_oauth_auth_url: AsyncMock) -> None:
        mcp_client = AsyncMock()
        build_oauth_auth_url.return_value = "https://auth.example.com/start"

        with patch("app.services.integrations.integration_connection_service.log.set") as log_set:
            response = await _redirect_to_oauth(mcp_client, "int-1", "gmail", "/callback/xyz")

        assert response.status == "redirect"
        assert response.integration_id == "int-1"
        assert response.name == "gmail"
        assert response.redirect_url == "https://auth.example.com/start"
        assert response.message == "OAuth authentication required"
        build_oauth_auth_url.assert_awaited_once_with(
            mcp_client.token_store,
            integration_id="int-1",
            redirect_uri=f"{get_api_base_url()}/api/v1/mcp/oauth/callback",
            redirect_path="/callback/xyz",
            challenge_data=None,
        )
        log_set.assert_called_once_with(
            integration={
                "provider": "gmail",
                "action": "connect_mcp",
                "status": "redirect",
                "auth_type": "oauth",
            }
        )

    async def test_passes_challenge_data_through(self, build_oauth_auth_url: AsyncMock) -> None:
        mcp_client = AsyncMock()
        build_oauth_auth_url.return_value = "https://auth.example.com/start"
        challenge: McpAuthChallenge = {"scope": "abc"}

        await _redirect_to_oauth(mcp_client, "int-1", "gmail", "/cb", challenge_data=challenge)

        args, kwargs = present(build_oauth_auth_url.await_args)
        assert args == (mcp_client.token_store,)
        assert kwargs["challenge_data"] == challenge


_PLATFORM_TARGET = _McpConnectTarget(
    user_id="u1",
    integration_id="int-1",
    integration_name="gmail",
    redirect_path="/cb",
    is_platform=True,
)


class TestHandleAuthRequired:
    """Direct tests for _handle_auth_required: bearer vs OAuth routing."""

    async def test_bearer_branch_returns_error_response(
        self, build_oauth_auth_url: AsyncMock
    ) -> None:
        mcp_client = AsyncMock()

        response = await _handle_auth_required(
            _PLATFORM_TARGET, mcp_client, detected_auth_type="bearer", probe_result=None
        )

        assert response.status == "error"
        assert response.error == "bearer_required"
        assert response.message == "This integration requires an API key."
        build_oauth_auth_url.assert_not_awaited()

    async def test_oauth_branch_redirects_with_challenge(
        self, build_oauth_auth_url: AsyncMock
    ) -> None:
        mcp_client = AsyncMock()
        build_oauth_auth_url.return_value = "https://auth.example.com/start"
        probe: McpProbeResult = {"oauth_challenge": {"scope": "s"}}

        response = await _handle_auth_required(
            _PLATFORM_TARGET, mcp_client, detected_auth_type="oauth", probe_result=probe
        )

        assert response.status == "redirect"
        kwargs = last_await(build_oauth_auth_url).kwargs
        assert kwargs["challenge_data"] == {"scope": "s"}
        assert kwargs["redirect_path"] == "/cb"


class TestConnectProbeDetection:
    """The probe-detection branch in connect_mcp_integration."""

    @patch(
        "app.services.integrations.integration_connection_service.update_user_integration_status",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_mcp_client",
        new_callable=AsyncMock,
    )
    async def test_probe_detects_auth_and_records_it(
        self, mock_get_client, mock_update_status, build_oauth_auth_url: AsyncMock
    ) -> None:
        mock_client = AsyncMock()
        build_oauth_auth_url.return_value = "https://auth.example.com"
        mock_get_client.return_value = mock_client

        result = await connect_mcp_integration(
            user_id=USER_ID,
            integration_id=INTEGRATION_ID,
            integration_name="Test",
            requires_auth=False,
            redirect_path="/integrations",
            probe_result={"requires_auth": True, "auth_type": "unknown"},
        )

        assert result.status == "redirect"
        mock_client.update_integration_auth_status.assert_awaited_once_with(
            INTEGRATION_ID, requires_auth=True, auth_type="unknown"
        )

    @patch(
        "app.services.integrations.integration_connection_service._handle_auth_required",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_mcp_client",
        new_callable=AsyncMock,
    )
    async def test_no_probe_means_no_detected_auth_type(self, mock_get_client, mock_handle) -> None:
        mock_handle.return_value = MagicMock()

        await connect_mcp_integration(
            user_id=USER_ID,
            integration_id=INTEGRATION_ID,
            integration_name="Test",
            requires_auth=True,
            redirect_path="/integrations",
        )

        assert mock_handle.await_args.kwargs["detected_auth_type"] is None

    @patch(
        "app.services.integrations.integration_connection_service.update_user_integration_status",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_mcp_client",
        new_callable=AsyncMock,
    )
    async def test_probe_uses_the_server_url_and_threads_its_challenge(
        self, mock_get_client, mock_update_status, build_oauth_auth_url: AsyncMock
    ) -> None:
        mock_client = AsyncMock()
        mock_client.probe_connection.return_value = {
            "requires_auth": True,
            "auth_type": "custom",
            "oauth_challenge": {"state": "s"},
        }
        build_oauth_auth_url.return_value = "https://auth.example.com"
        mock_get_client.return_value = mock_client

        result = await connect_mcp_integration(
            user_id=USER_ID,
            integration_id=INTEGRATION_ID,
            integration_name="Test",
            requires_auth=False,
            redirect_path="/integrations",
            server_url=SERVER_URL,
        )

        assert result.status == "redirect"
        mock_client.probe_connection.assert_awaited_once_with(SERVER_URL)
        kwargs = last_await(build_oauth_auth_url).kwargs
        assert kwargs["challenge_data"] == {"state": "s"}

    @patch(
        "app.services.integrations.integration_connection_service.update_user_integration_status",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_mcp_client",
        new_callable=AsyncMock,
    )
    async def test_probe_detected_bearer_asks_for_an_api_key(
        self, mock_get_client, mock_update_status, build_oauth_auth_url: AsyncMock
    ) -> None:
        mock_client = AsyncMock()
        build_oauth_auth_url.return_value = "https://auth.example.com"
        mock_get_client.return_value = mock_client

        result = await connect_mcp_integration(
            user_id=USER_ID,
            integration_id=INTEGRATION_ID,
            integration_name="Test",
            requires_auth=False,
            redirect_path="/integrations",
            probe_result={"requires_auth": True, "auth_type": "bearer"},
        )

        assert result.status == "error"
        assert result.error == "bearer_required"
        mock_client.update_integration_auth_status.assert_awaited_once_with(
            INTEGRATION_ID, requires_auth=True, auth_type="bearer"
        )
        build_oauth_auth_url.assert_not_awaited()

    @patch(
        "app.services.integrations.integration_connection_service.update_user_integration_status",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_mcp_client",
        new_callable=AsyncMock,
    )
    async def test_probe_ignored_when_auth_already_required(
        self, mock_get_client, mock_update_status, build_oauth_auth_url: AsyncMock
    ) -> None:
        mock_client = AsyncMock()
        build_oauth_auth_url.return_value = "https://auth.example.com"
        mock_get_client.return_value = mock_client

        result = await connect_mcp_integration(
            user_id=USER_ID,
            integration_id=INTEGRATION_ID,
            integration_name="Test",
            requires_auth=True,
            redirect_path="/integrations",
            probe_result={"requires_auth": True, "auth_type": "unknown"},
        )

        assert result.status == "redirect"
        mock_client.update_integration_auth_status.assert_not_awaited()


class TestConnectMorePaths:
    """The remaining connect_mcp_integration branches: default is_platform and connect-time OAuth discovery."""

    @patch(
        "app.services.integrations.integration_connection_service.update_user_integration_status",
        new_callable=AsyncMock,
    )
    @patch(
        "app.services.integrations.integration_connection_service.get_mcp_client",
        new_callable=AsyncMock,
    )
    async def test_default_platform_false_records_status(
        self, mock_get_client, mock_update_status, build_oauth_auth_url: AsyncMock
    ) -> None:
        mock_client = AsyncMock()
        build_oauth_auth_url.return_value = "https://auth.example.com"
        mock_get_client.return_value = mock_client

        result = await connect_mcp_integration(
            user_id=USER_ID,
            integration_id=INTEGRATION_ID,
            integration_name="Test",
            requires_auth=True,
            redirect_path="/integrations",
        )

        assert result.status == "redirect"
        mock_update_status.assert_awaited_once_with(
            USER_ID, INTEGRATION_ID, IntegrationStatus.CREATED
        )

    @patch(
        "app.services.integrations.integration_connection_service.get_mcp_client",
        new_callable=AsyncMock,
    )
    async def test_connect_time_oauth_discovery_routes_to_redirect(
        self, mock_get_client, build_oauth_auth_url: AsyncMock
    ) -> None:
        from mcp_use.client.exceptions import OAuthAuthenticationError

        mock_client = AsyncMock()
        mock_client.connect.side_effect = OAuthAuthenticationError("Need auth")
        build_oauth_auth_url.return_value = "https://auth.example.com"
        mock_get_client.return_value = mock_client

        result = await connect_mcp_integration(
            user_id=USER_ID,
            integration_id=INTEGRATION_ID,
            integration_name="Test",
            requires_auth=False,
            redirect_path="/integrations",
            is_platform=True,
        )

        assert result.status == "redirect"
        assert result.redirect_url == "https://auth.example.com"


class TestInvalidateCachesWhenTheStoreFails:
    """A failed record write on disconnect is logged and the per-user caches still bust."""

    _MODULE = "app.services.integrations.integration_connection_service"

    @pytest.mark.parametrize(
        ("platform", "writer"),
        [(True, "remove_user_integration"), (False, "update_user_integration_status")],
    )
    async def test_the_failure_is_logged_and_the_caches_still_bust(
        self, platform: bool, writer: str
    ) -> None:
        with (
            patch(
                f"{self._MODULE}.get_integration_by_id",
                return_value=MagicMock() if platform else None,
            ),
            patch(
                f"{self._MODULE}.{writer}",
                new_callable=AsyncMock,
                side_effect=RepositoryError("down"),
            ),
            patch(
                f"{self._MODULE}.invalidate_user_integration_caches", new_callable=AsyncMock
            ) as bust,
            patch(f"{self._MODULE}.log") as log,
        ):
            await _invalidate_caches("user-1", "gmail", "composio")

        bust.assert_awaited_once_with("user-1")
        assert log.warning.call_args.kwargs["error_type"] == "RepositoryError"


_CONNECTION_SERVICE = "app.services.integrations.integration_connection_service"


def _resolved_connector() -> ResolvedIntegration:
    return ResolvedIntegration(
        integration_id=CUSTOM_INTEGRATION_ID,
        name="GitHub CLI",
        description="",
        category="developer",
        managed_by="connector",
        source="custom",
        requires_auth=True,
        auth_type="bearer",
        mcp_config=None,
        platform_integration=None,
        custom_doc={"created_by": USER_ID},
    )


async def test_disconnecting_an_owned_connector_forgets_the_key_but_keeps_the_connector() -> None:
    resolve = AsyncMock(return_value=_resolved_connector())
    with (
        patch(f"{_CONNECTION_SERVICE}.IntegrationResolver.resolve", resolve),
        patch(f"{_CONNECTION_SERVICE}.disconnect_connector", new_callable=AsyncMock) as forget,
        patch(f"{_CONNECTION_SERVICE}.remove_user_integration", new_callable=AsyncMock) as remove,
        patch(f"{_CONNECTION_SERVICE}.delete_custom_integration", new_callable=AsyncMock) as delete,
        patch(f"{_CONNECTION_SERVICE}.update_user_integration_status", new_callable=AsyncMock),
        patch(f"{_CONNECTION_SERVICE}.emit_disconnected", new_callable=AsyncMock),
        patch(f"{_CONNECTION_SERVICE}.schedule_user_integrations_sync"),
    ):
        await disconnect_integration(USER_ID, CUSTOM_INTEGRATION_ID)

    forget.assert_awaited_once_with(USER_ID, CUSTOM_INTEGRATION_ID, remove=False)
    remove.assert_not_awaited()
    delete.assert_not_awaited()


async def test_removing_a_connected_connector_from_the_workspace_drops_its_row() -> None:
    record = make_integration_record(
        make_integration_account("ca_1"), user_id=USER_ID, integration_id=CUSTOM_INTEGRATION_ID
    )
    with (
        patch(f"{_CONNECTION_SERVICE}.get_account_record", AsyncMock(return_value=record)),
        patch(
            f"{_CONNECTION_SERVICE}.disconnect_integration", new_callable=AsyncMock
        ) as disconnect,
        patch(
            f"{_CONNECTION_SERVICE}.remove_user_integration", AsyncMock(return_value=False)
        ) as remove,
    ):
        removed = await remove_from_workspace(USER_ID, CUSTOM_INTEGRATION_ID)

    assert removed is True
    disconnect.assert_awaited_once_with(USER_ID, CUSTOM_INTEGRATION_ID)
    remove.assert_awaited_once_with(USER_ID, CUSTOM_INTEGRATION_ID)


@pytest.mark.parametrize(
    "has_record", [pytest.param(False, id="no record"), pytest.param(True, id="no accounts")]
)
@pytest.mark.parametrize("row_removed", [True, False])
async def test_removing_an_integration_with_no_accounts_only_drops_its_row(
    has_record: bool, row_removed: bool
) -> None:
    record = (
        make_integration_record(user_id=USER_ID, integration_id=CUSTOM_INTEGRATION_ID)
        if has_record
        else None
    )
    with (
        patch(f"{_CONNECTION_SERVICE}.get_account_record", AsyncMock(return_value=record)),
        patch(
            f"{_CONNECTION_SERVICE}.disconnect_integration", new_callable=AsyncMock
        ) as disconnect,
        patch(
            f"{_CONNECTION_SERVICE}.remove_user_integration", AsyncMock(return_value=row_removed)
        ) as remove,
    ):
        removed = await remove_from_workspace(USER_ID, CUSTOM_INTEGRATION_ID)

    assert removed is row_removed
    disconnect.assert_not_awaited()
    remove.assert_awaited_once_with(USER_ID, CUSTOM_INTEGRATION_ID)
