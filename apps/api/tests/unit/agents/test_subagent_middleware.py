"""Tests for app/agents/middleware/subagent.py — SubagentMiddleware."""

from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import BaseTool
import pytest

from app.agents.core.subagents.subagent_runner import subagent_row_id
from tests.helpers import last_await

MODULE = "app.agents.middleware.subagent"
ACTIVATION = "app.agents.core.subagents.integration_activation"
DELEGATION = "app.agents.core.subagents.delegation"

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


#: The parent's thread as the spawning step sees it: the message that asked is the newest.
_ASKED = [AIMessage(content="", id="m1")]


def _make_middleware(**kwargs):
    """Create SubagentMiddleware with default test wiring."""
    from app.agents.middleware.subagent import SubagentMiddleware, SubagentMiddlewareConfig

    defaults: dict[str, Any] = {
        "llm": None,
        "available_tools": [],
        "tool_registry": None,
        "max_turns": 5,
    }
    defaults.update(kwargs)
    return SubagentMiddleware(SubagentMiddlewareConfig(**defaults))


def _ready_middleware(**kwargs):
    """Middleware wired far enough to actually run a spawn."""
    mw = _make_middleware(llm=MagicMock(), spawn_middleware_factory=lambda space: [], **kwargs)
    mw.set_spawn_graph_provider(AsyncMock(return_value=MagicMock()))
    return mw


def _make_tool(name: str) -> MagicMock:
    """Create a mock BaseTool."""
    tool = MagicMock(spec=BaseTool)
    tool.name = name
    tool.ainvoke = AsyncMock(return_value=f"{name} result")
    return tool


def _make_config(user_id: str = "u1") -> dict:
    return {"configurable": {"user_id": user_id}}


def _make_spawn_config(**configurable) -> dict:
    return {
        "configurable": {
            "user_id": "u1",
            "conversation_id": "conv-1",
            "email": "u1@example.com",
            "user_name": "Ada",
            **configurable,
        }
    }


def _done(text: str):
    from app.agents.core.subagents.subagent_runner import SubagentOutcome

    return SubagentOutcome(text=text)


@contextmanager
def _spawn_harness(outcomes):
    """Patch only the edges of a spawn (stream context, memory retrieval, graph runner); rest stays real."""
    writer = MagicMock()
    execute = AsyncMock(side_effect=outcomes)
    registry = MagicMock(claim=AsyncMock(return_value=True), deregister=AsyncMock())
    with (
        patch(f"{MODULE}.build_initial_messages", new=AsyncMock(return_value=[])),
        patch(f"{DELEGATION}.current_stream_writer", return_value=writer),
        patch(f"{DELEGATION}.execute_subagent_stream", new=execute),
        patch(f"{DELEGATION}.thread_messages", new=AsyncMock(return_value=[])),
        patch(f"{DELEGATION}.RunningSubagents", return_value=registry),
    ):
        yield SimpleNamespace(writer=writer, execute=execute, registry=registry)


@contextmanager
def _context_harness(spawn_configurable=None):
    """Capture what _build_context hands the two config builders, using real keyword-only signatures, not AsyncMock."""
    captured = SimpleNamespace()
    captured.spawn_config = {"configurable": dict(spawn_configurable or {"user_id": "spawned-u1"})}

    async def build_agent_config(*, identity, lane=None, thread=None, turn=None, tracing=None):
        captured.identity = identity
        captured.lane = lane
        captured.thread = thread
        captured.turn = turn
        return captured.spawn_config

    async def build_initial_messages(*, system_message, agent_name, task, seed):
        captured.system_message = system_message
        captured.agent_name = agent_name
        captured.task = task
        captured.seed = seed
        return ["seeded"]

    with (
        patch(f"{MODULE}.build_agent_config", new=build_agent_config),
        patch(f"{MODULE}.build_initial_messages", new=build_initial_messages),
    ):
        yield captured


def _start_event(writer: MagicMock) -> dict:
    return next(
        c.args[0]["subagent_start"] for c in writer.call_args_list if "subagent_start" in c.args[0]
    )


def _event_names(writer: MagicMock) -> list[str]:
    return [next(iter(c.args[0])) for c in writer.call_args_list]


def _tool_message(command):
    return command.update["messages"][0]


