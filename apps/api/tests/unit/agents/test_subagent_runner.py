"""Unit tests for subagent_runner.py."""

import asyncio
from collections.abc import Iterator
from contextlib import contextmanager
import json
import time
from typing import Any, Literal, cast
from unittest.mock import AsyncMock, MagicMock, call, patch

import fakeredis.aioredis
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    AnyMessage,
    HumanMessage,
    RemoveMessage,
    SystemMessage,
    ToolMessage,
)
from langgraph.errors import GraphRecursionError
from prometheus_client import REGISTRY
import pytest

from app.agents.context.assemble import AssembledContext
from app.agents.context.slots import (
    APP_GUIDE_MARKER,
    SECTION_DEDUPE_MARKER,
    TODO_GUIDE_APP_ID,
    TODO_GUIDE_DEDUPE_KEY,
    PromptSlot,
)
from app.agents.context.tiers import AgentTier
from app.agents.core.agent_utils import IntegrationMetadata
from app.agents.core.background.session import RunKind, StreamSession, create_session
from app.agents.core.background.session_writer import make_session_writer
from app.agents.core.background.subagent_channel import SubagentCancel
from app.agents.core.graph_manager import GraphUnavailableError
from app.agents.core.run_progress import StallSignal
from app.agents.core.run_watcher import RunWatcher, WatchConfig, WatchState, watcher_for
from app.agents.core.subagents.subagent_runner import (
    SubagentExecutionContext,
    SubagentOutcome,
    ThreadSeed,
    _after_segment,
    _append_already_active_note,
    _consume_stream_event,
    _emit_finish_span,
    _ExecutorThreadPrep,
    _finalize_run,
    _finish_call,
    _inject_todo_guide_if_needed,
    _prior_turn_count,
    _process_messages_payload,
    _process_updates_payload,
    _seeded_watch,
    _spawn_tasks,
    _step0_prebound_tools,
    _store_watch,
    _StreamRun,
    build_initial_messages,
    compose_executor_brief,
    execute_subagent_stream,
    extract_brief_task,
    prepare_executor_execution,
    resume_subagent,
    thread_messages,
    thread_state,
)
from app.agents.llm.lane import AgentRole
from app.agents.prompts.workflow_prompts import WORKFLOW_DELIVERY_SECTIONS
from app.constants.agents import (
    NO_ANSWER_NOTICE,
    PLAYBOOK_CHECK_TAG,
    RUN_STALLED_NOTICE,
    AgentTag,
    wrap_agent_payload,
)
from app.constants.general import EXECUTOR_INTEGRATION_ID
from app.constants.graphs import GraphName
from app.constants.llm import (
    DEV_MODEL_OPTIONS,
    EXECUTOR_SEGMENT_STEPS,
    LOOP_GUARD_PROGRESS_KWARG,
    LOOP_GUARD_SIGNAL_KWARG,
    STOP_ANSWER_METADATA_KEY,
)
from app.constants.workflows import WorkflowDelivery
from app.helpers.agent_helpers import AgentIdentity, AgentLane, AgentThread
from app.models.agent_config import AgentConfigurable
from app.models.mcp_config import MCPConfig, SubAgentConfig
from app.models.stream_events import ToolRunOutcome
from app.models.subagent_models import Subagent
from app.override.langgraph_bigtool.utils import NUDGE_CONTINUE_NODE
from tests._harness.context_chain import slots_of
from tests.helpers import at, present

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_subagent_config(agent_name: str = "github_agent") -> SubAgentConfig:
    return SubAgentConfig(
        has_subagent=True,
        agent_name=agent_name,
        tool_space="github_space",
        domain="github",
        capabilities="github stuff",
        use_cases="github use",
        system_prompt="You are the GitHub agent.",
    )


def _make_subagent(
    subagent_id: str = "github",
    short_name: str | None = "gh",
    agent_name: str = "github_agent",
    provider: str = "github",
    managed_by: Literal["composio", "mcp", "internal"] = "composio",
) -> Subagent:
    """Create a real Subagent instance for tests."""
    return Subagent(
        id=subagent_id,
        name=subagent_id.title(),
        provider=provider,
        managed_by=managed_by,
        config=_make_subagent_config(agent_name=agent_name),
        short_name=short_name,
    )


def _make_ctx(**overrides) -> SubagentExecutionContext:
    defaults: dict[str, Any] = {
        "subagent_graph": AsyncMock(),
        "agent_name": "test_agent",
        "config": {"configurable": {"thread_id": "t1"}},
        "configurable": {"thread_id": "t1"},
        "integration_id": "test",
        "initial_state": {"messages": [], "todos": []},
        "user_id": "u1",
        "stream_id": None,
    }
    defaults.update(overrides)
    return SubagentExecutionContext(**defaults)


def _graph_with_an_empty_thread() -> MagicMock:
    """Return a graph double whose checkpoint holds no messages, so a run closes no open call."""
    graph = MagicMock()
    graph.aget_state = AsyncMock(return_value=MagicMock(values={}, next=(), created_at=None))
    return graph


def _make_run(**overrides) -> _StreamRun:
    """One in-flight execute_subagent_stream drive, without the stream.

    The per-mode handlers and the finalizer all take this by reference, so a
    test can drive them directly instead of through the astream loop.
    """
    defaults: dict[str, Any] = {
        "ctx": _make_ctx(),
        "stream_writer": None,
        "integration_metadata": None,
        "subagent_id": None,
    }
    ctx_overrides = overrides.pop("ctx_overrides", None)
    if ctx_overrides is not None:
        defaults["ctx"] = _make_ctx(**ctx_overrides)
    defaults.update(overrides)
    return _StreamRun(**defaults)


def _mcp_subagent(subagent_id: str, *, requires_auth: bool) -> Subagent:
    return Subagent(
        id=subagent_id,
        name=subagent_id,
        provider=subagent_id,
        managed_by="mcp",
        config=_make_subagent_config(agent_name=f"{subagent_id}_agent"),
        mcp_config=MCPConfig(server_url="https://mcp.test", requires_auth=requires_auth),
    )


FAKE_SUBAGENTS = (
    _make_subagent("github", "gh", "github_agent", "github"),
    _make_subagent("gmail", "gmail", "gmail_agent", "gmail"),
)


def _make_integration(
    integration_id: str = "github",
    short_name: str = "gh",
    has_subagent: bool = True,
    agent_name: str = "github_agent",
    provider: str = "github",
) -> MagicMock:
    """Subagent-shaped fixture for get_subagent_by_id, mirroring the Subagent dataclass surface."""
    subagent_cfg = MagicMock()
    subagent_cfg.has_subagent = has_subagent
    subagent_cfg.agent_name = agent_name
    subagent_cfg.system_prompt = "You are the GitHub agent."

    subagent = MagicMock()
    subagent.id = integration_id
    subagent.name = integration_id.title()
    subagent.short_name = short_name
    subagent.provider = provider
    subagent.config = subagent_cfg
    return subagent


# ---------------------------------------------------------------------------
# build_initial_messages
# ---------------------------------------------------------------------------


class TestBuildInitialMessages:
    """Canonical slot order: [static, dynamic_stable, memory_recall?, human_task, time]."""

    @staticmethod
    def _assembled(volatile: SystemMessage | None = None) -> Any:
        return patch(
            "app.agents.core.subagents.subagent_runner.assemble_context",
            new_callable=AsyncMock,
            return_value=AssembledContext(
                stable=SystemMessage(
                    content="Context", additional_kwargs={"dynamic_context": True}
                ),
                volatile=volatile,
            ),
        )

    @pytest.mark.asyncio
    async def test_seed_is_static_then_stable_then_task_then_clock(self):
        sys_msg = SystemMessage(content="System prompt")

        with self._assembled():
            result = await build_initial_messages(
                system_message=sys_msg,
                agent_name="test_agent",
                task="Do the thing",
                seed=ThreadSeed(
                    tier=AgentTier.EXECUTOR, configurable={"user_timezone": "Asia/Kolkata"}
                ),
            )

        assert slots_of(result) == [
            PromptSlot.STATIC,
            PromptSlot.DYNAMIC_STABLE,
            PromptSlot.CONVERSATION,
            PromptSlot.TIME,
        ]
        assert result[0] is sys_msg
        assert result[2].content == "Do the thing"

    @pytest.mark.asyncio
    async def test_volatile_content_is_slotted_before_the_conversation(self):
        """It has to stay inside the leading system block — Gemini drops a system message following a non-system one."""
        volatile = SystemMessage(content="recall", additional_kwargs={"memory_recall": True})

        with self._assembled(volatile=volatile):
            result = await build_initial_messages(
                system_message=SystemMessage(content="sys"),
                agent_name="agent",
                task="task",
                seed=ThreadSeed(tier=AgentTier.EXECUTOR, configurable={}),
            )

        assert slots_of(result) == [
            PromptSlot.STATIC,
            PromptSlot.DYNAMIC_STABLE,
            PromptSlot.MEMORY_RECALL,
            PromptSlot.CONVERSATION,
            PromptSlot.TIME,
        ]

    @pytest.mark.asyncio
    async def test_clock_is_last_and_is_not_a_system_message(self):
        with self._assembled():
            result = await build_initial_messages(
                system_message=SystemMessage(content="sys"),
                agent_name="agent",
                task="task",
                seed=ThreadSeed(
                    tier=AgentTier.EXECUTOR, configurable={"user_timezone": "Asia/Kolkata"}
                ),
            )

        assert isinstance(result[-1], HumanMessage)
        assert result[-1].additional_kwargs.get("time_context") is True

    @pytest.mark.asyncio
    async def test_human_message_has_visible_to(self):
        with self._assembled():
            result = await build_initial_messages(
                system_message=SystemMessage(content="sys"),
                agent_name="my_agent",
                task="task",
                seed=ThreadSeed(tier=AgentTier.EXECUTOR, configurable={}),
            )

        human_msg = next(m for m in result if m.type == "human" and m.content == "task")
        assert "my_agent" in human_msg.additional_kwargs["visible_to"]

    @pytest.mark.asyncio
    async def test_retrieval_query_defaults_to_task(self):
        with self._assembled() as mock_assemble:
            await build_initial_messages(
                system_message=SystemMessage(content="sys"),
                agent_name="agent",
                task="my search query",
                seed=ThreadSeed(tier=AgentTier.EXECUTOR, configurable={}),
            )

        assert mock_assemble.call_args.args[0].query == "my search query"

    @pytest.mark.asyncio
    async def test_retrieval_query_overrides_an_enhanced_task(self):
        """The executor injects routing hints into the task text; retrieving against those pollutes the search."""
        with self._assembled() as mock_assemble:
            await build_initial_messages(
                system_message=SystemMessage(content="sys"),
                agent_name="agent",
                task="enhanced task with hints",
                seed=ThreadSeed(
                    tier=AgentTier.EXECUTOR, configurable={}, retrieval_query="original query"
                ),
            )

        assert mock_assemble.call_args.args[0].query == "original query"

    @pytest.mark.asyncio
    async def test_the_comms_request_reaches_the_assembler_beside_the_retrieval_query(self):
        """Recall reuses what comms fetched for the user's own words; losing them re-recalls on the brief."""
        with self._assembled() as mock_assemble:
            await build_initial_messages(
                system_message=SystemMessage(content="sys"),
                agent_name="agent",
                task="enhanced task with hints",
                seed=ThreadSeed(
                    tier=AgentTier.EXECUTOR,
                    configurable={},
                    retrieval_query="book the usual table",
                    request_query="can you book our usual table for Friday?",
                ),
            )

        ctx = mock_assemble.call_args.args[0]
        assert ctx.request_query == "can you book our usual table for Friday?"
        assert ctx.query == "book the usual table"

    @pytest.mark.asyncio
    async def test_tier_and_ids_reach_the_assembler(self):
        """The tier selects which sections apply; the wrong one silently loses its sections."""
        with self._assembled() as mock_assemble:
            await build_initial_messages(
                system_message=SystemMessage(content="sys"),
                agent_name="agent",
                task="task",
                seed=ThreadSeed(
                    tier=AgentTier.SPAWN,
                    configurable={},
                    user_id="uid-1",
                    subagent_id="github_agent",
                ),
            )

        ctx = mock_assemble.call_args.args[0]
        assert ctx.tier is AgentTier.SPAWN
        assert ctx.user_id == "uid-1"
        assert ctx.subagent_id == "github_agent"


# ---------------------------------------------------------------------------
# execute_subagent_stream
# ---------------------------------------------------------------------------


