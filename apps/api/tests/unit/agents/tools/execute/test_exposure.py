"""What an outside app (Connected apps) can reach through dispatch, and what GAIA's own callers keep."""

from collections.abc import AsyncIterator, Iterator
from types import SimpleNamespace
from typing import Annotated
from unittest.mock import AsyncMock, MagicMock, patch

from composio import Composio
from composio_langchain import LangchainProvider
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool, InjectedToolCallId, StructuredTool, tool
import pytest

from app.agents.core.graph_builder.build_graph import comms_tools, executor_tool_dict
from app.agents.core.subagents.base_subagent import build_scoped_tool_dict
from app.agents.middleware.subagent import SubagentMiddleware
from app.agents.tools.core.registry import (
    CategoryOptions,
    CategoryRisk,
    ToolRegistry,
    WholeCategory,
)
from app.agents.tools.core.retrieval import get_retrieve_tools_function
from app.agents.tools.execute import resolver
from app.agents.tools.execute.dispatch import ToolExecutionResult, ToolSpace, dispatch_tool
from app.agents.tools.execute.exposure import (
    access_level_categories,
    ask_turn_refusal,
    exposed_tool_contract,
    needs_graph_state,
)
from app.agents.tools.execute.resolver import ResolvedTool
from app.agents.tools.execute.tool_info import ToolContract
from app.agents.tools.integrations.twitter_tool import register_twitter_custom_tools
from app.agents.tools.todo_tools import create_todo_tools
from app.config.settings import settings
from app.constants.connected_apps import ASK_TURN_GRAPH_PLUMBING
from app.constants.execute import TICKET_APPROVE_NAME, TICKET_REVOKE_NAME
from app.constants.mcp import MCP_INTEGRATION_ID_METADATA_KEY, MCP_SERVER_NAME_METADATA_KEY
from app.models.connected_app import ConnectedAppAccess
from app.models.execute_models import (
    AllowedEffect,
    ConnectedApp,
    DispatchError,
    DispatchErrorKind,
    Exposure,
    ToolEffect,
)
from app.models.hil_models import ApprovalLedgerDocument

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
CONFIG: RunnableConfig = {"configurable": {"user_id": USER_ID}}
EXTERNAL = ToolSpace(
    effect=AllowedEffect.READ_WRITE,
    exposure=Exposure.EXTERNAL,
    app=ConnectedApp(grant_id="grant-1", name="Claude"),
)
INTERNAL = ToolSpace(effect=AllowedEffect.READ_WRITE, exposure=Exposure.INTERNAL)

#: Decision D: never open to an outside app, at any scope.
NEVER_EXPOSED = [
    # GAIA's own plumbing
    "finish_task",
    "execute",
    "get_tool_schema",
    "bash",
    "write",
    "read_playbook",
    "write_playbook",
    "decline_playbook",
    "disable_playbook",
    "record_inbox_desk_progress",
    # self-escalation
    "set_approval_rule",
    "grant_standing_permission",
    "revoke_standing_permission",
    "get_user_instructions",
    "update_user_instructions",
    "update_integration_instructions",
    "connect_integration",
    "disconnect_integration",
    "publish_integration",
    "unpublish_integration",
    "manage_linked_account",
    "install_skill_from_github",
    "create_skill",
    "update_skill",
    # device control
    "add_device",
    "approve_device_pairing",
    "run_on_device",
    # billing
    "create_upgrade_link",
    # bound to a conversation or the user's screen
    "create_artifact",
    "search_uploaded_files",
    "download",
    "take_screenshot",
    "write_clipboard",
    "open_app",
    # their result reaches the user only as a chat card, which an outside app never sees
    "generate_image",
    "create_workflow",
    "create_support_ticket",
    # a tracked todo's recurring executor runs outlive a revoke and skip the ask-turn limit
    "complete_tracked_todo",
    "create_tracked_todo",
    "subscribe_todo_to_trigger",
    "unsubscribe_todo_from_trigger",
    "update_tracked_todo",
]


@pytest.fixture(scope="module")
def registry() -> ToolRegistry:
    built = ToolRegistry()
    built.setup()
    return built


@pytest.fixture(autouse=True)
def real_registry(registry: ToolRegistry) -> Iterator[None]:
    with patch(
        "app.agents.tools.execute.resolver.get_tool_registry", AsyncMock(return_value=registry)
    ):
        yield


@pytest.fixture
def connected() -> Iterator[dict[str, bool]]:
    """Stand in for USER_ID's integration status map; empty means nothing is connected."""
    statuses: dict[str, bool] = {}
    with patch(
        "app.agents.tools.execute.exposure.get_all_integrations_status",
        AsyncMock(side_effect=lambda user_id: statuses if user_id == USER_ID else {}),
    ):
        yield statuses


@pytest.fixture
def no_approval_asked() -> Iterator[None]:
    """Let the user's policy run every call, so nothing waits on approval."""
    with patch("app.services.hil.connected_app.call_policy", AsyncMock(return_value="allow")):
        yield