# ---------------------------------------------------------------------------
# SubagentMiddleware.__init__
# ---------------------------------------------------------------------------


class TestSubagentMiddlewareInit:
    def test_default_init_builds_the_model_facing_spawn_tool(self):
        from app.agents.prompts.spawn_subagent_prompts import SPAWN_SUBAGENT_DESCRIPTION

        mw = _make_middleware()

        assert [t.name for t in mw.tools] == ["spawn_subagent"]
        spawn = mw.tools[0]
        assert spawn.description == SPAWN_SUBAGENT_DESCRIPTION
        # tool_call_id, selected_tool_ids, messages and config are injected at runtime. If
        # they leak into the model-facing schema the LLM invents a tool_call_id
        # (breaking the row id and the resume checkpoint) and its own tool allowlist.
        assert set(spawn.tool_call_schema.model_json_schema()["properties"]) == {
            "task",
            "context",
            "background",
            "integration_ids",
            "apps_read_only",
        }
        assert "spawn_subagent" in mw._excluded_tools

    async def test_default_available_tools_yield_an_empty_spawn_registry(self):
        """Dropping the available_tools-or-[] fallback survives construction and only explodes mid-spawn."""
        mw = _ready_middleware(available_tools=None)

        with _spawn_harness(outcomes=[_done("ok")]):
            await mw.tools[0].coroutine(
                task="summarise",
                tool_call_id="call_1",
                selected_tool_ids=[],
                messages=_ASKED,
                config=_make_spawn_config(),
            )

        assert mw._spawn_graph_provider.await_args.kwargs["registry"] == {}

    def test_excluded_tools_include_spawn_subagent(self):
        mw = _make_middleware(excluded_tool_names={"some_tool"})
        assert "spawn_subagent" in mw._excluded_tools
        assert "some_tool" in mw._excluded_tools

    def test_custom_tool_runtime_config(self):
        from app.agents.tools.core.tool_runtime_config import ToolRuntimeConfig

        config = ToolRuntimeConfig(
            initial_tool_names=["my_tool"],
            enable_retrieve_tools=False,
            include_subagents_in_retrieve=True,
        )
        mw = _make_middleware(tool_runtime_config=config)
        assert mw._tool_runtime_config.initial_tool_names == ["my_tool"]
        assert mw._tool_runtime_config.enable_retrieve_tools is False

    def test_the_configured_store_is_kept(self):
        """set_store is the usual path; a caller that passes a store directly must not be silently dropped."""
        store = MagicMock()

        assert _make_middleware(store=store)._store is store

    def test_default_tool_runtime_config(self):
        mw = _make_middleware()
        assert mw._tool_runtime_config.enable_retrieve_tools is True
        assert mw._tool_runtime_config.include_subagents_in_retrieve is False
        assert "read" in mw._tool_runtime_config.initial_tool_names


# ---------------------------------------------------------------------------
# set_llm / set_store / set_tools
# ---------------------------------------------------------------------------


class TestSetters:
    def test_set_store(self):
        mw = _make_middleware()
        mock_store = MagicMock()
        mw.set_store(mock_store)
        assert mw._store is mock_store

    def test_set_tools_updates_all(self):
        mw = _make_middleware()
        tools = [_make_tool("t1")]
        registry = {"r1": _make_tool("r1")}
        mw.set_tools(
            tools=tools,
            registry=registry,
            excluded_tool_names={"bad_tool"},
            tool_space="gmail",
        )
        assert mw._available_tools == tools
        assert mw._tool_registry == registry
        assert "bad_tool" in mw._excluded_tools
        assert "spawn_subagent" in mw._excluded_tools
        assert mw._tool_space == "gmail"

    def test_set_tools_partial(self):
        mw = _make_middleware()
        original_tools = mw._available_tools
        mw.set_tools(tool_space="slack")
        assert mw._tool_space == "slack"
        assert mw._available_tools is original_tools

    def test_set_tools_with_runtime_config(self):
        from app.agents.tools.core.tool_runtime_config import ToolRuntimeConfig

        mw = _make_middleware()
        new_config = ToolRuntimeConfig(initial_tool_names=["x"], enable_retrieve_tools=False)
        mw.set_tools(tool_runtime_config=new_config)
        assert mw._tool_runtime_config is new_config


