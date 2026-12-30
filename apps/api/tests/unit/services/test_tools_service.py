"""Comprehensive unit tests for tools_service (app/services/tools/tools_service.py)."""

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.tools import StructuredTool
import pytest

from app.config.oauth_config import set_user_toolkit_integrations
from app.constants.integrations import IntegrationStatus
from app.constants.mcp import MCP_RENAMED_TOOL_NOTE
from app.models.hil_models import HILPreferences
from app.models.integration_models import McpToolsRollupEntry, StoredIntegrationTool
from app.models.mcp_config import ComposioConfig
from app.models.tools_models import ToolsCategoryResponse, ToolsListResponse
from app.schemas.integrations.responses import IntegrationToolApproval
from app.services.hil.policy import is_gated
from app.services.hil.tool_key import MCPToolIdentity, hil_tool_key
from app.services.mcp.langchain_adapter import MCP_ANNOTATIONS_METADATA_KEY
from app.services.mcp.tool_naming import stamp_tool_metadata
from app.services.tools.tools_service import (
    _build_tools_response,
    get_available_tools,
    get_integration_name,
    get_integration_tool_list,
    get_tool_categories,
    get_tools_by_category,
)
from shared.py.approvals import HilGuardSource
from tests.factories import make_oauth_integration
from tests.helpers import captured_wide_event
from tests.integration_account_factories import make_integration_record

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _mock_tool(name: str = "tool_1"):
    t = MagicMock()
    t.name = name
    return t


def _mock_category(
    tools: list | None = None,
    integration_name: str | None = None,
    require_integration: bool = False,
    space: str = "default",
    internal: bool = False,
):
    cat = MagicMock()
    cat.tools = tools or [_mock_tool()]
    cat.integration_name = integration_name
    cat.require_integration = require_integration
    cat.space = space
    cat.internal = internal
    return cat


# ---------------------------------------------------------------------------
# get_integration_name
# ---------------------------------------------------------------------------


def _rollup(raw: dict) -> dict[str, McpToolsRollupEntry]:
    return {key: McpToolsRollupEntry.model_validate(value) for key, value in raw.items()}


class TestGetIntegrationName:
    def test_returns_name_for_known_integration(self):
        with patch(
            "app.config.oauth_config.OAUTH_INTEGRATIONS",
            [SimpleNamespace(id="gmail", name="Gmail")],
        ):
            assert get_integration_name("gmail") == "Gmail"
            assert get_integration_name("Gmail") == "Gmail"

    def test_resolves_a_user_added_toolkit(self):
        set_user_toolkit_integrations(
            [
                make_oauth_integration(
                    integration_id="splitwise",
                    name="Splitwise",
                    managed_by="composio",
                    origin="user",
                    composio_config=ComposioConfig(auth_config_id="ac_user", toolkit="SPLITWISE"),
                )
            ]
        )
        try:
            assert get_integration_name("Splitwise") == "Splitwise"
        finally:
            set_user_toolkit_integrations([])

    def test_returns_none_for_unknown(self):
        with patch("app.config.oauth_config.OAUTH_INTEGRATIONS", []):
            assert get_integration_name("unknown") is None


# ---------------------------------------------------------------------------
# get_available_tools
# ---------------------------------------------------------------------------


class TestGetAvailableTools:
    async def test_coalesces_when_no_user(self):
        fake_response = ToolsListResponse(tools=[], total_count=0, categories=[])
        with patch(
            "app.services.tools.tools_service.coalesce_request",
            new_callable=AsyncMock,
            return_value=fake_response,
        ) as mock_coalesce:
            result = await get_available_tools(user_id=None)
            mock_coalesce.assert_called_once_with("global_tools", _build_tools_response)
            assert result == fake_response

    async def test_calls_user_catalog_with_user(self):
        """With a user_id, get_available_tools delegates to the caching layer."""
        fake_response = ToolsListResponse(tools=[], total_count=0, categories=[])
        with patch(
            "app.services.tools.tools_service._get_user_tools_catalog",
            new_callable=AsyncMock,
            return_value=fake_response,
        ) as mock_catalog:
            result = await get_available_tools(user_id="user_123")
            mock_catalog.assert_called_once_with("user_123")
            assert result == fake_response