class TestExecuteSubagentStream:
    @pytest.mark.asyncio
    async def test_accumulates_ai_content(self):
        chunk1 = AIMessageChunk(content="Hello ")
        chunk2 = AIMessageChunk(content="world")
        tool_msg = ToolMessage(content="done", tool_call_id="tc-acc")

        async def _fake_astream(*args, **kwargs):
            yield ("messages", (chunk1, {}))
            yield ("messages", (chunk2, {}))
            yield ("messages", (tool_msg, {}))

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream

        ctx = _make_ctx(subagent_graph=mock_graph)

        with patch("app.agents.core.subagents.subagent_runner.log"):
            result = await execute_subagent_stream(ctx)

        assert result.text == "Hello world"

    @pytest.mark.asyncio
    async def test_a_stop_the_completion_nudge_sent_back_is_not_part_of_the_answer(self):
        early = AIMessageChunk(content="Not added.", id="m1")
        final = AIMessageChunk(content="Skipped the todo you denied.", id="m2")

        async def _fake_astream(*args, **kwargs):
            yield ("messages", (early, {}))
            yield ("updates", {NUDGE_CONTINUE_NODE: {"messages": [HumanMessage("finish")]}})
            yield ("messages", (final, {}))

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph, integration_id=EXECUTOR_INTEGRATION_ID)

        with patch("app.agents.core.subagents.subagent_runner.log"):
            result = await execute_subagent_stream(ctx)

        assert result.text == "Skipped the todo you denied."

    @pytest.mark.asyncio
    async def test_silent_messages_skipped(self):
        chunk = AIMessageChunk(content="should skip")

        async def _fake_astream(*args, **kwargs):
            yield ("messages", (chunk, {"silent": True}))

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph)

        with patch("app.agents.core.subagents.subagent_runner.log"):
            result = await execute_subagent_stream(ctx)

        assert result.answered is False

    @pytest.mark.asyncio
    async def test_a_run_with_no_answer_is_reported_as_unconfirmed(self):
        async def _fake_astream(*args, **kwargs):
            return
            yield  # NOSONAR — intentionally unreachable: makes this an async generator

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph)

        with patch("app.agents.core.subagents.subagent_runner.log"):
            result = await execute_subagent_stream(ctx)

        assert result.answered is False
        assert result.text == NO_ANSWER_NOTICE.format(name=f"The {ctx.agent_name} run")

    @pytest.mark.asyncio
    async def test_tool_message_emits_tool_output(self):
        tool_msg = ToolMessage(content="tool result data", tool_call_id="tc-1")
        stream_writer = MagicMock()

        async def _fake_astream(*args, **kwargs):
            yield ("messages", (tool_msg, {}))

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph)

        with patch("app.agents.core.subagents.subagent_runner.log"):
            await execute_subagent_stream(ctx, stream_writer=stream_writer)

        stream_writer.assert_called_once()
        call_data = stream_writer.call_args[0][0]
        assert "tool_output" in call_data
        assert call_data["tool_output"]["tool_call_id"] == "tc-1"

    @pytest.mark.asyncio
    async def test_tool_message_content_not_truncated(self):
        """tool_output streams the full content without truncation."""
        long_content = "x" * 5000
        tool_msg = ToolMessage(content=long_content, tool_call_id="tc-2")
        stream_writer = MagicMock()

        async def _fake_astream(*args, **kwargs):
            yield ("messages", (tool_msg, {}))

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph)

        with patch("app.agents.core.subagents.subagent_runner.log"):
            await execute_subagent_stream(ctx, stream_writer=stream_writer)

        output = stream_writer.call_args[0][0]["tool_output"]["output"]
        assert output == long_content

    @pytest.mark.asyncio
    async def test_run_messages_capture_the_agents_tool_calls_and_their_results(self):
        """The outcome carries this run's tool-bearing messages: the agent's AIMessages plus their ToolMessages."""
        ai = AIMessage(
            content="",
            tool_calls=[
                {"name": "GMAIL_FETCH_MESSAGES", "args": {"max_messages": 5}, "id": "tc-1"}
            ],
        )
        tool_msg = ToolMessage(content="ok", tool_call_id="tc-1")

        async def _fake_astream(*args, **kwargs):
            yield ("updates", {"agent": {"messages": [ai]}})
            yield ("messages", (tool_msg, {}))

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph)

        with (
            patch("app.agents.core.subagents.subagent_runner.log"),
            # The SSE tool-card formatting is not under test — and unpatched it
            # reaches the real tool registry provider.
            patch(
                "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
                new_callable=AsyncMock,
                return_value=[],
            ),
        ):
            result = await execute_subagent_stream(ctx)

        assert result.run_messages == (ai, tool_msg)

    @pytest.mark.asyncio
    async def test_run_messages_skip_non_agent_node_updates(self):
        """Pre-model hooks replay historical AIMessages; those must not leak stale tool calls into the record."""
        stale = AIMessage(
            content="",
            tool_calls=[{"name": "OLD_TOOL", "args": {}, "id": "tc-old"}],
        )

        async def _fake_astream(*args, **kwargs):
            yield ("updates", {"manage_system_prompts_node": {"messages": [stale]}})

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph)

        with patch("app.agents.core.subagents.subagent_runner.log"):
            result = await execute_subagent_stream(ctx)

        assert result.run_messages == ()

    @pytest.mark.asyncio
    async def test_updates_emit_tool_data(self):
        """Updates stream mode should extract tool entries and emit them."""
        tool_entry = {"name": "web_search", "args": {"q": "test"}}
        stream_writer = MagicMock()

        async def _fake_astream(*args, **kwargs):
            yield ("updates", {"agent": {"messages": []}})

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph)

        with (
            patch("app.agents.core.subagents.subagent_runner.log"),
            patch(
                "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
                new_callable=AsyncMock,
                return_value=[("tc-1", tool_entry)],
            ),
        ):
            await execute_subagent_stream(ctx, stream_writer=stream_writer)

        stream_writer.assert_called_once()
        call_data = stream_writer.call_args[0][0]
        assert call_data["tool_data"] == tool_entry

    @pytest.mark.asyncio
    async def test_non_agent_node_updates_skipped(self):
        """Without this guard, a replayed checkpoint re-emits stale tool_calls, duplicating tools in the UI."""
        tool_entry = {"name": "web_search", "args": {"q": "test"}}
        stream_writer = MagicMock()

        async def _fake_astream(*args, **kwargs):
            # Simulate pre-model hook nodes replaying historical messages
            yield ("updates", {"adapt_media_node": {"messages": []}})
            yield ("updates", {"manage_system_prompts_node": {"messages": []}})
            # Only the "agent" node should produce tool_data
            yield ("updates", {"agent": {"messages": []}})

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph)

        call_count = 0

        def _extract_side_effect(**kwargs):
            nonlocal call_count
            call_count += 1
            return [("tc-1", tool_entry)]

        with (
            patch("app.agents.core.subagents.subagent_runner.log"),
            patch(
                "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
                new_callable=AsyncMock,
                side_effect=_extract_side_effect,
            ),
        ):
            await execute_subagent_stream(ctx, stream_writer=stream_writer)

        # extract_tool_entries_from_update should only be called once (for "agent" node)
        assert call_count == 1
        stream_writer.assert_called_once()
        call_data = stream_writer.call_args[0][0]
        assert call_data["tool_data"] == tool_entry

    @pytest.mark.asyncio
    async def test_custom_events_forwarded(self):
        custom_payload = {"progress": "50%"}
        stream_writer = MagicMock()

        async def _fake_astream(*args, **kwargs):
            yield ("custom", custom_payload)

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph)

        with patch("app.agents.core.subagents.subagent_runner.log"):
            await execute_subagent_stream(ctx, stream_writer=stream_writer)

        stream_writer.assert_called_once_with(custom_payload)

    @pytest.mark.asyncio
    async def test_no_stream_writer_no_errors(self):
        """When stream_writer is None, tool data and custom events are silently skipped."""
        tool_msg = ToolMessage(content="result", tool_call_id="tc-1")

        async def _fake_astream(*args, **kwargs):
            yield ("messages", (tool_msg, {}))
            yield ("custom", {"progress": "done"})

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph)

        with patch("app.agents.core.subagents.subagent_runner.log"):
            result = await execute_subagent_stream(ctx, stream_writer=None)

        # Should not raise
        assert result.answered is False

    @pytest.mark.asyncio
    async def test_cancellation_breaks_stream(self):
        chunk1 = AIMessageChunk(content="First ")
        chunk2 = AIMessageChunk(content="Second")

        async def _fake_astream(*args, **kwargs):
            yield ("messages", (chunk1, {}))
            yield ("messages", (chunk2, {}))

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph, stream_id="s-1")

        # is_cancelled returns False first, then True
        cancel_calls = [False, True]

        with (
            patch("app.agents.core.subagents.subagent_runner.log"),
            patch(
                "app.agents.core.subagents.subagent_runner.stop_requested",
                new_callable=AsyncMock,
                side_effect=cancel_calls,
            ),
        ):
            result = await execute_subagent_stream(ctx)

        # Only first chunk was accumulated before cancellation broke the loop.
        # When no tool ran the runner wraps the content in a diagnostic message;
        # verify "First " appears and "Second" does not (cancellation succeeded).
        assert "First " in result.text
        assert "Second" not in result.text

    async def test_executor_cancel_stops_the_stream_with_a_cancelled_result(self):
        """A targeted executor cancel (its flag raised) stops the subagent at the next superstep and returns a SUBAGENT_CANCELLED result, so the executor learns it stopped rather than reading a silent partial."""

        async def _fake_astream(*args, **kwargs):
            yield ("updates", {"agent": {"messages": []}})
            yield ("messages", (AIMessageChunk(content="should not reach"), {}))

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph, stream_id="s-1")

        fake_cancel = MagicMock()
        fake_cancel.is_requested = AsyncMock(return_value=True)
        fake_cancel.clear = AsyncMock()

        with (
            patch("app.agents.core.subagents.subagent_runner.log"),
            patch(
                "app.agents.core.subagents.subagent_runner.stop_requested",
                new_callable=AsyncMock,
                return_value=False,
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.SubagentCancel",
                return_value=fake_cancel,
            ),
        ):
            result = await execute_subagent_stream(ctx)

        assert "<subagent_cancelled>" in result.text
        assert "should not reach" not in result.text
        fake_cancel.clear.assert_awaited_once()

    @pytest.mark.regression
    async def test_a_run_whose_stream_the_user_stopped_reports_it_stopped(self):
        async def _fake_astream(*args, **kwargs):
            yield ("messages", (AIMessageChunk(content="partial"), {}))

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        with (
            patch("app.agents.core.subagents.subagent_runner.log"),
            patch(
                "app.agents.core.subagents.subagent_runner.stop_requested",
                new_callable=AsyncMock,
                return_value=True,
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.record_interruption",
                new_callable=AsyncMock,
            ) as record,
        ):
            ctx = _make_ctx(subagent_graph=mock_graph, stream_id="s-1")
            result = await execute_subagent_stream(ctx)

        assert result.stopped is True
        record.assert_awaited_once_with(
            mock_graph, {**ctx.config, "configurable": {**ctx.configurable, "segmented": True}}
        )

    async def test_a_run_that_finishes_is_not_stopped(self):
        async def _fake_astream(*args, **kwargs):
            yield ("messages", (AIMessageChunk(content="all of it"), {}))

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        with (
            patch("app.agents.core.subagents.subagent_runner.log"),
            patch(
                "app.agents.core.subagents.subagent_runner.stop_requested",
                new_callable=AsyncMock,
                return_value=False,
            ),
        ):
            ctx = _make_ctx(subagent_graph=mock_graph, stream_id="s-1")
            result = await execute_subagent_stream(ctx)

        assert result.stopped is False

    @pytest.mark.asyncio
    async def test_non_tuple_events_skipped(self):
        """Events with length != 2 should be silently skipped."""

        async def _fake_astream(*args, **kwargs):
            yield ("a", "b", "c")  # 3-tuple, should be skipped
            yield ("messages", (AIMessageChunk(content="ok"), {}))
            yield ("messages", (ToolMessage(content="done", tool_call_id="tc-skip"), {}))

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph)

        with patch("app.agents.core.subagents.subagent_runner.log"):
            result = await execute_subagent_stream(ctx)

        assert result.text == "ok"

    @pytest.mark.asyncio
    async def test_integration_metadata_passed_to_extract(self):
        metadata = IntegrationMetadata(icon_url="https://icon.png", name="Custom MCP")

        async def _fake_astream(*args, **kwargs):
            yield ("updates", {"agent": {"messages": []}})

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph)

        with (
            patch("app.agents.core.subagents.subagent_runner.log"),
            patch(
                "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
                new_callable=AsyncMock,
                return_value=[],
            ) as mock_extract,
        ):
            await execute_subagent_stream(ctx, integration_metadata=metadata)

        call_kwargs = mock_extract.call_args.kwargs
        assert call_kwargs["integration_metadata"] is metadata

    @pytest.mark.asyncio
    async def test_the_runs_subagent_id_tags_everything_it_emits(self):
        """The id the caller passes nests every event in the subagent's row; dropped, it renders outside it."""
        tool_msg = ToolMessage(content="result", tool_call_id="tc-sub")
        stream_writer = MagicMock()

        async def _fake_astream(*args, **kwargs):
            yield ("messages", (tool_msg, {}))

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph)

        with patch("app.agents.core.subagents.subagent_runner.log"):
            await execute_subagent_stream(ctx, stream_writer=stream_writer, subagent_id="sub-1")

        assert stream_writer.call_args[0][0]["tool_output"]["subagent_id"] == "sub-1"


# ---------------------------------------------------------------------------
# _process_updates_payload — driven directly, one payload at a time
# ---------------------------------------------------------------------------


class TestProcessUpdatesPayload:
    """The "updates" branch, called directly."""

    @staticmethod
    def _entries(entries: list[tuple[str, dict[str, Any]]]) -> Any:
        return patch(
            "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
            new_callable=AsyncMock,
            return_value=entries,
        )

    @pytest.mark.asyncio
    async def test_a_non_agent_node_is_skipped_without_abandoning_the_rest(self):
        """Skipping the pre-model hook must continue, not break, since the agent node's update follows in the SAME payload."""
        ai = AIMessage(content="", tool_calls=[{"name": "web_search", "args": {}, "id": "tc-1"}])
        writer = MagicMock()
        run = _make_run(stream_writer=writer)
        payload: dict[str, object] = {
            "manage_system_prompts_node": {"messages": []},
            "agent": {"messages": [ai]},
        }

        with (
            patch("app.agents.core.subagents.subagent_runner.log"),
            self._entries([("tc-1", {"name": "web_search"})]),
        ):
            await _process_updates_payload(run, payload)

        assert run.run_messages == [ai]
        writer.assert_called_once_with({"tool_data": {"name": "web_search"}})

    @pytest.mark.asyncio
    async def test_an_agent_update_without_messages_records_nothing(self):
        """The default is an empty list, not None — a node update with no messages at all is ordinary."""
        run = _make_run()

        with patch("app.agents.core.subagents.subagent_runner.log"), self._entries([]):
            await _process_updates_payload(run, {"agent": {"todos": []}})

        assert run.run_messages == []

    @pytest.mark.asyncio
    async def test_a_budget_stop_is_the_runs_answer_not_a_silent_end(self):
        """The wall answers without a model, so no token streams: its stop text must still be the result."""
        stop = "You've used this month's AI usage allowance, so chat, workflows and tracked todos are paused until December 8, when it resets."
        wall = AIMessage(content=stop, response_metadata={STOP_ANSWER_METADATA_KEY: True})
        run = _make_run()

        with patch("app.agents.core.subagents.subagent_runner.log"), self._entries([]):
            await _process_updates_payload(run, {"agent": {"messages": [wall]}})
            outcome = _finalize_run(run)

        assert outcome.text == stop
        assert outcome.answered

    @pytest.mark.asyncio
    async def test_only_a_models_own_message_marked_as_a_stop_is_the_stop_answer(self):
        """An ordinary reply is no stop's text, and a marker on anything but an AI message names none."""
        reply = AIMessage(content="an ordinary reply")
        marked_tool = ToolMessage(
            content="not a model's words",
            tool_call_id="tc-1",
            response_metadata={STOP_ANSWER_METADATA_KEY: True},
        )
        run = _make_run()

        with patch("app.agents.core.subagents.subagent_runner.log"), self._entries([]):
            await _process_updates_payload(run, {"agent": {"messages": [reply, marked_tool]}})

        assert run.stop_answer is None

    @pytest.mark.asyncio
    async def test_only_tool_bearing_messages_are_captured(self):
        """The filter reads tool_calls defensively: some messages in an update carry no such attribute at all."""
        ai = AIMessage(content="", tool_calls=[{"name": "web_search", "args": {}, "id": "tc-1"}])
        plain = HumanMessage(content="not a tool call")
        run = _make_run()

        with patch("app.agents.core.subagents.subagent_runner.log"), self._entries([]):
            await _process_updates_payload(run, {"agent": {"messages": [plain, ai]}})

        assert run.run_messages == [ai]

    @pytest.mark.asyncio
    async def test_the_extractor_receives_this_nodes_update_and_the_runs_own_state(self):
        metadata = {"icon_url": "https://icon.png"}
        run = _make_run(integration_metadata=metadata)
        run.emitted_tool_calls.add("tc-already")
        state_update = {"messages": []}

        with (
            patch("app.agents.core.subagents.subagent_runner.log"),
            self._entries([]) as mock_extract,
        ):
            await _process_updates_payload(run, {"agent": state_update})

        assert mock_extract.call_args.args == ()
        assert mock_extract.call_args.kwargs == {
            "state_update": state_update,
            "emitted_tool_calls": {"tc-already"},
            "integration_metadata": metadata,
            "user_id": "u1",
        }

    @pytest.mark.asyncio
    async def test_announcing_a_call_claims_its_result_for_this_stream_and_subagent(self):
        """note_tool_output_owner stops "messages" mode re-emitting the same ToolMessage untagged."""
        run = _make_run(subagent_id="sub-1", ctx_overrides={"stream_id": "s-1"})

        with (
            patch("app.agents.core.subagents.subagent_runner.log"),
            patch("app.agents.core.subagents.subagent_runner.note_tool_output_owner") as mock_note,
            self._entries([("tc-1", {"name": "web_search"})]),
        ):
            await _process_updates_payload(run, {"agent": {"messages": []}})

        assert mock_note.call_args_list == [call("s-1", "tc-1", "sub-1")]

    @pytest.mark.asyncio
    async def test_a_run_with_no_stream_id_claims_against_the_empty_string(self):
        run = _make_run(subagent_id="sub-1", ctx_overrides={"stream_id": None})

        with (
            patch("app.agents.core.subagents.subagent_runner.log"),
            patch("app.agents.core.subagents.subagent_runner.note_tool_output_owner") as mock_note,
            self._entries([("tc-1", {"name": "web_search"})]),
        ):
            await _process_updates_payload(run, {"agent": {"messages": []}})

        assert mock_note.call_args_list == [call("", "tc-1", "sub-1")]

    @pytest.mark.asyncio
    async def test_a_subagents_tool_data_carries_its_id_beside_the_entry(self):
        writer = MagicMock()
        run = _make_run(stream_writer=writer, subagent_id="sub-1")
        tool_entry = {"name": "web_search", "args": {"q": "test"}}

        with (
            patch("app.agents.core.subagents.subagent_runner.log"),
            self._entries([("tc-1", tool_entry)]),
        ):
            await _process_updates_payload(run, {"agent": {"messages": []}})

        assert writer.call_args_list == [
            call({"tool_data": {**tool_entry, "subagent_id": "sub-1"}})
        ]
        # The entry itself is never mutated in place — the tagged copy is a new dict.
        assert tool_entry == {"name": "web_search", "args": {"q": "test"}}

    @pytest.mark.asyncio
    async def test_without_a_subagent_id_the_entry_is_written_untagged(self):
        writer = MagicMock()
        run = _make_run(stream_writer=writer, subagent_id=None)
        tool_entry = {"name": "web_search", "args": {"q": "test"}}

        with (
            patch("app.agents.core.subagents.subagent_runner.log"),
            self._entries([("tc-1", tool_entry)]),
        ):
            await _process_updates_payload(run, {"agent": {"messages": []}})

        assert writer.call_args_list == [call({"tool_data": tool_entry})]


# ---------------------------------------------------------------------------
# _consume_stream_event — the per-mode dispatch
# ---------------------------------------------------------------------------


# The thread _make_ctx gives a run, as build_agent_config stamps it on that run's chunks.
_OWN: dict[str, object] = {"agent_thread_id": "t1"}
_SPAWN_THREAD = "spawn_conv_call_1"