# ---------------------------------------------------------------------------
# spawn_subagent tool (integration-style)
# ---------------------------------------------------------------------------


class TestSpawnSubagentTool:
    def test_tool_created(self):
        mw = _make_middleware()
        assert len(mw.tools) == 1
        tool = mw.tools[0]
        assert tool.name == "spawn_subagent"

    async def test_missing_llm_returns_tool_error_without_spawning(self):
        mw = _make_middleware()
        provider = AsyncMock()
        mw.set_spawn_graph_provider(provider)

        result = await mw.tools[0].coroutine(
            task="summarise the file",
            tool_call_id="call_1",
            selected_tool_ids=[],
            messages=_ASKED,
            config=_make_spawn_config(),
        )

        message = _tool_message(result)
        assert message.content == "Error: Subagent LLM not configured"
        assert message.status == "error"
        assert message.tool_call_id == "call_1"
        provider.assert_not_awaited()

    async def test_integration_ids_reach_the_delegation(self):
        mw = _ready_middleware()
        with patch.object(
            mw, "build_delegation", new=AsyncMock(side_effect=RuntimeError("stop"))
        ) as build:
            await mw.tools[0].coroutine(
                task="sweep",
                tool_call_id="call_1",
                selected_tool_ids=[],
                messages=_ASKED,
                config=_make_spawn_config(),
                integration_ids=["gmail", "googlecalendar"],
            )

        assert last_await(build).kwargs["integration_ids"] == ["gmail", "googlecalendar"]

    async def test_unexpected_failure_becomes_a_tool_error(self):
        mw = _ready_middleware()
        # Resumed once on its thread after the first crash; the second is the run's failure.
        crash = RuntimeError("vector store down")
        with _spawn_harness(outcomes=[crash, crash]) as h:
            result = await mw.tools[0].coroutine(
                task="summarise the file",
                tool_call_id="call_1",
                selected_tool_ids=[],
                messages=_ASKED,
                config=_make_spawn_config(),
            )

        message = _tool_message(result)
        assert message.content == "Subagent error: vector store down"
        assert message.status == "error"
        # A failed spawn must close its row, or the UI spins forever.
        assert _event_names(h.writer) == ["subagent_start", "subagent_end"]

    async def test_spawn_context_isolates_the_thread_and_starts_lean(self):
        mw = _ready_middleware(excluded_tool_names={"handoff"})
        with _spawn_harness(outcomes=[_done("ok")]) as h:
            await mw.tools[0].coroutine(
                task="summarise",
                tool_call_id="call_abc",
                selected_tool_ids=["read", "handoff", "spawn_subagent"],
                messages=_ASKED,
                config=_make_spawn_config(conversation_id="conv-9"),
            )

        ctx = h.execute.await_args.kwargs["ctx"]
        assert ctx.config["configurable"]["thread_id"] == "spawn_conv-9_m1:call_abc"
        assert ctx.initial_state["selected_tool_ids"] == []


class TestSpawnToolInheritance:
    """A spawn gets the tools its parent activated as loaded tools, never in the fixed set every spawn shares.

    The fixed tools open the request, so one that varied by parent would give each spawn its
    own prompt-cache prefix, and a graph of its own to compile.
    """

    async def test_inherits_parent_tools_when_enabled(self):
        mw = _ready_middleware(inherit_parent_tools=True, excluded_tool_names={"handoff"})
        with _context_harness():
            ctx = await mw._build_context(
                "do it",
                "",
                _make_spawn_config()["configurable"],
                "call_abc",
                ["gmail_send", "handoff", "spawn_subagent", "read"],
            )

        # Orchestration tools drop; the integration tools carry over.
        assert ctx.initial_state["selected_tool_ids"] == ["gmail_send", "read"]
        assert mw._spawn_graph_provider.await_args.kwargs["runtime"] is mw._tool_runtime_config
        assert "gmail_send" not in mw._tool_runtime_config.initial_tool_names

    async def test_no_inheritance_when_disabled(self):
        mw = _ready_middleware(excluded_tool_names={"handoff"})
        with _context_harness():
            ctx = await mw._build_context(
                "do it",
                "",
                _make_spawn_config()["configurable"],
                "call_abc",
                ["gmail_send", "read"],
            )

        assert ctx.initial_state["selected_tool_ids"] == []