class TestWorkspaceScoping:
    """_build_tools_response scopes all MCP tool visibility via get_user_integration_records (replaces _fetch_user_mcp_integrations)."""

    async def test_no_user_means_no_mcp_tools(self):
        """Anonymous call: get_user_integration_records is never called; all MCP tools are filtered out."""
        global_mcp = {"my_mcp": {"name": "X", "icon_url": None, "tools": [{"name": "t"}]}}
        mock_registry = AsyncMock()
        mock_registry.get_all_category_objects = MagicMock(return_value={})
        mock_mcp_store = MagicMock()
        mock_mcp_store.get_all_mcp_tools = AsyncMock(return_value=_rollup(global_mcp))

        with (
            patch(
                "app.services.tools.tools_service.get_tool_registry",
                new_callable=AsyncMock,
                return_value=mock_registry,
            ),
            patch(
                "app.services.tools.tools_service.get_all_mcp_tools",
                new=mock_mcp_store.get_all_mcp_tools,
            ),
        ):
            result = await _build_tools_response(None)

        assert result.total_count == 0

    async def test_user_with_added_integration_sees_tools(self):
        global_mcp = {
            "custom_1": {
                "name": "My MCP",
                "icon_url": None,
                "tools": [{"name": "tool_a"}, {"name": "tool_b"}],
            }
        }
        mock_registry = AsyncMock()
        mock_registry.get_all_category_objects = MagicMock(return_value={})
        mock_mcp_store = MagicMock()
        mock_mcp_store.get_all_mcp_tools = AsyncMock(return_value=_rollup(global_mcp))

        with (
            patch(
                "app.services.tools.tools_service.get_tool_registry",
                new_callable=AsyncMock,
                return_value=mock_registry,
            ),
            patch(
                "app.services.tools.tools_service.get_all_mcp_tools",
                new=mock_mcp_store.get_all_mcp_tools,
            ),
            patch(
                "app.services.tools.tools_service.get_user_integration_records",
                new_callable=AsyncMock,
                return_value=[
                    make_integration_record(
                        user_id="user_123",
                        integration_id="custom_1",
                        status=IntegrationStatus.CONNECTED,
                    )
                ],
            ),
        ):
            result = await _build_tools_response("user_123")

        assert result.total_count == 2
        names = {t.name for t in result.tools}
        assert names == {"tool_a", "tool_b"}

    async def test_user_without_integration_sees_nothing(self):
        global_mcp = {
            "custom_1": {"name": "My MCP", "icon_url": None, "tools": [{"name": "tool_a"}]}
        }
        mock_registry = AsyncMock()
        mock_registry.get_all_category_objects = MagicMock(return_value={})
        mock_mcp_store = MagicMock()
        mock_mcp_store.get_all_mcp_tools = AsyncMock(return_value=_rollup(global_mcp))

        with (
            patch(
                "app.services.tools.tools_service.get_tool_registry",
                new_callable=AsyncMock,
                return_value=mock_registry,
            ),
            patch(
                "app.services.tools.tools_service.get_all_mcp_tools",
                new=mock_mcp_store.get_all_mcp_tools,
            ),
            patch(
                "app.services.tools.tools_service.get_user_integration_records",
                new_callable=AsyncMock,
                return_value=[],  # user has no integrations
            ),
        ):
            result = await _build_tools_response("user_123")

        assert result.total_count == 0


# ---------------------------------------------------------------------------
# _build_tools_response
# ---------------------------------------------------------------------------


