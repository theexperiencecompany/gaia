"""Unit tests for activate_integration — tool registration + context injection."""

from collections.abc import Generator, Iterator
from contextlib import contextmanager
from typing import ClassVar
from unittest.mock import AsyncMock, MagicMock, call, patch

from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, tool as langchain_tool
from langgraph.types import Command
import pytest

from app.agents.context.slots import APP_GUIDE_MARKER, PromptSlot, slot_of
from app.agents.context.text import ACTIVATION_MULTI_ACCOUNT_POINTER
from app.agents.core.subagents import integration_activation
from app.agents.core.subagents.integration_activation import (
    ActivatedTools,
    _activate_tools,
    _activation_context,
    _activation_header,
    _has_several_accounts,
    _mcp_preload_names,
    activate_integration,
)
from app.agents.core.subagents.integration_target import ConnectorTarget, CustomMcpSubagent
from app.agents.prompts.user_instructions_prompts import USER_INSTRUCTIONS_HEADER
from app.agents.tools.core.registry import Tool
from app.agents.tools.execute.resolver import ResolvedTool
from app.constants.integrations import ConnectMode
from app.constants.llm import OPENING_STEP_METADATA_KEY
from app.constants.log_tags import LogTag
from app.constants.mcp import ACTIVATION_TOOL_INDEX_MAX, MCP_PRELOAD_ALL_MAX
from app.db.repositories.integrations import integration_repository
from app.services.mcp.mcp_errors import MCPAuthorizationRequiredError
from tests.helpers import captured_wide_event, named_tools
from tests.integration_account_factories import make_integration_account, make_integration_record

_MOD = "app.agents.core.subagents.integration_activation"

#: What the reply says in place of context when enrichment gathered nothing.
NO_CONTEXT = "(no additional context available)"
SPAWN_LINE = "Anything you spawn inherits the bound tools."


def _subagent(
    agent_name: str = "gmail_agent",
    managed_by: str = "composio",
    requires_auth: bool = False,
    notes: str = "You manage gmail.",
) -> MagicMock:
    subagent = MagicMock()
    subagent.id = "gmail"
    subagent.name = "Gmail"
    subagent.config.agent_name = agent_name
    subagent.config.system_prompt = notes
    subagent.managed_by = managed_by
    subagent.mcp_config = MagicMock(requires_auth=requires_auth) if managed_by == "mcp" else None
    return subagent


@pytest.fixture(autouse=True)
def _user_owns_their_custom_mcp() -> Iterator[None]:
    """Treat every custom MCP as the caller's own; tests of someone else's override this."""
    with patch(f"{_MOD}.check_user_has_integration", new=AsyncMock(return_value=True)):
        yield


def _auth_mcp() -> MagicMock:
    subagent = _subagent(agent_name="perplexity_agent", managed_by="mcp", requires_auth=True)
    subagent.id = "perplexity"
    subagent.name = "Perplexity"
    subagent.config.auto_bind_tools = None
    subagent.config.extra_initial_tools = None
    return subagent


def _custom_mcp() -> CustomMcpSubagent:
    return CustomMcpSubagent(id="abc123", name="Scholar")


def _mcp_client(tools: list[BaseTool]) -> MagicMock:
    client = MagicMock()
    client.ensure_connected = AsyncMock(return_value=tools)
    return client


class TestMcpPreloadNames:
    def test_a_small_server_preloads_every_tool(self) -> None:
        tools = named_tools(*(f"t{i}" for i in range(MCP_PRELOAD_ALL_MAX)))

        assert _mcp_preload_names(_custom_mcp(), tools) == [t.name for t in tools]

    def test_a_large_custom_server_preloads_none(self) -> None:
        tools = named_tools(*(f"t{i}" for i in range(MCP_PRELOAD_ALL_MAX + 1)))

        assert _mcp_preload_names(_custom_mcp(), tools) == []

    async def test_a_large_platform_server_preloads_only_its_exposed_startup_tools(self) -> None:
        target = _auth_mcp()
        target.config.auto_bind_tools = ["t3", "ghost"]
        target.config.extra_initial_tools = ["t1", "t3"]
        tools = named_tools(*(f"t{i}" for i in range(MCP_PRELOAD_ALL_MAX + 1)))

        async with captured_wide_event() as event:
            assert _mcp_preload_names(target, tools) == ["t3", "t1"]
        assert event["warnings"] == [
            {
                "msg": f"{LogTag.AGENT} Activation dropped startup tools the MCP server does not expose",
                "integration": "perplexity",
                "dropped_tools": ["ghost"],
            }
        ]


