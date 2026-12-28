"""Exact-output and exact-argument behaviour of integration_activation helpers."""

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.tools import BaseTool
import pytest

from app.agents.core.subagents.integration_activation import (
    ActivatedTools,
    _activate_mcp_tools,
    _activation_header,
    _connect_and_activate,
    _overview_section,
)
from app.agents.core.subagents.integration_target import ConnectorTarget, CustomMcpSubagent
from app.agents.core.subagents.registry import all_subagents
from app.config.oauth_config import set_user_toolkit_integrations
from app.constants.connectors import RUN_CONNECTOR_TOOL
from app.constants.log_tags import LogTag
from app.constants.mcp import MCP_PRELOAD_ALL_MAX
from app.models.composio_toolkit_models import ToolkitRecord
from app.models.subagent_models import Subagent
from app.services.composio.instance_toolkits import build_toolkit_integration
from app.services.connectors.service import ConnectorNotFoundError
from tests.connector_factories import make_connector_spec
from tests.helpers import captured_wide_event, named_tools

_MOD = "app.agents.core.subagents.integration_activation"
_WEATHER = ConnectorTarget(id="weather-abc", name="Weather", source="custom")


def _tools(count: int) -> list[BaseTool]:
    return named_tools(*(f"tool_{i}" for i in range(count)))


def _client(tools: list[BaseTool]) -> MagicMock:
    client = MagicMock()
    client.ensure_connected = AsyncMock(return_value=tools)
    return client


@pytest.mark.unit
@pytest.mark.asyncio
class TestActivateMcpTools:
    async def test_connects_the_callers_client_and_renders_docs_for_this_server(self) -> None:
        target = CustomMcpSubagent(id="abc123", name="My MCP")
        tools = _tools(2)
        client = _client(tools)
        get_client = AsyncMock(return_value=client)
        render = AsyncMock(return_value="DOCS")
        with (
            patch(f"{_MOD}.get_mcp_client", new=get_client),
            patch(f"{_MOD}._render_preload", new=render),
        ):
            activated = await _activate_mcp_tools("user1", target)

        get_client.assert_awaited_once_with("user1")
        client.ensure_connected.assert_awaited_once_with("abc123")
        render.assert_awaited_once_with("abc123", "user1", ["tool_0", "tool_1"])
        assert activated == ActivatedTools(
            total=2,
            bind=[],
            preload=["tool_0", "tool_1"],
            docs="DOCS",
            preload_capped=False,
            tools=tools,
        )

    async def test_a_server_with_no_tools_is_not_reported_as_capped(self) -> None:
        target = CustomMcpSubagent(id="abc123", name="My MCP")
        with (
            patch(f"{_MOD}.get_mcp_client", new=AsyncMock(return_value=_client([]))),
            patch(f"{_MOD}._render_preload", new=AsyncMock(return_value="")),
        ):
            activated = await _activate_mcp_tools("user1", target)

        assert activated.preload_capped is False

    async def test_a_custom_server_above_the_cap_preloads_nothing_and_is_capped(self) -> None:
        target = CustomMcpSubagent(id="abc123", name="My MCP")
        with (
            patch(
                f"{_MOD}.get_mcp_client",
                new=AsyncMock(return_value=_client(_tools(MCP_PRELOAD_ALL_MAX + 1))),
            ),
            patch(f"{_MOD}._render_preload", new=AsyncMock(return_value="")),
        ):
            activated = await _activate_mcp_tools("user1", target)

        assert activated.preload == []
        assert activated.preload_capped is True


@pytest.mark.unit
@pytest.mark.asyncio
class TestOverviewSection:
    @pytest.mark.parametrize("doc", [None, SimpleNamespace(description="", connector_config=None)])
    async def test_a_custom_mcp_without_a_description_has_no_overview(
        self, doc: SimpleNamespace | None
    ) -> None:
        repo = MagicMock()
        repo.get = AsyncMock(return_value=doc)
        with patch(f"{_MOD}.integration_repository", repo):
            result = await _overview_section(CustomMcpSubagent(id="abc123", name="My MCP"), None)

        assert result == ""
        repo.get.assert_awaited_once_with("abc123")

    async def test_a_connector_overview_is_its_usage_notes_for_this_user(self) -> None:
        doc, spec = MagicMock(), make_connector_spec("rest")
        load = AsyncMock(return_value=(doc, spec))
        render = MagicMock(return_value="## Weather: how to use it")
        with (
            patch(f"{_MOD}.load_connector", new=load),
            patch(f"{_MOD}.render_connector_usage", new=render),
        ):
            result = await _overview_section(_WEATHER, "u1")

        assert result == "## Weather: how to use it"
        load.assert_awaited_once_with("u1", "weather-abc")
        render.assert_called_once_with(doc, spec, "u1")

    @pytest.mark.parametrize(
        ("user_id", "load"),
        [
            pytest.param(None, AsyncMock(), id="no signed-in user"),
            pytest.param(
                "u1", AsyncMock(side_effect=ConnectorNotFoundError("gone")), id="connector gone"
            ),
        ],
    )
    async def test_a_connector_it_cannot_load_has_no_overview(
        self, user_id: str | None, load: AsyncMock
    ) -> None:
        with patch(f"{_MOD}.load_connector", new=load):
            assert await _overview_section(_WEATHER, user_id) == ""