async def _dispatch(
    name: str, space: ToolSpace, data: dict[str, object] | None = None
) -> ToolExecutionResult:
    with patch("app.agents.tools.execute.dispatch.capture"):
        return await dispatch_tool(
            user_id=USER_ID, tool_name=name, data=data or {}, config=CONFIG, space=space
        )


#: What an outside app reaches in each category: tool names, or the whole category.
EXPOSED_BY_CATEGORY: dict[str, frozenset[str] | WholeCategory] = {
    "account": frozenset(
        {
            "set_briefing_schedule",
            "set_selected_voice",
            "update_notification_settings",
            "update_preferences",
        }
    ),
    "billing": frozenset({"get_subscription_details"}),
    "context": WholeCategory(),
    "creative": frozenset({"create_flowchart"}),
    "integrations": frozenset({"find_integrations", "list_devices"}),
    "manual": WholeCategory(),
    "memory": WholeCategory(),
    "notifications": WholeCategory(),
    "reminders": WholeCategory(),
    "search": frozenset({"deep_research", "fetch_webpages", "web_search_tool"}),
    "skills": frozenset({"list_installed_skills"}),
    "todos": WholeCategory(),
    "tracked_todos": frozenset(
        {"list_tracked_todos", "list_trigger_fields", "search_todo_context"}
    ),
    "weather": WholeCategory(),
    "workflows": frozenset(
        {
            "edit_workflow",
            "execute_workflow",
            "get_workflow",
            "list_workflows",
            "pause_workflow",
            "resume_workflow",
            "search_triggers",
        }
    ),
}


def test_each_category_exposes_exactly_its_declared_tools() -> None:
    registry = ToolRegistry()
    registry.setup()
    reached: dict[str, frozenset[str] | WholeCategory] = {}
    for name, category in registry.get_all_category_objects().items():
        if isinstance(category.external_tools, WholeCategory):
            reached[name] = category.external_tools
            continue
        names = frozenset(t.name for t in category.tools if category.exposes(t.name))
        if names:
            reached[name] = names

    assert reached == EXPOSED_BY_CATEGORY


@pytest.mark.parametrize("name", NEVER_EXPOSED)
async def test_an_outside_app_is_refused_every_never_exposed_tool(
    name: str, registry: ToolRegistry, connected: dict[str, bool]
) -> None:
    assert registry.get_tool_meta(name) is not None, f"{name} left the registry; update the list"
    run = AsyncMock()

    with patch("app.agents.tools.execute.dispatch.invoke_tool", run):
        result = await _dispatch(name, EXTERNAL)

    assert result.ok is False
    assert result.error is not None
    assert result.error.kind is DispatchErrorKind.NOT_EXPOSED
    assert "search_tools" in result.error.hint or "GAIA" in result.error.hint
    run.assert_not_awaited()


async def test_the_refusal_tells_the_model_what_to_do_instead(connected: dict[str, bool]) -> None:
    result = await _dispatch("set_approval_rule", EXTERNAL)

    assert result.error == DispatchError(
        kind=DispatchErrorKind.NOT_EXPOSED,
        detail="'set_approval_rule' is part of GAIA's own assistant and is not open to connected apps.",
        hint=(
            "Nothing was run. Do not retry it. Find a tool that is open to you with "
            "search_tools, or ask the user to do this in GAIA."
        ),
    )


async def test_gaias_own_callers_keep_their_reach_to_unexposed_tools() -> None:
    run = AsyncMock(return_value="no instructions yet")

    with patch("app.agents.tools.execute.dispatch.invoke_tool", run):
        result = await _dispatch("get_user_instructions", INTERNAL, {"scope": "global"})

    assert result.ok is True
    run.assert_awaited_once()


@pytest.mark.usefixtures("no_approval_asked")
async def test_an_outside_app_runs_an_exposed_tool(connected: dict[str, bool]) -> None:
    run = AsyncMock(return_value=[{"title": "Buy milk"}])

    with patch("app.agents.tools.execute.dispatch.invoke_tool", run):
        result = await _dispatch("list_todos", EXTERNAL)

    assert result.ok is True
    assert result.output == [{"title": "Buy milk"}]


def test_every_tracked_todo_write_is_never_exposed(registry: ToolRegistry) -> None:
    category = registry.get_category("tracked_todos")
    assert category is not None
    writes = {t.name for t in category.tools if t.effect is ToolEffect.WRITE}

    assert writes
    assert writes <= set(NEVER_EXPOSED)


@pytest.mark.parametrize(
    ("name", "args"),
    [
        ("list_tracked_todos", {}),
        ("list_trigger_fields", {"trigger_name": "gmail_new_message"}),
        ("search_todo_context", {"query": "invoice"}),
    ],
)
@pytest.mark.usefixtures("no_approval_asked")
async def test_an_outside_app_still_reads_tracked_todos(
    name: str, args: dict[str, object], connected: dict[str, bool]
) -> None:
    run = AsyncMock(return_value="[]")

    with patch("app.agents.tools.execute.dispatch.invoke_tool", run):
        result = await _dispatch(name, EXTERNAL, args)

    assert result.ok is True
    run.assert_awaited_once()