class TestBuildToolsResponse:
    """Tests the unified _build_tools_response, which handles both registry and MCP tools scoped to the user's workspace."""

    def _patch_deps(
        self,
        registry_cats: dict,
        global_mcp: dict,
        user_records: list | None = None,
        mcp_raises: bool = False,
    ):
        """Context manager factory that patches the three external dependencies."""
        mock_registry = AsyncMock()
        mock_registry.get_all_category_objects = MagicMock(return_value=registry_cats)
        mock_mcp_store = MagicMock()
        if mcp_raises:
            mock_mcp_store.get_all_mcp_tools = AsyncMock(side_effect=Exception("mcp fail"))
        else:
            mock_mcp_store.get_all_mcp_tools = AsyncMock(return_value=_rollup(global_mcp))

        from contextlib import ExitStack

        stack = ExitStack()
        stack.enter_context(
            patch(
                "app.services.tools.tools_service.get_tool_registry",
                new_callable=AsyncMock,
                return_value=mock_registry,
            )
        )
        stack.enter_context(
            patch(
                "app.services.tools.tools_service.get_all_mcp_tools",
                new=mock_mcp_store.get_all_mcp_tools,
            )
        )
        if user_records is not None:
            stack.enter_context(
                patch(
                    "app.services.tools.tools_service.get_user_integration_records",
                    new_callable=AsyncMock,
                    return_value=user_records,
                )
            )
        return stack

    async def test_builds_from_registry_tools(self):
        tool = _mock_tool("my_tool")
        cat = _mock_category(tools=[tool], integration_name=None)

        with self._patch_deps({"general": cat}, {}, user_records=[]):
            with patch("app.services.tools.tools_service.get_integration_name", return_value=None):
                result = await _build_tools_response("user_a")

        assert isinstance(result, ToolsListResponse)
        assert result.total_count == 1
        assert result.tools[0].name == "my_tool"
        assert "general" in result.categories

    async def test_skips_duplicate_tools_from_registry(self):
        tool = _mock_tool("dup_tool")
        cat = _mock_category(tools=[tool, tool])

        with self._patch_deps({"cat1": cat}, {}, user_records=[]):
            with patch("app.services.tools.tools_service.get_integration_name", return_value=None):
                result = await _build_tools_response()

        assert result.total_count == 1

    async def test_includes_mcp_tools_for_workspace_user(self):
        """Tools from MCP integrations appear when the user has that integration added."""
        mock_registry = AsyncMock()
        mock_registry.get_all_category_objects = MagicMock(return_value={})

        global_mcp = {
            "custom_abc": {
                "name": "My Custom MCP",
                "icon_url": "https://example.com/icon.png",
                "tools": [{"name": "custom_tool_1"}],
            }
        }
        # User has custom_abc added and connected
        user_records = [
            make_integration_record(
                user_id="user_123", integration_id="custom_abc", status=IntegrationStatus.CONNECTED
            )
        ]

        with self._patch_deps({}, global_mcp, user_records=user_records):
            result = await _build_tools_response("user_123")

        assert result.total_count == 1
        assert result.tools[0].name == "custom_tool_1"
        assert result.tools[0].icon_url == "https://example.com/icon.png"

    async def test_excludes_mcp_tools_not_in_workspace(self):
        """MCP tools are not shown when the user hasn't added that integration."""
        global_mcp = {
            "deepwiki": {
                "name": "DeepWiki",
                "icon_url": None,
                "tools": [{"name": "search_wiki"}],
            }
        }
        # User has no integrations added
        with self._patch_deps({}, global_mcp, user_records=[]):
            result = await _build_tools_response("user_123")

        assert result.total_count == 0

    async def test_includes_global_mcp_tools_when_in_workspace(self):
        """Platform MCP tools appear when the user has that integration added."""
        global_mcp = {
            "deepwiki": {
                "name": "DeepWiki",
                "icon_url": None,
                "tools": [{"name": "search_wiki"}],
            }
        }
        user_records = [
            make_integration_record(
                user_id="user_123", integration_id="deepwiki", status=IntegrationStatus.CONNECTED
            )
        ]

        with self._patch_deps({}, global_mcp, user_records=user_records):
            result = await _build_tools_response("user_123")

        assert result.total_count == 1
        assert result.tools[0].name == "search_wiki"
        assert result.tools[0].display_name == "DeepWiki"

    async def test_anonymous_user_gets_no_mcp_tools(self):
        """Anonymous callers (user_id=None) get no MCP tools — workspace is empty."""
        global_mcp = {
            "deepwiki": {
                "name": "DeepWiki",
                "icon_url": None,
                "tools": [{"name": "search_wiki"}],
            }
        }
        with self._patch_deps({}, global_mcp):
            result = await _build_tools_response()

        assert result.total_count == 0

    async def test_mcp_fetch_failure_graceful(self):
        with self._patch_deps({}, {}, mcp_raises=True, user_records=[]):
            result = await _build_tools_response("user_a")

        assert result.total_count == 0

    async def test_mcp_skips_empty_tools_list(self):
        global_mcp = {"my_int": {"name": "My Int", "icon_url": None, "tools": []}}
        user_records = [
            make_integration_record(
                user_id="user_123", integration_id="my_int", status=IntegrationStatus.CONNECTED
            )
        ]

        with self._patch_deps({}, global_mcp, user_records=user_records):
            result = await _build_tools_response("user_123")

        assert result.total_count == 0

    async def test_mcp_skips_duplicate_tool_names(self):
        tool = _mock_tool("shared_tool")
        cat = _mock_category(tools=[tool])
        global_mcp = {
            "other_int": {
                "tools": [{"name": "shared_tool"}, {"name": "unique_tool"}],
            }
        }
        user_records = [
            make_integration_record(
                user_id="user_123", integration_id="other_int", status=IntegrationStatus.CONNECTED
            )
        ]

        with self._patch_deps({"cat1": cat}, global_mcp, user_records=user_records):
            with patch("app.services.tools.tools_service.get_integration_name", return_value=None):
                result = await _build_tools_response("user_123")

        names = [t.name for t in result.tools]
        assert names.count("shared_tool") == 1
        assert "unique_tool" in names

    async def test_added_but_not_connected_is_locked(self):
        """Tools for integrations in added but not connected are marked locked=True."""
        global_mcp = {
            "my_mcp": {
                "name": "My MCP",
                "icon_url": None,
                "tools": [{"name": "a_tool"}],
            }
        }
        # added but not connected
        user_records = [
            make_integration_record(
                user_id="user_123", integration_id="my_mcp", status=IntegrationStatus.CREATED
            )
        ]

        with self._patch_deps({}, global_mcp, user_records=user_records):
            result = await _build_tools_response("user_123")

        assert result.total_count == 1
        assert result.tools[0].locked is True

    async def test_a_registry_integration_is_scoped_and_locked_by_the_workspace(self):
        registry = {
            "GMAIL": _mock_category(tools=[_mock_tool("GMAIL_SEND")], require_integration=True),
            "SLACK": _mock_category(tools=[_mock_tool("SLACK_POST")], require_integration=True),
            "NOTION": _mock_category(tools=[_mock_tool("NOTION_ADD")], require_integration=True),
        }
        user_records = [
            make_integration_record(
                user_id="user_123", integration_id="gmail", status=IntegrationStatus.CONNECTED
            ),
            make_integration_record(
                user_id="user_123", integration_id="slack", status=IntegrationStatus.CREATED
            ),
        ]

        with self._patch_deps(registry, {}, user_records=user_records):
            result = await _build_tools_response("user_123")

        assert {t.name: t.locked for t in result.tools} == {
            "GMAIL_SEND": False,
            "SLACK_POST": True,
        }

    async def test_the_wide_event_counts_tools_locked_tools_and_categories(self):
        global_mcp = {
            "one": {"name": "One", "tools": [{"name": "t1"}, {"name": "t2"}]},
            "two": {"name": "Two", "tools": [{"name": "t3"}]},
        }
        user_records = [
            make_integration_record(
                user_id="user_123", integration_id="one", status=IntegrationStatus.CONNECTED
            ),
            make_integration_record(
                user_id="user_123", integration_id="two", status=IntegrationStatus.CREATED
            ),
        ]

        with (
            self._patch_deps({}, global_mcp, user_records=user_records),
            patch("app.services.tools.tools_service.log") as mock_log,
        ):
            await _build_tools_response("user_123")

        mock_log.set.assert_called_once_with(
            tools={"total_count": 3, "locked_count": 1, "category_count": 2}
        )