class TestConsumeStreamEvent:
    """The "messages" branch hands the run and the payload to the handler, which decides where the chunk's output is routed."""

    @pytest.mark.asyncio
    async def test_the_messages_handler_gets_the_run_and_the_payload(self):
        run = _make_run()
        payload = (AIMessageChunk(content="hi"), {})

        with patch(
            "app.agents.core.subagents.subagent_runner._process_messages_payload"
        ) as mock_handler:
            await _consume_stream_event(run, "messages", payload)

        assert mock_handler.call_args == call(run, payload)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("stream_id", "claimed_under"), [("s-1", "s-1"), (None, "")], ids=["stream", "no-stream"]
    )
    async def test_a_tool_result_is_claimed_under_the_runs_stream_id(
        self, stream_id: str | None, claimed_under: str
    ):
        writer = MagicMock()
        run = _make_run(
            stream_writer=writer, subagent_id="sub-1", ctx_overrides={"stream_id": stream_id}
        )
        payload: tuple[ToolMessage, dict[str, object]] = (
            ToolMessage(content="3 unread", tool_call_id="tc-1", name="read"),
            {},
        )

        with patch(
            "app.agents.core.subagents.subagent_runner.claim_tool_output", return_value=True
        ) as mock_claim:
            await _consume_stream_event(run, "messages", payload)

        assert mock_claim.call_args == call(claimed_under, "tc-1", "sub-1")
        assert writer.call_args == call(
            {
                "tool_output": {
                    "tool_call_id": "tc-1",
                    "output": "3 unread",
                    "subagent_id": "sub-1",
                    "failed": False,
                }
            }
        )

    @pytest.mark.asyncio
    async def test_a_failed_command_tool_result_carries_its_outcome_to_the_client(self):
        writer = MagicMock()
        run = _make_run(stream_writer=writer, subagent_id="sub-1")
        message = ToolMessage(
            content="exit_code: 3",
            tool_call_id="tc-1",
            name="bash",
            artifact=ToolRunOutcome(exit_code=3, failed=True),
        )

        with patch(
            "app.agents.core.subagents.subagent_runner.claim_tool_output", return_value=True
        ):
            await _consume_stream_event(run, "messages", (message, {}))

        assert writer.call_args == call(
            {
                "tool_output": {
                    "tool_call_id": "tc-1",
                    "output": "exit_code: 3",
                    "subagent_id": "sub-1",
                    "exit_code": 3,
                    "failed": True,
                }
            }
        )

    @pytest.mark.regression
    @pytest.mark.asyncio
    async def test_a_spawned_subagents_finish_is_never_the_runs_answer(self):
        """Regression: a desk's briefing was dropped and its subagent's finish_task result delivered instead."""
        run = _make_run()

        await _consume_stream_event(
            run,
            "messages",
            (
                ToolMessage(content="thread: 1a2b | ...", tool_call_id="tc-9", name="finish_task"),
                {"agent_thread_id": _SPAWN_THREAD},
            ),
        )
        await _consume_stream_event(
            run, "messages", (AIMessageChunk(content="2 need you", id="m-1"), _OWN)
        )

        assert run.complete_message == "2 need you"

    @pytest.mark.regression
    @pytest.mark.asyncio
    async def test_a_spawned_subagents_reply_is_never_part_of_the_runs_answer(self):
        """Regression: a desk's subagents' replies were delivered glued in front of its briefing."""
        run = _make_run()

        await _consume_stream_event(
            run,
            "messages",
            (
                AIMessageChunk(content="fetched_at: 1793963246", id="m-9"),
                {"agent_thread_id": _SPAWN_THREAD},
            ),
        )
        await _consume_stream_event(
            run, "messages", (AIMessageChunk(content="2 need you", id="m-1"), _OWN)
        )

        assert run.complete_message == "2 need you"

    @pytest.mark.asyncio
    async def test_the_runs_own_finish_is_its_answer(self):
        run = _make_run()

        await _consume_stream_event(
            run,
            "messages",
            (ToolMessage(content="the answer", tool_call_id="tc-1", name="finish_task"), _OWN),
        )

        assert run.complete_message == "the answer"


# ---------------------------------------------------------------------------
# _finalize_run
# ---------------------------------------------------------------------------


_NARRATION = (
    "The test_agent subagent ended without running any tool; it only produced "
    'planning text: "I will send the email". Re-issue the task with an '
    "explicit instruction to perform the action."
)


class TestFinalizeRun:
    """What a drained (or paused) run turns into, and the wide-event fields the outcome is stamped with."""

    @staticmethod
    def _ctx_overrides() -> dict[str, object]:
        return {
            "initial_state": {
                "messages": [HumanMessage(content="a"), HumanMessage(content="b")],
                "todos": [],
            }
        }

    def test_a_narration_only_run_is_reported_as_an_actionable_failure(self):
        run = _make_run(ctx_overrides=self._ctx_overrides())
        run.held.texts["m1"] = "I will send the email"

        with patch("app.agents.core.subagents.subagent_runner.log") as mock_log:
            outcome = _finalize_run(run)

        assert outcome.text == _NARRATION
        assert mock_log.warning.call_args == call(
            "subagent_returned_narration_only", subagent_name="test_agent"
        )
        assert mock_log.set.call_args == call(
            subagent={
                "name": "test_agent",
                "provider": "test",
                "response_length": len(_NARRATION),
                "messages_count": 2,
            }
        )

    def test_the_executors_plain_answer_is_its_answer(self):
        """A collection run's whole job is to report what landed, in words; nothing re-issues the executor."""
        run = _make_run(ctx_overrides={**self._ctx_overrides(), "integration_id": "executor"})
        run.held.texts["m1"] = "The report is drafted and saved."

        with patch("app.agents.core.subagents.subagent_runner.log"):
            outcome = _finalize_run(run)

        assert outcome.text == "The report is drafted and saved."

    def test_an_announced_tool_call_makes_the_same_text_an_ordinary_result(self):
        """A run that announced a call did the work, even if no ToolMessage came back before the stream ended."""
        run = _make_run(ctx_overrides=self._ctx_overrides())
        run.held.texts["m1"] = "I will send the email"
        run.emitted_tool_calls.add("tc-1")

        with patch("app.agents.core.subagents.subagent_runner.log") as mock_log:
            outcome = _finalize_run(run)

        assert outcome.text == "I will send the email"
        mock_log.warning.assert_not_called()
        assert mock_log.set.call_args == call(
            subagent={
                "name": "test_agent",
                "provider": "test",
                "response_length": len("I will send the email"),
                "messages_count": 2,
            }
        )


# ---------------------------------------------------------------------------
# prepare_executor_execution
# ---------------------------------------------------------------------------


class TestPrepareExecutorExecution:
    @pytest.fixture(autouse=True)
    def _mock_uploaded_files(self):
        # prepare_executor_execution surfaces conversation uploads via
        # FileService.list_conversation_files (a database query). Unit tests must
        # not touch the DB, so stub it out for the whole class.
        with patch(
            "app.agents.core.subagents.subagent_runner.FileService.list_conversation_files",
            new_callable=AsyncMock,
            return_value=[],
        ):
            yield

    def _prepare_patches(self, build_config, graph=None):
        """Everything prepare_executor_execution reaches outside itself."""
        return (
            patch(
                "app.agents.core.graph_manager.GraphManager.get_graph",
                new_callable=AsyncMock,
                return_value=graph if graph is not None else _graph_with_an_empty_thread(),
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.build_agent_config",
                build_config,
            ),
            patch(
                "app.helpers.message_helpers.create_system_message",
                return_value=SystemMessage(content="executor sys"),
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.assemble_context",
                new_callable=AsyncMock,
                return_value=AssembledContext(
                    stable=SystemMessage(
                        content="ctx", additional_kwargs={"dynamic_context": True}
                    ),
                    volatile=None,
                ),
            ),
        )

    @pytest.mark.asyncio
    async def test_the_executors_config_is_built_from_the_conversation_it_belongs_to(self):
        """The executor gets its OWN config, derived from comms's; every argument here is load-bearing."""
        build_config = AsyncMock(return_value={"configurable": {"thread_id": "executor_t1"}})
        configurable: AgentConfigurable = {
            "user_id": "u1",
            "thread_id": "t1",
            "email": "t@t.com",
            "user_name": "Test",
        }
        graph, config, system, context = self._prepare_patches(build_config)
        with graph, config, system, context:
            await prepare_executor_execution(task="run tests", configurable=configurable)

        assert build_config.call_args.args == ()
        # Dataclass equality, so this stays exactly as strict as the flat-kwargs
        # dict it replaced: every field of every group has to match.
        assert build_config.call_args.kwargs == {
            "identity": AgentIdentity(
                conversation_id="t1",
                user={"user_id": "u1", "email": "t@t.com", "name": "Test"},
                agent_name="executor_agent",
            ),
            "lane": AgentLane(role=AgentRole.EXECUTOR, dev_option=None, reasoning_effort="low"),
            "thread": AgentThread(
                thread_id="executor_t1",
                base_configurable=configurable,
                subagent_id="executor_agent",
                vfs_session_id="t1",
                recursion_limit=EXECUTOR_SEGMENT_STEPS,
            ),
        }

    @pytest.mark.asyncio
    async def test_the_users_own_request_rides_to_the_executors_context_with_the_bare_task(self):
        """The executor recalls on the message comms already recalled on, and on the unenhanced task."""
        build_config = AsyncMock(return_value={"configurable": {"thread_id": "executor_t1"}})
        graph, config, system, context = self._prepare_patches(build_config)
        with graph, config, system, context as mock_assemble:
            await prepare_executor_execution(
                task="book the usual table",
                configurable={
                    "user_id": "u1",
                    "thread_id": "t1",
                    "email": "t@t.com",
                    "user_name": "Test",
                    "user_request": "can you book our usual table for Friday?",
                },
            )

        ctx = mock_assemble.call_args.args[0]
        assert ctx.request_query == "can you book our usual table for Friday?"
        assert ctx.query == "book the usual table"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("task", "loaded"),
        [
            (
                f"triage the inbox\n\n{PLAYBOOK_CHECK_TAG}\nDecide on the playbook.",
                [
                    "read_run_record",
                    "read_playbook",
                    "write_playbook",
                    "decline_playbook",
                    "disable_playbook",
                ],
            ),
            (f"explain what {PLAYBOOK_CHECK_TAG} means", []),
        ],
        ids=["asked to decide", "only quotes the tag"],
    )
    async def test_a_run_asked_to_decide_on_a_playbook_opens_holding_its_tools(
        self, task: str, loaded: list[str]
    ):
        build_config = AsyncMock(return_value={"configurable": {"thread_id": "executor_t1"}})
        graph, config, system, context = self._prepare_patches(build_config)
        connected = patch(
            "app.agents.core.subagents.subagent_runner.get_live_connected_integration_ids",
            new_callable=AsyncMock,
            return_value=set(),
        )
        with graph, config, system, context, connected:
            ctx, error = await prepare_executor_execution(
                task=task, configurable={"user_id": "u1", "thread_id": "t1", "email": "t@t.com"}
            )

        assert error is None and ctx is not None and ctx.initial_state is not None
        assert ctx.initial_state["selected_tool_ids"] == loaded

    @pytest.mark.asyncio
    async def test_extend_opens_with_named_matches_implicit_connected_domain_apps(self):
        from app.agents.core.subagents.subagent_runner import _extend_opens_with_named

        with patch(
            "app.agents.core.subagents.subagent_runner.get_live_connected_integration_ids",
            new_callable=AsyncMock,
            return_value={"gmail", "linear"},
        ):
            assert await _extend_opens_with_named([], "check my tickets", "u1") == ["linear"]
            assert await _extend_opens_with_named([], "any unread emails in my inbox?", "u1") == [
                "gmail"
            ]
            assert await _extend_opens_with_named([], "what is on my calendar?", "u1") == []
            assert await _extend_opens_with_named([], "create a pdf report", "u1") == ["docgen"]

    @pytest.mark.asyncio
    async def test_extend_opens_with_named_avoids_rival_cold_toolkits_in_same_domain(self):
        from app.agents.core.subagents.subagent_runner import _extend_opens_with_named

        all_connected = {
            "calcom",
            "github",
            "gmail",
            "googlecalendar",
            "googledocs",
            "googledrive",
            "googlesheets",
            "linear",
            "notion",
            "outlook",
        }
        with patch(
            "app.agents.core.subagents.subagent_runner.get_live_connected_integration_ids",
            new_callable=AsyncMock,
            return_value=all_connected,
        ):
            # Explicit Linear prompt must NEVER eagerly register 790 GitHub tools.
            assert await _extend_opens_with_named([], "Show my open Linear issues", "u1") == [
                "linear"
            ]
            # Calendar prompts (explicit or implicit) must NEVER register 175 Cal.com tools or Outlook.
            assert await _extend_opens_with_named(
                [], "What is on my Google Calendar today?", "u1"
            ) == ["googlecalendar"]
            assert await _extend_opens_with_named([], "What is on my calendar today?", "u1") == [
                "googlecalendar"
            ]
            # Cal.com booking prompt opens ONLY calcom.
            assert await _extend_opens_with_named([], "Show my Cal.com bookings", "u1") == [
                "calcom"
            ]
            # Google Drive & Docs open on turn 1 via live connected status (incl. underscore slug).
            assert await _extend_opens_with_named(
                [], "List my 5 most recent Google Drive files", "u1"
            ) == ["googledrive"]
            assert await _extend_opens_with_named([], "Search my google_drive files", "u1") == [
                "googledrive"
            ]
            assert await _extend_opens_with_named(
                [], "List my 5 most recent Google Docs", "u1"
            ) == ["googledocs"]
            # Implicit multi-domain & explicit multi-app prompts still open both apps cleanly.
            assert await _extend_opens_with_named([], "Check my inbox and calendar", "u1") == [
                "gmail",
                "googlecalendar",
            ]
            assert await _extend_opens_with_named(
                [], "Show my open Linear issues and GitHub PRs", "u1"
            ) == ["github", "linear"]

        # Explicit Google Docs prompt when only Notion is connected must NOT falsely open Notion.
        with patch(
            "app.agents.core.subagents.subagent_runner.get_live_connected_integration_ids",
            new_callable=AsyncMock,
            return_value={"notion"},
        ):
            assert (
                await _extend_opens_with_named([], "List my 5 most recent Google Docs", "u1") == []
            )

    @pytest.mark.asyncio
    async def test_the_dev_executor_model_comms_stashed_becomes_this_runs_dev_option(self):
        """DEV-ONLY: without this the executor silently inherits comms's lane and the header's picker does nothing."""
        build_config = AsyncMock(return_value={"configurable": {"thread_id": "executor_t1"}})
        graph, config, system, context = self._prepare_patches(build_config)
        with graph, config, system, context:
            await prepare_executor_execution(
                task="run tests",
                configurable={
                    "user_id": "u1",
                    "thread_id": "t1",
                    "email": "t@t.com",
                    "user_name": "Test",
                    "dev_executor_model": "minimax-m3",
                },
            )

        assert build_config.call_args.kwargs["lane"].dev_option == DEV_MODEL_OPTIONS["minimax-m3"]

    @pytest.mark.asyncio
    async def test_an_unknown_stashed_id_selects_no_dev_option(self):
        build_config = AsyncMock(return_value={"configurable": {"thread_id": "executor_t1"}})
        graph, config, system, context = self._prepare_patches(build_config)
        with graph, config, system, context:
            await prepare_executor_execution(
                task="run tests",
                configurable={
                    "user_id": "u1",
                    "thread_id": "t1",
                    "email": "t@t.com",
                    "user_name": "Test",
                    "dev_executor_model": "no-such-model",
                },
            )

        assert build_config.call_args.kwargs["lane"].dev_option is None

    @pytest.mark.asyncio
    async def test_happy_path(self):
        mock_graph = _graph_with_an_empty_thread()

        with (
            patch(
                "app.agents.core.graph_manager.GraphManager.get_graph",
                new_callable=AsyncMock,
                return_value=mock_graph,
            ) as get_graph,
            patch(
                "app.agents.core.subagents.subagent_runner.build_agent_config",
                return_value={"configurable": {"thread_id": "executor_t1"}},
            ),
            patch(
                "app.helpers.message_helpers.create_system_message",
                return_value=SystemMessage(content="executor sys"),
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.assemble_context",
                new_callable=AsyncMock,
                return_value=AssembledContext(
                    stable=SystemMessage(
                        content="ctx", additional_kwargs={"dynamic_context": True}
                    ),
                    volatile=None,
                ),
            ),
        ):
            ctx, error = await prepare_executor_execution(
                task="run tests",
                configurable={
                    "user_id": "u1",
                    "thread_id": "t1",
                    "email": "t@t.com",
                    "user_name": "Test",
                },
            )

        assert error is None
        assert ctx is not None
        assert ctx.agent_name == "executor_agent"
        assert ctx.integration_id == "executor"
        assert ctx.subagent_graph is mock_graph
        get_graph.assert_awaited_once_with(GraphName.EXECUTOR)
        # A fresh executor run starts with no todos carried over from the last one.
        assert present(ctx.initial_state)["todos"] == []

    @pytest.mark.asyncio
    async def test_executor_graph_unavailable(self):
        with patch(
            "app.agents.core.graph_manager.GraphManager.get_graph",
            new_callable=AsyncMock,
            side_effect=GraphUnavailableError("executor_agent", "provider failed in test"),
        ):
            ctx, error = await prepare_executor_execution(
                task="task",
                configurable={"user_id": "u1", "thread_id": "t1"},
            )

        assert ctx is None
        assert "not available" in present(error)

    @pytest.mark.asyncio
    async def test_the_tool_the_user_picked_is_named_and_its_app_opened(self):
        """When tool_category matches a known subagent, a hint is injected."""
        mock_graph = _graph_with_an_empty_thread()
        github = _make_subagent("github", "gh", "github_agent", "github")

        with (
            patch(
                "app.agents.core.graph_manager.GraphManager.get_graph",
                new_callable=AsyncMock,
                return_value=mock_graph,
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.build_agent_config",
                return_value={"configurable": {"thread_id": "executor_t1"}},
            ),
            patch(
                "app.helpers.message_helpers.create_system_message",
                return_value=SystemMessage(content="executor sys"),
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.assemble_context",
                new_callable=AsyncMock,
                return_value=AssembledContext(
                    stable=SystemMessage(
                        content="ctx", additional_kwargs={"dynamic_context": True}
                    ),
                    volatile=None,
                ),
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.get_subagent_by_id",
                return_value=github,
            ),
        ):
            ctx, error = await prepare_executor_execution(
                task="search repos",
                configurable={
                    "user_id": "u1",
                    "thread_id": "t1",
                    "tool_category": "github",
                    "selected_tool": "github_search_repos",
                },
            )

        assert error is None
        # Found by slot, not position: the clock now trails the task, so an
        # index-based lookup would silently read the wrong message.
        task_msg = next(
            m
            for m in present(present(ctx).initial_state)["messages"]
            if m.type == "human" and not m.additional_kwargs.get("time_context")
        )
        assert task_msg.content == (
            "search repos\n\nThe user picked the 'github_search_repos' tool for this: use it."
        )
        assert present(present(ctx).initial_state)["opens_with"] == ["github"]

    @pytest.mark.asyncio
    async def test_a_run_handed_nothing_opens_with_nothing(self):
        mock_graph = _graph_with_an_empty_thread()

        with (
            patch(
                "app.agents.core.graph_manager.GraphManager.get_graph",
                new_callable=AsyncMock,
                return_value=mock_graph,
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.build_agent_config",
                return_value={"configurable": {"thread_id": "executor_t1"}},
            ),
            patch(
                "app.helpers.message_helpers.create_system_message",
                return_value=SystemMessage(content="executor sys"),
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.assemble_context",
                new_callable=AsyncMock,
                return_value=AssembledContext(
                    stable=SystemMessage(
                        content="ctx", additional_kwargs={"dynamic_context": True}
                    ),
                    volatile=None,
                ),
            ),
        ):
            ctx, error = await prepare_executor_execution(
                task="plain task",
                configurable={
                    "user_id": "u1",
                    "thread_id": "t1",
                },
            )

        state = present(present(ctx).initial_state)
        assert state["opens_with"] == []
        task_msg = next(m for m in state["messages"] if m.content == "plain task")
        assert task_msg.type == "human"

    @pytest.mark.asyncio
    async def test_stream_id_propagated(self):
        mock_graph = _graph_with_an_empty_thread()

        with (
            patch(
                "app.agents.core.graph_manager.GraphManager.get_graph",
                new_callable=AsyncMock,
                return_value=mock_graph,
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.build_agent_config",
                return_value={"configurable": {"thread_id": "executor_t1"}},
            ),
            patch(
                "app.helpers.message_helpers.create_system_message",
                return_value=SystemMessage(content="sys"),
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.assemble_context",
                new_callable=AsyncMock,
                return_value=AssembledContext(
                    stable=SystemMessage(
                        content="ctx", additional_kwargs={"dynamic_context": True}
                    ),
                    volatile=None,
                ),
            ),
        ):
            ctx, error = await prepare_executor_execution(
                task="task",
                configurable={"user_id": "u1", "thread_id": "t1"},
                stream_id="my-stream-id",
            )

        assert present(ctx).stream_id == "my-stream-id"

    @pytest.mark.asyncio
    async def test_vfs_session_id_fallback_to_thread_id(self):
        """When vfs_session_id is not in configurable, thread_id is used."""
        mock_graph = _graph_with_an_empty_thread()

        with (
            patch(
                "app.agents.core.graph_manager.GraphManager.get_graph",
                new_callable=AsyncMock,
                return_value=mock_graph,
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.build_agent_config",
                return_value={"configurable": {"thread_id": "executor_t1"}},
            ) as mock_build_config,
            patch(
                "app.helpers.message_helpers.create_system_message",
                return_value=SystemMessage(content="sys"),
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.assemble_context",
                new_callable=AsyncMock,
                return_value=AssembledContext(
                    stable=SystemMessage(
                        content="ctx", additional_kwargs={"dynamic_context": True}
                    ),
                    volatile=None,
                ),
            ),
        ):
            await prepare_executor_execution(
                task="task",
                configurable={"user_id": "u1", "thread_id": "t1"},
            )

        call_kwargs = mock_build_config.call_args.kwargs
        assert call_kwargs["thread"].vfs_session_id == "t1"

    @pytest.mark.asyncio
    async def test_the_seed_carries_the_tier_the_user_and_the_unenhanced_query(self):
        """The query must stay the ORIGINAL task; the workflow section injected into enhanced_task would pollute the search."""
        build_config = AsyncMock(return_value={"configurable": {"thread_id": "executor_t1"}})
        graph, config, system, context = self._prepare_patches(build_config)
        with graph, config, system, context as mock_assemble:
            ctx, error = await prepare_executor_execution(
                task="run tests",
                configurable={"user_id": "u1", "thread_id": "t1", "workflow_id": "wf-1"},
            )

        assert error is None
        seed_ctx = mock_assemble.call_args.args[0]
        assert seed_ctx.tier is AgentTier.EXECUTOR
        assert seed_ctx.user_id == "u1"
        assert seed_ctx.query == "run tests"

        task_msg = next(
            m
            for m in present(present(ctx).initial_state)["messages"]
            if m.type == "human" and not m.additional_kwargs.get("time_context")
        )
        # The seeded turn is the enhanced text, addressed to the executor by name.
        assert task_msg.additional_kwargs["visible_to"] == {"executor_agent"}
        assert isinstance(task_msg.content, str)
        assert task_msg.content.startswith("run tests\n")
        assert task_msg.content != "run tests"

    @pytest.mark.asyncio
    @pytest.mark.parametrize("delivery", list(WorkflowDelivery))
    async def test_a_workflow_run_is_told_its_delivery_mode(
        self, delivery: WorkflowDelivery
    ) -> None:
        build_config = AsyncMock(return_value={"configurable": {"thread_id": "executor_t1"}})
        graph, config, system, context = self._prepare_patches(build_config)
        with graph, config, system, context:
            ctx, _ = await prepare_executor_execution(
                task="run tests",
                configurable={
                    "user_id": "u1",
                    "thread_id": "t1",
                    "workflow_id": "wf-1",
                    "workflow_delivery": delivery,
                },
            )

        task_msg = next(
            m
            for m in present(present(ctx).initial_state)["messages"]
            if m.type == "human" and not m.additional_kwargs.get("time_context")
        )
        assert task_msg.content == f"run tests\n{WORKFLOW_DELIVERY_SECTIONS[delivery]}"

    @pytest.mark.asyncio
    async def test_a_legacy_silent_run_is_told_it_is_silent(self) -> None:
        """A run queued before deploy carries only workflow_notify_on_completion=False."""
        build_config = AsyncMock(return_value={"configurable": {"thread_id": "executor_t1"}})
        graph, config, system, context = self._prepare_patches(build_config)
        legacy: dict[str, object] = {
            "user_id": "u1",
            "thread_id": "t1",
            "workflow_id": "wf-1",
            "workflow_notify_on_completion": False,
        }
        with graph, config, system, context:
            ctx, _ = await prepare_executor_execution(
                task="run tests", configurable=cast("AgentConfigurable", legacy)
            )

        task_msg = next(
            m
            for m in present(present(ctx).initial_state)["messages"]
            if m.type == "human" and not m.additional_kwargs.get("time_context")
        )
        silent = WORKFLOW_DELIVERY_SECTIONS[WorkflowDelivery.SILENT]
        assert task_msg.content == f"run tests\n{silent}"

    @pytest.mark.parametrize(
        ("handed", "category", "opens_with"),
        [
            (["gmail", "todos"], None, ["gmail", "todos"]),
            ([], "notion-mcp", ["notion-mcp"]),
            (["gmail"], "notion-mcp", ["gmail", "notion-mcp"]),
            (["gmail"], "nope", ["gmail"]),
        ],
        ids=["handed", "a picked tool's app", "both", "a category that is no app"],
    )
    async def test_a_run_opens_with_what_it_was_handed_and_the_picked_tools_app(
        self, handed: list[str], category: str | None, opens_with: list[str]
    ):
        notion = _mcp_subagent("notion-mcp", requires_auth=True)
        build_config = AsyncMock(return_value={"configurable": {"thread_id": "executor_t1"}})
        get_graph, build, system, assemble = self._prepare_patches(build_config)
        with (
            get_graph,
            build,
            system,
            assemble,
            patch(
                "app.agents.core.subagents.subagent_runner.get_subagent_by_id",
                side_effect={"notion-mcp": notion}.get,
            ),
        ):
            ctx, _ = await prepare_executor_execution(
                task="find the roadmap page",
                configurable={
                    "user_id": "u1",
                    "thread_id": "t1",
                    "integration_ids": handed,
                    "tool_category": category,
                },
            )

        state = present(present(ctx).initial_state)
        assert state["opens_with"] == opens_with
        assert "find the roadmap page" in [m.content for m in state["messages"]]

    @pytest.mark.parametrize(
        ("task_text", "verbatim", "expected"),
        [
            ("plain task", None, "plain task"),
            ("find Priya's email", "line 1\n\nline 2", "find Priya's email"),
            (f"check inbox\n\n{PLAYBOOK_CHECK_TAG}\nDecide now.", "check inbox", "check inbox"),
        ],
    )
    def test_extract_brief_task_strips_verbatim_and_footers(
        self, task_text: str, verbatim: str | None, expected: str
    ):
        from app.constants.agents import TimeHorizon
        from app.models.ownership_models import ExecutorIntent

        brief = (
            compose_executor_brief(
                task_text,
                ["Done check one"],
                verbatim_request=verbatim,
                intent=ExecutorIntent(
                    desired_outcome="Reply drafted",
                    time_horizon=TimeHorizon.ONE_SHOT,
                ),
            )
            if verbatim is not None
            else task_text
        )
        assert extract_brief_task(brief, verbatim_request=verbatim) == expected

    def test_extract_brief_task_falls_back_when_stripped_text_is_empty(self):
        brief = "Original request (verbatim):\nhello\n\n\n\nOutcome the user actually wants: x"
        assert extract_brief_task(brief, verbatim_request="hello") == brief

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("created_at", "pending", "expects_cleanup"),
        [
            ("2020-01-01T00:00:00+00:00", (), True),
            ("2099-01-01T00:00:00+00:00", (), False),
            ("2020-01-01T00:00:00+00:00", ("tools",), False),
        ],
        ids=["cold-settled", "warm", "cold-in-flight"],
    )
    async def test_prepare_executor_execution_prunes_only_idle_cold_threads(
        self, created_at: str, pending: tuple[str, ...], expects_cleanup: bool
    ):
        from langchain_core.messages import RemoveMessage

        recall_msg = SystemMessage(
            content="old recall", id="old-rec", additional_kwargs={"memory_recall": True}
        )
        big_tool = ToolMessage(content="z" * 2_000, tool_call_id="c1", name="read", id="t1")
        mock_graph = MagicMock()
        mock_graph.aget_state = AsyncMock(
            return_value=MagicMock(
                values={"messages": [recall_msg, big_tool]},
                next=pending,
                created_at=created_at,
            )
        )
        build_config = AsyncMock(return_value={"configurable": {"thread_id": "executor_t1"}})
        get_graph, build, system, assemble = self._prepare_patches(build_config, graph=mock_graph)
        with get_graph, build, system, assemble:
            ctx, error = await prepare_executor_execution(
                task="check status",
                configurable={"user_id": "u1", "thread_id": "t1"},
            )

        assert error is None
        msgs = present(present(ctx).initial_state)["messages"]
        if expects_cleanup:
            assert RemoveMessage(id="old-rec") in msgs
            assert any(
                isinstance(m, ToolMessage) and m.id == "t1" and "[trimmed on wake:" in m.content
                for m in msgs
            )
        else:
            assert not any(isinstance(m, RemoveMessage) for m in msgs)
            assert not any(isinstance(m, ToolMessage) for m in msgs)

    @pytest.mark.asyncio
    async def test_named_connected_providers_auto_open_up_to_two(self):
        gmail = _make_subagent("gmail", "gm", "gmail_agent", "gmail")
        slack = _make_subagent("slack", "sl", "slack_agent", "slack")
        notion = _mcp_subagent("notion", requires_auth=True)
        build_config = AsyncMock(return_value={"configurable": {"thread_id": "executor_t1"}})
        get_graph, build, system, assemble = self._prepare_patches(build_config)
        with (
            get_graph,
            build,
            system,
            assemble,
            patch(
                "app.agents.core.subagents.subagent_runner.providers_named_in",
                return_value=[gmail, slack, notion],
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.get_live_connected_integration_ids",
                new_callable=AsyncMock,
                return_value={"gmail", "notion"},
            ) as mock_connected,
        ):
            ctx, error = await prepare_executor_execution(
                task="check messages",
                configurable={
                    "user_id": "u1",
                    "thread_id": "t1",
                    "user_request": "check Gmail, Slack, and Notion",
                },
            )

        assert error is None
        mock_connected.assert_awaited_once_with("u1")
        assert present(present(ctx).initial_state)["opens_with"] == ["gmail", "notion"]

    @pytest.mark.asyncio
    async def test_two_handed_integrations_skip_auto_open_lookup(self):
        build_config = AsyncMock(return_value={"configurable": {"thread_id": "executor_t1"}})
        get_graph, build, system, assemble = self._prepare_patches(build_config)
        with (
            get_graph,
            build,
            system,
            assemble,
            patch(
                "app.agents.core.subagents.subagent_runner.get_live_connected_integration_ids",
                new_callable=AsyncMock,
            ) as mock_connected,
        ):
            ctx, error = await prepare_executor_execution(
                task="check messages",
                configurable={
                    "user_id": "u1",
                    "thread_id": "t1",
                    "integration_ids": ["gmail", "todos"],
                    "user_request": "check Slack and Notion",
                },
            )

        assert error is None
        mock_connected.assert_not_awaited()
        assert present(present(ctx).initial_state)["opens_with"] == ["gmail", "todos"]