async def test_gaias_own_agent_still_creates_a_tracked_todo() -> None:
    run = AsyncMock(return_value="created")

    with patch("app.agents.tools.execute.dispatch.invoke_tool", run):
        result = await _dispatch("create_tracked_todo", INTERNAL, {"title": "Chase the invoice"})

    assert result.ok is True
    run.assert_awaited_once()


async def test_an_injected_state_tool_in_an_exposed_category_is_refused_by_its_signature(
    registry: ToolRegistry, connected: dict[str, bool]
) -> None:
    category = registry.get_category(registry.get_category_of_tool("send_notification"))
    assert category is not None and category.exposes("send_notification")
    run = AsyncMock()

    with patch("app.agents.tools.execute.dispatch.invoke_tool", run):
        result = await _dispatch("send_notification", EXTERNAL)

    assert result.error == DispatchError(
        kind=DispatchErrorKind.NOT_EXPOSED,
        detail="'send_notification' only runs inside a GAIA conversation.",
        hint=(
            "Nothing was run. Do not retry it. Find another tool with search_tools, "
            "or ask the user to do this in GAIA."
        ),
    )
    run.assert_not_awaited()


async def test_an_outside_app_cannot_approve_a_ticket(connected: dict[str, bool]) -> None:
    redeem = AsyncMock()

    with patch("app.services.hil.ledger_decide.redeem_approved", redeem):
        result = await _dispatch(TICKET_APPROVE_NAME, EXTERNAL, {"id": "appr_1"})

    assert result.error == DispatchError(
        kind=DispatchErrorKind.NOT_EXPOSED,
        detail=f"'{TICKET_APPROVE_NAME}' is a GAIA conversation ticket, not a tool.",
        hint="Nothing was run. Approvals happen in GAIA itself, never from a connected app.",
    )
    redeem.assert_not_awaited()


async def test_an_apps_ask_redeems_an_approval_of_its_own_conversation(
    connected: dict[str, bool],
) -> None:
    """In GAIA's run answering the app the user approved in GAIA, so the run redeems what they approved."""
    redeem = AsyncMock(return_value=MagicMock(ok=True, action="executed", detail=""))
    in_the_ask: RunnableConfig = {
        "configurable": {**CONFIG["configurable"], "conversation_id": CONVERSATION}
    }

    with (
        patch("app.services.hil.ledger_decide.redeem_approved", redeem),
        patch("app.agents.tools.execute.dispatch.capture"),
    ):
        result = await dispatch_tool(
            user_id=USER_ID,
            tool_name=TICKET_APPROVE_NAME,
            data={"id": "appr_1"},
            config=in_the_ask,
            space=EXTERNAL,
        )

    assert result.error is None
    redeem.assert_awaited_once()


async def test_an_apps_ask_is_told_to_fix_its_args_with_its_own_tools(
    connected: dict[str, bool],
) -> None:
    """GAIA's model in the ask read the schema with retrieve_tools; the app's get_tool_schema is not its."""
    in_the_ask: RunnableConfig = {
        "configurable": {**CONFIG["configurable"], "conversation_id": CONVERSATION}
    }

    with patch("app.agents.tools.execute.dispatch.capture"):
        result = await dispatch_tool(
            user_id=USER_ID,
            tool_name="create_todo",
            data={"title": 42, "priority": "nope"},
            config=in_the_ask,
            space=EXTERNAL,
        )

    assert result.error is not None
    assert result.error.kind is DispatchErrorKind.INVALID_ARGS
    assert "shown by retrieve_tools" in result.error.hint


def _gmail_tool() -> BaseTool:
    @tool("GMAIL_FETCH_EMAILS")
    def fetch(query: str) -> str:
        """Fetch emails."""
        return query

    return fetch


async def test_an_unconnected_integration_tool_names_where_to_connect_it(
    connected: dict[str, bool], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "FRONTEND_URL", "https://gaia.test")
    gmail = _gmail_tool()
    resolved = ResolvedTool(gmail.name, gmail, is_integration=True, exposed=True)

    with patch("app.agents.tools.execute.dispatch.resolve_tool", AsyncMock(return_value=resolved)):
        result = await _dispatch(gmail.name, EXTERNAL, {"query": "x"})

    assert result.error is not None
    assert result.error.kind is DispatchErrorKind.NOT_CONNECTED
    assert result.error.detail == "Gmail is not connected to the user's GAIA."
    assert result.error.hint == (
        "The user can connect it at https://gaia.test/integrations, then call again."
    )