# ---------------------------------------------------------------------------
# get_tools_by_category
# ---------------------------------------------------------------------------


class TestGetToolsByCategory:
    async def test_returns_tools_for_category(self):
        tool = _mock_tool("my_tool")
        cat = _mock_category(tools=[tool])
        mock_registry = AsyncMock()
        mock_registry.get_category = MagicMock(return_value=cat)

        with (
            patch(
                "app.services.tools.tools_service.get_tool_registry",
                new_callable=AsyncMock,
                return_value=mock_registry,
            ),
            patch(
                "app.services.tools.tools_service.get_integration_name",
                return_value="My Cat",
            ),
        ):
            result = await get_tools_by_category("my_cat")

        assert isinstance(result, ToolsCategoryResponse)
        assert result.count == 1
        assert result.tools[0].name == "my_tool"
        assert result.tools[0].display_name == "My Cat"

    async def test_returns_empty_for_unknown_category(self):
        mock_registry = AsyncMock()
        mock_registry.get_category = MagicMock(return_value=None)

        with patch(
            "app.services.tools.tools_service.get_tool_registry",
            new_callable=AsyncMock,
            return_value=mock_registry,
        ):
            result = await get_tools_by_category("unknown")

        assert result.count == 0
        assert result.tools == []


# ---------------------------------------------------------------------------
# get_tool_categories
# ---------------------------------------------------------------------------