# ---------------------------------------------------------------------------
# Nesting: which row a spawned subagent renders inside
# ---------------------------------------------------------------------------


class TestSpawnNesting:
    """A spawn inherits its parent's row id so the UI can nest it.

    subagent_start carries parent_subagent_id, read straight off the
    running config. The client builds its subagent tree from that field alone
    (stream_utils.reconstruct_subagent_groups), so a spawn that loses it does
    not render in the wrong place — it renders at the top level, as a sibling of
    the very subagent that started it.
    """

    async def test_a_spawn_inside_a_subagent_is_nested_under_it(self):
        mw = _ready_middleware()
        with _spawn_harness(outcomes=[_done("done")]) as h:
            await mw.tools[0].coroutine(
                task="read the attachment",
                tool_call_id="call_1",
                selected_tool_ids=[],
                messages=_ASKED,
                config=_make_spawn_config(subagent_id="parent-row-1"),
            )

        assert _start_event(h.writer)["parent_subagent_id"] == "parent-row-1"

    async def test_a_spawn_from_the_executor_has_no_parent(self):
        """The executor is not a subagent and owns no row, so its spawns belong at the top level."""
        mw = _ready_middleware()
        with _spawn_harness(outcomes=[_done("done")]) as h:
            await mw.tools[0].coroutine(
                task="read the attachment",
                tool_call_id="call_1",
                selected_tool_ids=[],
                messages=_ASKED,
                config=_make_spawn_config(),
            )

        assert "parent_subagent_id" not in _start_event(h.writer)

    async def test_a_spawn_gets_its_own_row_distinct_from_its_parent(self):
        mw = _ready_middleware()
        with _spawn_harness(outcomes=[_done("done")]) as h:
            await mw.tools[0].coroutine(
                task="read the attachment",
                tool_call_id="call_1",
                selected_tool_ids=[],
                messages=_ASKED,
                config=_make_spawn_config(subagent_id="parent-row-1"),
            )

        event = _start_event(h.writer)
        assert event["subagent_id"] != event["parent_subagent_id"]
        assert event["agent_type"] == "spawned"

    async def test_the_row_id_is_stable_across_replays_of_one_call(self):
        """An approval pause replays the spawn; a fresh row id each time would orphan the paused row."""
        mw = _ready_middleware()
        ids = []
        for _ in range(2):
            with _spawn_harness(outcomes=[_done("done")]) as h:
                await mw.tools[0].coroutine(
                    task="read the attachment",
                    tool_call_id="call_same",
                    selected_tool_ids=[],
                    messages=_ASKED,
                    config=_make_spawn_config(subagent_id="parent-row-1"),
                )
            ids.append(_start_event(h.writer)["subagent_id"])

        assert ids[0] == ids[1]

    @pytest.mark.regression
    async def test_a_call_id_used_again_in_a_later_message_is_another_spawn(self):
        """Some models number their calls anew: the second task landed on the first one's thread."""
        mw = _ready_middleware()
        threads, rows = set(), set()
        for asked_in in ("m1", "m2"):
            with _spawn_harness(outcomes=[_done("done")]) as h:
                await mw.tools[0].coroutine(
                    task="read the attachment",
                    tool_call_id="call_1",
                    selected_tool_ids=[],
                    messages=[AIMessage(content="", id=asked_in)],
                    config=_make_spawn_config(conversation_id="conv-9"),
                )
            threads.add(h.execute.await_args.kwargs["ctx"].config["configurable"]["thread_id"])
            rows.add(_start_event(h.writer)["subagent_id"])

        assert threads == {"spawn_conv-9_m1:call_1", "spawn_conv-9_m2:call_1"}
        assert len(rows) == 2


# ---------------------------------------------------------------------------
# _build_context: what the spawn's own run config is built from
# ---------------------------------------------------------------------------