# ---------------------------------------------------------------------------
# reasoning: streamed per delta, persisted per block
# ---------------------------------------------------------------------------


def _thinking(text: str) -> AIMessageChunk:
    return AIMessageChunk(content="", additional_kwargs={"reasoning_content": text})


@contextmanager
def _real_stream_writer(stream_id: str = "s-reasoning"):
    """Drive the run through the REAL session writer over a live session; a MagicMock writer cannot coalesce."""
    session = create_session(stream_id, RunKind.QUEUED)
    yield make_session_writer(stream_id), session


def _collected_reasoning(session: StreamSession) -> list[str]:
    return [evt["reasoning"]["content"] for evt in session.tool_events if "reasoning" in evt]


class TestReasoningPersistsPerBlock:
    """The SAVE coalesces each contiguous run of thinking into one entry.

    One prod conversation ended up carrying ~22k reasoning entries when saved
    per token instead.
    """

    @pytest.mark.asyncio
    async def test_four_deltas_persist_as_two_entries(self):
        with _real_stream_writer() as (writer, session):

            async def _fake_astream(*args, **kwargs):
                yield ("messages", (_thinking("a"), {}))
                yield ("messages", (_thinking("b"), {}))
                yield ("messages", (_thinking("c"), {}))
                yield ("updates", {"agent": {"messages": []}})
                yield ("messages", (_thinking("d"), {}))

            mock_graph = _graph_with_an_empty_thread()
            mock_graph.astream = _fake_astream
            ctx = _make_ctx(subagent_graph=mock_graph)

            with (
                patch("app.agents.core.subagents.subagent_runner.log"),
                patch(
                    "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
                    new_callable=AsyncMock,
                    return_value=[("tc-1", {"name": "web_search"})],
                ),
            ):
                await execute_subagent_stream(ctx, stream_writer=writer)

            # Persistence: the tool call is the only boundary, so two blocks.
            assert _collected_reasoning(session) == ["abc", "d"]

    @pytest.mark.asyncio
    async def test_thinking_with_no_tool_after_it_is_one_entry_not_dropped(self):
        with _real_stream_writer() as (writer, session):

            async def _fake_astream(*args, **kwargs):
                yield ("messages", (_thinking("no tool "), {}))
                yield ("messages", (_thinking("followed this"), {}))

            mock_graph = _graph_with_an_empty_thread()
            mock_graph.astream = _fake_astream
            ctx = _make_ctx(subagent_graph=mock_graph)

            with patch("app.agents.core.subagents.subagent_runner.log"):
                await execute_subagent_stream(ctx, stream_writer=writer)

            assert _collected_reasoning(session) == ["no tool followed this"]

    @pytest.mark.asyncio
    async def test_a_run_that_parks_on_an_approval_keeps_its_thinking(self):
        with _real_stream_writer() as (writer, session):

            async def _fake_astream(*args, **kwargs):
                yield ("messages", (_thinking("this one "), {}))
                yield ("messages", (_thinking("needs a human"), {}))
                yield ("updates", {"__interrupt__": ()})

            mock_graph = _graph_with_an_empty_thread()
            mock_graph.astream = _fake_astream
            ctx = _make_ctx(subagent_graph=mock_graph)

            with patch("app.agents.core.subagents.subagent_runner.log"):
                await execute_subagent_stream(ctx, stream_writer=writer)

            assert _collected_reasoning(session) == ["this one needs a human"]

    @pytest.mark.asyncio
    async def test_two_subagents_thinking_on_one_stream_never_merge(self):
        """Merging on adjacency alone would splice one subagent's thinking into another's block."""
        with _real_stream_writer() as (writer, session):
            writer({"reasoning": {"content": "alpha ", "subagent_id": "sub-1"}})
            writer({"reasoning": {"content": "beta", "subagent_id": "sub-2"}})
            writer({"reasoning": {"content": " more", "subagent_id": "sub-2"}})

            assert _collected_reasoning(session) == ["alpha ", "beta more"]


# ---------------------------------------------------------------------------
# latency: one active span per segment
# ---------------------------------------------------------------------------


def _subagent_count(integration_id: str, status: str) -> float:
    # The span labels the registry integration id, never the per-call row uuid.
    return (
        REGISTRY.get_sample_value(
            "subagent_run_seconds_count", {"subagent_id": integration_id, "status": status}
        )
        or 0.0
    )


def _subagent_sum(integration_id: str, status: str) -> float:
    return (
        REGISTRY.get_sample_value(
            "subagent_run_seconds_sum", {"subagent_id": integration_id, "status": status}
        )
        or 0.0
    )


class _FakeClock:
    """A time stub standing in for subagent_runner.time, one tick per call."""

    def __init__(self, *values: float) -> None:
        self._values = list(values)

    def perf_counter(self) -> float:
        return self._values.pop(0)