class TestGetToolCategories:
    async def test_returns_category_counts(self):
        cat1 = _mock_category(tools=[_mock_tool("t1"), _mock_tool("t2")])
        cat2 = _mock_category(tools=[_mock_tool("t3")])
        mock_registry = AsyncMock()
        mock_registry.get_all_category_objects = MagicMock(return_value={"c1": cat1, "c2": cat2})

        with patch(
            "app.services.tools.tools_service.get_tool_registry",
            new_callable=AsyncMock,
            return_value=mock_registry,
        ):
            result = await get_tool_categories()

        assert result == {"c1": 2, "c2": 1}


class TestLockedAndFilteredTools:
    """Verifies workspace-scoping and locked/unlocked state in _build_tools_response (replaces get_user_mcp_tools / merge_tools_responses)."""

    async def _build(self, user_records: list, global_mcp: dict) -> ToolsListResponse:
        mock_registry = AsyncMock()
        mock_registry.get_all_category_objects = MagicMock(return_value={})
        mock_mcp_store = MagicMock()
        mock_mcp_store.get_all_mcp_tools = AsyncMock(return_value=_rollup(global_mcp))

        with (
            patch(
                "app.services.tools.tools_service.get_tool_registry",
                new_callable=AsyncMock,
                return_value=mock_registry,
            ),
            patch(
                "app.services.tools.tools_service.get_all_mcp_tools",
                new=mock_mcp_store.get_all_mcp_tools,
            ),
            patch(
                "app.services.tools.tools_service.get_user_integration_records",
                new_callable=AsyncMock,
                return_value=user_records,
            ),
        ):
            return await _build_tools_response("user_123")

    async def test_the_workspace_is_read_for_the_asking_user(self):
        global_mcp = {"m1": {"name": "M1", "icon_url": None, "tools": [{"name": "t1"}]}}
        records = {
            "user_123": [
                make_integration_record(
                    user_id="user_123", integration_id="m1", status=IntegrationStatus.CONNECTED
                )
            ]
        }
        mock_registry = AsyncMock()
        mock_registry.get_all_category_objects = MagicMock(return_value={})

        async def _records_of(user_id):
            return records.get(user_id, [])

        with (
            patch(
                "app.services.tools.tools_service.get_tool_registry",
                new_callable=AsyncMock,
                return_value=mock_registry,
            ),
            patch(
                "app.services.tools.tools_service.get_all_mcp_tools",
                new=AsyncMock(return_value=_rollup(global_mcp)),
            ),
            patch(
                "app.services.tools.tools_service.get_user_integration_records",
                new=AsyncMock(side_effect=_records_of),
            ),
        ):
            result = await _build_tools_response("user_123")

        assert [tool.name for tool in result.tools] == ["t1"]

    async def test_connected_integration_tools_not_locked(self):
        global_mcp = {"m1": {"name": "M1", "icon_url": None, "tools": [{"name": "t1"}]}}
        result = await self._build(
            [
                make_integration_record(
                    user_id="user_123", integration_id="m1", status=IntegrationStatus.CONNECTED
                )
            ],
            global_mcp,
        )
        assert result.total_count == 1
        assert result.tools[0].locked is False

    async def test_added_not_connected_tools_are_locked(self):
        global_mcp = {"m1": {"name": "M1", "icon_url": None, "tools": [{"name": "t1"}]}}
        result = await self._build(
            [
                make_integration_record(
                    user_id="user_123", integration_id="m1", status=IntegrationStatus.CREATED
                )
            ],
            global_mcp,
        )
        assert result.total_count == 1
        assert result.tools[0].locked is True

    async def test_unadded_integration_filtered_out(self):
        global_mcp = {"m1": {"name": "M1", "icon_url": None, "tools": [{"name": "t1"}]}}
        result = await self._build([], global_mcp)
        assert result.total_count == 0

    async def test_the_stored_integration_name_is_the_display_name(self):
        global_mcp = {"m1": {"name": "MCP One", "icon_url": None, "tools": [{"name": "tool_a"}]}}
        result = await self._build(
            [
                make_integration_record(
                    user_id="user_123", integration_id="m1", status=IntegrationStatus.CONNECTED
                )
            ],
            global_mcp,
        )
        assert result.tools[0].display_name == "MCP One"

    async def test_icon_url_forwarded_from_mcp_store(self):
        global_mcp = {
            "m1": {
                "name": "MCP One",
                "icon_url": "https://example.com/icon.png",
                "tools": [{"name": "tool_a"}, {"name": "tool_b"}],
            }
        }
        result = await self._build(
            [
                make_integration_record(
                    user_id="user_123", integration_id="m1", status=IntegrationStatus.CONNECTED
                )
            ],
            global_mcp,
        )
        assert result.total_count == 2
        assert all(t.icon_url == "https://example.com/icon.png" for t in result.tools)

    async def test_duplicate_tool_names_deduplicated(self):
        """The same tool name from two different MCPs counts only once."""
        global_mcp = {
            "m1": {"name": "M1", "icon_url": None, "tools": [{"name": "same_tool"}]},
            "m2": {"name": "M2", "icon_url": None, "tools": [{"name": "same_tool"}]},
        }
        result = await self._build(
            [
                make_integration_record(
                    user_id="user_123", integration_id="m1", status=IntegrationStatus.CONNECTED
                ),
                make_integration_record(
                    user_id="user_123", integration_id="m2", status=IntegrationStatus.CONNECTED
                ),
            ],
            global_mcp,
        )
        assert result.total_count == 1

    async def test_empty_tools_list_skipped(self):
        global_mcp = {"m1": {"name": "M1", "icon_url": None, "tools": []}}
        result = await self._build(
            [
                make_integration_record(
                    user_id="user_123", integration_id="m1", status=IntegrationStatus.CONNECTED
                )
            ],
            global_mcp,
        )
        assert result.total_count == 0


