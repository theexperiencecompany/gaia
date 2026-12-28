"""Unit tests for my_integrations (the user's personalized integration catalog).

The merge of platform config + connection status + custom integrations is
the unit under test; get_integration_tools authorization is tested too.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.config.oauth_config import set_user_toolkit_integrations
from app.config.settings import settings
from app.constants.integrations import IntegrationStatus, ToolsSetup
from app.models.connector_cards import (
    ConnectorCardInfo,
    KeyMethodCard,
)
from app.models.hil_models import HILPreferences
from app.models.integration_models import (
    IntegrationResponse,
    StoredIntegrationTool,
    UserIntegrationResponse,
    UserIntegrationsListResponse,
)
from app.models.mcp_config import ComposioConfig
from app.models.runtime_models import InstanceSettingsDocument
from app.schemas.integrations.responses import (
    ConnectorToolGroup,
    IntegrationConfigItem,
    IntegrationsConfigResponse,
    IntegrationToolApproval,
    MyIntegrationItem,
    MyIntegrationsResponse,
)
from app.services.composio import auth_config_resolver
from app.services.hil.tool_key import ConnectorCommand, connector_command_key
from app.services.integrations import my_integrations
from app.services.integrations.my_integrations import get_integration_tools, get_my_integrations
from app.utils.errors import AppError
from tests.connector_factories import make_connector_spec
from tests.factories import make_oauth_integration

_MOD = "app.services.integrations.my_integrations"
USER_ID = "507f1f77bcf86cd799439011"


_PLATFORM_ITEM_FIELDS = {
    "id",
    "name",
    "description",
    "category",
    "source",
    "managed_by",
    "status",
    "tools_setup",
    "requires_auth",
    "auth_type",
    "is_featured",
    "display_priority",
    "available",
    "slug",
    "origin",
    "icon_url",
    "tool_count",
}


def _config_item(**overrides: object) -> IntegrationConfigItem:
    data: dict[str, object] = {
        "id": "github",
        "name": "GitHub",
        "description": "Code hosting",
        "category": "developer",
        "provider": "composio",
        "available": True,
        "is_special": False,
        "display_priority": 1,
        "included_integrations": [],
        "is_featured": True,
        "managed_by": "composio",
        "auth_type": "oauth",
        "requires_auth": True,
        "source": "platform",
        "slug": "github",
    }
    data.update(overrides)
    return IntegrationConfigItem.model_validate(data)


def _integration_response(**overrides: object) -> IntegrationResponse:
    data: dict[str, object] = {
        "integration_id": "custom-tool",
        "name": "Custom Tool",
        "description": "My MCP server",
        "category": "custom",
        "managed_by": "mcp",
        "source": "custom",
        "is_featured": False,
        "display_priority": 0,
        "tools": [StoredIntegrationTool(name="do")],
        "is_public": True,
        "created_by": USER_ID,
    }
    data.update(overrides)
    return IntegrationResponse.model_validate(data)


def _user_integration(**overrides: object) -> UserIntegrationResponse:
    data: dict[str, object] = {
        "integration_id": "custom-tool",
        "status": "connected",
        "created_at": datetime.now(UTC),
        "integration": _integration_response(),
    }
    data.update(overrides)
    return UserIntegrationResponse.model_validate(data)


@pytest.fixture
def mock_redis_cache() -> Iterator[None]:
    """Bypass the @Cacheable layer so the wrapped function body runs."""
    with (
        patch("app.decorators.caching.get_cache", new_callable=AsyncMock, return_value=None),
        patch("app.decorators.caching.set_cache", new_callable=AsyncMock),
    ):
        yield


@pytest.fixture
def mock_deps() -> Iterator[SimpleNamespace]:
    with (
        patch(f"{_MOD}.build_integrations_config") as m_config,
        patch(f"{_MOD}.get_all_integrations_status", new_callable=AsyncMock) as m_status,
        patch(f"{_MOD}.get_user_integrations", new_callable=AsyncMock) as m_user,
        patch(f"{_MOD}.get_tool_categories", new_callable=AsyncMock) as m_categories,
        patch(f"{_MOD}.IntegrationResolver.resolve_for_user", new_callable=AsyncMock) as m_resolve,
        patch(f"{_MOD}.can_user_access_integration", new_callable=AsyncMock) as m_has,
        patch(f"{_MOD}.get_integration_tool_list", new_callable=AsyncMock) as m_tools,
    ):
        m_config.return_value = IntegrationsConfigResponse(integrations=[_config_item()])
        m_status.return_value = {}
        m_user.return_value = UserIntegrationsListResponse(integrations=[])
        m_categories.return_value = {"Developer": 4}
        m_tools.return_value = []
        yield SimpleNamespace(
            config=m_config,
            status=m_status,
            user=m_user,
            categories=m_categories,
            resolve=m_resolve,
            has=m_has,
            tools=m_tools,
        )


@pytest.fixture
def user_toolkit() -> Iterator[None]:
    """Install one user-added Composio toolkit in the user layer, then reset it."""
    set_user_toolkit_integrations(
        [
            make_oauth_integration(
                integration_id="splitwise",
                name="Splitwise",
                description="Split expenses",
                category="finance",
                provider="splitwise",
                managed_by="composio",
                origin="user",
                icon_url="https://example.com/splitwise.png",
                composio_config=ComposioConfig(auth_config_id="ac_user", toolkit="SPLITWISE"),
            )
        ]
    )
    yield
    set_user_toolkit_integrations([])


def _user_toolkit_row(status: str) -> UserIntegrationResponse:
    return _user_integration(
        integration_id="splitwise",
        status=status,
        integration=_integration_response(
            integration_id="splitwise", name="Splitwise", managed_by="composio", source="platform"
        ),
    )


@pytest.mark.usefixtures("user_toolkit", "mock_redis_cache")
class TestUserToolkits:
    @pytest.mark.parametrize("status", ["created", "connected"])
    async def test_added_toolkit_is_a_platform_item_with_its_row_status(
        self, mock_deps: SimpleNamespace, status: str
    ) -> None:
        mock_deps.user.return_value = UserIntegrationsListResponse(
            integrations=[_user_toolkit_row(status)]
        )

        result = await my_integrations.get_my_integrations_snapshot(USER_ID)

        item = next(i for i in result.integrations if i.id == "splitwise")
        assert (item.source, item.origin, item.status) == ("platform", "user", status)
        assert (item.name, item.description, item.category) == (
            "Splitwise",
            "Split expenses",
            "finance",
        )
        assert item.managed_by == "composio"
        assert item.icon_url == "https://example.com/splitwise.png"
        assert item.created_by is None
        assert item.instance_setup_required is False
        assert [i.id for i in result.integrations].count("splitwise") == 1

    async def test_another_user_without_the_row_does_not_see_it(
        self, mock_deps: SimpleNamespace
    ) -> None:
        result = await my_integrations.get_my_integrations_snapshot("507f1f77bcf86cd799439022")

        assert [i.id for i in result.integrations] == ["github"]

    async def test_code_and_custom_items_are_unchanged(self, mock_deps: SimpleNamespace) -> None:
        mock_deps.user.return_value = UserIntegrationsListResponse(
            integrations=[_user_toolkit_row("created"), _user_integration()]
        )

        result = await my_integrations.get_my_integrations_snapshot(USER_ID)

        by_id = {i.id: i for i in result.integrations}
        assert (by_id["github"].source, by_id["github"].origin) == ("platform", "code")
        assert (by_id["custom-tool"].source, by_id["custom-tool"].origin) == ("custom", "code")


class TestGetMyIntegrations:
    async def test_snapshot_does_not_wait_for_external_status_checks(
        self, mock_deps: SimpleNamespace, mock_redis_cache: None
    ) -> None:
        mock_deps.status.side_effect = AssertionError("snapshot must remain fast")

        result = await my_integrations.get_my_integrations_snapshot(USER_ID)

        assert result.integrations[0].status == "not_connected"
        mock_deps.status.assert_not_awaited()

    async def test_composio_integrations_this_instance_cannot_connect_are_flagged(
        self,
        mock_deps: SimpleNamespace,
        mock_redis_cache: None,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(settings, "ENV", "selfhost")
        monkeypatch.setattr(settings, "COMPOSIO_AUTH_CONFIG_OVERRIDES", {})
        stored = InstanceSettingsDocument(key="composio_auth_configs", value={"slack": "ac_s"})
        monkeypatch.setattr(
            auth_config_resolver,
            "instance_settings_repository",
            SimpleNamespace(find_by_key=AsyncMock(return_value=stored)),
        )
        auth_config_resolver.invalidate_auth_config_cache()
        mock_deps.config.return_value = IntegrationsConfigResponse(
            integrations=[
                _config_item(),
                _config_item(id="slack", name="Slack", slug="slack"),
                _config_item(id="deepwiki", name="DeepWiki", slug="deepwiki", managed_by="mcp"),
            ]
        )

        result = await my_integrations.get_my_integrations_snapshot(USER_ID)
        auth_config_resolver.invalidate_auth_config_cache()

        flagged = {item.id: item.instance_setup_required for item in result.integrations}
        assert flagged == {"github": True, "slack": False, "deepwiki": False}

    async def test_auth_mcp_uses_reconciled_status_over_connected_db_record(
        self, mock_deps: SimpleNamespace, mock_redis_cache: None
    ) -> None:
        mock_deps.config.return_value = IntegrationsConfigResponse(
            integrations=[
                _config_item(
                    id="posthog",
                    name="PostHog",
                    managed_by="mcp",
                    provider="posthog",
                )
            ]
        )
        mock_deps.status.return_value = {"posthog": False}
        mock_deps.user.return_value = UserIntegrationsListResponse(
            integrations=[
                _user_integration(
                    integration_id="posthog",
                    status="connected",
                    integration=_integration_response(
                        integration_id="posthog",
                        name="PostHog",
                        managed_by="mcp",
                        source="platform",
                    ),
                )
            ]
        )

        result = await get_my_integrations(USER_ID)

        assert result.integrations[0].status == "created"
        mock_deps.status.assert_awaited_once_with(USER_ID)
        mock_deps.user.assert_awaited_once_with(USER_ID)

    async def test_live_connected_upgrades_stale_snapshot_and_clears_expired_at(
        self, mock_deps: SimpleNamespace, mock_redis_cache: None
    ) -> None:
        died = datetime(2026, 8, 15, 9, 0, tzinfo=UTC)
        mock_deps.config.return_value = IntegrationsConfigResponse(
            integrations=[
                _config_item(
                    id="github",
                    name="GitHub",
                    managed_by="composio",
                    provider="composio",
                )
            ]
        )
        mock_deps.status.return_value = {"github": True}
        mock_deps.user.return_value = UserIntegrationsListResponse(
            integrations=[
                _user_integration(
                    integration_id="github",
                    status="expired",
                    expired_at=died,
                    integration=_integration_response(
                        integration_id="github",
                        name="GitHub",
                        source="platform",
                    ),
                )
            ]
        )

        result = await get_my_integrations(USER_ID)

        assert result.integrations[0].status == "connected"
        assert result.integrations[0].expired_at is None
        mock_deps.status.assert_awaited_once_with(USER_ID)
        mock_deps.user.assert_awaited_once_with(USER_ID)

    async def test_overlay_leaves_consistent_rows_untouched(
        self, mock_deps: SimpleNamespace, mock_redis_cache: None
    ) -> None:
        """A row that already agrees with the live map is returned untouched."""
        sentinel = MyIntegrationsResponse(
            integrations=[
                MyIntegrationItem(
                    id="posthog",
                    name="PostHog",
                    description="Product analytics",
                    category="business",
                    source="platform",
                    managed_by="mcp",
                    status=IntegrationStatus.CONNECTED,
                    requires_auth=True,
                    auth_type="oauth",
                    tool_count=1,
                )
            ],
            total=1,
        )
        with (
            patch(f"{_MOD}.get_my_integrations_snapshot", new_callable=AsyncMock) as m_snap,
            patch(f"{_MOD}.get_all_integrations_status", new_callable=AsyncMock) as m_status,
        ):
            m_snap.return_value = sentinel
            m_status.return_value = {"posthog": True}

            result = await get_my_integrations(USER_ID)

        assert result is sentinel
        m_snap.assert_awaited_once_with(USER_ID)
        m_status.assert_awaited_once_with(USER_ID)

    async def test_overlay_does_not_downgrade_a_never_connected_mcp(
        self, mock_deps: SimpleNamespace, mock_redis_cache: None
    ) -> None:
        """Only a stale connected auth-MCP flips to created."""
        mock_deps.config.return_value = IntegrationsConfigResponse(
            integrations=[
                _config_item(
                    id="posthog",
                    name="PostHog",
                    managed_by="mcp",
                    provider="posthog",
                )
            ]
        )
        mock_deps.status.return_value = {"posthog": False}
        mock_deps.user.return_value = UserIntegrationsListResponse(integrations=[])

        result = await get_my_integrations(USER_ID)

        assert result.integrations[0].status == "not_connected"

    async def test_overlay_preserves_untouched_rows_alongside_changed_ones(
        self, mock_deps: SimpleNamespace, mock_redis_cache: None
    ) -> None:
        """Untouched rows keep their content alongside changed ones."""
        mock_deps.config.return_value = IntegrationsConfigResponse(
            integrations=[
                _config_item(
                    id="posthog",
                    name="PostHog",
                    managed_by="mcp",
                    provider="posthog",
                ),
                _config_item(
                    id="deepwiki",
                    name="DeepWiki",
                    managed_by="mcp",
                    provider="deepwiki",
                ),
            ]
        )
        mock_deps.status.return_value = {"posthog": True}
        mock_deps.user.return_value = UserIntegrationsListResponse(
            integrations=[
                _user_integration(
                    integration_id="posthog",
                    status="created",
                    integration=_integration_response(
                        integration_id="posthog",
                        name="PostHog",
                        managed_by="mcp",
                        source="platform",
                    ),
                )
            ]
        )

        result = await get_my_integrations(USER_ID)

        by_id = {item.id: item for item in result.integrations}
        assert by_id["posthog"].status == "connected"
        assert by_id["deepwiki"].status == "not_connected"
        assert by_id["deepwiki"].name == "DeepWiki"

    async def test_platform_integration_with_registry_tool_count(
        self, mock_deps: SimpleNamespace, mock_redis_cache: None
    ) -> None:
        """The registry tool-count fallback keys on the lowercased integration id."""
        mock_deps.categories.return_value = {"Github": 4}

        result = await get_my_integrations(USER_ID)

        assert isinstance(result, MyIntegrationsResponse)
        assert result.total == 1
        item = result.integrations[0]
        assert item.id == "github"
        assert item.source == "platform"
        assert item.status == "not_connected"
        assert item.tool_count == 4

    async def test_platform_item_carries_every_catalog_and_user_row_field(
        self, mock_deps: SimpleNamespace, mock_redis_cache: None
    ) -> None:
        mock_deps.config.return_value = IntegrationsConfigResponse(
            integrations=[
                _config_item(
                    available=False,
                    auth_type="bearer",
                    is_featured=True,
                    display_priority=7,
                    icon_url="https://icons/github.png",
                    origin="code",
                )
            ]
        )
        mock_deps.user.return_value = UserIntegrationsListResponse(
            integrations=[
                _user_integration(
                    integration_id="github",
                    status="connected",
                    tools_setup=ToolsSetup.RUNNING,
                    integration=_integration_response(
                        integration_id="github", source="platform", managed_by="composio"
                    ),
                )
            ]
        )

        item = (await get_my_integrations(USER_ID)).integrations[0]

        assert item.model_dump(include=_PLATFORM_ITEM_FIELDS) == {
            "id": "github",
            "name": "GitHub",
            "description": "Code hosting",
            "category": "developer",
            "source": "platform",
            "managed_by": "composio",
            "status": "connected",
            "tools_setup": ToolsSetup.RUNNING,
            "requires_auth": True,
            "auth_type": "bearer",
            "is_featured": True,
            "display_priority": 7,
            "available": False,
            "slug": "github",
            "origin": "code",
            "icon_url": "https://icons/github.png",
            "tool_count": 1,
        }

    async def test_platform_integration_without_registry_match_has_zero_tools(
        self, mock_deps: SimpleNamespace, mock_redis_cache: None
    ) -> None:
        mock_deps.categories.return_value = {"Developer": 4}

        result = await get_my_integrations(USER_ID)

        assert result.integrations[0].tool_count == 0

    async def test_platform_status_from_connection_map(
        self, mock_deps: SimpleNamespace, mock_redis_cache: None
    ) -> None:
        mock_deps.status.return_value = {"github": True}

        result = await get_my_integrations(USER_ID)

        assert result.integrations[0].status == "connected"

    async def test_user_integration_status_and_tool_count_win(
        self, mock_deps: SimpleNamespace, mock_redis_cache: None
    ) -> None:
        mock_deps.user.return_value = UserIntegrationsListResponse(
            integrations=[
                _user_integration(
                    integration_id="github",
                    status="created",
                    integration=_integration_response(
                        integration_id="github",
                        name="GitHub",
                        source="platform",
                        tools=[StoredIntegrationTool(name="a"), StoredIntegrationTool(name="b")],
                    ),
                )
            ]
        )

        result = await get_my_integrations(USER_ID)

        item = result.integrations[0]
        assert item.status == "created"
        assert item.tool_count == 2

    async def test_expired_platform_integration_carries_expired_at(
        self, mock_deps: SimpleNamespace, mock_redis_cache: None
    ) -> None:
        """Dropping expired_at collapses a connection that broke into one never set up."""
        died = datetime(2026, 8, 15, 9, 0, tzinfo=UTC)
        mock_deps.user.return_value = UserIntegrationsListResponse(
            integrations=[
                _user_integration(
                    integration_id="github",
                    status="expired",
                    expired_at=died,
                    integration=_integration_response(
                        integration_id="github", name="GitHub", source="platform"
                    ),
                )
            ]
        )

        result = await get_my_integrations(USER_ID)

        item = result.integrations[0]
        assert item.status == "expired"
        assert item.expired_at == died

    async def test_platform_integration_without_user_record_has_no_expired_at(
        self, mock_deps: SimpleNamespace, mock_redis_cache: None
    ) -> None:
        result = await get_my_integrations(USER_ID)

        assert result.integrations[0].expired_at is None

    async def test_expired_custom_integration_carries_expired_at(
        self, mock_deps: SimpleNamespace, mock_redis_cache: None
    ) -> None:
        died = datetime(2026, 8, 15, 9, 0, tzinfo=UTC)
        mock_deps.user.return_value = UserIntegrationsListResponse(
            integrations=[_user_integration(status="expired", expired_at=died)]
        )

        result = await get_my_integrations(USER_ID)

        custom = next(i for i in result.integrations if i.id == "custom-tool")
        assert custom.expired_at == died

    async def test_custom_integration_appended(
        self, mock_deps: SimpleNamespace, mock_redis_cache: None
    ) -> None:
        mock_deps.user.return_value = UserIntegrationsListResponse(
            integrations=[_user_integration()]
        )

        result = await get_my_integrations(USER_ID)

        assert result.total == 2
        custom = next(i for i in result.integrations if i.id == "custom-tool")
        assert custom.source == "custom"
        assert custom.status == "connected"
        assert custom.tool_count == 1
        assert custom.is_public is True
        assert custom.created_by == USER_ID

    async def test_an_integration_someone_else_published_does_not_name_their_account(
        self, mock_deps: SimpleNamespace, mock_redis_cache: None
    ) -> None:
        mock_deps.user.return_value = UserIntegrationsListResponse(
            integrations=[
                _user_integration(integration=_integration_response(created_by="publisher-id"))
            ]
        )

        result = await get_my_integrations(USER_ID)

        custom = next(i for i in result.integrations if i.id == "custom-tool")
        assert custom.created_by is None

    async def test_platform_integration_not_duplicated_as_custom(
        self, mock_deps: SimpleNamespace, mock_redis_cache: None
    ) -> None:
        mock_deps.user.return_value = UserIntegrationsListResponse(
            integrations=[
                _user_integration(
                    integration_id="GITHUB",
                    integration=_integration_response(integration_id="GITHUB", source="platform"),
                )
            ]
        )

        result = await get_my_integrations(USER_ID)

        assert result.total == 1
        assert all(i.id == "github" for i in result.integrations)

    async def test_empty_catalog_still_lists_user_integrations(
        self, mock_deps: SimpleNamespace, mock_redis_cache: None
    ) -> None:
        mock_deps.config.return_value = IntegrationsConfigResponse(integrations=[])
        mock_deps.user.return_value = UserIntegrationsListResponse(
            integrations=[_user_integration()]
        )

        result = await get_my_integrations(USER_ID)

        assert result.total == 1
        assert result.integrations[0].source == "custom"


class TestGetIntegrationTools:
    async def test_platform_integration_always_readable(self, mock_deps: SimpleNamespace) -> None:
        mock_deps.resolve.return_value = SimpleNamespace(source="platform", connector_config=None)
        mock_deps.tools.return_value = [
            IntegrationToolApproval(name="a", approval_key="a"),
            IntegrationToolApproval(name="b", approval_key="b"),
        ]

        response = await get_integration_tools("github", USER_ID)

        assert response.integration_id == "github"
        assert response.count == 2
        assert [t.name for t in response.tools] == ["a", "b"]

    async def test_public_custom_integration_readable(self, mock_deps: SimpleNamespace) -> None:
        resolved = SimpleNamespace(
            source="custom",
            custom_doc={"is_public": True, "created_by": "other"},
            connector_config=None,
        )
        mock_deps.resolve.return_value = resolved
        mock_deps.has.return_value = True

        await get_integration_tools("custom-tool", USER_ID)

        assert mock_deps.tools.await_args.args[0] == "custom-tool"
        mock_deps.has.assert_awaited_once_with(resolved, USER_ID)

    async def test_own_custom_integration_readable(self, mock_deps: SimpleNamespace) -> None:
        resolved = SimpleNamespace(
            source="custom",
            custom_doc={"is_public": False, "created_by": USER_ID},
            connector_config=None,
        )
        mock_deps.resolve.return_value = resolved
        mock_deps.has.return_value = True

        await get_integration_tools("custom-tool", USER_ID)

        mock_deps.has.assert_awaited_once_with(resolved, USER_ID)

    async def test_private_custom_in_workspace_readable(self, mock_deps: SimpleNamespace) -> None:
        resolved = SimpleNamespace(
            source="custom",
            custom_doc={"is_public": False, "created_by": "other"},
            connector_config=None,
        )
        mock_deps.resolve.return_value = resolved
        mock_deps.has.return_value = True

        await get_integration_tools("custom-tool", USER_ID)

        mock_deps.has.assert_awaited_once_with(resolved, USER_ID)

    async def test_private_custom_forbidden(self, mock_deps: SimpleNamespace) -> None:
        resolved = SimpleNamespace(
            source="custom",
            custom_doc={"is_public": False, "created_by": "other"},
            connector_config=None,
        )
        mock_deps.resolve.return_value = resolved
        mock_deps.has.return_value = False

        with pytest.raises(AppError) as exc_info:
            await get_integration_tools("custom-tool", USER_ID)

        assert exc_info.value.status_code == 403
        assert exc_info.value.message == "Integration not accessible"
        assert exc_info.value.why == "This integration is private and not in your workspace"
        mock_deps.has.assert_awaited_once_with(resolved, USER_ID)
        mock_deps.tools.assert_not_awaited()

    async def test_a_connector_lists_the_command_types_the_user_remembered(
        self, mock_deps: SimpleNamespace
    ) -> None:
        mine = connector_command_key(ConnectorCommand("conn-1", "POST /emails"))
        other = connector_command_key(ConnectorCommand("conn-2", "POST /emails"))
        mock_deps.resolve.return_value = SimpleNamespace(
            source="custom",
            is_public=False,
            created_by=USER_ID,
            name="Resend",
            connector_config=make_connector_spec("rest"),
        )
        prefs = HILPreferences(tool_overrides={mine: False, other: False, "GMAIL_SEND_EMAIL": True})

        with patch.object(
            my_integrations, "get_hil_preferences", AsyncMock(return_value=prefs)
        ) as read_prefs:
            response = await get_integration_tools("conn-1", USER_ID)

        assert response.tools == []
        assert response.count == 4
        assert [(t.name, t.group, t.approval_key) for t in response.connector_tools] == [
            ("What it lists", ConnectorToolGroup.RUNS_FREELY, None),
            ("Anything else it can read", ConnectorToolGroup.RUNS_FREELY, None),
            ("POST /emails", ConnectorToolGroup.ALWAYS_ALLOWED, mine),
            ("Anything else that makes a change", ConnectorToolGroup.ASKS_FIRST, None),
        ]
        read_prefs.assert_awaited_once_with(USER_ID)
        mock_deps.tools.assert_not_awaited()

    @pytest.mark.parametrize(
        ("source", "created_by", "trusted"),
        [("platform", "someone", True), ("custom", USER_ID, True), ("custom", "someone", False)],
    )
    async def test_a_connector_list_is_built_by_whether_the_user_can_trust_its_spec(
        self, mock_deps: SimpleNamespace, source: str, created_by: str, trusted: bool
    ) -> None:
        spec = make_connector_spec("rest")
        mock_deps.resolve.return_value = SimpleNamespace(
            source=source,
            is_public=True,
            created_by=created_by,
            name="Resend",
            connector_config=spec,
        )

        with (
            patch.object(
                my_integrations, "get_hil_preferences", AsyncMock(return_value=HILPreferences())
            ),
            patch.object(my_integrations, "build_connector_tool_list", return_value=[]) as build,
        ):
            response = await get_integration_tools("conn-1", USER_ID)

        build.assert_called_once_with("conn-1", spec, {}, trusted=trusted)
        assert response.count == 0

    async def test_unresolved_returns_empty_response(self, mock_deps: SimpleNamespace) -> None:
        mock_deps.resolve.return_value = None

        response = await get_integration_tools("ghost", USER_ID)

        assert response.integration_id == "ghost"
        assert response.tools == []
        assert response.count == 0
        assert response.count == 0
        mock_deps.resolve.assert_awaited_once_with("ghost", USER_ID)


def _item(**overrides: object) -> MyIntegrationItem:
    data: dict[str, object] = {
        "id": "x",
        "name": "X",
        "description": "d",
        "category": "custom",
        "source": "custom",
        "managed_by": "mcp",
        "status": "connected",
    }
    return MyIntegrationItem.model_validate(data | overrides)


def test_a_bearer_mcp_server_offers_its_token_as_the_one_key_method() -> None:
    [method] = _item(auth_type="bearer", requires_auth=True).connect_methods

    assert isinstance(method, KeyMethodCard)
    assert [(f.name, f.label) for f in method.fields] == [("bearer_token", "API token")]


def test_an_oauth_or_open_mcp_server_offers_no_key_method() -> None:
    assert _item(auth_type="oauth").connect_methods == []
    assert _item(auth_type="none").connect_methods == []


def test_a_connector_offers_its_own_methods_not_the_mcp_token() -> None:
    connector = ConnectorCardInfo.from_spec(make_connector_spec(), from_catalog=False)

    item = _item(managed_by="connector", auth_type="bearer", connector=connector)

    assert item.connect_methods == connector.methods