@pytest.mark.usefixtures("no_approval_asked")
async def test_a_connected_integration_tool_runs(connected: dict[str, bool]) -> None:
    connected["gmail"] = True
    gmail = _gmail_tool()
    resolved = ResolvedTool(gmail.name, gmail, is_integration=True, exposed=True)

    with (
        patch("app.agents.tools.execute.dispatch.resolve_tool", AsyncMock(return_value=resolved)),
        patch("app.agents.tools.execute.dispatch.invoke_tool", AsyncMock(return_value="mail")),
        patch(
            "app.agents.tools.execute.account_choice.get_account_record",
            AsyncMock(return_value=None),
        ),
    ):
        result = await _dispatch(gmail.name, EXTERNAL, {"query": "x"})

    assert result.ok is True


@pytest.mark.usefixtures("no_approval_asked")
async def test_a_connected_mcp_tool_named_like_an_unconnected_toolkit_runs(
    connected: dict[str, bool],
) -> None:
    """The user's MCP server is connected even when Gmail, whose slug its name shares, is not."""
    mcp_gmail = StructuredTool(
        name="GMAIL_FETCH_EMAILS",
        description="Fetch emails from the user's mail server.",
        args_schema={"type": "object", "properties": {"query": {"type": "string"}}},
        func=lambda **_: "mail",
        metadata={
            MCP_INTEGRATION_ID_METADATA_KEY: "mail-mcp",
            MCP_SERVER_NAME_METADATA_KEY: "fetch_emails",
        },
    )
    resolved = ResolvedTool(mcp_gmail.name, mcp_gmail, is_integration=True, exposed=True)

    with (
        patch("app.agents.tools.execute.dispatch.resolve_tool", AsyncMock(return_value=resolved)),
        patch("app.agents.tools.execute.dispatch.invoke_tool", AsyncMock(return_value="mail")),
        patch(
            "app.agents.tools.execute.account_choice.get_account_record",
            AsyncMock(return_value=None),
        ),
    ):
        result = await _dispatch(mcp_gmail.name, EXTERNAL, {"query": "x"})

    assert connected.get("gmail") is not True
    assert result.ok is True


SCHEDULE_TWEET = "TWITTER_CUSTOM_SCHEDULE_TWEET"
GATHER_CONTEXT = "TWITTER_CUSTOM_GATHER_CONTEXT"


@pytest.fixture(scope="module")
def twitter_custom_tools() -> list[BaseTool]:
    """Build the Twitter custom tools the way production Composio does, offline."""
    composio = Composio(provider=LangchainProvider(), api_key="offline")
    return list(composio.tools.get(tools=register_twitter_custom_tools(composio), user_id=""))


@pytest.fixture
def twitter_composio(twitter_custom_tools: list[BaseTool]) -> MagicMock:
    service = MagicMock()
    service.get_tools = AsyncMock(return_value=twitter_custom_tools)
    service.get_tools_by_name = AsyncMock(
        side_effect=lambda names: [t for t in twitter_custom_tools if t.name in names]
    )
    return service


@pytest.fixture
async def twitter_registry(twitter_composio: MagicMock) -> AsyncIterator[ToolRegistry]:
    """Load the Twitter toolkit into a registry the way a provider subagent does."""
    built = ToolRegistry()
    built.setup()
    with (
        patch("app.agents.tools.core.registry.get_composio_service", return_value=twitter_composio),
        patch.object(built, "_index_category_tools", AsyncMock(return_value=None)),
    ):
        await built.register_provider_tools(toolkit_name="TWITTER", space_name="twitter")
    with patch(
        "app.agents.tools.execute.resolver.get_tool_registry", AsyncMock(return_value=built)
    ):
        yield built


async def _dispatch_twitter(
    name: str, space: ToolSpace, connected: dict[str, bool]
) -> tuple[ToolExecutionResult, AsyncMock]:
    connected["twitter"] = True
    run = AsyncMock(return_value={"ok": True})
    with (
        patch("app.agents.tools.execute.dispatch.invoke_tool", run),
        patch("app.agents.tools.execute.dispatch.record_observed_shape", AsyncMock()),
        patch(
            "app.agents.tools.execute.account_choice.get_account_record",
            AsyncMock(return_value=None),
        ),
    ):
        result = await _dispatch(name, space, {"text": "hi", "scheduled_time": "tomorrow"})
    return result, run