class TestBuildContextWiring:
    """The single seam where the parent run crosses into the spawn.

    Identity, thread and retrieval inputs are all passed by keyword into frozen
    dataclasses whose every field has a default, so a dropped or nulled one
    builds a perfectly valid object: the spawn just runs as nobody, on the
    parent's own thread, or with the comms turn limit instead of its own. The
    three objects are therefore pinned whole rather than field by field.
    """

    TASK = "summarise the attachment"

    async def _build(self, mw):
        return await mw._build_context(
            self.TASK,
            "",
            _make_spawn_config(conversation_id="conv-9")["configurable"],
            "call_abc",
            [],
        )

    async def test_the_spawn_runs_as_the_parents_user_in_the_parents_conversation(self):
        from app.constants.general import SPAWN_AGENT_NAME
        from app.helpers.agent_helpers import AgentIdentity

        mw = _ready_middleware()
        with _context_harness() as h:
            await self._build(mw)

        assert h.identity == AgentIdentity(
            conversation_id="conv-9",
            user={"user_id": "u1", "email": "u1@example.com", "name": "Ada"},
            agent_name=SPAWN_AGENT_NAME,
        )

    async def test_the_spawn_gets_its_own_thread_and_its_own_turn_limit(self):
        """max_turns and thread id both silently fall back to a working default when dropped."""
        from app.constants.general import SPAWN_AGENT_NAME
        from app.helpers.agent_helpers import AgentThread

        mw = _ready_middleware(max_turns=7)
        config = _make_spawn_config(conversation_id="conv-9")
        with _context_harness() as h:
            await mw._build_context(self.TASK, "", config["configurable"], "call_abc", [])

        assert h.thread == AgentThread(
            thread_id="spawn_conv-9_call_abc",
            base_configurable=config["configurable"],
            subagent_id=SPAWN_AGENT_NAME,
            recursion_limit=7,
        )

    async def test_the_thread_seed_retrieves_against_the_spawns_own_run(self):
        """The seed must read the SPAWN's own configurable, not the parent's, and retrieve against the task."""
        from app.agents.context.tiers import AgentTier
        from app.agents.core.subagents.subagent_runner import ThreadSeed

        mw = _ready_middleware()
        with _context_harness() as h:
            await self._build(mw)

        assert h.seed == ThreadSeed(
            tier=AgentTier.SPAWN,
            configurable=h.spawn_config["configurable"],
            user_id="u1",
            retrieval_query=self.TASK,
        )