# ---------------------------------------------------------------------------
# get_integration_tool_list — the approval key each per-tool switch writes
# ---------------------------------------------------------------------------


@pytest.fixture
def unclassified() -> Iterator[AsyncMock]:
    """Answer the gate's reading of every listed tool: nothing guards it."""
    with patch(
        "app.services.tools.tools_service.destructive_source", new=AsyncMock(return_value=None)
    ) as guard:
        yield guard


@pytest.mark.usefixtures("unclassified")
class TestIntegrationToolApprovalKey:
    """The settings switch sends this key back unchanged, so it must be the key the gate reads."""

    async def test_a_registry_tool_keys_by_its_bare_name(self):
        category = _mock_category(tools=[_mock_tool("GMAIL_SEND_EMAIL")])
        category.tools[0].destructive = True
        category.tools[0].tool.description = "Send an email"
        registry = MagicMock()
        registry.get_all_category_objects.return_value = {"gmail": category}
        with patch(
            "app.services.tools.tools_service.get_tool_registry",
            new=AsyncMock(return_value=registry),
        ):
            (tool,) = await get_integration_tool_list("gmail")

        assert tool.approval_key == "GMAIL_SEND_EMAIL"

    async def test_browser_submit_lists_one_switch_per_kind_a_user_may_allow(self):
        """S3: a bare browser_submit switch was read by nothing; pay and delete always ask, so have none."""
        category = _mock_category(tools=[_mock_tool("browser_submit")])
        category.tools[0].destructive = True
        category.tools[0].tool.description = "Click a final step"
        registry = MagicMock()
        registry.get_all_category_objects.return_value = {"browser": category}
        with patch(
            "app.services.tools.tools_service.get_tool_registry",
            new=AsyncMock(return_value=registry),
        ):
            rows = await get_integration_tool_list("browser")

        assert [(row.approval_key, row.rule_value) for row in rows] == [
            ("browser_submit:agree", "agree"),
            ("browser_submit:send", "send"),
            ("browser_submit:submit", "submit"),
        ]
        assert {row.name for row in rows} == {"browser_submit"}

    async def test_a_registry_tool_from_a_no_auth_mcp_keys_by_its_server(self):
        """Seen on this branch: deepwiki's toggle wrote ask_question while the gate read mcp:deepwiki:ask_question."""
        category = _mock_category(tools=[_mock_tool("ask_question")])
        category.tools[0].destructive = False
        category.tools[0].tool.description = "Ask about a repo"
        category.tools[0].tool.name = "ask_question"
        category.tools[0].tool.metadata = {}
        stamp_tool_metadata(
            [category.tools[0].tool], "deepwiki", "https://mcp.deepwiki.com", "DeepWiki"
        )
        registry = MagicMock()
        registry.get_all_category_objects.return_value = {"deepwiki": category}
        with patch(
            "app.services.tools.tools_service.get_tool_registry",
            new=AsyncMock(return_value=registry),
        ):
            (tool,) = await get_integration_tool_list("deepwiki")

        assert tool.approval_key == "mcp:deepwiki:ask_question"

    async def test_an_mcp_tool_keys_by_its_server_and_its_name_there(self):
        registry = MagicMock()
        registry.get_all_category_objects.return_value = {}
        stored = [StoredIntegrationTool(name="delete_item", description="Delete one item")]
        with (
            patch(
                "app.services.tools.tools_service.get_tool_registry",
                new=AsyncMock(return_value=registry),
            ),
            patch(
                "app.services.tools.tools_service.get_integration_tools",
                new=AsyncMock(return_value=stored),
            ),
        ):
            (tool,) = await get_integration_tool_list("posthog")

        assert tool.approval_key == hil_tool_key(
            "delete_item", MCPToolIdentity(integration_id="posthog", server_name="delete_item")
        )
        assert tool.approval_key == "mcp:posthog:delete_item"