#: Phrases that only make sense to a delegated worker reporting to a parent. The
#: executor reads these notes about itself, acting in its own turn, so any of them
#: tells it to stop after one call, hand back a report, or call a tool it must not.
_WORKER_ONLY_PHRASES = (
    "delegated task",
    "PRIMARY DIRECTIVE",
    "finish_task",
    "main agent",
    "the parent",
    "activity report",
    "one successful tool call",
)

_PLATFORM_INTEGRATIONS = [sa for sa in all_subagents() if sa.config.system_prompt]


@pytest.mark.unit
@pytest.mark.asyncio
class TestOperatingNotesAddressTheExecutor:
    """The notes activation injects are read by the executor about its own work.

    They were written for per-integration worker graphs that no longer exist, so
    they told the executor it was a delegated worker that stops after one read and
    reports to a parent, which pulls against sweeps that should be split up.
    """

    @pytest.mark.parametrize("subagent", _PLATFORM_INTEGRATIONS, ids=lambda sa: sa.id)
    async def test_notes_carry_no_worker_scaffolding(self, subagent: Subagent) -> None:
        notes = await _overview_section(subagent, None)

        found = [phrase for phrase in _WORKER_ONLY_PHRASES if phrase.lower() in notes.lower()]
        assert not found, f"{subagent.id} notes still address a delegated worker: {found}"


@pytest.mark.unit
class TestActivationHeader:
    def test_stamped_capped_mcp_server_points_at_retrieve_tools(self) -> None:
        activated = ActivatedTools(total=11, bind=[], preload=[], docs="", preload_capped=True)

        header = _activation_header("posthog", activated, stamped=True, guided=False)

        assert header == (
            "Integration 'posthog' is now active with 11 tools. "
            f"It exposes more than {MCP_PRELOAD_ALL_MAX} tools, so none are preloaded — "
            "find the ones this task needs with retrieve_tools. "
            "Anything you spawn inherits the bound tools.\n\n"
        )

    def test_remaining_tool_names_under_the_cap_have_no_overflow_suffix(self) -> None:
        header = _activation_header(
            "gmail",
            ActivatedTools(5, [], [], "", tools=named_tools("LIST", "STOP")),
            True,
            guided=False,
        )

        assert header == (
            "Integration 'gmail' is now active with 5 tools. "
            "Other gmail tools, each with the data it takes (? = optional): LIST{x:int}, STOP{x:int}. "
            "Run one of these with execute right away, without loading it first; only one shown "
            "with no data at all is loaded by name before it runs. "
            "Anything you spawn inherits the bound tools.\n\n"
        )