class TestSubagentRunLatency:
    @pytest.mark.asyncio
    async def test_finished_segment_observes_success_span(self):
        async def _fake_astream(*args, **kwargs):
            yield ("updates", {"agent": {"messages": [AIMessage(content="done")]}})

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph)
        before = _subagent_count("test", "success")

        with patch("app.agents.core.subagents.subagent_runner.log"):
            outcome = await execute_subagent_stream(
                ctx, stream_writer=MagicMock(), subagent_id="lat-sub"
            )

        assert outcome.text
        assert _subagent_count("test", "success") == before + 1

    @pytest.mark.asyncio
    async def test_per_call_row_id_never_becomes_a_series(self):
        """The span carries the registry integration id, not the per-call UI row uuid."""

        async def _fake_astream(*args, **kwargs):
            yield ("updates", {"agent": {"messages": [AIMessage(content="done")]}})

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph)

        with patch("app.agents.core.subagents.subagent_runner.log"):
            await execute_subagent_stream(
                ctx, stream_writer=MagicMock(), subagent_id="row-uuid-per-call-1"
            )

        assert (
            REGISTRY.get_sample_value(
                "subagent_run_seconds_count",
                {"subagent_id": "row-uuid-per-call-1", "status": "success"},
            )
            is None
        )

    @pytest.mark.asyncio
    async def test_failed_segment_observes_error_span(self):
        async def _fake_astream(*args, **kwargs):
            raise RuntimeError("graph exploded")
            yield ("updates", {})

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph)
        before = _subagent_count("test", "error")

        with (
            patch("app.agents.core.subagents.subagent_runner.log"),
            pytest.raises(RuntimeError, match="graph exploded"),
        ):
            await execute_subagent_stream(ctx, stream_writer=MagicMock(), subagent_id="lat-sub-err")

        assert _subagent_count("test", "error") == before + 1

    @pytest.mark.asyncio
    async def test_stream_is_driven_with_seed_state_segmented_config_and_async_durability(self):
        """Pins the seed state, the three stream modes, the segmented run config and per-step checkpoints."""
        captured: dict[str, Any] = {}

        async def _fake_astream(*args, **kwargs):
            captured["args"] = args
            captured["kwargs"] = kwargs
            yield ("updates", {"agent": {"messages": [AIMessage(content="done")]}})

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph)

        with patch("app.agents.core.subagents.subagent_runner.log"):
            await execute_subagent_stream(ctx, stream_writer=MagicMock())

        assert captured["args"] == (ctx.initial_state,)
        assert captured["kwargs"]["stream_mode"] == ["messages", "custom", "updates"]
        assert captured["kwargs"]["config"] == {
            **ctx.config,
            "configurable": {**ctx.configurable, "segmented": True},
        }
        assert captured["kwargs"]["durability"] == "async"

    @pytest.mark.asyncio
    async def test_custom_mcp_label_collapses_to_one_series(self):
        """A custom MCP integration's user-created name collapses to the literal "custom_mcp"."""

        async def _fake_astream(*args, **kwargs):
            yield ("updates", {"agent": {"messages": [AIMessage(content="done")]}})

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(
            subagent_graph=mock_graph,
            agent_name="custom_mcp_google",
            integration_id="google",
        )
        before = _subagent_count("custom_mcp", "success")

        with patch("app.agents.core.subagents.subagent_runner.log"):
            await execute_subagent_stream(ctx, stream_writer=MagicMock())

        assert _subagent_count("custom_mcp", "success") == before + 1

    @pytest.mark.asyncio
    async def test_label_falls_back_integration_id_then_agent_name_then_unknown(self):
        async def _fake_astream(*args, **kwargs):
            yield ("updates", {"agent": {"messages": [AIMessage(content="done")]}})

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream

        agent_ctx = _make_ctx(subagent_graph=mock_graph, agent_name="test_agent", integration_id="")
        agent_before = _subagent_count("test_agent", "success")
        with patch("app.agents.core.subagents.subagent_runner.log"):
            await execute_subagent_stream(agent_ctx, stream_writer=MagicMock())
        assert _subagent_count("test_agent", "success") == agent_before + 1

        unknown_ctx = _make_ctx(subagent_graph=mock_graph, agent_name="", integration_id="")
        unknown_before = _subagent_count("unknown", "success")
        with patch("app.agents.core.subagents.subagent_runner.log"):
            await execute_subagent_stream(unknown_ctx, stream_writer=MagicMock())
        assert _subagent_count("unknown", "success") == unknown_before + 1

    @pytest.mark.asyncio
    async def test_cancelled_segment_observes_cancelled_span_not_success(self):
        async def _fake_astream(*args, **kwargs):
            yield ("messages", (AIMessageChunk(content="partial"), {}))

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph, stream_id="s-cancel")
        cancelled_before = _subagent_count("test", "cancelled")
        success_before = _subagent_count("test", "success")

        with (
            patch("app.agents.core.subagents.subagent_runner.log"),
            patch(
                "app.agents.core.subagents.subagent_runner.stop_requested",
                new_callable=AsyncMock,
                return_value=True,
            ) as mock_is_cancelled,
        ):
            outcome = await execute_subagent_stream(
                ctx, stream_writer=MagicMock(), subagent_id="lat-cancel"
            )

        mock_is_cancelled.assert_awaited_once_with("s-cancel")
        assert outcome.stopped is True
        assert _subagent_count("test", "cancelled") == cancelled_before + 1
        assert _subagent_count("test", "success") == success_before

    @pytest.mark.asyncio
    async def test_success_span_records_elapsed_seconds_not_the_summed_clock(self):
        async def _fake_astream(*args, **kwargs):
            yield ("updates", {"agent": {"messages": [AIMessage(content="done")]}})

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph)
        before = _subagent_sum("test", "success")

        with (
            patch("app.agents.core.subagents.subagent_runner.log"),
            patch(
                "app.agents.core.subagents.subagent_runner.time",
                new=_FakeClock(100.0, 100.25),
            ),
        ):
            await execute_subagent_stream(ctx, stream_writer=MagicMock(), subagent_id="lat-clock")

        assert _subagent_sum("test", "success") == pytest.approx(before + 0.25)

    @pytest.mark.asyncio
    async def test_error_span_records_elapsed_seconds_not_the_summed_clock(self):
        async def _fake_astream(*args, **kwargs):
            raise RuntimeError("graph exploded")
            yield ("updates", {})

        mock_graph = _graph_with_an_empty_thread()
        mock_graph.astream = _fake_astream
        ctx = _make_ctx(subagent_graph=mock_graph)
        before = _subagent_sum("test", "error")

        with (
            patch("app.agents.core.subagents.subagent_runner.log"),
            patch(
                "app.agents.core.subagents.subagent_runner.time",
                new=_FakeClock(200.0, 200.5),
            ),
            pytest.raises(RuntimeError, match="graph exploded"),
        ):
            await execute_subagent_stream(
                ctx, stream_writer=MagicMock(), subagent_id="lat-clock-err"
            )

        assert _subagent_sum("test", "error") == pytest.approx(before + 0.5)


# ---------------------------------------------------------------------------
# reasoning sources: standard content blocks, and the provider fallback
# ---------------------------------------------------------------------------


async def _reasoning_frames(*chunks: AIMessageChunk) -> list[dict[str, Any]]:
    """Stream the chunks through a run and return the reasoning frames it wrote."""

    async def _fake_astream(*args, **kwargs):
        for chunk in chunks:
            yield ("messages", (chunk, {}))

    mock_graph = _graph_with_an_empty_thread()
    mock_graph.astream = _fake_astream
    writer = MagicMock()
    with patch("app.agents.core.subagents.subagent_runner.log"):
        await execute_subagent_stream(_make_ctx(subagent_graph=mock_graph), stream_writer=writer)
    return [c.args[0]["reasoning"] for c in writer.call_args_list if "reasoning" in c.args[0]]


class TestReasoningDeltaSources:
    async def test_a_standard_reasoning_block_streams_beside_the_answer_text(self):
        chunk = AIMessageChunk(
            content=[
                {"type": "text", "text": "Here is the plan."},
                {"type": "reasoning", "reasoning": "weighing two options"},
            ]
        )

        assert await _reasoning_frames(chunk) == [{"content": "weighing two options"}]

    async def test_several_reasoning_blocks_in_one_chunk_stream_as_one_delta(self):
        chunk = AIMessageChunk(
            content=[
                {"type": "reasoning", "reasoning": "first, "},
                {"type": "reasoning", "reasoning": "then second"},
            ]
        )

        assert await _reasoning_frames(chunk) == [{"content": "first, then second"}]

    async def test_a_v1_content_lists_bare_strings_are_not_reasoning(self):
        chunk = AIMessageChunk(
            content=["plain text", {"type": "reasoning", "reasoning": "checking the date"}],
            response_metadata={"output_version": "v1"},
        )

        assert await _reasoning_frames(chunk) == [{"content": "checking the date"}]

    async def test_a_non_string_provider_reasoning_field_is_streamed_as_text(self):
        # content_blocks only lifts a str reasoning_content; anything else takes the fallback.
        chunk = AIMessageChunk(content="", additional_kwargs={"reasoning_content": {"step": 1}})

        assert await _reasoning_frames(chunk) == [{"content": "{'step': 1}"}]

    async def test_a_chunk_with_no_thinking_streams_no_reasoning(self):
        assert await _reasoning_frames(AIMessageChunk(content="just the answer")) == []


# ---------------------------------------------------------------------------
# the executor's targeted cancel, keyed by the subagent's own thread
# ---------------------------------------------------------------------------

SUBAGENT_THREAD = "spawn_c1_call-1"
_SUPERSTEP: tuple[str, dict[str, dict[str, list[AIMessage]]]] = (
    "updates",
    {"agent": {"messages": []}},
)


def _cancellable_run(*events: tuple[str, Any], stream_id: str | None = "s-1") -> Any:
    async def _fake_astream(*args, **kwargs):
        for event in events:
            yield event

    mock_graph = _graph_with_an_empty_thread()
    mock_graph.astream = _fake_astream
    return _make_ctx(
        subagent_graph=mock_graph,
        config={"configurable": {"thread_id": SUBAGENT_THREAD}},
        configurable={"thread_id": SUBAGENT_THREAD},
        stream_id=stream_id,
    )


async def _drive(ctx: SubagentExecutionContext) -> SubagentOutcome:
    with (
        patch("app.agents.core.subagents.subagent_runner.log"),
        patch(
            "app.agents.core.subagents.subagent_runner.stop_requested",
            new_callable=AsyncMock,
            return_value=False,
        ),
    ):
        return await execute_subagent_stream(ctx, stream_writer=MagicMock())


class TestTheExecutorsCancel:
    async def test_a_cancel_for_this_thread_stops_it_and_says_it_was_stopped(self, fake_redis):
        await SubagentCancel(SUBAGENT_THREAD).request()
        ctx = _cancellable_run(
            _SUPERSTEP, ("messages", (AIMessageChunk(content="should not reach"), {}))
        )

        outcome = await _drive(ctx)

        assert outcome.text == wrap_agent_payload(
            AgentTag.SUBAGENT_CANCELLED, "Stopped by the executor before finishing."
        )
        assert (outcome.segments, outcome.spawns, outcome.checkins, outcome.watch_cut) == (
            1,
            0,
            0,
            None,
        )
        assert isinstance(outcome.turns, int)
        assert await SubagentCancel(SUBAGENT_THREAD).is_requested() is False

    async def test_what_it_said_before_the_cancel_is_what_the_executor_gets(self, fake_redis):
        await SubagentCancel(SUBAGENT_THREAD).request()
        ctx = _cancellable_run(
            ("messages", (AIMessageChunk(content="found 3 of 5 invoices"), {})), _SUPERSTEP
        )

        outcome = await _drive(ctx)

        assert outcome.text == wrap_agent_payload(
            AgentTag.SUBAGENT_CANCELLED, "found 3 of 5 invoices"
        )

    async def test_a_cancel_for_a_sibling_thread_does_not_stop_it(self, fake_redis):
        await SubagentCancel("spawn_c1_call-2").request()

        outcome = await _drive(_cancellable_run(_SUPERSTEP))

        assert outcome.answered is False
        assert await SubagentCancel("spawn_c1_call-2").is_requested() is True

    async def test_a_run_with_no_stream_is_not_cancellable(self, fake_redis):
        await SubagentCancel(SUBAGENT_THREAD).request()

        outcome = await _drive(_cancellable_run(_SUPERSTEP, stream_id=None))

        assert outcome.answered is False
        assert await SubagentCancel(SUBAGENT_THREAD).is_requested() is True

    async def test_the_stopped_segment_is_timed_as_cancelled_under_its_label(self, fake_redis):
        await SubagentCancel(SUBAGENT_THREAD).request()
        count_before = _subagent_count("test", "cancelled")
        sum_before = _subagent_sum("test", "cancelled")

        with patch("app.agents.core.subagents.subagent_runner.time", new=_FakeClock(10.0, 10.75)):
            await _drive(_cancellable_run(_SUPERSTEP))

        assert _subagent_count("test", "cancelled") == count_before + 1
        assert _subagent_sum("test", "cancelled") == pytest.approx(sum_before + 0.75)


class _ColdMcpClient:
    """A user's MCPClient that has not loaded the tool in this process: only its owner lookup knows it."""

    async def named_tools(self) -> dict[str, list[Any]]:
        return {}

    async def resolve_tool_owner(self, tool_name: str) -> str | None:
        return "int_weather" if tool_name == "get_forecast" else None


class _UnknownToolRegistry:
    def get_category_of_tool(self, tool_name: str) -> str:
        return "unknown"

    def get_all_tools_for_search(self) -> list[Any]:
        return []


@pytest.mark.asyncio
async def test_an_executor_runs_custom_mcp_tool_card_names_the_integration_it_came_from() -> None:
    forecast_call = AIMessage(
        content="",
        tool_calls=[{"name": "get_forecast", "args": {"city": "Pune"}, "id": "tc-fc"}],
    )

    async def _fake_astream(*args: Any, **kwargs: Any) -> Any:
        yield ("updates", {"agent": {"messages": [forecast_call]}})

    mock_graph = _graph_with_an_empty_thread()
    mock_graph.astream = _fake_astream
    stream_writer = MagicMock()

    with (
        patch("app.agents.core.subagents.subagent_runner.log"),
        patch(
            "app.agents.core.agent_utils.get_tool_registry",
            new_callable=AsyncMock,
            return_value=_UnknownToolRegistry(),
        ),
        patch(
            "app.services.mcp.mcp_client.get_mcp_client",
            new_callable=AsyncMock,
            return_value=_ColdMcpClient(),
        ),
        patch(
            "app.agents.core.agent_utils.get_mcp_client",
            new_callable=AsyncMock,
            return_value=_ColdMcpClient(),
        ),
        patch(
            "app.agents.core.agent_utils._integration_display",
            new_callable=AsyncMock,
            return_value=("https://weather.example/icon.png", "Bundle Weather"),
        ),
    ):
        await execute_subagent_stream(
            _make_ctx(subagent_graph=mock_graph, user_id="u1"), stream_writer=stream_writer
        )

    card = stream_writer.call_args[0][0]["tool_data"]["data"]
    assert card["tool_category"] == "int_weather"
    assert card["integration_name"] == "Bundle Weather"
    assert card["icon_url"] == "https://weather.example/icon.png"


# ---------------------------------------------------------------------------
# Segments: a run continues past its step limit while it makes progress
# ---------------------------------------------------------------------------

_StreamEvent = tuple[str, object]


def _tool_result(*, progress: bool, thread: str = "t1") -> _StreamEvent:
    kwargs = {LOOP_GUARD_PROGRESS_KWARG: True} if progress else {}
    message = ToolMessage(content="r", tool_call_id="c", name="look", additional_kwargs=kwargs)
    return ("messages", (message, {"agent_thread_id": thread}))


def _reply(text: str) -> _StreamEvent:
    return ("messages", (AIMessageChunk(content=text, id=f"m-{text}"), {}))


def _turn_event(index: int) -> _StreamEvent:
    message = AIMessage(
        content="",
        tool_calls=[{"name": "lookup", "args": {"path": f"f{index}"}, "id": f"c{index}"}],
    )
    return ("updates", {"agent": {"messages": [message]}})


def _reply_turn_event() -> _StreamEvent:
    return ("updates", {"agent": {"messages": [AIMessage(content="working", tool_calls=[])]}})


def _spawn_turn_event(index: int) -> _StreamEvent:
    message = AIMessage(
        content="",
        tool_calls=[
            {"name": "spawn_subagent", "args": {"task": f"slice {index}"}, "id": f"s{index}"}
        ],
    )
    return ("updates", {"agent": {"messages": [message]}})


class _SegmentedGraph:
    """Plays one scripted segment per astream call; a segment marked limited ends in the step limit."""

    def __init__(self, *segments: tuple[list[_StreamEvent], bool]) -> None:
        self.segments = list(segments)
        self.calls: list[tuple[object, dict[str, Any], str]] = []
        self.aget_state = AsyncMock(return_value=MagicMock(values={}))

    async def astream(self, graph_input: object, **kwargs: Any):
        self.calls.append((graph_input, kwargs["config"], kwargs["durability"]))
        events, limited = self.segments[len(self.calls) - 1]
        for event in events:
            yield event
        if limited:
            raise GraphRecursionError("segment used its steps")


async def _run_segments(graph: _SegmentedGraph, **ctx_overrides: Any) -> SubagentOutcome:
    with patch("app.agents.core.subagents.subagent_runner.log"):
        return await execute_subagent_stream(
            _make_ctx(subagent_graph=graph, **ctx_overrides), subagent_id="sub-1"
        )


_RUN_CONFIGURABLE = {"thread_id": "t1", "segmented": True, "subagent_id": "sub-1"}