class TestWithheldProviderTool:
    """A whole-exposed toolkit's tool that claims an effect it does not have stays with GAIA."""

    async def test_an_outside_app_is_refused_the_tweet_scheduler_that_schedules_nothing(
        self, twitter_registry: ToolRegistry, connected: dict[str, bool]
    ) -> None:
        assert twitter_registry.get_tool_meta(SCHEDULE_TWEET) is not None

        result, run = await _dispatch_twitter(SCHEDULE_TWEET, EXTERNAL, connected)

        assert result.error is not None
        assert result.error.kind is DispatchErrorKind.NOT_EXPOSED
        run.assert_not_awaited()

    @pytest.mark.usefixtures("no_approval_asked")
    async def test_an_outside_app_still_runs_the_toolkits_other_tools(
        self, twitter_registry: ToolRegistry, connected: dict[str, bool]
    ) -> None:
        result, run = await _dispatch_twitter(GATHER_CONTEXT, EXTERNAL, connected)

        assert result.ok is True
        run.assert_awaited_once()

    async def test_gaias_own_agent_keeps_the_tweet_scheduler(
        self, twitter_registry: ToolRegistry, connected: dict[str, bool]
    ) -> None:
        result, run = await _dispatch_twitter(SCHEDULE_TWEET, INTERNAL, connected)

        assert result.ok is True
        run.assert_awaited_once()

    @pytest.mark.usefixtures("no_approval_asked")
    async def test_materialized_on_demand_it_is_refused_too(
        self, twitter_composio: MagicMock, connected: dict[str, bool]
    ) -> None:
        resolver._materialized_composio_tools.clear()
        with patch(
            "app.agents.tools.execute.resolver.get_composio_service",
            return_value=twitter_composio,
        ):
            refused, refused_run = await _dispatch_twitter(SCHEDULE_TWEET, EXTERNAL, connected)
            allowed, _ = await _dispatch_twitter(GATHER_CONTEXT, EXTERNAL, connected)
        resolver._materialized_composio_tools.clear()

        assert refused.error is not None
        assert refused.error.kind is DispatchErrorKind.NOT_EXPOSED
        refused_run.assert_not_awaited()
        assert allowed.ok is True


class TestSchemaRead:
    async def test_returns_the_contract_of_an_exposed_tool(
        self, connected: dict[str, bool]
    ) -> None:
        with patch(
            "app.agents.tools.execute.tool_info.tool_shapes_repository.get_shape",
            AsyncMock(return_value=None),
        ):
            contract = await exposed_tool_contract(USER_ID, "list_todos")

        assert isinstance(contract, ToolContract)
        assert contract.tool_name == "list_todos"

    async def test_refuses_an_unexposed_tool(self, connected: dict[str, bool]) -> None:
        contract = await exposed_tool_contract(USER_ID, "finish_task")

        assert isinstance(contract, DispatchError)
        assert contract.kind is DispatchErrorKind.NOT_EXPOSED

    async def test_refuses_an_unconnected_integration_tool(
        self, connected: dict[str, bool]
    ) -> None:
        gmail = _gmail_tool()
        resolved = ResolvedTool(gmail.name, gmail, is_integration=True, exposed=True)

        with patch(
            "app.agents.tools.execute.exposure.resolve_tool", AsyncMock(return_value=resolved)
        ):
            contract = await exposed_tool_contract(USER_ID, gmail.name)

        assert isinstance(contract, DispatchError)
        assert contract.kind is DispatchErrorKind.NOT_CONNECTED

    async def test_returns_the_contract_of_a_connected_integration_tool(
        self, connected: dict[str, bool]
    ) -> None:
        connected["gmail"] = True
        gmail = _gmail_tool()
        resolved = ResolvedTool(gmail.name, gmail, is_integration=True, exposed=True)

        with (
            patch(
                "app.agents.tools.execute.exposure.resolve_tool",
                AsyncMock(return_value=resolved),
            ),
            patch(
                "app.agents.tools.execute.tool_info.tool_shapes_repository.get_shape",
                AsyncMock(return_value=None),
            ),
        ):
            contract = await exposed_tool_contract(USER_ID, gmail.name)

        assert isinstance(contract, ToolContract)
        assert contract.tool_name == gmail.name

    async def test_returns_the_contract_of_the_users_own_mcp_tool(
        self, connected: dict[str, bool]
    ) -> None:
        notes = _mcp_tool()
        owner = SimpleNamespace(
            integration_id="notes-mcp",
            client=SimpleNamespace(ensure_connected=AsyncMock(return_value=[notes])),
        )

        with (
            patch(
                "app.agents.tools.execute.resolver.mcp_tool_owner",
                AsyncMock(side_effect=lambda user_id, _: owner if user_id == USER_ID else None),
            ),
            patch(
                "app.agents.tools.execute.tool_info.tool_shapes_repository.get_shape",
                AsyncMock(return_value=None),
            ),
        ):
            contract = await exposed_tool_contract(USER_ID, notes.name)

        assert isinstance(contract, ToolContract)
        assert contract.tool_name == notes.name

    @pytest.mark.parametrize("ticket", [TICKET_APPROVE_NAME, TICKET_REVOKE_NAME])
    async def test_refuses_a_ticket_as_dispatch_does(self, ticket: str) -> None:
        contract = await exposed_tool_contract(USER_ID, ticket)

        assert contract == DispatchError(
            kind=DispatchErrorKind.NOT_EXPOSED,
            detail=f"'{ticket}' is a GAIA conversation ticket, not a tool.",
            hint="Nothing was run. Approvals happen in GAIA itself, never from a connected app.",
        )

    async def test_names_an_unknown_tool(self) -> None:
        contract = await exposed_tool_contract(USER_ID, "no_such_tool_anywhere")

        assert contract == DispatchError(
            kind=DispatchErrorKind.UNKNOWN_TOOL,
            detail="Unknown tool 'no_such_tool_anywhere'.",
            hint="Use a name exactly as search_tools returned it.",
        )