class TestBuildDelegation:
    """build_delegation turns a spawn call into the run it delegates."""

    async def test_the_delegation_carries_its_row_task_and_tools(self):
        mw = _ready_middleware(inherit_parent_tools=True)
        parent = _make_spawn_config(conversation_id="conv-9")["configurable"]
        with _context_harness() as h:
            delegation = await mw.build_delegation(
                task="draw the flowchart",
                context="the user's notes",
                parent_configurable=parent,
                call_key="call_abc",
                inherited_tool_names=["create_flowchart"],
            )

        assert delegation.subagent_id == subagent_row_id("call_abc")
        assert h.task == "Context:\nthe user's notes\n\nTask:\ndraw the flowchart"
        assert delegation.ctx.initial_state["selected_tool_ids"] == ["create_flowchart"]

    async def test_a_reader_spawn_is_apps_read_only(self):
        mw = _ready_middleware()
        parent = _make_spawn_config()["configurable"]
        with _context_harness() as h:
            await mw.build_delegation(
                task="read slack",
                context="",
                parent_configurable=parent,
                call_key="call_abc",
                inherited_tool_names=None,
                apps_read_only=True,
            )

        assert h.turn is not None and h.turn.apps_read_only is True

    async def test_a_regular_spawn_is_not_apps_read_only_by_default(self):
        mw = _ready_middleware()
        parent = _make_spawn_config()["configurable"]
        with _context_harness() as h:
            await mw.build_delegation(
                task="handle records",
                context="",
                parent_configurable=parent,
                call_key="call_abc",
                inherited_tool_names=None,
            )

        assert h.turn is not None and h.turn.apps_read_only is False

    async def test_the_spawn_tool_defaults_to_writable_apps(self):
        mw = _ready_middleware()
        with _context_harness() as h, _spawn_harness(outcomes=[_done("ok")]):
            await mw.tools[0].coroutine(
                task="handle records",
                tool_call_id="call_abc",
                selected_tool_ids=[],
                messages=_ASKED,
                config=_make_spawn_config(),
            )

        assert h.turn is not None and h.turn.apps_read_only is False

    async def test_build_context_defaults_to_writable_apps(self):
        mw = _ready_middleware()
        with _context_harness() as h:
            await mw._build_context(
                "handle records", "", _make_spawn_config()["configurable"], "call_abc", []
            )

        assert h.turn is not None and h.turn.apps_read_only is False

    async def test_listed_integrations_are_active_before_the_spawn_starts(self):
        """A spawn given integration_ids opens with each one activated, as if it had called it."""
        from app.agents.core.subagents import integration_activation

        loaded = integration_activation.IntegrationLoad(
            text="Integration 'gmail' is now active with 44 tools.",
            bind=["query_json"],
            record=integration_activation.ActivationRecord(activated_integration="gmail"),
        )
        mw = _ready_middleware(inherit_parent_tools=True)
        parent = _make_spawn_config()["configurable"]
        with (
            _context_harness(),
            patch(f"{ACTIVATION}.load_integration", new=AsyncMock(return_value=loaded)) as load,
        ):
            delegation = await mw.build_delegation(
                task="find job emails from the last 7 days",
                context="",
                parent_configurable=parent,
                call_key="call_abc",
                inherited_tool_names=["create_flowchart"],
                integration_ids=["gmail", "gmail"],
            )

        load.assert_awaited_once()
        assert last_await(load).args[:2] == ("gmail", parent)
        call_message, result = delegation.ctx.initial_state["messages"][-2:]
        assert isinstance(call_message, AIMessage) and isinstance(result, ToolMessage)
        # The spawn's own turn says nothing; it only calls the tool, as a model would.
        assert call_message.content == ""
        assert call_message.tool_calls == [
            {
                "name": "activate_integration",
                "args": {"integration_id": "gmail"},
                "id": call_message.tool_calls[0]["id"],
                "type": "tool_call",
            }
        ]
        assert result.tool_call_id == call_message.tool_calls[0]["id"]
        assert result.name == "activate_integration"
        assert result.content == loaded.text
        assert result.artifact == {"activated_integration": "gmail"}
        assert delegation.ctx.initial_state["selected_tool_ids"] == [
            "create_flowchart",
            "query_json",
        ]

    @pytest.mark.parametrize(
        ("task", "name"),
        [
            (
                "Summarise the quarterly revenue report,  then draft the board memo",
                "Summarise the quarterly revenue report,…",
            ),
            ("a" * 41, "a" * 40 + "…"),
            ("a" * 40, "a" * 40),
            ("", "Subagent"),
        ],
        ids=["long_task_truncates_and_trims", "one_past_the_limit", "at_the_limit", "no_task"],
    )
    async def test_the_row_is_named_after_its_task(self, task: str, name: str):
        mw = _ready_middleware()
        with _context_harness():
            delegation = await mw.build_delegation(
                task=task,
                context="",
                parent_configurable=_make_spawn_config()["configurable"],
                call_key="call_abc",
                inherited_tool_names=None,
            )

        assert delegation.display.name == name


class TestSpawnStartEvent:
    async def test_the_start_event_is_pinned_whole(self):
        """tool_category marks it a spawn and drops out entirely when nulled (exclude_none), so pin the payload whole."""
        from app.agents.core.subagents.subagent_runner import subagent_row_id

        mw = _ready_middleware()
        with _spawn_harness(outcomes=[_done("ok")]) as h:
            await mw.tools[0].coroutine(
                task="summarise the attachment",
                tool_call_id="call_abc",
                selected_tool_ids=[],
                messages=_ASKED,
                config=_make_spawn_config(subagent_id="parent-row-1"),
            )

        event = _start_event(h.writer)
        assert {k: v for k, v in event.items() if k != "started_at"} == {
            "subagent_id": subagent_row_id("m1:call_abc"),
            "subagent_name": "summarise the attachment",
            "agent_type": "spawned",
            "tool_category": "spawn_subagent",
            "parent_subagent_id": "parent-row-1",
        }