@pytest.mark.unit
class TestSegments:
    async def test_a_progressing_run_resumes_its_thread_past_each_step_limit(self) -> None:
        graph = _SegmentedGraph(
            ([_tool_result(progress=True)], True),
            ([_tool_result(progress=True)], True),
            ([_tool_result(progress=True)], True),
            ([_reply("done")], False),
        )

        outcome = await _run_segments(graph)

        assert [graph_input for graph_input, _, _ in graph.calls] == [
            {"messages": [], "todos": []},
            None,
            None,
            None,
        ]
        assert [config["configurable"] for _, config, _ in graph.calls] == [_RUN_CONFIGURABLE] * 4
        assert {durability for _, _, durability in graph.calls} == {"async"}
        assert (outcome.text, outcome.stalled) == ("done", False)

    async def test_two_segments_without_progress_wind_down_to_one_report(self) -> None:
        graph = _SegmentedGraph(
            ([_tool_result(progress=True)], True),
            ([_tool_result(progress=False)], True),
            ([_tool_result(progress=False)], True),
            ([_reply("report")], False),
        )

        outcome = await _run_segments(graph)

        configs = [config["configurable"] for _, config, _ in graph.calls]
        assert configs == [_RUN_CONFIGURABLE] * 3 + [{**_RUN_CONFIGURABLE, "winding_down": True}]
        assert graph.calls[-1][0] is None
        assert outcome.stalled is True
        assert outcome.text == wrap_agent_payload(
            AgentTag.RUN_STALLED,
            RUN_STALLED_NOTICE.format(name="The test_agent run", segments=2, report="report"),
        )

    async def test_progress_between_stuck_segments_restarts_the_count(self) -> None:
        graph = _SegmentedGraph(
            ([_tool_result(progress=False)], True),
            ([_tool_result(progress=True)], True),
            ([_tool_result(progress=False)], True),
            ([_reply("done")], False),
        )

        outcome = await _run_segments(graph)

        assert len(graph.calls) == 4
        assert "winding_down" not in graph.calls[-1][1]["configurable"]
        assert (outcome.text, outcome.stalled) == ("done", False)

    async def test_a_long_run_checks_in_with_the_agent_at_the_turn_threshold(self) -> None:
        graph = _SegmentedGraph(
            (
                [_turn_event(0), _turn_event(1), _reply_turn_event(), _tool_result(progress=True)],
                True,
            ),
            ([_turn_event(2), _tool_result(progress=True), _reply("done")], False),
        )
        watcher = RunWatcher(
            WatchConfig(first_checkin_turns=2, extension_turns=(10,), hard_turns=50),
            is_subagent=True,
        )

        with (
            patch(
                "app.agents.core.subagents.subagent_runner.watcher_for",
                return_value=watcher,
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
                new_callable=AsyncMock,
                return_value=[],
            ),
        ):
            outcome = await _run_segments(graph)

        checkin_input = graph.calls[1][0]
        assert isinstance(checkin_input, dict)
        messages = at(checkin_input, "messages")
        assert len(messages) == 1
        assert isinstance(at(messages, 0), HumanMessage)
        assert "Run check-in" in at(messages, 0).content
        assert (outcome.text, outcome.checkins, outcome.turns) == ("done", 1, 4)
        assert (outcome.segments, outcome.spawns, outcome.watch_cut) == (2, 0, None)

    async def test_a_checkin_waits_for_the_pending_tool_call_to_finish(self) -> None:
        graph = _SegmentedGraph(
            ([_turn_event(0), _turn_event(1), _tool_result(progress=True)], True),
            ([_reply_turn_event(), _tool_result(progress=True)], True),
            ([_reply_turn_event(), _tool_result(progress=True)], True),
            ([_reply("done")], False),
        )
        watcher = RunWatcher(
            WatchConfig(first_checkin_turns=2, extension_turns=(10,), hard_turns=50),
            is_subagent=True,
        )

        with (
            patch(
                "app.agents.core.subagents.subagent_runner.watcher_for",
                return_value=watcher,
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
                new_callable=AsyncMock,
                return_value=[],
            ),
        ):
            outcome = await _run_segments(graph)

        assert graph.calls[1][0] is None
        checkin_input = graph.calls[2][0]
        assert isinstance(checkin_input, dict)
        message = at(checkin_input, "messages", 0)
        assert isinstance(message, HumanMessage)
        assert "<run_checkin>" in str(message.content)
        assert "Run check-in" in str(message.content)
        assert graph.calls[3][0] is None
        assert outcome.checkins == 1

    async def test_a_deferred_checkin_is_not_consumed_while_tools_stay_pending(self) -> None:
        graph = _SegmentedGraph(
            ([_turn_event(0), _turn_event(1), _tool_result(progress=True)], True),
            ([_turn_event(2), _turn_event(3), _tool_result(progress=True)], True),
            ([_reply("report")], False),
        )
        watcher = RunWatcher(
            WatchConfig(first_checkin_turns=2, extension_turns=(2, 10), hard_turns=4),
            is_subagent=True,
        )

        with (
            patch(
                "app.agents.core.subagents.subagent_runner.watcher_for",
                return_value=watcher,
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
                new_callable=AsyncMock,
                return_value=[],
            ),
        ):
            outcome = await _run_segments(graph, integration_id=EXECUTOR_INTEGRATION_ID)

        assert graph.calls[1][0] is None
        assert graph.calls[2][1]["configurable"].get("winding_down") is True
        assert outcome.checkins == 1
        assert outcome.watch_cut == "turn_budget_exceeded"

    async def test_a_deferred_checkin_at_the_hard_cap_records_the_cut_instead_of_delivering(
        self,
    ) -> None:
        graph = _SegmentedGraph(
            ([_turn_event(0), _turn_event(1), _tool_result(progress=True)], True),
            ([_reply_turn_event(), _tool_result(progress=True)], True),
            ([_reply("report")], False),
        )
        watcher = RunWatcher(
            WatchConfig(first_checkin_turns=2, extension_turns=(10,), hard_turns=3),
            is_subagent=True,
        )

        with (
            patch(
                "app.agents.core.subagents.subagent_runner.watcher_for",
                return_value=watcher,
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
                new_callable=AsyncMock,
                return_value=[],
            ),
        ):
            outcome = await _run_segments(graph)

        assert outcome.watch_cut == "turn_budget_exceeded"
        assert outcome.checkins == 1
        assert graph.calls[2][1]["configurable"].get("winding_down") is True
        for graph_input, _, _ in graph.calls:
            assert "Run check-in" not in str(graph_input)

    def test_after_segment_delivery_clears_the_pending_prompt(self) -> None:
        watcher = RunWatcher(
            WatchConfig(first_checkin_turns=2, extension_turns=(10,), hard_turns=50),
            is_subagent=True,
        )
        decision = watcher.observe(turns=2, progress=1)
        assert decision.prompt is not None
        run = _make_run()
        run.progress = 1

        graph_input, wrap = _after_segment(run, watcher)

        assert graph_input is not None
        assert wrap is False
        assert watcher.pending_prompt is None
        again, again_wrap = _after_segment(run, watcher)
        assert again is None
        assert again_wrap is False

    def test_after_segment_at_the_hard_cap_wraps_instead_of_delivering(self) -> None:
        watcher = RunWatcher(
            WatchConfig(first_checkin_turns=2, extension_turns=(10,), hard_turns=3),
            is_subagent=True,
        )
        watcher.observe(turns=2, progress=1)
        watcher.note_turns(3)
        run = _make_run()
        run.progress = 1
        run.turns = ["a", "b", "c"]

        graph_input, wrap = _after_segment(run, watcher)

        assert graph_input is None
        assert wrap is True
        assert watcher.stats.cut_reason == "turn_budget_exceeded"
        assert watcher.pending_prompt is None

    async def test_a_second_checkin_uses_the_progress_Since_the_first(self) -> None:
        graph = _SegmentedGraph(
            (
                [_turn_event(0), _turn_event(1), _reply_turn_event(), _tool_result(progress=True)],
                True,
            ),
            ([_turn_event(2), _reply_turn_event()], True),
            ([_reply("done")], False),
        )
        watcher = RunWatcher(
            WatchConfig(first_checkin_turns=2, extension_turns=(2, 10), hard_turns=50),
            is_subagent=True,
        )

        with (
            patch(
                "app.agents.core.subagents.subagent_runner.watcher_for",
                return_value=watcher,
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
                new_callable=AsyncMock,
                return_value=[],
            ),
        ):
            outcome = await _run_segments(graph)

        assert isinstance(graph.calls[1][0], dict)
        second = graph.calls[2][0]
        assert isinstance(second, dict)
        assert "no new verified progress" in str(at(second, "messages", 0).content)
        assert outcome.checkins == 2

    async def test_a_paused_run_keeps_its_checkin_and_spawn_counts(self) -> None:
        graph = _SegmentedGraph(
            (
                [_turn_event(0), _turn_event(1), _reply_turn_event(), _tool_result(progress=True)],
                True,
            ),
            ([_spawn_turn_event(0)], False),
        )
        watcher = RunWatcher(
            WatchConfig(first_checkin_turns=2, extension_turns=(10,), hard_turns=50),
            is_subagent=True,
        )

        clock_calls = {"count": 0}

        def fake_monotonic() -> float:
            clock_calls["count"] += 1
            return 50.0 if clock_calls["count"] > 2 else 0.0

        with (
            patch(
                "app.agents.core.subagents.subagent_runner.watcher_for",
                return_value=watcher,
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.time.monotonic",
                side_effect=fake_monotonic,
            ),
        ):
            outcome = await _run_segments(graph, slot_ends_at=50.0)

        assert outcome.paused is True
        assert (outcome.spawns, outcome.checkins, outcome.segments) == (1, 1, 2)

    async def test_a_deferred_checkin_survives_a_pause_and_is_delivered_on_resume(self) -> None:
        graph = _SegmentedGraph(
            ([_turn_event(0), _turn_event(1), _tool_result(progress=True)], True),
            ([_spawn_turn_event(0)], False),
            ([_reply_turn_event(), _tool_result(progress=True)], True),
            ([_reply("done")], False),
        )
        config = WatchConfig(first_checkin_turns=2, extension_turns=(10,), hard_turns=50)
        configurable = {"thread_id": "t1", "root_request_id": "rr-deferred"}

        def fake_watcher_for(
            *, is_executor: bool, initial_turns: int = 0, state: WatchState | None = None
        ) -> RunWatcher:
            if state is not None:
                return RunWatcher.restore(config, is_subagent=not is_executor, state=state)
            return RunWatcher(config, is_subagent=not is_executor, initial_turns=initial_turns)

        def fake_monotonic() -> float:
            return 50.0 if len(graph.calls) >= 2 else 0.0

        client = fakeredis.aioredis.FakeRedis(decode_responses=True)
        with (
            patch("app.agents.core.subagents.subagent_runner.redis_cache") as cache,
            patch(
                "app.agents.core.subagents.subagent_runner.watcher_for",
                side_effect=fake_watcher_for,
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.time.monotonic",
                side_effect=fake_monotonic,
            ),
        ):
            cache.client = client
            first = await _run_segments(graph, configurable=configurable, slot_ends_at=50.0)
            assert first.paused is True
            stored = json.loads(await client.get("run_turns:t1:rr-deferred"))
            assert "Run check-in" in stored["pending_prompt"]

            second = await _run_segments(graph, configurable=configurable, initial_state=None)

        assert graph.calls[2][0] is None
        delivered = graph.calls[3][0]
        assert isinstance(delivered, dict)
        assert "Run check-in" in str(at(delivered, "messages", 0).content)
        assert (second.text, second.paused, second.checkins, second.watch_cut) == (
            "done",
            False,
            1,
            None,
        )

    async def test_the_inbox_desk_respawn_pattern_is_named_at_the_checkin(self) -> None:
        """The production failure shape: re-delegating the same sub-task in stronger words."""
        spawns = [
            (
                "updates",
                {
                    "agent": {
                        "messages": [
                            AIMessage(
                                content="",
                                tool_calls=[
                                    {
                                        "name": "spawn_subagent",
                                        "args": {"task": "Review the Gmail Follow Ups audit"},
                                        "id": "s1",
                                    }
                                ],
                            )
                        ]
                    }
                },
            ),
            (
                "updates",
                {
                    "agent": {
                        "messages": [
                            AIMessage(
                                content="",
                                tool_calls=[
                                    {
                                        "name": "spawn_subagent",
                                        "args": {
                                            "task": "RETRY: review the gmail follow ups audit NOW"
                                        },
                                        "id": "s2",
                                    }
                                ],
                            )
                        ]
                    }
                },
            ),
        ]
        graph = _SegmentedGraph(
            ([*[_turn_event(i) for i in range(48)], *spawns, _tool_result(progress=True)], True),
            ([_reply_turn_event(), _tool_result(progress=True)], True),
            ([_reply("done")], False),
        )

        with patch(
            "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
            new_callable=AsyncMock,
            return_value=[],
        ):
            outcome = await _run_segments(graph, integration_id=EXECUTOR_INTEGRATION_ID)

        delivered = graph.calls[2][0]
        assert isinstance(delivered, dict)
        content = str(at(delivered, "messages", 0).content)
        assert "same sub-task more than once" in content
        assert outcome.checkins == 1
        assert outcome.spawns == 2
        assert outcome.turns == 51

    async def test_a_deferred_checkin_waits_through_a_pending_segment(self) -> None:
        graph = _SegmentedGraph(
            ([_turn_event(0), _turn_event(1), _tool_result(progress=True)], True),
            ([_turn_event(2), _tool_result(progress=True)], True),
            ([_reply_turn_event(), _tool_result(progress=True)], True),
            ([_reply("done")], False),
        )
        watcher = RunWatcher(
            WatchConfig(first_checkin_turns=2, extension_turns=(10,), hard_turns=50),
            is_subagent=True,
        )

        with (
            patch(
                "app.agents.core.subagents.subagent_runner.watcher_for",
                return_value=watcher,
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
                new_callable=AsyncMock,
                return_value=[],
            ),
        ):
            outcome = await _run_segments(graph)

        assert graph.calls[1][0] is None
        assert graph.calls[2][0] is None
        delivered = graph.calls[3][0]
        assert isinstance(delivered, dict)
        assert outcome.checkins == 1

    async def test_an_executor_seeded_from_its_checkpoint_runs_below_its_cap(self) -> None:
        graph = _SegmentedGraph(([_reply("done")], False))
        graph.aget_state = AsyncMock(
            return_value=MagicMock(
                values={"messages": [AIMessage(content="x") for _ in range(100)]}
            )
        )
        ctx = _make_ctx(
            subagent_graph=graph,
            integration_id=EXECUTOR_INTEGRATION_ID,
            initial_state=None,
            configurable={"thread_id": "t1", "root_request_id": "rr-ckpt"},
        )

        with patch("app.agents.core.subagents.subagent_runner.redis_cache") as cache:
            cache.client.get = AsyncMock(return_value=None)
            cache.client.set = AsyncMock()
            outcome = await execute_subagent_stream(
                ctx, stream_writer=MagicMock(), subagent_id="sub-1"
            )

        assert outcome.watch_cut is None
        assert outcome.turns == 100
        assert "winding_down" not in graph.calls[0][1]["configurable"]

    async def test_a_paused_report_keeps_the_hard_cap_cut(self) -> None:
        graph = _SegmentedGraph(([_spawn_turn_event(0)], False))
        watcher = RunWatcher(
            WatchConfig(first_checkin_turns=5, extension_turns=(5,), hard_turns=10),
            is_subagent=True,
            initial_turns=10,
        )

        with (
            patch(
                "app.agents.core.subagents.subagent_runner.watcher_for",
                return_value=watcher,
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch("app.agents.core.subagents.subagent_runner.time.monotonic", return_value=50.0),
        ):
            outcome = await _run_segments(
                graph, integration_id=EXECUTOR_INTEGRATION_ID, slot_ends_at=50.0
            )

        assert outcome.paused is True
        assert (outcome.watch_cut, outcome.turns, outcome.segments) == (
            "turn_budget_exceeded",
            11,
            1,
        )
        assert outcome.spawns == 1

    async def test_a_resumed_run_at_the_hard_cap_goes_straight_to_its_report(self) -> None:
        graph = _SegmentedGraph(([_reply("report")], False))
        watcher = RunWatcher(
            WatchConfig(first_checkin_turns=5, extension_turns=(5,), hard_turns=10),
            is_subagent=True,
            initial_turns=10,
        )

        with (
            patch(
                "app.agents.core.subagents.subagent_runner.watcher_for",
                return_value=watcher,
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
                new_callable=AsyncMock,
                return_value=[],
            ),
        ):
            outcome = await _run_segments(graph, integration_id=EXECUTOR_INTEGRATION_ID)

        assert len(graph.calls) == 1
        assert graph.calls[0][0] is None
        assert graph.calls[0][1]["configurable"].get("winding_down") is True
        assert (outcome.text, outcome.watch_cut, outcome.turns) == (
            "report",
            "turn_budget_exceeded",
            10,
        )

    async def test_the_hard_cap_at_a_segment_boundary_wraps_up_to_the_report(self) -> None:
        graph = _SegmentedGraph(
            ([_turn_event(0), _turn_event(1), _tool_result(progress=True)], True),
            ([_reply("report")], False),
        )
        watcher = RunWatcher(
            WatchConfig(first_checkin_turns=2, extension_turns=(10,), hard_turns=2),
            is_subagent=True,
        )

        with (
            patch(
                "app.agents.core.subagents.subagent_runner.watcher_for",
                return_value=watcher,
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
                new_callable=AsyncMock,
                return_value=[],
            ),
        ):
            outcome = await _run_segments(graph, integration_id=EXECUTOR_INTEGRATION_ID)

        assert len(graph.calls) == 2
        assert graph.calls[1][1]["configurable"].get("winding_down") is True
        assert outcome.watch_cut == "turn_budget_exceeded"

    async def test_a_checkins_counters_reach_the_wide_event(self) -> None:
        graph = _SegmentedGraph(
            (
                [
                    _turn_event(0),
                    _spawn_turn_event(0),
                    _turn_event(1),
                    _reply_turn_event(),
                    _tool_result(progress=True),
                ],
                True,
            ),
            ([_turn_event(2), _tool_result(progress=True), _reply("done")], False),
        )
        watcher = RunWatcher(
            WatchConfig(first_checkin_turns=2, extension_turns=(10,), hard_turns=50),
            is_subagent=True,
        )
        client = fakeredis.aioredis.FakeRedis(decode_responses=True)

        with (
            patch("app.agents.core.subagents.subagent_runner.log") as mock_log,
            patch("app.agents.core.subagents.subagent_runner.redis_cache") as cache,
            patch(
                "app.agents.core.subagents.subagent_runner.watcher_for",
                return_value=watcher,
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
                new_callable=AsyncMock,
                return_value=[],
            ),
        ):
            cache.client = client
            outcome = await execute_subagent_stream(
                _make_ctx(
                    subagent_graph=graph,
                    configurable={"thread_id": "t1", "root_request_id": "rr-log"},
                ),
                stream_writer=MagicMock(),
                subagent_id="sub-1",
            )

        stamps = [
            call.kwargs["run_watch"]
            for call in mock_log.set.call_args_list
            if "run_watch" in call.kwargs
        ]
        assert stamps and stamps[-1]["checkins"] == 1
        assert stamps[-1]["turns"] == 5
        assert outcome.spawns == 1
        stored = await client.get("run_turns:t1:rr-log")
        assert json.loads(stored)["turns"] == 5

    async def test_an_executor_seeded_below_its_cap_runs_normally(self) -> None:
        graph = _SegmentedGraph(([_reply("done")], False))
        client = fakeredis.aioredis.FakeRedis(decode_responses=True)
        ctx = _make_ctx(
            subagent_graph=graph,
            integration_id=EXECUTOR_INTEGRATION_ID,
            configurable={"thread_id": "t1", "root_request_id": "rr-100"},
        )

        with patch("app.agents.core.subagents.subagent_runner.redis_cache") as cache:
            cache.client = client
            await _store_watch(ctx, watcher_for(is_executor=True, initial_turns=100), 0)
            outcome = await execute_subagent_stream(
                ctx, stream_writer=MagicMock(), subagent_id="sub-1"
            )

        assert outcome.watch_cut is None
        assert outcome.turns == 100
        assert "winding_down" not in graph.calls[0][1]["configurable"]

    def test_finish_call_returns_the_last_declared_outcome_and_id(self) -> None:
        run = _make_run(
            run_messages=[
                ToolMessage(content="earlier", tool_call_id="z0"),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "finish_task",
                            "args": {"outcome": "blocked", "result": "no"},
                            "id": "f0",
                        }
                    ],
                ),
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "finish_task",
                            "args": {"outcome": "done", "result": "ok"},
                            "id": "f1",
                        }
                    ],
                ),
            ]
        )

        assert _finish_call(run) == ("done", "f1")

    def test_finish_call_without_a_call_id_returns_an_empty_id(self) -> None:
        run = _make_run(
            run_messages=[
                AIMessage(
                    content="",
                    tool_calls=[{"name": "finish_task", "args": {"outcome": "done"}, "id": None}],
                )
            ]
        )

        assert _finish_call(run) == ("done", "")

    def test_an_accepted_finish_is_not_reported_refused(self) -> None:
        run = _make_run(
            ctx_overrides={"configurable": {"thread_id": "t1", "root_request_id": "rr-2"}},
            run_messages=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "finish_task",
                            "args": {"outcome": "done", "result": "ok"},
                            "id": "f1",
                        }
                    ],
                ),
                ToolMessage(content="ok", tool_call_id="f1", name="finish_task"),
            ],
        )
        run.finish_result = "ok"

        with patch("app.agents.core.subagents.subagent_runner.emit_finish_observation") as emit:
            _emit_finish_span(run)

        emit.assert_called_once()
        assert emit.call_args.kwargs["refused"] is False

    def test_a_finish_without_its_result_message_is_reported_refused(self) -> None:
        run = _make_run(
            run_messages=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "finish_task",
                            "args": {"outcome": "done", "result": "ok"},
                            "id": "f1",
                        }
                    ],
                )
            ]
        )

        with patch("app.agents.core.subagents.subagent_runner.emit_finish_observation") as emit:
            _emit_finish_span(run)

        emit.assert_called_once()
        assert emit.call_args.kwargs["refused"] is True

    def test_spawn_tasks_collects_only_spawn_calls_with_text_tasks(self) -> None:
        run = _make_run(
            run_messages=[
                ToolMessage(content="earlier", tool_call_id="z0"),
                AIMessage(
                    content="",
                    tool_calls=[
                        {"name": "spawn_subagent", "args": {"task": "alpha"}, "id": "s1"},
                        {"name": "read", "args": {"path": "x"}, "id": "r1"},
                        {"name": "spawn_subagent", "args": {"task": 123}, "id": "s2"},
                    ],
                ),
            ]
        )

        assert _spawn_tasks(run) == ["alpha"]

    def test_a_refused_finish_stays_refused_behind_a_later_question(self) -> None:
        run = _make_run(
            ctx_overrides={"configurable": {"thread_id": "t1", "root_request_id": "rr-1"}},
            run_messages=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "finish_task",
                            "args": {"outcome": "done", "result": "ok"},
                            "id": "f1",
                        }
                    ],
                ),
                ToolMessage(
                    content="not finished", tool_call_id="f1", name="finish_task", status="error"
                ),
                AIMessage(
                    content="",
                    tool_calls=[{"name": "ask_user", "args": {"question": "which?"}, "id": "a1"}],
                ),
                ToolMessage(content="which?", tool_call_id="a1", name="ask_user"),
            ],
        )
        run.finish_result = "which?"

        with patch("app.agents.core.subagents.subagent_runner.emit_finish_observation") as emit:
            _emit_finish_span(run)

        emit.assert_called_once()
        assert emit.call_args.kwargs["outcome"] == "done"
        assert emit.call_args.kwargs["refused"] is True
        assert emit.call_args.kwargs["agent_name"] == "test_agent"
        assert emit.call_args.kwargs["trace_seed"] == "rr-1"

    async def test_seeded_watch_prefers_the_persisted_state(self) -> None:
        client = fakeredis.aioredis.FakeRedis(decode_responses=True)
        ctx = _make_ctx(
            configurable={"thread_id": "t1", "root_request_id": "rr-1"}, initial_state=None
        )

        with patch("app.agents.core.subagents.subagent_runner.redis_cache") as cache:
            cache.client = client
            await _store_watch(ctx, watcher_for(is_executor=False, initial_turns=42), 0)
            seeded = await _seeded_watch(ctx)
            assert seeded is not None and seeded.turns == 42
            assert await client.ttl("run_turns:t1:rr-1") == 86400
            await _store_watch(ctx, watcher_for(is_executor=False), 0)
            seeded = await _seeded_watch(ctx)
            assert seeded is not None and seeded.turns == 42
            await _store_watch(ctx, watcher_for(is_executor=False, initial_turns=1), 0)
            seeded = await _seeded_watch(ctx)
            assert seeded is not None and seeded.turns == 1

    async def test_seeded_watch_is_scoped_to_the_runs_own_thread(self) -> None:
        client = fakeredis.aioredis.FakeRedis(decode_responses=True)
        ctx_a = _make_ctx(
            configurable={"thread_id": "t1", "root_request_id": "rr-1"}, initial_state=None
        )
        ctx_b = _make_ctx(
            configurable={"thread_id": "t2", "root_request_id": "rr-1"}, initial_state=None
        )

        with patch("app.agents.core.subagents.subagent_runner.redis_cache") as cache:
            cache.client = client
            await _store_watch(ctx_a, watcher_for(is_executor=False, initial_turns=42), 0)

            assert await _seeded_watch(ctx_b) is None

    async def test_prior_turn_count_reads_the_checkpoint(self) -> None:
        graph = MagicMock()
        graph.aget_state = AsyncMock(
            return_value=MagicMock(
                values={"messages": [AIMessage(content="a"), AIMessage(content="b")]}
            )
        )
        ctx = _make_ctx(
            subagent_graph=graph,
            initial_state=None,
            configurable={"thread_id": "t1"},
        )

        assert await _prior_turn_count(ctx) == 2

    async def test_prior_turn_count_propagates_a_checkpoint_read_failure(self) -> None:
        graph = MagicMock()
        graph.aget_state = AsyncMock(side_effect=RuntimeError("checkpoint gone"))
        ctx = _make_ctx(
            subagent_graph=graph,
            initial_state=None,
            configurable={"thread_id": "t1"},
        )

        with pytest.raises(RuntimeError, match="checkpoint gone"):
            await _prior_turn_count(ctx)

    async def test_seeded_watch_ignores_a_counter_without_a_root_id(self) -> None:
        client = fakeredis.aioredis.FakeRedis(decode_responses=True)
        await client.set("run_turns:t1:None", "99")
        ctx = _make_ctx(
            initial_state=None,
            configurable={"thread_id": "t1"},
        )

        with (
            patch("app.agents.core.subagents.subagent_runner.redis_cache") as cache,
            patch("app.agents.core.subagents.subagent_runner.log") as mock_log,
        ):
            cache.client = client
            assert await _seeded_watch(ctx) is None

        assert not any(
            "watcher turn seed" in str(call.args[0]) for call in mock_log.warning.call_args_list
        )

    async def test_seeded_watch_propagates_a_counter_read_failure(self) -> None:
        ctx = _make_ctx(
            initial_state=None,
            configurable={"thread_id": "t1", "root_request_id": "rr-1"},
        )

        with (
            patch("app.agents.core.subagents.subagent_runner.redis_cache") as cache,
            patch("app.agents.core.subagents.subagent_runner.log") as mock_log,
        ):
            cache.client = MagicMock(get=AsyncMock(side_effect=RuntimeError("redis down")))
            with pytest.raises(RuntimeError, match="redis down"):
                await _seeded_watch(ctx)

        assert any(
            "Could not read watcher turn seed" in str(call.args[0])
            for call in mock_log.error.call_args_list
        )

    async def test_seeded_watch_raises_on_corrupt_state(self) -> None:
        client = fakeredis.aioredis.FakeRedis(decode_responses=True)
        await client.set("run_turns:t1:rr-1", "not-json")
        ctx = _make_ctx(
            initial_state=None,
            configurable={"thread_id": "t1", "root_request_id": "rr-1"},
        )

        with (
            patch("app.agents.core.subagents.subagent_runner.redis_cache") as cache,
            patch("app.agents.core.subagents.subagent_runner.log") as mock_log,
        ):
            cache.client = client
            with pytest.raises(ValueError, match="^Persisted watcher state is unreadable$"):
                await _seeded_watch(ctx)

        assert any("unreadable" in str(call.args[0]) for call in mock_log.error.call_args_list)

    async def test_seeded_watch_raises_on_a_well_formed_but_invalid_state(self) -> None:
        client = fakeredis.aioredis.FakeRedis(decode_responses=True)
        await client.set("run_turns:t1:rr-1", "{}")
        ctx = _make_ctx(
            initial_state=None,
            configurable={"thread_id": "t1", "root_request_id": "rr-1"},
        )

        with (
            patch("app.agents.core.subagents.subagent_runner.redis_cache") as cache,
            patch("app.agents.core.subagents.subagent_runner.log") as mock_log,
        ):
            cache.client = client
            with pytest.raises(ValueError, match="^Persisted watcher state is unreadable$"):
                await _seeded_watch(ctx)

        assert any("unreadable" in str(call.args[0]) for call in mock_log.error.call_args_list)

    async def test_store_watch_propagates_a_failed_write_when_required(self) -> None:
        ctx = _make_ctx(
            initial_state=None,
            configurable={"thread_id": "t1", "root_request_id": "rr-1"},
        )

        with (
            patch("app.agents.core.subagents.subagent_runner.redis_cache") as cache,
            patch("app.agents.core.subagents.subagent_runner.log") as mock_log,
        ):
            cache.client = MagicMock(set=AsyncMock(side_effect=RuntimeError("redis down")))
            with pytest.raises(RuntimeError, match="redis down"):
                await _store_watch(
                    ctx, watcher_for(is_executor=False, initial_turns=5), 0, required=True
                )

        assert any(
            "Could not store watcher turns" in str(call.args[0])
            for call in mock_log.error.call_args_list
        )

    async def test_store_watch_logs_and_returns_on_a_failed_write_when_not_required(
        self,
    ) -> None:
        ctx = _make_ctx(
            initial_state=None,
            configurable={"thread_id": "t1", "root_request_id": "rr-1"},
        )

        with (
            patch("app.agents.core.subagents.subagent_runner.redis_cache") as cache,
            patch("app.agents.core.subagents.subagent_runner.log") as mock_log,
        ):
            cache.client = MagicMock(set=AsyncMock(side_effect=RuntimeError("redis down")))
            await _store_watch(ctx, watcher_for(is_executor=False, initial_turns=5), 0)

        assert any(
            "Could not store watcher turns" in str(call.args[0])
            for call in mock_log.warning.call_args_list
        )

    async def test_store_watch_without_a_root_id_writes_nothing(self) -> None:
        client = fakeredis.aioredis.FakeRedis(decode_responses=True)
        ctx = _make_ctx(configurable={"thread_id": "t1"})

        with (
            patch("app.agents.core.subagents.subagent_runner.redis_cache") as cache,
            patch("app.agents.core.subagents.subagent_runner.log") as mock_log,
        ):
            cache.client = client
            await _store_watch(ctx, watcher_for(is_executor=False, initial_turns=5), 0)

            assert await client.keys("*") == []
        assert not any(
            "Could not store watcher turns" in str(call.args[0])
            for call in mock_log.warning.call_args_list
        )

    async def test_seeded_watch_fresh_run_is_none(self) -> None:
        ctx = _make_ctx(configurable={"thread_id": "t1", "root_request_id": "rr-1"})

        with (
            patch("app.agents.core.subagents.subagent_runner.redis_cache") as cache,
            patch("app.agents.core.subagents.subagent_runner.log") as mock_log,
        ):
            cache.client.get = AsyncMock(return_value=None)
            cache.client.set = AsyncMock()
            assert await _seeded_watch(ctx) is None

        assert not any(
            "watcher turn seed" in str(call.args[0]) for call in mock_log.warning.call_args_list
        )

    async def test_a_paused_run_is_not_acknowledged_when_its_policy_write_fails(self) -> None:
        graph = _SegmentedGraph(
            (
                [_turn_event(0), _turn_event(1), _reply_turn_event(), _tool_result(progress=True)],
                True,
            ),
            ([_spawn_turn_event(0)], False),
        )
        watcher = RunWatcher(
            WatchConfig(first_checkin_turns=2, extension_turns=(10,), hard_turns=50),
            is_subagent=True,
        )
        clock_calls = {"count": 0}

        def fake_monotonic() -> float:
            clock_calls["count"] += 1
            return 50.0 if clock_calls["count"] > 2 else 0.0

        failing = MagicMock(
            get=AsyncMock(return_value=None),
            set=AsyncMock(side_effect=RuntimeError("redis down")),
        )
        before = _subagent_count("test", "error")
        with (
            patch("app.agents.core.subagents.subagent_runner.redis_cache") as cache,
            patch(
                "app.agents.core.subagents.subagent_runner.watcher_for",
                return_value=watcher,
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
                new_callable=AsyncMock,
                return_value=[],
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.time.monotonic",
                side_effect=fake_monotonic,
            ),
        ):
            cache.client = failing
            with pytest.raises(RuntimeError, match="redis down"):
                await _run_segments(
                    graph,
                    configurable={"thread_id": "t1", "root_request_id": "rr-pause"},
                    slot_ends_at=50.0,
                )

        assert _subagent_count("test", "error") == before + 1

    async def test_a_watcher_read_failure_observes_an_error(self) -> None:
        graph = _SegmentedGraph(([_reply("done")], False))
        failing = MagicMock(get=AsyncMock(side_effect=RuntimeError("redis down")))
        before = _subagent_count("test", "error")

        with patch("app.agents.core.subagents.subagent_runner.redis_cache") as cache:
            cache.client = failing
            with pytest.raises(RuntimeError, match="redis down"):
                await _run_segments(
                    graph, configurable={"thread_id": "t1", "root_request_id": "rr-seed"}
                )

        assert _subagent_count("test", "error") == before + 1

    async def test_a_finished_run_still_returns_when_its_policy_write_fails(self) -> None:
        graph = _SegmentedGraph(([_tool_result(progress=True), _reply("done")], False))
        watcher = RunWatcher(
            WatchConfig(first_checkin_turns=2, extension_turns=(10,), hard_turns=50),
            is_subagent=True,
        )
        failing = MagicMock(
            get=AsyncMock(return_value=None),
            set=AsyncMock(side_effect=RuntimeError("redis down")),
        )

        with (
            patch("app.agents.core.subagents.subagent_runner.redis_cache") as cache,
            patch(
                "app.agents.core.subagents.subagent_runner.watcher_for",
                return_value=watcher,
            ),
            patch(
                "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
                new_callable=AsyncMock,
                return_value=[],
            ),
        ):
            cache.client = failing
            outcome = await _run_segments(
                graph, configurable={"thread_id": "t1", "root_request_id": "rr-done"}
            )

        assert outcome.text == "done"

    async def test_a_spawned_run_s_progress_is_not_its_parent_s(self) -> None:
        graph = _SegmentedGraph(
            ([_tool_result(progress=True, thread="spawn-thread")], True),
            ([_tool_result(progress=True, thread="spawn-thread")], True),
            ([_reply("report")], False),
        )

        outcome = await _run_segments(graph)

        assert outcome.stalled is True

    async def test_a_report_call_that_keeps_going_fails_loudly(self) -> None:
        graph = _SegmentedGraph(([], True), ([], True), ([], True))

        with pytest.raises(RuntimeError) as raised:
            await _run_segments(graph)

        assert str(raised.value) == "test_agent kept going after its tool-less report call"