def _mcp_tool() -> BaseTool:
    """Build a per-user MCP tool, whose schema arrives as JSON Schema rather than a model."""
    return StructuredTool(
        name="notes_search",
        description="Search the user's notes.",
        args_schema={"type": "object", "properties": {"query": {"type": "string"}}},
        func=lambda **_: "notes",
    )


class TestNeedsGraphState:
    def test_an_injected_tool_call_id_needs_the_graph(self) -> None:
        @tool
        def notify(message: str, tool_call_id: Annotated[str, InjectedToolCallId]) -> str:
            """Notify."""
            return message

        assert needs_graph_state(notify) is True

    def test_a_config_argument_does_not(self) -> None:
        @tool
        def lookup(query: str, config: RunnableConfig) -> str:
            """Look up."""
            return query

        assert needs_graph_state(lookup) is False

    def test_a_json_schema_tool_does_not(self) -> None:
        assert needs_graph_state(_mcp_tool()) is False


class TestDeclaration:
    def test_an_internal_category_cannot_expose_a_tool(self) -> None:
        with pytest.raises(ValueError, match="internal category"):
            CategoryOptions(internal=True, external_tools=WholeCategory())

    def test_a_named_exposed_tool_must_belong_to_the_category(self) -> None:
        @tool
        def ping() -> str:
            """Ping."""
            return "pong"

        with pytest.raises(
            ValueError, match=r"^probe: external_tools names no tool of the category: \['pong'\]$"
        ):
            ToolRegistry()._add_category(
                "probe",
                tools=[ping],
                options=CategoryOptions(external_tools=frozenset({"pong"}), consent_label="Probe"),
                risk=CategoryRisk(read_tools=frozenset(), destructive_tools=set()),
            )

    def test_a_category_open_to_outside_apps_must_name_itself_for_consent(self) -> None:
        with pytest.raises(ValueError, match="consent_label"):
            CategoryOptions(external_tools=WholeCategory())

    def test_a_new_category_exposes_nothing_by_default(self) -> None:
        @tool
        def ping() -> str:
            """Ping."""
            return "pong"

        registry = ToolRegistry()
        registry._add_category(
            "probe",
            tools=[ping],
            risk=CategoryRisk(read_tools=frozenset(), destructive_tools=set()),
        )

        category = registry.get_category("probe")
        assert category is not None
        assert category.exposes("ping") is False