class TestSpawnRunsInTheBackgroundByDefault:
    """The executor keeps working while a spawn runs; waiting for it is the explicit choice."""

    async def test_a_live_conversation_gets_the_acknowledgement_naming_the_subagent(self):
        from app.agents.core.subagents.subagent_runner import subagent_row_id

        mw = _ready_middleware()
        with (
            _spawn_harness(outcomes=[]) as h,
            patch(f"{DELEGATION}.try_claim_bg_dispatch", new=AsyncMock(return_value=True)),
            patch(f"{DELEGATION}._start_background_run") as start,
        ):
            result = await mw.tools[0].coroutine(
                task="summarise the attachment",
                tool_call_id="call_bg",
                selected_tool_ids=[],
                messages=_ASKED,
                config=_make_spawn_config(stream_id="stream-1", execution_mode="interactive"),
            )

        content = _tool_message(result).content
        assert "started in the background" in content
        assert subagent_row_id("m1:call_bg") in content
        # What steers a running spawn is loaded by the spawn that needs steering.
        assert result.update["selected_tool_ids"] == [
            "list_running_subagents",
            "message_subagent",
            "cancel_subagent",
        ]
        start.assert_called_once()
        # Nothing ran inside the executor's tool call: the run belongs to the task.
        h.execute.assert_not_awaited()
        assert h.registry.claim.await_args.args[0].subagent_thread_id == "spawn_conv-1_m1:call_bg"

    async def test_background_false_waits_and_returns_the_result(self):
        mw = _ready_middleware()
        with (
            _spawn_harness(outcomes=[_done("the summary")]),
            patch(f"{DELEGATION}._start_background_run") as start,
        ):
            result = await mw.tools[0].coroutine(
                task="summarise the attachment",
                tool_call_id="call_fg",
                selected_tool_ids=[],
                messages=_ASKED,
                config=_make_spawn_config(stream_id="stream-1", execution_mode="interactive"),
                background=False,
            )

        assert _tool_message(result).content == "the summary"
        assert "selected_tool_ids" not in result.update
        start.assert_not_called()


class TestLargeResultsPointToSpawns:
    """A large tool result tells the agent that can spawn to hand further reading to spawns.

    Regression: a 60-day mail sweep pulled ten 30k-char query_json/grep results
    into the executor's own context (45k to 160k prompt tokens) because every
    note on them said only "narrow your query". The hint rides on
    SubagentMiddleware, which a spawned child never has (test_subagent_cannot_spawn),
    so a subagent is never told to spawn.
    """

    async def _wrap(self, result):
        mw = _make_middleware()
        request = SimpleNamespace(tool_call={"name": "query_json", "args": {}, "id": "c1"})
        handler = AsyncMock(return_value=result)
        wrapped = await mw.awrap_tool_call(request, handler)
        handler.assert_awaited_once_with(request)
        return wrapped

    async def test_a_result_exactly_at_the_size_line_carries_the_hint(self):
        from app.agents.prompts import spawn_subagent_prompts
        from app.constants import agents

        body = "x" * agents.LARGE_TOOL_RESULT_CHARS
        wrapped = await self._wrap(ToolMessage(content=body, tool_call_id="c1"))

        assert wrapped.content.endswith(spawn_subagent_prompts.LARGE_RESULT_SPAWN_HINT)

    async def test_a_result_just_under_the_size_line_is_left_alone(self):
        from app.constants import agents

        result = ToolMessage(content="x" * (agents.LARGE_TOOL_RESULT_CHARS - 1), tool_call_id="c1")

        assert await self._wrap(result) is result

    async def test_a_large_result_in_content_blocks_gets_the_hint_as_a_text_block(self):
        from app.agents.prompts import spawn_subagent_prompts

        blocks: list[str | dict] = [{"type": "text", "text": "y" * 30_000}]
        wrapped = await self._wrap(ToolMessage(content=blocks, tool_call_id="c1"))

        assert wrapped.content[0] == blocks[0]
        assert wrapped.content[1] == {
            "type": "text",
            "text": f"\n\n{spawn_subagent_prompts.LARGE_RESULT_SPAWN_HINT}",
        }

    async def test_a_large_result_carries_the_hint_after_its_content(self):
        from app.agents.prompts import spawn_subagent_prompts

        body = "x" * 30_000
        wrapped = await self._wrap(ToolMessage(content=body, tool_call_id="c1", name="query_json"))

        assert wrapped.content.startswith(body)
        assert wrapped.content.endswith(spawn_subagent_prompts.LARGE_RESULT_SPAWN_HINT)
        assert wrapped.tool_call_id == "c1"

    @staticmethod
    def _saved_file_digest() -> ToolMessage:
        from app.agents.workspace.offload import mark_offload

        return ToolMessage(
            content="[GMAIL_FETCH_MESSAGES compacted: record_limit (693 records)] digest",
            tool_call_id="c1",
            additional_kwargs=mark_offload(
                {},
                {
                    "path": "/workspace/sessions/s/tool_outputs/mail.jsonl",
                    "bytes": 600_000,
                    "fmt": "jsonl",
                    "producer": "GMAIL_FETCH_MESSAGES",
                    "records": 693,
                },
            ),
        )

    async def test_a_short_digest_of_a_saved_file_carries_the_hint(self):
        from app.agents.prompts import spawn_subagent_prompts

        wrapped = await self._wrap(self._saved_file_digest())

        assert wrapped.content.endswith(spawn_subagent_prompts.LARGE_RESULT_SPAWN_HINT)

    async def test_a_small_result_is_left_alone(self):
        small = ToolMessage(content="(no matches)", tool_call_id="c1")

        assert await self._wrap(small) is small

    async def test_a_saved_file_arriving_with_tool_binds_keeps_the_binds(self):
        """Compaction returns a Command that also binds query_json/grep; the hint must not drop them."""
        from langgraph.types import Command

        from app.agents.prompts import spawn_subagent_prompts

        command = Command(
            update={"messages": [self._saved_file_digest()], "selected_tool_ids": ["query_json"]}
        )

        wrapped = await self._wrap(command)

        assert wrapped.update["selected_tool_ids"] == ["query_json"]
        (message,) = wrapped.update["messages"]
        assert message.content.endswith(spawn_subagent_prompts.LARGE_RESULT_SPAWN_HINT)

    async def test_a_small_command_result_is_left_alone(self):
        from langgraph.types import Command

        command = Command(update={"messages": [ToolMessage(content="ok", tool_call_id="c1")]})

        assert await self._wrap(command) is command