@pytest.mark.unit
def test_each_stamped_result_of_the_run_itself_counts_once() -> None:
    run = _make_run()
    stamped = ToolMessage(
        content="r",
        tool_call_id="c",
        name="look",
        additional_kwargs={LOOP_GUARD_PROGRESS_KWARG: True},
    )
    plain = ToolMessage(content="r", tool_call_id="d", name="look")

    for message in (stamped, plain, stamped):
        _process_messages_payload(run, (message, {}))

    assert run.progress == 2


@pytest.fixture
def _no_tool_cards() -> Iterator[None]:
    """Announce no tool cards: these runs are about turns and segments, not what the UI shows."""
    with patch(
        "app.agents.core.subagents.subagent_runner.extract_tool_entries_from_update",
        AsyncMock(return_value=[]),
    ):
        yield


def _turn(*names: str) -> _StreamEvent:
    """One agent-node update whose model turn called names, with its token count."""
    message = AIMessage(
        content="",
        tool_calls=[{"name": name, "args": {}, "id": f"{name}-c"} for name in names],
        usage_metadata={"input_tokens": 100, "output_tokens": 1, "total_tokens": 101},
    )
    return ("updates", {"agent": {"messages": [message]}})


def _signalled(signal: StallSignal) -> _StreamEvent:
    message = ToolMessage(
        content="r",
        tool_call_id="c",
        name="look",
        additional_kwargs={LOOP_GUARD_SIGNAL_KWARG: signal.value},
    )
    return ("messages", (message, {"agent_thread_id": "t1"}))