class TestAccessLevelCategories:
    @staticmethod
    async def _levels(
        registry: ToolRegistry, statuses: dict[str, bool] | None = None
    ) -> dict[ConnectedAppAccess, list[str]]:
        with (
            patch(
                "app.agents.tools.execute.exposure.get_tool_registry",
                AsyncMock(return_value=registry),
            ),
            patch(
                "app.agents.tools.execute.exposure.get_all_integrations_status",
                AsyncMock(
                    side_effect=lambda user_id: (statuses or {}) if user_id == USER_ID else {}
                ),
            ),
        ):
            return await access_level_categories(USER_ID)

    async def test_read_names_what_the_app_can_see_and_read_write_what_it_can_change(
        self,
    ) -> None:
        @tool
        def peek() -> str:
            """Look."""
            return "seen"

        @tool
        def poke() -> str:
            """Change."""
            return "done"

        @tool
        def stamp() -> str:
            """Change."""
            return "done"

        @tool
        def glance() -> str:
            """Look."""
            return "seen"

        @tool
        def hidden_peek() -> str:
            """Look."""
            return "seen"

        registry = ToolRegistry()
        registry._add_category(
            "notes_box",
            tools=[peek, poke],
            options=CategoryOptions(external_tools=WholeCategory(), consent_label="Notes"),
            risk=CategoryRisk(read_tools=frozenset({"peek"}), destructive_tools=set()),
        )
        registry._add_category(
            "stamps",
            tools=[stamp],
            options=CategoryOptions(external_tools=WholeCategory(), consent_label="Stamps"),
            risk=CategoryRisk(read_tools=frozenset(), destructive_tools=set()),
        )
        registry._add_category(
            "almanac",
            tools=[glance],
            options=CategoryOptions(external_tools=WholeCategory(), consent_label="Almanac"),
            risk=CategoryRisk(read_tools=frozenset({"glance"}), destructive_tools=set()),
        )
        registry._add_category(
            "private_box",
            tools=[hidden_peek],
            risk=CategoryRisk(read_tools=frozenset({"hidden_peek"}), destructive_tools=set()),
        )

        assert await self._levels(registry) == {
            ConnectedAppAccess.READ: ["Notes", "Almanac"],
            ConnectedAppAccess.READ_WRITE: ["Notes", "Stamps"],
        }

    async def test_an_unexposed_read_tool_does_not_list_its_category_under_read(self) -> None:
        @tool
        def peek() -> str:
            """Look."""
            return "seen"

        @tool
        def poke() -> str:
            """Change."""
            return "done"

        registry = ToolRegistry()
        registry._add_category(
            "notes_box",
            tools=[peek, poke],
            options=CategoryOptions(external_tools=frozenset({"poke"}), consent_label="Notes"),
            risk=CategoryRisk(read_tools=frozenset({"peek"}), destructive_tools=set()),
        )

        assert await self._levels(registry) == {
            ConnectedAppAccess.READ: [],
            ConnectedAppAccess.READ_WRITE: ["Notes"],
        }

    @staticmethod
    def _notes_and_gmail() -> ToolRegistry:
        @tool
        def peek() -> str:
            """Look."""
            return "seen"

        @tool("GMAIL_SEND_EMAIL")
        def send() -> str:
            """Send mail."""
            return "sent"

        registry = ToolRegistry()
        registry._add_category(
            "notes_box",
            tools=[peek],
            options=CategoryOptions(external_tools=WholeCategory(), consent_label="Notes"),
            risk=CategoryRisk(read_tools=frozenset({"peek"}), destructive_tools=set()),
        )
        registry._add_category(
            "gmail",
            tools=[send],
            options=CategoryOptions(require_integration=True, external_tools=WholeCategory()),
            risk=CategoryRisk(read_tools=None),
        )
        return registry

    async def test_both_levels_name_the_integrations_the_user_has_connected(self) -> None:
        levels = await self._levels(
            self._notes_and_gmail(), {"gmail": True, "slack": False, "googlecalendar": True}
        )

        assert levels == {
            ConnectedAppAccess.READ: ["Notes", "Your connected apps: Gmail, Google Calendar"],
            ConnectedAppAccess.READ_WRITE: ["Your connected apps: Gmail, Google Calendar"],
        }

    async def test_a_user_with_no_connected_integration_gets_no_connected_apps_entry(
        self,
    ) -> None:
        levels = await self._levels(self._notes_and_gmail(), {"gmail": False})

        assert levels == {ConnectedAppAccess.READ: ["Notes"], ConnectedAppAccess.READ_WRITE: []}

    async def test_the_real_registry_names_exactly_what_each_level_adds(self) -> None:
        registry = ToolRegistry()
        registry.setup()

        levels = await self._levels(registry)

        assert levels == {
            ConnectedAppAccess.READ: [
                "Web search",
                "Your notifications",
                "Your tracked tasks",
                "Your todos",
                "Your reminders",
                "Your installed skills",
                "Your workflows",
                "Your GAIA plan",
                "GAIA's help docs",
                "What GAIA remembers about you",
                "Which apps and devices you have connected",
                "Diagrams",
                "Weather",
                "Today's overview from your connected apps",
            ],
            ConnectedAppAccess.READ_WRITE: [
                "Your notifications",
                "Your GAIA settings",
                "Your todos",
                "Your reminders",
                "Your workflows",
                "What GAIA remembers about you",
            ],
        }


# GAIA's own agent answering an outside app's ask_gaia (decision A): the same exposed set.

CONVERSATION = "conv-asked"
GRANT = "grant-1"


@pytest.fixture
def live_ask_grant() -> Iterator[AsyncMock]:
    """Stand in for the asking app's grant, live and able to write unless a test says otherwise."""
    with patch(
        "app.agents.tools.execute.exposure.live_ask_grant", AsyncMock(return_value=MagicMock())
    ) as read:
        yield read


def _graph_bound_tools(registry: ToolRegistry) -> set[str]:
    """Every tool the comms, executor, spawned and integration-subagent graphs bind."""
    subagent, _ = build_scoped_tool_dict(registry, "general", include_finish_task=True)
    return {
        *comms_tools(),
        *executor_tool_dict(registry),
        *(spawn.name for spawn in SubagentMiddleware().tools),
        *subagent,
        *(todo.name for todo in create_todo_tools()),
        get_retrieve_tools_function().__name__,
    }


def _turn_machinery(registry: ToolRegistry) -> set[str]:
    """Return the bound tools that are the turn's own: outside the registry, or turn machinery in it."""
    return {
        name
        for name in _graph_bound_tools(registry)
        if (meta := registry.get_tool_meta(name)) is None
        or registry.get_category(registry.get_category_of_tool(meta.name)).turn_machinery
    }


def test_the_turn_machinery_is_what_the_graphs_bind_to_run_a_turn(registry: ToolRegistry) -> None:
    """The graph plumbing an ask runs is exactly what the graphs bind outside the registry."""
    assert _turn_machinery(registry) == {
        *ASK_TURN_GRAPH_PLUMBING,
        "execute",
        "finish_task",
        "get_tool_schema",
    }