@pytest.mark.unit
@pytest.mark.asyncio
class TestConnectAndActivateOwnership:
    async def test_custom_mcp_ownership_is_checked_for_this_user_and_integration(self) -> None:
        target = CustomMcpSubagent(id="abc123", name="My MCP")
        owns = AsyncMock(return_value=False)
        with patch(f"{_MOD}.check_user_has_integration", new=owns):
            result = await _connect_and_activate(target, "user1")

        assert result == "Unknown integration 'abc123'."
        owns.assert_awaited_once_with("user1", "abc123")

    async def test_an_approved_connector_preloads_run_connector_for_this_user(self) -> None:
        spec = make_connector_spec("rest")
        owns = AsyncMock(return_value=True)
        load = AsyncMock(return_value=(MagicMock(), spec))
        approves = AsyncMock(return_value=True)
        render = AsyncMock(return_value="RUN_CONNECTOR DOCS")
        with (
            patch(f"{_MOD}.check_user_has_integration", new=owns),
            patch(f"{_MOD}.load_connector", new=load),
            patch(f"{_MOD}.connection_approves", new=approves),
            patch(f"{_MOD}.render_preload_block", new=render),
        ):
            result = await _connect_and_activate(_WEATHER, "user1")

        assert result == ActivatedTools(
            total=1, bind=[], preload=[RUN_CONNECTOR_TOOL], docs="RUN_CONNECTOR DOCS"
        )
        owns.assert_awaited_once_with("user1", "weather-abc")
        load.assert_awaited_once_with("user1", "weather-abc")
        approves.assert_awaited_once_with("user1", "weather-abc", spec)
        render.assert_awaited_once_with("user1", [RUN_CONNECTOR_TOOL])

    async def test_a_connector_whose_docs_render_empty_is_warned_under_its_id(self) -> None:
        with (
            patch(f"{_MOD}.check_user_has_integration", new=AsyncMock(return_value=True)),
            patch(
                f"{_MOD}.load_connector",
                new=AsyncMock(return_value=(MagicMock(), make_connector_spec("rest"))),
            ),
            patch(f"{_MOD}.connection_approves", new=AsyncMock(return_value=True)),
            patch(f"{_MOD}.render_preload_block", new=AsyncMock(return_value="")),
        ):
            async with captured_wide_event() as event:
                await _connect_and_activate(_WEATHER, "user1")

        assert event["warnings"] == [
            {
                "msg": f"{LogTag.AGENT} Activation preloaded tools but rendered no docs",
                "integration": "weather-abc",
                "preloaded": [RUN_CONNECTOR_TOOL],
            }
        ]

    async def test_a_connector_spec_the_user_has_not_approved_asks_them_to_connect(self) -> None:
        prompt = AsyncMock(return_value="connect weather")
        with (
            patch(f"{_MOD}.check_user_has_integration", new=AsyncMock(return_value=True)),
            patch(
                f"{_MOD}.load_connector",
                new=AsyncMock(return_value=(MagicMock(), make_connector_spec("rest"))),
            ),
            patch(f"{_MOD}.connection_approves", new=AsyncMock(return_value=False)),
            patch(f"{_MOD}.ask_to_connect", new=prompt),
        ):
            result = await _connect_and_activate(_WEATHER, "user1")

        assert result == "connect weather"
        prompt.assert_awaited_once_with("user1", "weather-abc", "Weather")

    async def test_a_connector_that_is_gone_is_unknown(self) -> None:
        with (
            patch(f"{_MOD}.check_user_has_integration", new=AsyncMock(return_value=True)),
            patch(
                f"{_MOD}.load_connector",
                new=AsyncMock(side_effect=ConnectorNotFoundError("gone")),
            ),
        ):
            result = await _connect_and_activate(_WEATHER, "user1")

        assert result == "Unknown integration 'weather-abc'."


@pytest.fixture
def user_added_attio() -> Iterator[Subagent]:
    record = ToolkitRecord(
        slug="attio", name="Attio", description="CRM", category="crm", auth_scheme="OAUTH2"
    )
    set_user_toolkit_integrations(
        [build_toolkit_integration(record, origin="user", auth_config_id="ac_1")]
    )
    yield next(s for s in all_subagents() if s.id == "attio")
    set_user_toolkit_integrations([])


@pytest.mark.unit
@pytest.mark.asyncio
class TestUserAddedToolkitOwnership:
    async def test_a_toolkit_this_user_never_added_points_to_connect_integration(
        self, user_added_attio: Subagent
    ) -> None:
        owns = AsyncMock(return_value=False)
        connection = AsyncMock()
        with (
            patch(f"{_MOD}.check_user_has_integration", new=owns),
            patch(f"{_MOD}.check_integration_connection", new=connection),
        ):
            result = await _connect_and_activate(user_added_attio, "user1")

        assert result == (
            "Attio is not in this user's integrations yet. Add it with "
            "connect_integration(integration_ids=['attio']), which also shows its connect card."
        )
        owns.assert_awaited_once_with("user1", "attio")
        connection.assert_not_awaited()

    async def test_a_toolkit_this_user_added_goes_on_to_the_connection_check(
        self, user_added_attio: Subagent
    ) -> None:
        connection = AsyncMock(return_value="Attio needs to be connected.")
        with (
            patch(f"{_MOD}.check_user_has_integration", new=AsyncMock(return_value=True)),
            patch(f"{_MOD}.check_integration_connection", new=connection),
        ):
            result = await _connect_and_activate(user_added_attio, "user1")

        assert result == "Attio needs to be connected."
        connection.assert_awaited_once_with("attio", "user1")