class TestActivationContext:
    @pytest.fixture
    def sources(self, monkeypatch: pytest.MonkeyPatch) -> dict[str, MagicMock]:
        """Patch every enrichment source to answer; tests blank the ones they do not need."""
        mocks: dict[str, MagicMock] = {
            "get_instructions": AsyncMock(return_value="Always CC me."),
            "build_provider_metadata_block": AsyncMock(
                return_value="USER CONTEXT FOR GMAIL:\n- email: me@x.com"
            ),
            "get_available_skills_text": AsyncMock(return_value="- gmail-draft-send"),
            "integration_skills_block": MagicMock(return_value="## Workspace skills\n- triage"),
        }
        for name, mock in mocks.items():
            monkeypatch.setattr(f"{_MOD}.{name}", mock)
        return mocks

    async def test_every_section_lands_in_order_for_this_integration_and_user(
        self, sources: dict[str, MagicMock]
    ) -> None:
        context = await _activation_context(_subagent(), "u1", False, guided=False)

        assert context == "\n\n".join(
            [
                "## gmail: how it works\nYou manage gmail.",
                f'<user_instructions scope="gmail">\n{USER_INSTRUCTIONS_HEADER}\n\n'
                "Always CC me.\n</user_instructions>",
                "USER CONTEXT FOR GMAIL:\n- email: me@x.com",
                "## gmail skills available to read on demand\n- gmail-draft-send",
                "## Workspace skills\n- triage",
            ]
        )
        sources["get_instructions"].assert_awaited_once_with("u1", "gmail")
        sources["build_provider_metadata_block"].assert_awaited_once_with("gmail", "u1")
        sources["get_available_skills_text"].assert_awaited_once_with("u1", "gmail_agent")
        sources["integration_skills_block"].assert_called_once_with("gmail")

    async def test_a_custom_mcp_reads_its_doc_and_its_own_skills(
        self, sources: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A custom MCP has no static config: its name, description and skills come from the user's own integration."""
        doc = MagicMock(description="Searches papers.", connector_config=None)
        lookup = AsyncMock(return_value=doc)
        monkeypatch.setattr(integration_repository, "get", lookup)
        custom = CustomMcpSubagent(id="abc123", name="Scholar")

        context = await _activation_context(custom, "u1", True, guided=False)

        sections = context.split("\n\n")
        assert sections[0] == "## Scholar: what it is\nSearches papers."
        assert ACTIVATION_MULTI_ACCOUNT_POINTER.format(integration="Scholar") in sections
        lookup.assert_awaited_once_with("abc123")
        sources["get_instructions"].assert_awaited_once_with("u1", "abc123")
        sources["get_available_skills_text"].assert_awaited_once_with("u1", "custom_mcp_abc123")
        sources["integration_skills_block"].assert_called_once_with("abc123")

    async def test_a_connector_leads_with_the_usage_notes_it_loads_for_this_user(
        self, sources: dict[str, MagicMock], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        load = AsyncMock(return_value=(MagicMock(), MagicMock()))
        monkeypatch.setattr(f"{_MOD}.load_connector", load)
        monkeypatch.setattr(
            f"{_MOD}.render_connector_usage", MagicMock(return_value="## Weather: how to use it")
        )
        connector = ConnectorTarget(id="weather-abc", name="Weather", source="custom")

        context = await _activation_context(connector, "u1", False, guided=False)

        assert context.split("\n\n")[0] == "## Weather: how to use it"
        load.assert_awaited_once_with("u1", "weather-abc")

    async def test_empty_everywhere_yields_empty_context(
        self, sources: dict[str, MagicMock]
    ) -> None:
        sources["integration_skills_block"].return_value = ""

        assert await _activation_context(_subagent(notes=""), None, False, guided=False) == ""
        sources["get_instructions"].assert_not_awaited()

    async def test_enrichment_failure_degrades_to_partial_and_is_logged(
        self, sources: dict[str, MagicMock]
    ) -> None:
        """A transient store failure mid-enrichment must not abort activation."""
        sources["get_instructions"].side_effect = ConnectionError("database down")

        async with captured_wide_event() as event:
            context = await _activation_context(_subagent(), "u1", False, guided=False)

        assert context == "## gmail: how it works\nYou manage gmail."
        assert event["warnings"] == [
            {
                "msg": f"{LogTag.AGENT} Activation context enrichment failed; degrading to partial",
                "integration": "gmail",
                "error_type": "ConnectionError",
                "error": "database down",
            }
        ]

    async def test_several_accounts_point_at_the_per_turn_list_instead_of_copying_it(
        self, sources: dict[str, MagicMock]
    ) -> None:
        """Activation runs once per conversation; an account added later must not be hidden by a stale copy."""
        context = await _activation_context(_subagent(), "u1", True, guided=False)

        assert ACTIVATION_MULTI_ACCOUNT_POINTER.format(integration="Gmail") in context.split("\n\n")
        sources["build_provider_metadata_block"].assert_not_awaited()


class TestAppGuide:
    """What activating an integration tells everyone alike opens the request, billed once for all."""

    #: A run handed gmail: GAIA's own first step asked for it, and no model has been called yet.
    OPENING: ClassVar[list[AnyMessage]] = [
        HumanMessage("what came in today?"),
        AIMessage("", response_metadata={OPENING_STEP_METADATA_KEY: True}),
    ]
    GUIDE = (
        "# App guide: gmail\nIt applies once activate_integration says gmail is active.\n\n"
        "## gmail: how it works\nYou manage gmail.\n\n## Workspace skills\n- triage\n\nDOCS"
    )

    @pytest.fixture(autouse=True)
    def _gmail(self, monkeypatch: pytest.MonkeyPatch) -> None:
        answers: dict[str, MagicMock] = {
            "get_integration_target": AsyncMock(return_value=_subagent()),
            "check_integration_connection": AsyncMock(return_value=None),
            "_has_several_accounts": AsyncMock(return_value=False),
            "_activate_tools": AsyncMock(return_value=ActivatedTools(40, [], ["GMAIL_X"], "DOCS")),
            "mark_active": AsyncMock(),
            "get_instructions": AsyncMock(return_value="Always CC me."),
            "build_provider_metadata_block": AsyncMock(return_value="- email: me@x.com"),
            "get_available_skills_text": AsyncMock(return_value="- my-own-skill"),
            "integration_skills_block": MagicMock(return_value="## Workspace skills\n- triage"),
        }
        for name, answer in answers.items():
            monkeypatch.setattr(f"{_MOD}.{name}", answer)

    async def _load(self, history: list[AnyMessage]) -> tuple[list[AnyMessage], str]:
        """Return the guides a gmail activation adds to history, and its reply."""
        loaded = await integration_activation.load_integration(
            "gmail", {"user_id": "u1", "conversation_id": "c9"}, history
        )
        *guides, reply = loaded.messages("call1")
        return guides, str(reply.content)

    async def test_an_app_a_run_opens_with_puts_its_guide_in_the_shared_opening(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        skills = MagicMock(return_value="## Workspace skills\n- triage")
        monkeypatch.setattr(f"{_MOD}.integration_skills_block", skills)
        guides, reply = await self._load(self.OPENING)

        assert [guide.content for guide in guides] == [self.GUIDE]
        assert skills.call_args_list[0] == call("gmail")
        assert slot_of(guides[0]) is PromptSlot.APP_GUIDE
        # The user's own part, which would split the shared text per user, stays in the reply.
        assert "Always CC me." in reply
        assert "me@x.com" in reply
        assert "my-own-skill" in reply
        assert "preloaded in its app guide, near the top of this conversation: NOT bound" in reply
        assert not [part for part in ("You manage gmail.", "triage", "DOCS") if part in reply]

    async def test_a_spawn_given_the_app_opens_on_the_same_guide(self) -> None:
        spawn = await integration_activation.preload_integrations(["gmail"], {"user_id": "u1"})

        guide = next(m for m in spawn.messages if isinstance(m, SystemMessage))
        assert guide.content == self.GUIDE

    async def test_an_app_loaded_once_the_model_has_answered_is_explained_in_the_reply(
        self,
    ) -> None:
        guides, reply = await self._load([*self.OPENING, AIMessage("On it.")])

        assert guides == []
        assert reply.endswith("## Workspace skills\n- triage\n\nDOCS")
        assert "You manage gmail." in reply

    async def test_a_guide_already_in_the_thread_is_not_sent_again(self) -> None:
        """A fold drops the activation reply but keeps the opening, guide included."""
        guide = SystemMessage(self.GUIDE, additional_kwargs={APP_GUIDE_MARKER: "gmail"})

        guides, reply = await self._load([guide, AIMessage("On it.")])

        assert guides == []
        assert "DOCS" not in reply
        assert "Always CC me." in reply

    async def test_a_guide_from_before_a_tool_changed_does_not_stand_in_for_todays(self) -> None:
        """The opening outlives a fold and a deploy; the reply then carries the schemas as they are."""
        old = SystemMessage(
            "# App guide: gmail\nOLD DOCS", additional_kwargs={APP_GUIDE_MARKER: "gmail"}
        )

        guides, reply = await self._load([old, AIMessage("On it.")])

        assert guides == []
        assert reply.endswith("DOCS")
        assert "the schemas section at the end of this message" in reply

    async def test_spawns_given_the_same_apps_in_another_order_open_alike(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        async def resolve(integration_id: str) -> MagicMock:
            subagent = _subagent()
            subagent.id = integration_id
            return subagent

        monkeypatch.setattr(f"{_MOD}.get_integration_target", resolve)
        opened = [
            [m.content for m in spawn.messages if isinstance(m, SystemMessage)]
            for spawn in [
                await integration_activation.preload_integrations(apps, {"user_id": "u1"})
                for apps in (["slack", "gmail"], ["gmail", "slack", "gmail"])
            ]
        ]

        assert opened[0] == opened[1]
        assert len(opened[0]) == 2

    async def test_another_apps_guide_says_nothing_about_this_one(self) -> None:
        slack = SystemMessage("slack", additional_kwargs={APP_GUIDE_MARKER: "slack"})

        guides, _ = await self._load([slack, *self.OPENING])

        assert [guide.content for guide in guides] == [self.GUIDE]


class TestHasSeveralAccounts:
    @pytest.mark.parametrize(("count", "several"), [(0, False), (1, False), (2, True)])
    async def test_it_counts_the_users_accounts_on_this_integration(
        self, count: int, several: bool
    ) -> None:
        accounts = [make_integration_account(f"ca_{i}") for i in range(count)]
        record = make_integration_record(*accounts, user_id="u1")
        with patch(f"{_MOD}.get_account_record", AsyncMock(return_value=record)) as lookup:
            assert await _has_several_accounts("gmail", "u1") is several
        lookup.assert_awaited_once_with("u1", "gmail")

    async def test_no_user_has_no_accounts(self) -> None:
        with patch(f"{_MOD}.get_account_record", AsyncMock()) as lookup:
            assert await _has_several_accounts("gmail", None) is False
        lookup.assert_not_awaited()

    async def test_an_unreadable_record_counts_as_one_account_and_is_logged(self) -> None:
        with patch(f"{_MOD}.get_account_record", AsyncMock(side_effect=ConnectionError("down"))):
            async with captured_wide_event() as event:
                assert await _has_several_accounts("gmail", "u1") is False
        assert event["warnings"] == [
            {
                "msg": f"{LogTag.AGENT} Activation could not read the integration's accounts",
                "integration": "gmail",
                "error_type": "ConnectionError",
                "error": "down",
            }
        ]


class TestActivateTools:
    async def test_counts_tools_in_the_registered_category(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        registry = MagicMock()
        tools = named_tools("TOOL_A", "TOOL_B")
        registry.get_category.return_value = MagicMock(tools=[Tool(tool) for tool in tools])
        register = AsyncMock(return_value="gmail_toolkit")
        monkeypatch.setattr(f"{_MOD}.register_integration_tools", register)
        monkeypatch.setattr(f"{_MOD}.get_tool_registry", AsyncMock(return_value=registry))
        subagent = _subagent()

        assert await _activate_tools(subagent) == ActivatedTools(2, [], [], "", tools=tools)
        register.assert_awaited_once_with(subagent)
        registry.get_category.assert_called_once_with("gmail_toolkit")

    async def test_a_category_the_registry_cannot_find_counts_zero(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        registry = MagicMock()
        registry.get_category.return_value = None
        monkeypatch.setattr(
            f"{_MOD}.register_integration_tools", AsyncMock(return_value="gmail_toolkit")
        )
        monkeypatch.setattr(f"{_MOD}.get_tool_registry", AsyncMock(return_value=registry))

        assert (await _activate_tools(_subagent())).total == 0

    async def test_no_category_means_no_integration_tools(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Internal integrations ride on core tools — nothing category-specific loads."""
        registry = MagicMock()
        registry.get_tool_meta.return_value = None
        monkeypatch.setattr(f"{_MOD}.register_integration_tools", AsyncMock(return_value=None))
        monkeypatch.setattr(f"{_MOD}.get_tool_registry", AsyncMock(return_value=registry))

        activated = await _activate_tools(_subagent(managed_by="internal"))

        assert activated == ActivatedTools(0, [], [], "")
        registry.get_category.assert_not_called()

    async def test_the_split_and_the_docs_are_resolved_for_this_user(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        subagent = _subagent()
        subagent.config.auto_bind_tools = ["GMAIL_FETCH_MESSAGES"]
        subagent.config.extra_initial_tools = ["query_json"]
        registry = MagicMock()
        split = AsyncMock(return_value=(["query_json"], ["GMAIL_FETCH_MESSAGES"]))
        render = AsyncMock(return_value="DOCS")
        monkeypatch.setattr(f"{_MOD}.register_integration_tools", AsyncMock(return_value=None))
        monkeypatch.setattr(f"{_MOD}.get_tool_registry", AsyncMock(return_value=registry))
        monkeypatch.setattr(f"{_MOD}.split_startup_tools", split)
        monkeypatch.setattr(f"{_MOD}.render_preload_block", render)

        async with captured_wide_event() as event:
            result = await _activate_tools(subagent, "u1")

        assert result == ActivatedTools(0, ["query_json"], ["GMAIL_FETCH_MESSAGES"], "DOCS")
        split.assert_awaited_once_with("u1", ["GMAIL_FETCH_MESSAGES", "query_json"])
        render.assert_awaited_once_with("u1", ["GMAIL_FETCH_MESSAGES"])
        assert "warnings" not in event


def _split_registry(known: set[str], integration_names: set[str]) -> MagicMock:
    """Build a registry mock that classifies integration_names as execute-routed."""
    registry = MagicMock()
    registry.get_tool_meta.side_effect = lambda n: MagicMock() if n in known else None
    registry.get_category_of_tool.side_effect = lambda n: (
        "int_cat" if n in integration_names else "general"
    )

    def _get_category(name: str) -> MagicMock:
        category = MagicMock(tools=[MagicMock()] * 40)
        category.require_integration = name == "int_cat"
        return category

    registry.get_category.side_effect = _get_category
    return registry


def _resolved_tool(name: str) -> ResolvedTool:
    """Build a resolvable fake integration tool with a real renderable schema."""

    @langchain_tool
    def _fake(query: str) -> str:
        """Run a fake query."""
        return query

    _fake.name = name
    return ResolvedTool(name=name, tool=_fake, is_integration=True)


class TestAutoBind:
    """Parity with the integration's own subagent, which preloads these as schema docs at startup.

    Activation binds the internal helpers and documents the integration tools — binding an
    integration tool here would reintroduce the provider-side binding the proxy exists to remove.
    """

    @staticmethod
    def _patch_registries(monkeypatch: pytest.MonkeyPatch, registry: MagicMock) -> None:
        monkeypatch.setattr(f"{_MOD}.register_integration_tools", AsyncMock(return_value="GMAIL"))
        monkeypatch.setattr(f"{_MOD}.get_tool_registry", AsyncMock(return_value=registry))
        monkeypatch.setattr(
            "app.agents.tools.core.retrieval.get_tool_registry",
            AsyncMock(return_value=registry),
        )

    @pytest.mark.usefixtures("no_observed_tool_shapes")
    async def test_splits_bind_helpers_from_preloaded_integration_tools(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        subagent = _subagent()
        subagent.config.auto_bind_tools = ["GMAIL_FETCH_MESSAGES", "GMAIL_FETCH_THREAD"]
        subagent.config.extra_initial_tools = ["query_json", "grep"]
        known = {"GMAIL_FETCH_MESSAGES", "GMAIL_FETCH_THREAD", "query_json", "grep"}
        integration = {"GMAIL_FETCH_MESSAGES", "GMAIL_FETCH_THREAD"}

        self._patch_registries(monkeypatch, _split_registry(known, integration))
        monkeypatch.setattr(
            "app.agents.tools.core.retrieval.find_tool",
            AsyncMock(side_effect=lambda _u, n: _resolved_tool(n)),
        )

        activated = await _activate_tools(subagent)
        assert activated.total == 40
        assert activated.bind == ["query_json", "grep"]
        assert activated.preload == ["GMAIL_FETCH_MESSAGES", "GMAIL_FETCH_THREAD"]
        assert "## GMAIL_FETCH_MESSAGES" in activated.docs
        assert "## GMAIL_FETCH_THREAD" in activated.docs
        assert "NOT bound" in activated.docs

    @pytest.mark.usefixtures("no_observed_tool_shapes")
    async def test_drops_names_the_registry_does_not_hold(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An unregistered name is silently ignored at bind time, so reporting it as bound would tell the model it can call something it cannot."""
        subagent = _subagent()
        subagent.config.auto_bind_tools = ["GMAIL_FETCH_MESSAGES", "GMAIL_GHOST_TOOL"]
        subagent.config.extra_initial_tools = None

        self._patch_registries(
            monkeypatch, _split_registry({"GMAIL_FETCH_MESSAGES"}, {"GMAIL_FETCH_MESSAGES"})
        )
        monkeypatch.setattr(
            "app.agents.tools.core.retrieval.find_tool",
            AsyncMock(side_effect=lambda _u, n: _resolved_tool(n)),
        )

        async with captured_wide_event() as event:
            activated = await _activate_tools(subagent)

        assert activated.bind == []
        assert activated.preload == ["GMAIL_FETCH_MESSAGES"]
        assert event["warnings"] == [
            {
                "msg": f"{LogTag.AGENT} Activation dropped unregistered startup tools",
                "integration": "gmail",
                "dropped_tools": ["GMAIL_GHOST_TOOL"],
            }
        ]

    async def test_unrenderable_preload_warns_instead_of_binding(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """When docs cannot render, the tool is reported — not silently bound behind the proxy's back."""
        subagent = _subagent()
        subagent.config.auto_bind_tools = ["GMAIL_FETCH_MESSAGES"]
        subagent.config.extra_initial_tools = None

        self._patch_registries(
            monkeypatch, _split_registry({"GMAIL_FETCH_MESSAGES"}, {"GMAIL_FETCH_MESSAGES"})
        )
        monkeypatch.setattr(
            "app.agents.tools.core.retrieval.find_tool",
            AsyncMock(return_value=None),
        )

        async with captured_wide_event() as event:
            activated = await _activate_tools(subagent)

        assert (activated.total, activated.bind, activated.preload, activated.docs) == (
            40,
            [],
            ["GMAIL_FETCH_MESSAGES"],
            "",
        )
        assert len(activated.tools) == 40
        assert {
            "msg": f"{LogTag.AGENT} Activation preloaded tools but rendered no docs",
            "integration": "gmail",
            "preloaded": ["GMAIL_FETCH_MESSAGES"],
        } in event["warnings"]


class TestActivationHeader:
    """The reply's lead tells the model exactly which of three retrieve paths works this run."""

    PRELOAD_NOTE = (
        "1 integration tool(s) are preloaded in the schemas section at the end of this "
        "message: NOT bound, do NOT call them by name. Run them "
        'with execute(task_description="...", tool_name="<NAME>", data={...}) '
        "built from those schemas."
    )

    def test_bound_helpers_and_a_searchable_preload(self) -> None:
        header = _activation_header(
            "gmail",
            ActivatedTools(40, ["query_json", "grep"], ["GMAIL_X"], "D"),
            True,
            guided=False,
        )

        assert header == (
            "Integration 'gmail' is now active with 40 tools. "
            "2 helper tool(s) are ALREADY BOUND and callable right now: query_json, grep. "
            f"Call those directly. {self.PRELOAD_NOTE} retrieve_tools searches gmail too, so "
            f"use it if you need one of the other 37. {SPAWN_LINE}\n\n"
        )

    def test_the_remaining_count_never_goes_negative(self) -> None:
        header = _activation_header(
            "gmail", ActivatedTools(1, [], ["GMAIL_X"], "D"), True, guided=False
        )

        assert "one of the other 0." in header

    def test_an_unstamped_preload_asks_for_exact_names(self) -> None:
        header = _activation_header(
            "gmail", ActivatedTools(40, [], ["GMAIL_X"], "D"), False, guided=False
        )

        assert header == (
            f"Integration 'gmail' is now active with 40 tools. {self.PRELOAD_NOTE} "
            "retrieve_tools query search does not cover this integration in this run — pass "
            "exact tool names from the schemas above instead of searching for them. "
            f"{SPAWN_LINE}\n\n"
        )

    def test_a_preload_that_rendered_no_docs_is_not_described_as_preloaded(self) -> None:
        header = _activation_header(
            "gmail", ActivatedTools(40, [], ["GMAIL_X"], ""), True, guided=False
        )

        assert header == (
            "Integration 'gmail' is now active with 40 tools. "
            f"Use retrieve_tools to bind the ones this task needs. {SPAWN_LINE}\n\n"
        )

    def test_bound_helpers_alone_need_no_retrieve_guidance(self) -> None:
        header = _activation_header(
            "gmail", ActivatedTools(40, ["query_json"], [], ""), True, guided=False
        )

        assert header == (
            "Integration 'gmail' is now active with 40 tools. "
            "1 helper tool(s) are ALREADY BOUND and callable right now: query_json. "
            f"Call those directly. {SPAWN_LINE}\n\n"
        )

    def test_an_unstamped_activation_asks_for_exact_names(self) -> None:
        header = _activation_header("gmail", ActivatedTools(40, [], [], ""), False, guided=False)

        assert header == (
            "Integration 'gmail' is now active with 40 tools. Use retrieve_tools with exact "
            "tool names to bind the ones this task needs — query search does not cover this "
            f"integration in this run. {SPAWN_LINE}\n\n"
        )

    def test_one_of_gaias_own_areas_names_its_tools_as_ones_to_call_by_name(self) -> None:
        """Regression: it read "active with 0 tools", and live runs sent a bound tool through execute."""
        header = _activation_header(
            "todos", ActivatedTools(0, ["create_todo", "list_todos"], [], ""), False, guided=False
        )

        assert header == (
            "Integration 'todos' is now active. Its 2 tools are ALREADY BOUND: create_todo, "
            "list_todos. Call each directly by its own name, never through execute. "
            f"{SPAWN_LINE}\n\n"
        )

    def test_nothing_registered_points_away_from_retrieve_tools(self) -> None:
        header = _activation_header("todos", ActivatedTools(0, [], [], ""), False, guided=False)

        assert header == (
            "Integration 'todos' is now active with 0 tools. It registered no tools of its own "
            "— everything it offers is in the context above. Use retrieve_tools only for "
            f"unrelated needs. {SPAWN_LINE}\n\n"
        )

    def test_zero_tools_with_an_undocumented_preload_is_not_called_empty(self) -> None:
        header = _activation_header(
            "gmail", ActivatedTools(0, [], ["GMAIL_X"], ""), False, guided=False
        )

        assert "It registered no tools of its own" not in header
        assert "Use retrieve_tools with exact tool names" in header

    def test_remaining_tools_are_listed_with_their_data_up_to_the_cap(self) -> None:
        names = [f"TOOL_{i}" for i in range(60)]
        header = _activation_header(
            "gmail",
            ActivatedTools(60, ["BOUND_TOOL"], ["PRELOADED_TOOL"], "", tools=named_tools(*names)),
            True,
            guided=False,
        )

        shown = ", ".join(f"{name}{{x:int}}" for name in names[:ACTIVATION_TOOL_INDEX_MAX])
        assert header == (
            "Integration 'gmail' is now active with 60 tools. "
            "1 helper tool(s) are ALREADY BOUND and callable right now: BOUND_TOOL. "
            "Call those directly. "
            "Other gmail tools, each with the data it takes (? = optional): "
            f"{shown} (+10 more — retrieve_tools finds them by name). "
            "Run one of these with execute right away, without loading it first; only one shown "
            "with no data at all is loaded by name before it runs. "
            f"{SPAWN_LINE}\n\n"
        )


class TestActivateIntegrationTool:
    @staticmethod
    def _invoke(
        configurable: dict[str, str] | None = None,
        history: list[AnyMessage] | None = None,
        call_id: str = "call1",
        **kwargs: str,
    ) -> tuple[ToolCall, RunnableConfig]:
        # messages is injected from graph state at run time, where the model has already spoken.
        args: dict[str, object] = {**kwargs, "messages": history or [AIMessage("On it.")]}
        return (
            {"args": args, "name": "activate_integration", "type": "tool_call", "id": call_id},
            {"configurable": configurable or {}},
        )

    @staticmethod
    def _history_after(command: Command, integration_id: str, call_id: str) -> list[AnyMessage]:
        """Build the run's history once an activation call and its reply have landed in it."""
        asked = AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "activate_integration",
                    "args": {"integration_id": integration_id},
                    "id": call_id,
                    "type": "tool_call",
                }
            ],
        )
        return [asked, *command.update["messages"]]

    @staticmethod
    def _text(command: Command) -> str:
        return str(command.update["messages"][-1].content)

    @staticmethod
    def _bound(command: Command) -> list[str]:
        return list(command.update.get("selected_tool_ids") or [])

    @pytest.fixture
    def connected(self) -> Iterator[AsyncMock]:
        """Resolve gmail as a connected composio integration."""
        resolve = AsyncMock(return_value=_subagent())
        with (
            patch(f"{_MOD}.get_integration_target", new=resolve),
            patch(f"{_MOD}.check_integration_connection", new=AsyncMock(return_value=None)),
            patch(f"{_MOD}._has_several_accounts", new=AsyncMock(return_value=False)),
        ):
            yield resolve

    async def test_a_custom_mcp_the_user_never_added_is_unknown_and_not_named(self) -> None:
        """Another user's private custom MCP must not be activatable, nor reveal its name."""
        someone_elses = CustomMcpSubagent(id="abc123", name="Secret Project Wiki")
        connect = AsyncMock()
        with (
            patch(f"{_MOD}.get_integration_target", new=AsyncMock(return_value=someone_elses)),
            patch(f"{_MOD}.check_user_has_integration", new=AsyncMock(return_value=False)),
            patch(f"{_MOD}.check_mcp_connection", new=connect),
        ):
            call, run_cfg = self._invoke({"user_id": "bob"}, integration_id="abc123")
            result = await activate_integration.ainvoke(call, run_cfg)

        assert self._text(result) == "Unknown integration 'abc123'."
        connect.assert_not_awaited()

    async def test_unknown_integration_fails_loud(self) -> None:
        resolve = AsyncMock(return_value=None)
        async with captured_wide_event() as event:
            with patch(f"{_MOD}.get_integration_target", new=resolve):
                call, run_cfg = self._invoke({}, integration_id="nope")
                result = await activate_integration.ainvoke(call, run_cfg)

        assert self._text(result) == "Unknown integration 'nope'."
        resolve.assert_awaited_once_with("nope")
        assert event["activation"] == {"integration": "nope"}
        assert event["warnings"] == [
            {"msg": f"{LogTag.AGENT} Activation requested for unknown integration"}
        ]

    async def test_registers_tools_and_returns_expertise(self, connected: AsyncMock) -> None:
        activate_tools = AsyncMock(return_value=ActivatedTools(7, [], [], ""))
        context = AsyncMock(return_value="PROMPT + SKILLS")
        async with captured_wide_event() as event:
            with (
                patch(f"{_MOD}._activate_tools", new=activate_tools),
                patch(f"{_MOD}._activation_context", new=context),
            ):
                call, run_cfg = self._invoke({"user_id": "u1"}, integration_id="gmail")
                result = await activate_integration.ainvoke(call, run_cfg)

        activate_tools.assert_awaited_once_with(connected.return_value, "u1")
        context.assert_awaited_once_with(connected.return_value, "u1", False, guided=False)
        assert self._text(result) == (
            _activation_header("gmail", ActivatedTools(7, [], [], ""), False, guided=False)
            + "PROMPT + SKILLS"
        )
        assert event["activation"] == {
            "integration": "gmail",
            "tool_count": 7,
            "bound_now": 0,
            "preloaded": 0,
            "context_length": len("PROMPT + SKILLS"),
            "guided": False,
        }

    async def test_an_empty_context_says_so_and_docs_trail_the_reply(
        self, connected: AsyncMock
    ) -> None:
        with (
            patch(
                f"{_MOD}._activate_tools",
                new=AsyncMock(return_value=ActivatedTools(40, ["query_json"], ["GMAIL_X"], "DOCS")),
            ),
            patch(f"{_MOD}._activation_context", new=AsyncMock(return_value="")),
            patch(f"{_MOD}.mark_active", new=AsyncMock()),
        ):
            call, run_cfg = self._invoke(
                {"user_id": "u1", "conversation_id": "c9"}, integration_id="gmail"
            )
            result = await activate_integration.ainvoke(call, run_cfg)

        assert self._text(result) == (
            _activation_header(
                "gmail", ActivatedTools(40, ["query_json"], ["GMAIL_X"], "DOCS"), True, guided=False
            )
            + f"{NO_CONTEXT}\n\nDOCS"
        )
        assert self._bound(result) == ["query_json"]

    async def test_reply_preloads_docs_and_binds_only_helpers(self, connected: AsyncMock) -> None:
        """The reply carries integration schemas as docs while selected_tool_ids holds only the internal helpers — an integration tool must never be both documented-as-unbound and bound."""
        docs = "2 integration tool(s) preloaded below.\n## GMAIL_FETCH_MESSAGES"
        with (
            patch(
                f"{_MOD}._activate_tools",
                new=AsyncMock(
                    return_value=ActivatedTools(40, ["query_json"], ["GMAIL_FETCH_MESSAGES"], docs)
                ),
            ),
            patch(f"{_MOD}._activation_context", new=AsyncMock(return_value="CTX")),
        ):
            call, run_cfg = self._invoke({"user_id": "u1"}, integration_id="gmail")
            result = await activate_integration.ainvoke(call, run_cfg)

        text = self._text(result)
        assert "ALREADY BOUND" in text and "query_json" in text
        assert "NOT bound" in text
        assert "## GMAIL_FETCH_MESSAGES" in text
        # Schemas live in the trailing section, never interleaved with context.
        assert text.index("CTX") < text.index("## GMAIL_FETCH_MESSAGES")
        assert self._bound(result) == ["query_json"]

    async def test_several_accounts_bind_no_extra_tools(self, connected: AsyncMock) -> None:
        context = AsyncMock(return_value="CTX")
        with (
            patch(
                f"{_MOD}._activate_tools",
                new=AsyncMock(return_value=ActivatedTools(40, ["query_json"], [], "")),
            ),
            patch(f"{_MOD}._has_several_accounts", new=AsyncMock(return_value=True)) as several,
            patch(f"{_MOD}._activation_context", new=context),
        ):
            call, run_cfg = self._invoke({"user_id": "u1"}, integration_id="gmail")
            result = await activate_integration.ainvoke(call, run_cfg)

        several.assert_awaited_once_with("gmail", "u1")
        # Account tools cost context on every turn; the agent retrieves them when it needs one.
        assert self._bound(result) == ["query_json"]
        context.assert_awaited_once_with(connected.return_value, "u1", True, guided=False)

    async def test_an_activation_still_in_history_is_not_reloaded(
        self, connected: AsyncMock
    ) -> None:
        """A follow-up or a retry after a failed call must not re-send 40-odd schemas still in history."""
        activate_tools = AsyncMock(return_value=ActivatedTools(40, ["query_json"], [], "DOCS"))
        with (
            patch(f"{_MOD}.register_integration_tools", new=AsyncMock()),
            patch(f"{_MOD}._activate_tools", new=activate_tools),
            patch(f"{_MOD}._activation_context", new=AsyncMock(return_value="CTX")),
        ):
            call, run_cfg = self._invoke({"user_id": "u1"}, integration_id="gmail")
            first = await activate_integration.ainvoke(call, run_cfg)
            async with captured_wide_event() as event:
                call, run_cfg = self._invoke(
                    {"user_id": "u1"},
                    history=self._history_after(first, "gmail", "call1"),
                    call_id="call2",
                    integration_id="gmail",
                )
                again = await activate_integration.ainvoke(call, run_cfg)

        activate_tools.assert_awaited_once()
        assert self._text(again) == integration_activation.ALREADY_ACTIVE_REPLY.format(
            integration_id="gmail"
        )
        assert self._bound(again) == []
        assert event["activation"] == {"integration": "gmail", "already_active": True}

    @pytest.mark.regression
    async def test_an_already_active_reply_registers_its_tools_in_a_fresh_process(
        self, connected: AsyncMock
    ) -> None:
        """Regression: on a restarted process or another replica the reply skipped registration."""
        activate_tools = AsyncMock(return_value=ActivatedTools(40, ["query_json"], [], "DOCS"))
        register = AsyncMock(return_value="gmail")
        with (
            patch(f"{_MOD}._activate_tools", new=activate_tools),
            patch(f"{_MOD}._activation_context", new=AsyncMock(return_value="CTX")),
        ):
            call, run_cfg = self._invoke({"user_id": "u1"}, integration_id="gmail")
            first = await activate_integration.ainvoke(call, run_cfg)
            call, run_cfg = self._invoke(
                {"user_id": "u1"},
                history=self._history_after(first, "gmail", "call1"),
                call_id="call2",
                integration_id="gmail",
            )
            with patch(f"{_MOD}.register_integration_tools", new=register):
                again = await activate_integration.ainvoke(call, run_cfg)

        register.assert_awaited_once_with(connected.return_value)
        assert self._text(again) == integration_activation.ALREADY_ACTIVE_REPLY.format(
            integration_id="gmail"
        )

    async def test_an_integration_preloaded_into_a_spawn_counts_as_active(
        self, connected: AsyncMock
    ) -> None:
        """A spawn that calls activate_integration on what it was spawned with must not reload it."""
        activate_tools = AsyncMock(return_value=ActivatedTools(40, ["query_json"], [], "DOCS"))
        with (
            patch(f"{_MOD}.register_integration_tools", new=AsyncMock()),
            patch(f"{_MOD}._activate_tools", new=activate_tools),
            patch(f"{_MOD}._activation_context", new=AsyncMock(return_value="CTX")),
        ):
            preloaded = await integration_activation.preload_integrations(
                ["gmail"], {"user_id": "u1"}
            )
            call, run_cfg = self._invoke(
                {"user_id": "u1"},
                history=preloaded.messages,
                call_id="call2",
                integration_id="gmail",
            )
            again = await activate_integration.ainvoke(call, run_cfg)

        activate_tools.assert_awaited_once()
        assert preloaded.bind == ["query_json"]
        assert self._text(again) == integration_activation.ALREADY_ACTIVE_REPLY.format(
            integration_id="gmail"
        )

    async def test_a_connect_prompt_in_history_does_not_count_as_active(self) -> None:
        """Once the user connects, the next activation must load the tools the first could not."""
        connect = AsyncMock(side_effect=["Connect your Gmail account to continue.", None])
        activate_tools = AsyncMock(return_value=ActivatedTools(40, [], [], ""))
        with (
            patch(f"{_MOD}.get_integration_target", new=AsyncMock(return_value=_subagent())),
            patch(f"{_MOD}.check_integration_connection", new=connect),
            patch(f"{_MOD}._has_several_accounts", new=AsyncMock(return_value=False)),
            patch(f"{_MOD}._activate_tools", new=activate_tools),
            patch(f"{_MOD}._activation_context", new=AsyncMock(return_value="CTX")),
        ):
            call, run_cfg = self._invoke({"user_id": "u1"}, integration_id="gmail")
            prompt = await activate_integration.ainvoke(call, run_cfg)
            call, run_cfg = self._invoke(
                {"user_id": "u1"},
                history=self._history_after(prompt, "gmail", "call1"),
                call_id="call2",
                integration_id="gmail",
            )
            loaded = await activate_integration.ainvoke(call, run_cfg)

        activate_tools.assert_awaited_once()
        assert "is now active" in self._text(loaded)

    async def test_another_integrations_activation_does_not_count(self) -> None:
        """Gmail being active says nothing about calendar."""
        calendar = _subagent()
        calendar.id = "googlecalendar"
        activate_tools = AsyncMock(return_value=ActivatedTools(40, [], [], ""))
        with (
            patch(
                f"{_MOD}.get_integration_target",
                new=AsyncMock(side_effect=[_subagent(), calendar]),
            ),
            patch(f"{_MOD}.check_integration_connection", new=AsyncMock(return_value=None)),
            patch(f"{_MOD}._has_several_accounts", new=AsyncMock(return_value=False)),
            patch(f"{_MOD}._activate_tools", new=activate_tools),
            patch(f"{_MOD}._activation_context", new=AsyncMock(return_value="CTX")),
        ):
            call, run_cfg = self._invoke({"user_id": "u1"}, integration_id="gmail")
            first = await activate_integration.ainvoke(call, run_cfg)
            call, run_cfg = self._invoke(
                {"user_id": "u1"},
                history=self._history_after(first, "gmail", "call1"),
                call_id="call2",
                integration_id="googlecalendar",
            )
            other = await activate_integration.ainvoke(call, run_cfg)

        assert activate_tools.await_count == 2
        assert "Integration 'googlecalendar' is now active" in self._text(other)

    async def test_unconnected_integration_returns_the_connect_prompt(self) -> None:
        """Activating an unconnected integration must gate on the connection check."""
        connect = AsyncMock(return_value="Connect your Gmail account to continue.")
        async with captured_wide_event() as event:
            with (
                patch(f"{_MOD}.get_integration_target", new=AsyncMock(return_value=_subagent())),
                patch(f"{_MOD}.check_integration_connection", new=connect),
                patch(f"{_MOD}._activate_tools", new=AsyncMock()) as activate_tools,
            ):
                call, run_cfg = self._invoke({"user_id": "u1"}, integration_id="gmail")
                result = await activate_integration.ainvoke(call, run_cfg)

        connect.assert_awaited_once_with("gmail", "u1")
        activate_tools.assert_not_awaited()
        assert self._text(result) == "Connect your Gmail account to continue."
        assert event["activation"] == {"integration": "gmail", "connected": False}

    async def test_internal_integration_skips_the_connection_check(self) -> None:
        """Built-ins (todos, reminders) have no account to connect."""
        connect = AsyncMock()
        with (
            patch(
                f"{_MOD}.get_integration_target",
                new=AsyncMock(return_value=_subagent(managed_by="internal")),
            ),
            patch(f"{_MOD}.check_integration_connection", new=connect),
            patch(
                f"{_MOD}._activate_tools", new=AsyncMock(return_value=ActivatedTools(0, [], [], ""))
            ),
            patch(f"{_MOD}._activation_context", new=AsyncMock(return_value="")),
        ):
            call, run_cfg = self._invoke({"user_id": "u1"}, integration_id="todos")
            result = await activate_integration.ainvoke(call, run_cfg)

        connect.assert_not_awaited()
        assert "is now active" in self._text(result)

    @pytest.mark.parametrize(
        "resolved",
        [_auth_mcp(), _custom_mcp()],
        ids=["auth-required-mcp", "custom-mcp"],
    )
    async def test_an_unconnected_per_user_mcp_returns_the_connect_prompt(
        self, resolved: MagicMock | CustomMcpSubagent
    ) -> None:
        check = AsyncMock(return_value="Connect it to continue.")
        async with captured_wide_event() as event:
            with (
                patch(f"{_MOD}.get_integration_target", new=AsyncMock(return_value=resolved)),
                patch(f"{_MOD}.check_mcp_connection", new=check),
                patch(f"{_MOD}.check_integration_connection", new=AsyncMock()) as composio,
                patch(f"{_MOD}._activate_mcp_tools", new=AsyncMock()) as activate_mcp,
            ):
                call, run_cfg = self._invoke({"user_id": "u1"}, integration_id=resolved.id)
                result = await activate_integration.ainvoke(call, run_cfg)

        check.assert_awaited_once_with(resolved.id, "u1")
        composio.assert_not_awaited()
        activate_mcp.assert_not_awaited()
        assert self._text(result) == "Connect it to continue."
        assert event["activation"] == {"integration": resolved.id, "connected": False}

    async def test_a_per_user_mcp_needs_a_signed_in_user(self) -> None:
        check = AsyncMock()
        with (
            patch(f"{_MOD}.get_integration_target", new=AsyncMock(return_value=_custom_mcp())),
            patch(f"{_MOD}.check_mcp_connection", new=check),
        ):
            call, run_cfg = self._invoke({}, integration_id="abc123")
            result = await activate_integration.ainvoke(call, run_cfg)

        check.assert_not_awaited()
        assert self._text(result) == (
            "'abc123' needs a signed-in user, so it cannot be activated in this run."
        )

    async def test_a_connected_mcp_preloads_every_schema_binds_nothing_and_stamps(self) -> None:
        client = _mcp_client(named_tools("search", "fetch"))
        render = AsyncMock(return_value="DOCS")
        mark = AsyncMock()
        async with captured_wide_event() as event:
            with self._mcp_run(_auth_mcp(), client, render, mark):
                call, run_cfg = self._invoke(
                    {"user_id": "u1", "conversation_id": "c9"}, integration_id="perplexity"
                )
                result = await activate_integration.ainvoke(call, run_cfg)

        client.ensure_connected.assert_awaited_once_with("perplexity")
        render.assert_awaited_once_with("u1", ["search", "fetch"])
        mark.assert_awaited_once_with("c9", "perplexity")
        assert self._text(result) == (
            _activation_header(
                "perplexity", ActivatedTools(2, [], ["search", "fetch"], "DOCS"), True, guided=False
            )
            + "CTX\n\nDOCS"
        )
        # MCP tools close over the user's session, so they are never bound — execute runs them.
        assert "selected_tool_ids" not in result.update
        assert event["activation"] == {
            "integration": "perplexity",
            "tool_count": 2,
            "bound_now": 0,
            "preloaded": 2,
            "context_length": len("CTX"),
            "guided": False,
        }

    async def test_a_users_own_mcp_server_never_goes_in_the_shared_opening(self) -> None:
        """Its tools are that user's, so a guide of them would be shared with nobody."""
        client = _mcp_client(named_tools("search"))
        with self._mcp_run(_custom_mcp(), client, AsyncMock(return_value="DOCS"), AsyncMock()):
            call, run_cfg = self._invoke(
                {"user_id": "u1", "conversation_id": "c9"},
                history=TestAppGuide.OPENING,
                integration_id="abc123",
            )
            result = await activate_integration.ainvoke(call, run_cfg)

        assert [type(message) for message in result.update["messages"]] == [ToolMessage]
        assert self._text(result).endswith("CTX\n\nDOCS")

    async def test_a_large_custom_mcp_preloads_nothing_and_points_at_retrieve_tools(self) -> None:
        tools = named_tools(*(f"tool_{i}" for i in range(MCP_PRELOAD_ALL_MAX + 2)))
        render = AsyncMock(return_value="")
        with self._mcp_run(_custom_mcp(), _mcp_client(tools), render, AsyncMock()):
            call, run_cfg = self._invoke(
                {"user_id": "u1", "conversation_id": "c9"}, integration_id="abc123"
            )
            result = await activate_integration.ainvoke(call, run_cfg)

        render.assert_awaited_once_with("u1", [])
        assert self._text(result) == (
            _activation_header(
                "abc123",
                ActivatedTools(
                    MCP_PRELOAD_ALL_MAX + 2,
                    [],
                    [],
                    "",
                    preload_capped=True,
                    tools=tools,
                ),
                True,
                guided=False,
            )
            + "CTX"
        )
        assert "Other abc123 tools, each with the data it takes (? = optional): tool_0{" in (
            self._text(result)
        )
        assert "tool_11" in self._text(result)
        assert f"more than {MCP_PRELOAD_ALL_MAX} tools, so none are preloaded" in (
            self._text(result)
        )
        assert "selected_tool_ids" not in result.update

    async def test_a_connect_failure_surfaces_its_reason(self) -> None:
        client = _mcp_client([])
        client.ensure_connected.side_effect = ConnectionRefusedError("refused")
        mark = AsyncMock()
        async with captured_wide_event() as event:
            with self._mcp_run(_custom_mcp(), client, AsyncMock(), mark):
                call, run_cfg = self._invoke(
                    {"user_id": "u1", "conversation_id": "c9"}, integration_id="abc123"
                )
                result = await activate_integration.ainvoke(call, run_cfg)

        assert self._text(result) == (
            "Could not connect to Scholar ('abc123'): refused. Its tools are unavailable "
            "right now — tell the user instead of retrying it in this turn."
        )
        mark.assert_not_awaited()
        assert event["activation"] == {
            "integration": "abc123",
            "connected": False,
            "error_type": "ConnectionRefusedError",
        }
        assert {
            "msg": f"{LogTag.AGENT} Activation could not connect the MCP server",
            "integration": "abc123",
            "auth_failed": False,
            "error_type": "ConnectionRefusedError",
            "error": "refused",
        } in event["warnings"]

    async def test_an_auth_failure_renders_the_reconnect_card(self) -> None:
        client = _mcp_client([])
        client.ensure_connected.side_effect = MCPAuthorizationRequiredError("perplexity")
        reconnect = AsyncMock(return_value="Reconnect Perplexity to continue.")
        with (
            self._mcp_run(_auth_mcp(), client, AsyncMock(), AsyncMock()),
            patch(f"{_MOD}.request_integration_connection", new=reconnect),
        ):
            call, run_cfg = self._invoke({"user_id": "u1"}, integration_id="perplexity")
            result = await activate_integration.ainvoke(call, run_cfg)

        reconnect.assert_awaited_once_with(
            "perplexity", "Perplexity", "u1", mode=ConnectMode.RECONNECT
        )
        assert self._text(result) == "Reconnect Perplexity to continue."

    async def test_an_unexpected_error_is_not_swallowed(self) -> None:
        client = _mcp_client([])
        client.ensure_connected.side_effect = KeyError("bug")
        with self._mcp_run(_custom_mcp(), client, AsyncMock(), AsyncMock()):
            call, run_cfg = self._invoke({"user_id": "u1"}, integration_id="abc123")
            with pytest.raises(KeyError):
                await activate_integration.ainvoke(call, run_cfg)

    @staticmethod
    @contextmanager
    def _mcp_run(
        target: MagicMock | CustomMcpSubagent,
        client: MagicMock,
        render: AsyncMock,
        mark: AsyncMock,
    ) -> Generator[None]:
        """Run a connected per-user MCP activation against a fake MCP client."""
        with (
            patch(f"{_MOD}.get_integration_target", new=AsyncMock(return_value=target)),
            patch(f"{_MOD}.check_mcp_connection", new=AsyncMock(return_value=None)),
            patch(f"{_MOD}.get_mcp_client", new=AsyncMock(return_value=client)),
            patch(f"{_MOD}.render_preload_block", new=render),
            patch(f"{_MOD}._has_several_accounts", new=AsyncMock(return_value=False)),
            patch(f"{_MOD}._activation_context", new=AsyncMock(return_value="CTX")),
            patch(f"{_MOD}.mark_active", new=mark),
        ):
            yield

    async def test_non_auth_mcp_integration_activates(self) -> None:
        with (
            patch(
                f"{_MOD}.get_integration_target",
                new=AsyncMock(return_value=_subagent(managed_by="mcp", requires_auth=False)),
            ),
            patch(
                f"{_MOD}._activate_tools", new=AsyncMock(return_value=ActivatedTools(3, [], [], ""))
            ),
            patch(f"{_MOD}._activation_context", new=AsyncMock(return_value="")),
        ):
            call, run_cfg = self._invoke({"user_id": "u1"}, integration_id="deepwiki")
            result = await activate_integration.ainvoke(call, run_cfg)

        assert "3 tools" in self._text(result)

    @pytest.mark.parametrize(
        "activated",
        [
            ActivatedTools(40, [], [], ""),
            ActivatedTools(0, ["query_json"], [], ""),
            ActivatedTools(0, [], ["GMAIL_X"], ""),
        ],
        ids=["tools-only", "bound-only", "preloaded-only"],
    )
    async def test_anything_made_available_stamps_the_conversation(
        self, connected: AsyncMock, activated: ActivatedTools
    ) -> None:
        """Discovery searches activated namespaces, so a success that yields tools must stamp — otherwise retrieve_tools stays blind to them."""
        mark = AsyncMock()
        with (
            patch(f"{_MOD}._activate_tools", new=AsyncMock(return_value=activated)),
            patch(f"{_MOD}._activation_context", new=AsyncMock(return_value="")),
            patch(f"{_MOD}.mark_active", new=mark),
        ):
            call, run_cfg = self._invoke(
                {"user_id": "u1", "conversation_id": "c9"}, integration_id="gmail"
            )
            await activate_integration.ainvoke(call, run_cfg)

        mark.assert_awaited_once_with("c9", "gmail")

    async def test_empty_activation_does_not_stamp(self, connected: AsyncMock) -> None:
        """Nothing became available — stamping would add a fruitless namespace search to every later discovery call in the conversation."""
        mark = AsyncMock()
        with (
            patch(
                f"{_MOD}._activate_tools", new=AsyncMock(return_value=ActivatedTools(0, [], [], ""))
            ),
            patch(f"{_MOD}._activation_context", new=AsyncMock(return_value="")),
            patch(f"{_MOD}.mark_active", new=mark),
        ):
            call, run_cfg = self._invoke({"user_id": "u1"}, integration_id="todos")
            await activate_integration.ainvoke(call, run_cfg)

        mark.assert_not_awaited()

    async def test_missing_conversation_id_skips_stamp(self, connected: AsyncMock) -> None:
        mark = AsyncMock()
        async with captured_wide_event() as event:
            with (
                patch(
                    f"{_MOD}._activate_tools",
                    new=AsyncMock(return_value=ActivatedTools(40, [], ["GMAIL_X"], "DOCS")),
                ),
                patch(f"{_MOD}._activation_context", new=AsyncMock(return_value="")),
                patch(f"{_MOD}.mark_active", new=mark),
            ):
                call, run_cfg = self._invoke({"user_id": "u1"}, integration_id="gmail")
                result = await activate_integration.ainvoke(call, run_cfg)

        mark.assert_not_awaited()
        # The stamp is what makes "retrieve_tools searches gmail too" true —
        # without it the reply must not make that promise.
        assert "retrieve_tools searches gmail too" not in self._text(result)
        assert "exact tool names" in self._text(result)
        assert event["warnings"] == [
            {
                "msg": f"{LogTag.AGENT} Activation stamp skipped: no conversation_id",
                "integration": "gmail",
            }
        ]

    async def test_stamped_activation_promises_namespace_search(self, connected: AsyncMock) -> None:
        with (
            patch(
                f"{_MOD}._activate_tools",
                new=AsyncMock(return_value=ActivatedTools(40, [], ["GMAIL_X"], "DOCS")),
            ),
            patch(f"{_MOD}._activation_context", new=AsyncMock(return_value="")),
            patch(f"{_MOD}.mark_active", new=AsyncMock()),
        ):
            call, run_cfg = self._invoke(
                {"user_id": "u1", "conversation_id": "c9"}, integration_id="gmail"
            )
            result = await activate_integration.ainvoke(call, run_cfg)

        assert "retrieve_tools searches gmail too" in self._text(result)

    async def test_zero_tool_activation_does_not_point_at_retrieve_tools(
        self, connected: AsyncMock
    ) -> None:
        """Nothing registered — "use retrieve_tools" would send the model after tools that do not exist."""
        with (
            patch(
                f"{_MOD}._activate_tools", new=AsyncMock(return_value=ActivatedTools(0, [], [], ""))
            ),
            patch(f"{_MOD}._activation_context", new=AsyncMock(return_value="")),
            patch(f"{_MOD}.mark_active", new=AsyncMock()),
        ):
            call, run_cfg = self._invoke(
                {"user_id": "u1", "conversation_id": "c9"}, integration_id="todos"
            )
            result = await activate_integration.ainvoke(call, run_cfg)

        text = self._text(result)
        assert "0 tools" in text
        assert "Use retrieve_tools to bind" not in text


def test_tool_exports() -> None:
    assert integration_activation.tools == [integration_activation.activate_integration]


def test_another_tools_artifact_never_reads_as_an_activation() -> None:
    foreign = ToolMessage(
        content="offloaded",
        tool_call_id="c1",
        name="query_json",
        artifact={"activated_integration": ["not", "a", "string"]},
    )

    assert integration_activation.still_active([foreign], "gmail") is False


def test_only_registry_backed_integrations_are_registered() -> None:
    custom = CustomMcpSubagent(id="abc123", name="Wiki")
    gmail = _subagent()

    assert integration_activation._registry_backed(custom) is None
    assert integration_activation._registry_backed(gmail) is gmail