def _gate_guarding(
    name: str, description: str, hint: bool | None, server: MCPToolIdentity | None
) -> AsyncMock:
    """Stand in for the gate: guard only a call read with exactly these inputs."""

    async def read(
        tool_name: str,
        tool_description: str = "",
        *,
        destructive_hint: bool | None = None,
        mcp_tool: MCPToolIdentity | None = None,
    ) -> HilGuardSource | None:
        seen = (tool_name, tool_description, destructive_hint, mcp_tool)
        return HilGuardSource.CLASSIFIED if seen == (name, description, hint, server) else None

    return AsyncMock(side_effect=read)


class TestTheDefaultIsWhatTheGateReads:
    """A row asks by default exactly when the gate, given the same tool, would guard it."""

    async def test_a_registry_tool_is_read_with_its_description_hint_and_server(self):
        tool = StructuredTool.from_function(
            func=lambda question: None, name="ask_question", description="Ask about a repo"
        )
        tool.metadata = {MCP_ANNOTATIONS_METADATA_KEY: {"destructiveHint": True}}
        stamp_tool_metadata([tool], "deepwiki", "https://mcp.deepwiki.com", "DeepWiki")
        category = _mock_category(tools=[SimpleNamespace(name="ask_question", tool=tool)])
        registry = MagicMock()
        registry.get_all_category_objects.return_value = {"deepwiki": category}
        identity = MCPToolIdentity(integration_id="deepwiki", server_name="ask_question")
        with (
            patch(
                "app.services.tools.tools_service.get_tool_registry",
                new=AsyncMock(return_value=registry),
            ),
            patch(
                "app.services.tools.tools_service.destructive_source",
                new=_gate_guarding("ask_question", "Ask about a repo", True, identity),
            ),
        ):
            (row,) = await get_integration_tool_list("deepwiki")

        assert row.destructive is True

    async def test_a_stored_mcp_tool_is_read_with_its_description_and_server(self):
        registry = MagicMock()
        registry.get_all_category_objects.return_value = {}
        stored = [StoredIntegrationTool(name="delete_item", description="Delete one item")]
        identity = MCPToolIdentity(integration_id="posthog", server_name="delete_item")
        with (
            patch(
                "app.services.tools.tools_service.get_tool_registry",
                new=AsyncMock(return_value=registry),
            ),
            patch(
                "app.services.tools.tools_service.get_integration_tools",
                new=AsyncMock(return_value=stored),
            ),
            patch(
                "app.services.tools.tools_service.destructive_source",
                new=_gate_guarding("delete_item", "Delete one item", None, identity),
            ),
        ):
            (row,) = await get_integration_tool_list("posthog")

        assert (row.destructive, row.description) == (True, "Delete one item")

    async def test_a_stored_tool_with_no_description_is_read_with_none(self):
        registry = MagicMock()
        registry.get_all_category_objects.return_value = {}
        stored = [StoredIntegrationTool(name="delete_item", description=None)]
        identity = MCPToolIdentity(integration_id="posthog", server_name="delete_item")
        with (
            patch(
                "app.services.tools.tools_service.get_tool_registry",
                new=AsyncMock(return_value=registry),
            ),
            patch(
                "app.services.tools.tools_service.get_integration_tools",
                new=AsyncMock(return_value=stored),
            ),
            patch(
                "app.services.tools.tools_service.destructive_source",
                new=_gate_guarding("delete_item", "", None, identity),
            ),
        ):
            (row,) = await get_integration_tool_list("posthog")

        assert row.destructive is True