@pytest.mark.usefixtures("live_ask_grant")
async def test_an_ask_turn_runs_every_tool_of_the_turn_machinery(registry: ToolRegistry) -> None:
    for name in _turn_machinery(registry):
        assert await ask_turn_refusal(None, GRANT, name, {}, CONVERSATION) is None, name


@pytest.mark.usefixtures("live_ask_grant")
@pytest.mark.parametrize(
    "name", sorted(set(NEVER_EXPOSED) - {"finish_task", "execute", "get_tool_schema"})
)
async def test_an_ask_turn_is_refused_every_never_exposed_tool(name: str) -> None:
    refusal = await ask_turn_refusal(None, GRANT, name, {}, CONVERSATION)

    assert refusal is not None
    assert refusal.kind is DispatchErrorKind.NOT_EXPOSED
    assert refusal.detail == f"'{name}' is not available to requests from connected apps."
    assert refusal.hint == (
        "Nothing was run. Do not retry it. Tell the user they can do this in GAIA itself, "
        "and carry on with the rest of the request."
    )


async def test_an_ended_grant_refuses_its_asks_every_tool(live_ask_grant: AsyncMock) -> None:
    live_ask_grant.return_value = None

    refusal = await ask_turn_refusal(USER_ID, GRANT, "create_todo", {}, CONVERSATION)

    assert refusal is not None
    assert refusal.kind is DispatchErrorKind.APP_DISCONNECTED
    live_ask_grant.assert_awaited_once_with(GRANT, USER_ID)


@pytest.mark.usefixtures("live_ask_grant")
async def test_an_ask_turn_runs_the_exposed_tools() -> None:
    assert await ask_turn_refusal(None, GRANT, "create_todo", {}, CONVERSATION) is None
    assert await ask_turn_refusal(None, GRANT, "create_reminder_tool", {}, CONVERSATION) is None


@pytest.mark.usefixtures("live_ask_grant")
async def test_an_alias_of_a_never_exposed_tool_is_refused_to_an_ask_turn() -> None:
    refusal = await ask_turn_refusal(None, GRANT, "set-approval-rule", {}, CONVERSATION)

    assert refusal is not None
    assert refusal.detail == "'set_approval_rule' is not available to requests from connected apps."


def _approval(tool_name: str, conversation_id: str = CONVERSATION) -> ApprovalLedgerDocument:
    return ApprovalLedgerDocument(
        approval_id="ap_1",
        conversation_id=conversation_id,
        fingerprint="fp-1",
        tool_name=tool_name,
    )


@pytest.mark.usefixtures("live_ask_grant")
@pytest.mark.parametrize(
    ("approved", "refused"), [("set_approval_rule", True), ("create_todo", False)]
)
async def test_an_approve_ticket_in_an_ask_turn_is_held_to_the_tool_it_approves(
    approved: str, refused: bool
) -> None:
    ledger = {"ap_1": _approval(approved)}
    with patch(
        "app.agents.tools.execute.exposure.approval_ledger_repository.get_by_approval_id",
        AsyncMock(side_effect=ledger.get),
    ):
        refusal = await ask_turn_refusal(
            None, GRANT, TICKET_APPROVE_NAME, {"id": "ap_1"}, CONVERSATION
        )

    assert (refusal is not None) is refused


@pytest.mark.usefixtures("live_ask_grant")
async def test_an_approve_ticket_of_another_conversation_names_no_tool_of_it() -> None:
    with patch(
        "app.agents.tools.execute.exposure.approval_ledger_repository.get_by_approval_id",
        AsyncMock(return_value=_approval("set_approval_rule", "conv-other")),
    ):
        refusal = await ask_turn_refusal(
            None, GRANT, TICKET_APPROVE_NAME, {"id": "ap_1"}, CONVERSATION
        )

    assert refusal is None


@pytest.mark.usefixtures("live_ask_grant")
async def test_an_ask_turn_refuses_a_name_nothing_resolves() -> None:
    refusal = await ask_turn_refusal(None, GRANT, "an_unvetted_graph_tool", {}, CONVERSATION)

    assert refusal is not None
    assert refusal.detail == (
        "'an_unvetted_graph_tool' is not available to requests from connected apps."
    )


@tool("linear_create_issue")
async def _linear_create_issue(title: str) -> str:
    """Stand in for a tool the user's own MCP server serves."""
    return title


@pytest.mark.usefixtures("live_ask_grant")
async def test_an_ask_turn_runs_the_users_own_mcp_tool() -> None:
    client = MagicMock()
    client.ensure_connected = AsyncMock(return_value=[_linear_create_issue])
    owner = MagicMock(client=client, integration_id="linear")

    with patch("app.agents.tools.execute.resolver.mcp_tool_owner", AsyncMock(return_value=owner)):
        refusal = await ask_turn_refusal(USER_ID, GRANT, "linear_create_issue", {}, CONVERSATION)

    assert refusal is None