async def _stalled_event(graph: _SegmentedGraph) -> dict[str, Any]:
    with patch("app.agents.core.subagents.subagent_runner.log") as log:
        await execute_subagent_stream(_make_ctx(subagent_graph=graph), subagent_id="sub-1")
    (stalled,) = [
        c.kwargs["run_stalled"] for c in log.set.call_args_list if "run_stalled" in c.kwargs
    ]
    return stalled


@pytest.mark.unit
@pytest.mark.usefixtures("_no_tool_cards")
class TestAStalledRunsTelemetry:
    """What a stalled run was stuck on goes on its wide event, never into its result."""

    async def test_the_loop_guards_latest_signal_names_the_stall(self) -> None:
        graph = _SegmentedGraph(
            ([_turn("look"), _signalled(StallSignal.SAME_RESULT)], True),
            ([_turn("look"), _signalled(StallSignal.IDENTICAL_FAILURE)], True),
            ([_reply("report")], False),
        )
        graph.aget_state = AsyncMock(
            return_value=MagicMock(
                values={
                    "todos": [
                        {"id": "a", "content": "x", "status": "pending", "created_at": ""},
                        {"id": "b", "content": "y", "status": "completed", "created_at": ""},
                    ]
                }
            )
        )

        stalled = await _stalled_event(graph)

        assert stalled == {
            "signal": StallSignal.IDENTICAL_FAILURE.value,
            "segments": 2,
            "input_tokens": 200,
            "open_items": 1,
        }

    async def test_with_no_signal_a_stall_is_no_new_state(self) -> None:
        graph = _SegmentedGraph(
            ([_tool_result(progress=False)], True),
            ([_tool_result(progress=False)], True),
            ([_reply("report")], False),
        )

        stalled = await _stalled_event(graph)

        assert (stalled["signal"], stalled["open_items"]) == (StallSignal.NO_NEW_STATE.value, 0)

    async def test_progress_clears_an_old_segments_signal(self) -> None:
        graph = _SegmentedGraph(
            ([_signalled(StallSignal.SAME_RESULT)], True),
            ([_tool_result(progress=True)], True),
            ([_tool_result(progress=False)], True),
            ([_tool_result(progress=False)], True),
            ([_reply("report")], False),
        )

        stalled = await _stalled_event(graph)

        assert stalled["signal"] == StallSignal.NO_NEW_STATE.value


@pytest.mark.unit
@pytest.mark.usefixtures("_no_tool_cards")
class TestAStuckSegment:
    async def test_a_turn_repeated_three_times_ends_its_segment_early(self) -> None:
        graph = _SegmentedGraph(
            ([_turn("look"), _turn("look"), _turn("look"), _turn("never-reached")], False),
            ([_turn("look"), _turn("look"), _turn("look")], False),
            ([_reply("report")], False),
        )

        outcome = await _run_segments(graph)

        assert outcome.stalled is True
        assert len(graph.calls) == 3
        assert graph.calls[1][0] is None

    async def test_a_cycle_is_looked_for_within_one_segment(self) -> None:
        graph = _SegmentedGraph(
            ([_turn("look"), _turn("look"), _tool_result(progress=True)], True),
            ([_turn("look"), _reply("done")], False),
        )

        outcome = await _run_segments(graph)

        assert (outcome.text, outcome.stalled) == ("done", False)


@pytest.mark.unit
@pytest.mark.usefixtures("_no_tool_cards")
class TestARunsTimeSlot:
    async def test_a_run_past_its_slot_pauses_after_the_step_under_way(self) -> None:
        graph = _SegmentedGraph(([_turn("look"), _turn("never-reached")], False))

        outcome = await _run_segments(graph, slot_ends_at=0.0)

        assert (outcome.paused, outcome.stalled, outcome.text) == (True, False, "")

    @pytest.mark.parametrize("ends_with_process", [True, False])
    async def test_a_stopping_process_pauses_only_a_run_another_job_continues(
        self, ends_with_process: bool
    ) -> None:
        """Regression: a deploy cut agent runs off instead of handing them to the next server."""
        graph = _SegmentedGraph(([_turn("look"), _reply("done")], False))
        stopping = asyncio.Event()
        stopping.set()

        with patch(
            "app.agents.core.subagents.subagent_runner.shutdown_requested", return_value=stopping
        ):
            outcome = await _run_segments(
                graph,
                slot_ends_at=time.monotonic() + 3600,
                slot_ends_with_process=ends_with_process,
            )

        assert outcome.paused is ends_with_process

    async def test_a_run_inside_its_slot_runs_on(self) -> None:
        graph = _SegmentedGraph(([_turn("look"), _reply("done")], False))

        outcome = await _run_segments(graph, slot_ends_at=time.monotonic() + 3600)

        assert (outcome.paused, outcome.stalled, len(graph.calls)) == (False, False, 1)


def test_a_resumed_run_continues_its_checkpoint_with_no_new_input() -> None:
    ctx = _make_ctx(subagent_graph=MagicMock())

    resumed = resume_subagent(ctx)

    assert resumed.initial_state is None
    assert (resumed.config, resumed.subagent_graph) == (ctx.config, ctx.subagent_graph)
    assert ctx.initial_state is not None


@pytest.mark.unit
@pytest.mark.usefixtures("_no_tool_cards")
class TestTheRunsTurns:
    async def test_different_turns_in_a_row_are_work_not_a_cycle(self) -> None:
        graph = _SegmentedGraph(
            ([_turn("look"), _turn("read"), _turn("send"), _tool_result(progress=True)], False),
        )

        outcome = await _run_segments(graph)

        assert (outcome.stalled, len(graph.calls)) == (False, 1)

    async def test_a_paused_run_keeps_the_calls_it_announced_and_is_metered_paused(self) -> None:
        graph = _SegmentedGraph(([_turn("look"), _turn("never-reached")], False))
        with (
            patch("app.agents.core.subagents.subagent_runner.observe_subagent_run") as observe,
            patch("app.agents.core.subagents.subagent_runner.time.monotonic", return_value=50.0),
        ):
            outcome = await _run_segments(graph, slot_ends_at=50.0)

        assert outcome.paused is True
        assert (outcome.turns, outcome.segments, outcome.spawns, outcome.checkins) == (1, 1, 0, 0)
        announced = [m for m in outcome.run_messages if isinstance(m, AIMessage)]
        assert [m.tool_calls[0]["name"] for m in announced] == ["look"]
        assert observe.call_args.kwargs == {"subagent_id": "test", "status": "paused"}
        assert 0 <= observe.call_args.args[0] < 60


@pytest.mark.unit
class TestAFinishTheGateRefused:
    def test_its_result_answers_nothing(self) -> None:
        run = _StreamRun(
            ctx=_make_ctx(), stream_writer=None, integration_metadata=None, subagent_id=None
        )
        refused = ToolMessage(
            content="Not finished: open items",
            tool_call_id="f1",
            name="finish_task",
            status="error",
        )

        _process_messages_payload(run, (refused, {}))

        assert run.finish_result is None


@pytest.mark.unit
class TestAThreadReadBack:
    async def test_its_state_and_messages_come_from_the_runs_own_checkpoint(self) -> None:
        message = HumanMessage(content="hi")
        graph = MagicMock()
        graph.aget_state = AsyncMock(return_value=MagicMock(values={"messages": [message]}))
        ctx = _make_ctx(subagent_graph=graph)

        assert await thread_state(ctx) == {"messages": [message]}
        assert await thread_messages(ctx) == [message]
        graph.aget_state.assert_awaited_with(ctx.config)

    @pytest.mark.parametrize("values", [{}, None, "not a channel map"])
    async def test_a_thread_that_never_ran_holds_nothing(self, values: object) -> None:
        graph = MagicMock()
        graph.aget_state = AsyncMock(return_value=MagicMock(values=values))
        ctx = _make_ctx(subagent_graph=graph)

        assert await thread_state(ctx) == {}
        assert await thread_messages(ctx) == []


@pytest.mark.unit
@pytest.mark.usefixtures("_no_tool_cards")
class TestAnAnswerPastTheSlot:
    async def test_a_final_answer_after_the_slot_is_delivered_not_paused(self) -> None:
        """A run that answers after its slot ended has finished: its answer must not be lost."""
        answer = ("updates", {"agent": {"messages": [AIMessage(content="all done")]}})
        graph = _SegmentedGraph(([answer, _reply("all done")], False))

        outcome = await _run_segments(graph, slot_ends_at=0.0)

        assert outcome.paused is False

    async def test_a_finish_after_the_slot_is_delivered_not_paused(self) -> None:
        graph = _SegmentedGraph(([_turn("finish_task"), _reply("finished")], False))

        outcome = await _run_segments(graph, slot_ends_at=0.0)

        assert outcome.paused is False

    async def test_a_finish_beside_the_last_action_is_not_paused_between_the_two(self) -> None:
        """Paused there, the graph had ended by the resume, which then had no answer to deliver."""
        graph = _SegmentedGraph(([_turn("create_todo", "finish_task"), _reply("finished")], False))

        outcome = await _run_segments(graph, slot_ends_at=0.0)

        assert outcome.paused is False


@pytest.mark.unit
def test_append_already_active_note_appends_to_last_human_message_only() -> None:
    first = HumanMessage(content="turn 1")
    second = HumanMessage(content="turn 2 brief")
    messages: list[AnyMessage | RemoveMessage] = [
        SystemMessage(content="sys"),
        first,
        AIMessage(content="ok"),
        second,
    ]

    _append_already_active_note(messages, ["gmail", "todos"])

    assert messages[1].content == "turn 1"
    assert isinstance(messages[3], HumanMessage)
    assert "Already active in this conversation" in str(messages[3].content)
    assert "gmail, todos" in str(messages[3].content)
    assert "do NOT call activate_integration again" in str(messages[3].content)


@pytest.mark.unit
def test_executor_effort_never_switches_mid_interactive_thread_when_active_todo_id_arrives() -> (
    None
):
    """Guardrail: switching effort mid-thread busts OpenAI prompt cache; only isolated background runs use medium."""
    from app.agents.core.subagents.subagent_runner import _executor_effort

    assert _executor_effort({}) == "low"
    assert _executor_effort({"active_todo_id": "todo-1"}) == "low"
    assert _executor_effort({"workflow_id": "wf-1"}) == "medium"
    assert (
        _executor_effort({"active_todo_id": "todo-1", "execution_mode": "background"}) == "medium"
    )


@pytest.mark.unit
def test_append_already_active_note_noop_when_empty() -> None:
    messages: list[AnyMessage | RemoveMessage] = [HumanMessage(content="turn 1")]
    _append_already_active_note(messages, [])
    assert messages[0].content == "turn 1"


@pytest.mark.unit
def test_step0_prebound_tools_matches_specialist_signals_and_skips_plain_queries() -> None:
    from app.agents.prompts.tools_by_name import (
        ARTIFACT_TOOL_NAMES,
        BROWSER_ENTRY_TOOL_NAMES,
        DEVICE_TOOL_NAMES,
        TRACKED_TODO_TOOL_NAMES,
    )

    # Plain Gmail/Calendar query stays completely lean (zero specialist pre-binds).
    selected, needs_todo = _step0_prebound_tools(
        "Check my inbox for unread messages from Sarah",
        "did sarah email me?",
        {},
    )
    assert selected == []
    assert needs_todo is False

    # Active todo id pre-binds all 5 tracked-todo tools and requests the todo guide.
    selected, needs_todo = _step0_prebound_tools("Check status", None, {"active_todo_id": "todo-1"})
    assert all(name in selected for name in TRACKED_TODO_TOOL_NAMES)
    assert needs_todo is True

    # Browser, artifact (non-PDF), and device signals pre-bind cleanly.
    selected_b, _ = _step0_prebound_tools("Open the website and fill out the form", None, {})
    assert all(name in selected_b for name in BROWSER_ENTRY_TOOL_NAMES)

    selected_a, _ = _step0_prebound_tools("Build an interactive comparison dashboard", None, {})
    assert all(name in selected_a for name in ARTIFACT_TOOL_NAMES)

    selected_pdf, _ = _step0_prebound_tools("Export a PDF report", None, {})
    assert not any(name in selected_pdf for name in ARTIFACT_TOOL_NAMES)

    selected_d, _ = _step0_prebound_tools("Check local file on my mac", None, {})
    assert all(name in selected_d for name in DEVICE_TOOL_NAMES)


@pytest.mark.unit
def test_inject_todo_guide_uses_app_guide_on_fresh_and_deduped_tail_on_warm() -> None:
    from app.agents.prompts.todo_prompts import TODO_SYSTEM_PROMPT

    # Path 2A: fresh thread lifts guide to slot 1 (APP_GUIDE_MARKER).
    fresh_msgs: list[AnyMessage | RemoveMessage] = [
        SystemMessage(content="static"),
        HumanMessage(content="track this ongoing task"),
    ]
    _inject_todo_guide_if_needed(
        fresh_msgs,
        needs_tracked_todos=True,
        prep=_ExecutorThreadPrep([], [], thread_is_fresh=True, has_todo_guide=False),
    )
    assert isinstance(fresh_msgs[1], SystemMessage)
    assert fresh_msgs[1].additional_kwargs.get(APP_GUIDE_MARKER) == TODO_GUIDE_APP_ID
    assert TODO_SYSTEM_PROMPT in fresh_msgs[1].content
    assert "do NOT call read_manual('tracked-todos')" in fresh_msgs[1].content

    # Path 2B: warm thread inserts deduped MEMORY_CORE guide right before the turn's
    # HumanMessage so Turn-1 prefix stays cached AND the request never ends on a
    # trailing SystemMessage (which OpenAI Responses skips caching on Step 1).
    warm_msgs: list[AnyMessage | RemoveMessage] = [
        SystemMessage(content="static"),
        HumanMessage(content="turn 2 follow up on the tracker"),
    ]
    _inject_todo_guide_if_needed(
        warm_msgs,
        needs_tracked_todos=True,
        prep=_ExecutorThreadPrep([], [], thread_is_fresh=False, has_todo_guide=False),
    )
    assert isinstance(warm_msgs[1], SystemMessage)
    assert warm_msgs[1].additional_kwargs.get(SECTION_DEDUPE_MARKER) == TODO_GUIDE_DEDUPE_KEY
    assert TODO_SYSTEM_PROMPT in warm_msgs[1].content
    assert isinstance(warm_msgs[-1], HumanMessage)

    # Path 2C: retrieve_tools binding a tracked-todo tool appends TODO_SYSTEM_PROMPT.
    from app.agents.tools.core.retrieval import _render_binding_response

    rendered = _render_binding_response(["create_tracked_todo"], [], {}, [], [])
    assert TODO_SYSTEM_PROMPT in rendered


def test_step0_prebound_tools_skips_tracked_todos_for_pure_workflows() -> None:
    """Explicit workflow creation with recurring schedules must not inject tracked-todo tools."""
    from app.agents.core.subagents.subagent_runner import _step0_prebound_tools

    wf_selected, wf_needs = _step0_prebound_tools(
        "Create an automated workflow using create_workflow: every morning at 6am meditate",
        "Create an automated workflow using the create_workflow tool: every morning at 6am",
        {},
    )
    assert wf_needs is False
    assert "create_tracked_todo" not in wf_selected

    canvas_selected, canvas_needs = _step0_prebound_tools(
        "Start a tracker for my loft conversion with a Current State canvas section",
        None,
        {},
    )
    assert canvas_needs is True
    assert "create_tracked_todo" in canvas_selected