class TestAStoredComposioToolkit:
    """A toolkit no call registered yet lists from the store, so its rows key and default as the gate reads it."""

    async def _stored_gmail(self) -> list[IntegrationToolApproval]:
        registry = MagicMock()
        registry.get_all_category_objects.return_value = {}
        stored = [
            StoredIntegrationTool(name="GMAIL_SEND_EMAIL", description="Send an email"),
            StoredIntegrationTool(name="GMAIL_FETCH_EMAILS", description="Fetch emails"),
        ]
        with (
            patch(
                "app.services.tools.tools_service.get_tool_registry",
                new=AsyncMock(return_value=registry),
            ),
            patch(
                "app.services.tools.tools_service.get_integration_tools",
                new=AsyncMock(return_value=stored),
            ),
        ):
            return await get_integration_tool_list("gmail")

    async def test_its_rows_key_by_the_bare_slug(self):
        rows = await self._stored_gmail()

        assert [row.approval_key for row in rows] == ["GMAIL_SEND_EMAIL", "GMAIL_FETCH_EMAILS"]

    async def test_its_rows_default_to_the_reviewed_list(self):
        rows = await self._stored_gmail()

        assert [row.destructive for row in rows] == [True, False]


@pytest.mark.usefixtures("unclassified")
class TestStoredListHoldingMastersRenames:
    """Seen on this branch: a list master stored held posthog_execute, so its toggle wrote a key the gate never reads."""

    async def test_an_entry_master_renamed_is_not_offered_a_key(self):
        registry = MagicMock()
        registry.get_all_category_objects.return_value = {}
        stored = [
            StoredIntegrationTool(
                name="posthog_execute",
                description=MCP_RENAMED_TOOL_NOTE.format(
                    original="execute", renamed="posthog_execute"
                )
                + "Run a query.",
            ),
            StoredIntegrationTool(name="query", description="Query events."),
        ]
        with (
            patch(
                "app.services.tools.tools_service.get_tool_registry",
                new=AsyncMock(return_value=registry),
            ),
            patch(
                "app.services.tools.tools_service.get_integration_tools",
                new=AsyncMock(return_value=stored),
            ),
        ):
            async with captured_wide_event() as event:
                listed = await get_integration_tool_list("posthog")

        assert [tool.approval_key for tool in listed] == ["mcp:posthog:query"]
        (warning,) = event["warnings"]
        assert warning["integration_id"] == "posthog"
        assert warning["tools"] == ["posthog_execute"]


@pytest.mark.usefixtures("unclassified")
class TestSettingsKeyIsTheKeyTheGateReads:
    """Both sides build the key with hil_tool_key, so a switch the user flips must change the gate's answer."""

    async def test_a_no_auth_mcp_tool_switched_off_in_settings_is_not_gated(self):
        tool = MagicMock()
        tool.name = "ask_question"
        tool.description = "Ask about a repo"
        tool.metadata = {}
        stamp_tool_metadata([tool], "deepwiki", "https://mcp.deepwiki.com", "DeepWiki")
        category = _mock_category(
            tools=[SimpleNamespace(name="ask_question", tool=tool, destructive=True)]
        )
        registry = MagicMock()
        registry.get_all_category_objects.return_value = {"deepwiki": category}
        with patch(
            "app.services.tools.tools_service.get_tool_registry",
            new=AsyncMock(return_value=registry),
        ):
            (listed,) = await get_integration_tool_list("deepwiki")

        prefs = HILPreferences(mode="always_ask", tool_overrides={listed.approval_key: False})
        with patch(
            "app.services.hil.classification.destructive_source",
            new=AsyncMock(return_value=HilGuardSource.CLASSIFIED),
        ):
            assert await is_gated(prefs, "ask_question", tool, {}) is None

    async def test_a_user_mcp_tool_switched_off_in_settings_is_not_gated_under_a_collision_name(
        self,
    ):
        live = MagicMock()
        live.name = "delete_item"
        live.description = "Delete one item"
        live.metadata = {}
        stamp_tool_metadata([live], "posthog", "https://mcp.posthog.com", "PostHog")
        live.name = "posthog_delete_item"
        registry = MagicMock()
        registry.get_all_category_objects.return_value = {}
        stored = [StoredIntegrationTool(name="delete_item", description="Delete one item")]
        with (
            patch(
                "app.services.tools.tools_service.get_tool_registry",
                new=AsyncMock(return_value=registry),
            ),
            patch(
                "app.services.tools.tools_service.get_integration_tools",
                new=AsyncMock(return_value=stored),
            ),
        ):
            (listed,) = await get_integration_tool_list("posthog")

        prefs = HILPreferences(mode="always_ask", tool_overrides={listed.approval_key: False})
        with patch(
            "app.services.hil.classification.destructive_source",
            new=AsyncMock(return_value=HilGuardSource.CLASSIFIED),
        ):
            assert await is_gated(prefs, live.name, live, {}) is None