class TestSpawnSkillIds:
    def _ids(self, task: str, inherited: list[str]) -> list[str]:
        from app.agents.middleware.subagent import _spawn_skill_ids

        fake = ("asana", "gmail", "notion", "slack")
        with patch(f"{MODULE}.integration_subagent_ids", return_value=fake):
            return _spawn_skill_ids(task, inherited)

    def test_a_task_naming_an_integration_matches_it(self) -> None:
        assert self._ids("check my gmail drafts", []) == ["gmail"]

    def test_inherited_tools_match_their_integration(self) -> None:
        assert self._ids("do the thing", ["NOTION_FETCH_DATA"]) == ["notion"]

    def test_an_unrelated_spawn_matches_nothing(self) -> None:
        assert self._ids("summarise the attachment", ["read"]) == []

    def test_matches_are_capped_at_three(self) -> None:
        matched = self._ids("gmail notion slack asana all of it", [])

        assert matched == ["asana", "gmail", "notion"]


class TestSpawnSkillInjection:
    """Matched integrations ride the seed; the skills section renders their indexes."""

    async def _seed_ids(
        self, integration_ids: list[str], preloaded: tuple[HumanMessage, ...] = ()
    ) -> tuple[str, ...]:
        mw = _ready_middleware()
        with (
            _context_harness() as h,
            patch(f"{MODULE}.integration_subagent_ids", return_value=("gmail",)),
        ):
            await mw._build_context(
                "check my gmail drafts",
                "",
                _make_spawn_config(conversation_id="conv-9")["configurable"],
                "call_skill",
                [],
                preloaded,
                integration_ids,
            )
        return h.seed.skill_integration_ids

    async def test_matched_integrations_ride_the_seed(self) -> None:
        assert await self._seed_ids([]) == ("gmail",)

    async def test_preloaded_integrations_are_not_seeded_again(self) -> None:
        preloaded = (HumanMessage(content="## Available skills for gmail\n- archive"),)
        assert await self._seed_ids(["gmail"], preloaded) == ()

    async def test_requested_but_unrendered_integrations_are_still_seeded(self) -> None:
        assert await self._seed_ids(["gmail"]) == ("gmail",)
