"""Real integration tests for the GAIA comms agent.

Exercises the production build_comms_graph; test_comms_agent_flow.py is the sibling covering
streaming, edge cases and multi-turn accumulation over the same builder. External I/O (DB
clients, LLM API calls, the memory service) is
mocked so the LangGraph routing, the pre_model_hooks (manage_system_prompts_node),
the provider transcript, the end_graph_hooks (follow_up_actions_node) and tool registration
all run for real.
"""

import asyncio
import contextlib
import os
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import uuid4

import httpx
from langchain_core.language_models import LanguageModelInput
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.runnables import ConfigurableField, RunnableConfig
from openai import InternalServerError, RateLimitError
from pydantic import Field
import pytest
import tenacity

from app.agents.core.graph_builder.build_graph import build_comms_graph
from app.agents.core.nodes.drain_conversation_log import close_feed, feed, open_feed
from app.agents.core.nodes.follow_up_actions_node import FollowUpActions
from app.agents.llm import lane as lane_module
from app.agents.llm.lane import ModelLane
from app.agents.middleware.interrupted_lookups import LOOKUPS_CLOSED
from app.config.settings import settings
from app.constants.conversation import (
    ABSORBED_NOTE,
    ABSORBED_NOTE_SUFFIX,
    LOG_SEQ,
    TURN_CONTEXT_ID_SUFFIX,
)
from app.constants.llm import (
    LANE_FIELD_ID,
    LLM_RETRY_MAX_ATTEMPTS,
    LLMProviderName,
)
from app.models.integration_models import UserIntegrationCapabilities
from app.utils.search import WebSearchResult
from tests.helpers import (
    BindableToolsFakeModel,
    create_fake_llm,
    create_fake_llm_with_tool_calls,
)


@pytest.fixture
def full_production_middleware(monkeypatch: pytest.MonkeyPatch):
    """Build the SAME middleware stack as production, not the degraded test default.

    Summarization middleware is gated on GOOGLE_API_KEY; unset (the test
    default) it is silently dropped, building a different graph than
    production. Opt-in, not autouse: the key also enables the model fallback.
    """
    import app.agents.middleware.factory as factory_mod

    prev = os.environ.get("GOOGLE_API_KEY")
    os.environ["GOOGLE_API_KEY"] = "test-key"  # pragma: allowlist secret
    monkeypatch.setattr(factory_mod, "_summarization_llm", None, raising=False)
    with patch.object(settings, "GOOGLE_API_KEY", "test-key"):  # pragma: allowlist secret
        yield
    monkeypatch.setattr(factory_mod, "_summarization_llm", None, raising=False)
    if prev is None:
        os.environ.pop("GOOGLE_API_KEY", None)
    else:
        os.environ["GOOGLE_API_KEY"] = prev


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _thread_config(extra: dict[str, Any] | None = None) -> RunnableConfig:
    """Return a LangGraph config dict with a unique thread_id."""
    configurable: dict[str, Any] = {
        "thread_id": str(uuid4()),
        "user_id": str(uuid4()),
    }
    if extra:
        configurable.update(extra)
    return {"configurable": configurable}


def _make_catalog_store_mock() -> MagicMock:
    """Return a mock that satisfies langgraph.store.base.BaseStore."""
    store = MagicMock()
    store.aget = AsyncMock(return_value=None)
    store.aput = AsyncMock(return_value=None)
    store.abatch = AsyncMock(return_value=[])
    store.alist_namespaces = AsyncMock(return_value=[])
    return store


# Boundary-only patches for follow_up_actions_node: mocks only ainvoke_structured,
# get_user_integration_capabilities, and get_stream_writer. Its internal slicing,
# prompt construction and guards run for real.

_VALID_FOLLOW_UP = FollowUpActions(
    actions=[
        "Schedule a follow-up meeting",
        "Send summary email",
        "Update the task list",
        "Check calendar availability",
    ]
)


def _follow_up_node_io_patches(
    *,
    writer_fn: Any = None,
    follow_up: FollowUpActions = _VALID_FOLLOW_UP,
    capabilities: UserIntegrationCapabilities | None = None,
) -> list:
    """Return patches mocking only follow_up_actions_node's I/O boundaries.

    The structured LLM call, the integrations lookup, the previous-suggestions
    Postgres read, and the stream writer are mocked; the node's internal
    slicing/prompt/guard logic runs for real.
    """
    if writer_fn is None:
        writer_fn = lambda _: None  # noqa: E731  # default no-op writer for an optional hook parameter

    if capabilities is None:
        capabilities = UserIntegrationCapabilities(tool_names=[])

    return [
        # I/O boundary 1: the structured LLM call (returns the validated schema)
        patch(
            "app.agents.core.nodes.follow_up_actions_node.ainvoke_structured",
            new_callable=AsyncMock,
            return_value=follow_up,
        ),
        # I/O boundary 2: external integrations DB/HTTP call
        patch(
            "app.agents.core.nodes.follow_up_actions_node.get_user_integration_capabilities",
            new_callable=AsyncMock,
            return_value=capabilities,
        ),
        # I/O boundary 3: Postgres read of suggestions already shown in this thread
        patch(
            "app.agents.core.nodes.follow_up_actions_node.conversation_repository.get_recent_follow_up_actions",
            new_callable=AsyncMock,
            return_value=[],
        ),
        # I/O boundary 4: LangGraph stream context
        patch(
            "app.agents.core.nodes.follow_up_actions_node.current_stream_writer",
            return_value=writer_fn,
        ),
    ]


@contextlib.contextmanager
def _apply_all_patches(
    store_mock: MagicMock,
    io_patches: list,
    extra_patches: list | None = None,
):
    """Apply store, checkpointer, io, executor, memory patches via ExitStack.

    This avoids *io_patches unpacking inside with() which Python
    does not support (it produces a tuple, not individual context managers).
    """
    with contextlib.ExitStack() as stack:
        stack.enter_context(
            patch(
                "app.db.vector.catalog_store.providers.aget",
                new_callable=AsyncMock,
                return_value=store_mock,
            )
        )
        stack.enter_context(
            patch(
                "app.agents.core.graph_builder.build_graph.get_checkpointer_manager",
                new_callable=AsyncMock,
                return_value=None,
            )
        )
        for p in io_patches:
            stack.enter_context(p)
        stack.enter_context(
            patch(
                "app.agents.core.background.executor_runner.prepare_executor_execution",
                new_callable=AsyncMock,
                return_value=(None, "executor not available in tests"),
            )
        )
        stack.enter_context(
            patch(
                "app.agents.tools.memory_tools.memory_engine",
                new_callable=MagicMock,
            )
        )
        for p in extra_patches or []:
            stack.enter_context(p)
        yield


@pytest.fixture
async def comms_graph_simple():
    """Build the REAL comms agent graph with a single plain-text fake response."""
    fake_llm = create_fake_llm(["Hello! How can I help you today?"])
    store_mock = _make_catalog_store_mock()

    io_patches = _follow_up_node_io_patches()

    with _apply_all_patches(store_mock, io_patches):
        async with build_comms_graph(chat_llm=fake_llm, in_memory_checkpointer=True) as graph:
            yield graph


@pytest.fixture
async def comms_graph_with_tool_call():
    """Build the REAL comms agent graph whose fake LLM emits a call_executor tool call, then text."""
    tool_call_spec = {
        "name": "call_executor",
        "args": {"task": "Check the weather"},
        "id": "call_executor_001",
        "type": "tool_call",
    }
    fake_llm = create_fake_llm_with_tool_calls([tool_call_spec, "Done! The weather is sunny."])
    store_mock = _make_catalog_store_mock()

    io_patches = _follow_up_node_io_patches()

    with _apply_all_patches(store_mock, io_patches):
        async with build_comms_graph(chat_llm=fake_llm, in_memory_checkpointer=True) as graph:
            yield graph


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.integration
class TestRealCommsAgent:
    """Integration tests that exercise the production GAIA comms agent graph."""

    # ------------------------------------------------------------------
    # 1. Compilation
    # ------------------------------------------------------------------

    async def test_graph_can_be_compiled(self, full_production_middleware):
        """build_comms_graph() must compile without raising, with the FULL production middleware stack."""
        store_mock = _make_catalog_store_mock()
        fake_llm = create_fake_llm(["ok"])

        with (
            patch(
                "app.db.vector.catalog_store.providers.aget",
                new_callable=AsyncMock,
                return_value=store_mock,
            ),
            patch(
                "app.agents.core.graph_builder.build_graph.get_checkpointer_manager",
                new_callable=AsyncMock,
                return_value=None,
            ),
        ):
            async with build_comms_graph(chat_llm=fake_llm, in_memory_checkpointer=True) as graph:
                # The graph object must exist and expose the langgraph compiled-graph API
                assert graph is not None
                assert hasattr(graph, "ainvoke")
                assert hasattr(graph, "astream")
                assert hasattr(graph, "aget_state")

    # ------------------------------------------------------------------
    # 2. Message flows through real pre_model_hooks
    # ------------------------------------------------------------------

    async def test_message_flows_through_real_nodes(self, comms_graph_simple):
        """The graph must complete and run the real pre_model_hooks without error."""
        config = _thread_config()

        result = await comms_graph_simple.ainvoke(
            {
                "messages": [
                    SystemMessage(content="You are a helpful assistant."),
                    HumanMessage(content="Hello!"),
                ]
            },
            config=config,
        )

        messages = result["messages"]
        assert len(messages) >= 2, "Expected at least the input messages + LLM reply"

        ai_messages = [m for m in messages if isinstance(m, AIMessage)]
        assert len(ai_messages) >= 1, "Graph should have produced at least one AIMessage"

        # The manage_system_prompts_node keeps only the latest non-memory system
        # prompt; there should be at most one non-memory system message.
        system_messages = [m for m in messages if m.type == "system"]
        non_memory_system = [
            m for m in system_messages if not m.additional_kwargs.get("memory_message", False)
        ]
        assert len(non_memory_system) <= 1, (
            "manage_system_prompts_node should keep at most one non-memory system prompt, "
            f"found {len(non_memory_system)}"
        )

    async def test_an_unanswered_tool_call_is_answered_before_the_llm_sees_it(
        self, comms_graph_simple
    ):
        """A dangling tool call must reach the LLM answered as unfinished."""
        config = _thread_config()

        dangling_tool_call_id = "dangling_call_001"

        # An AIMessage with a tool call that has NO corresponding ToolMessage
        dangling_ai = AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "call_executor",
                    "args": {"task": "dangling"},
                    "id": dangling_tool_call_id,
                    "type": "tool_call",
                }
            ],
        )

        # The graph should complete: the provider transcript answers the dangling
        # tool call before passing messages to the model.
        result = await comms_graph_simple.ainvoke(
            {
                "messages": [
                    HumanMessage(content="What can you do?"),
                    dangling_ai,
                ]
            },
            config=config,
        )

        # The transcript answers dangling tool calls ephemerally, not in the checkpoint;
        # reaching here without a LangChain unmatched-tool-call error proves it ran.
        ai_messages = [m for m in result["messages"] if isinstance(m, AIMessage)]
        assert len(ai_messages) >= 1, (
            "Graph should have produced at least one AIMessage after answering the dangling tool call"
        )

        # Verify the graph produced a NEW AIMessage (not just the dangling one).
        # The new message has no tool_calls (it's a terminal response).
        new_ai_messages = [m for m in ai_messages if not getattr(m, "tool_calls", None)]
        assert len(new_ai_messages) >= 1, (
            "The graph should have produced a new AIMessage with no pending tool calls."
        )

    async def test_pre_model_hook_pruning_persists_to_checkpoint(self, comms_graph_simple):
        """manage_system_prompts_node's pruning is durable: stale prompts are tombstoned out."""
        config = _thread_config()

        result = await comms_graph_simple.ainvoke(
            {
                "messages": [
                    SystemMessage(content="Old system prompt."),
                    HumanMessage(content="First message."),
                    SystemMessage(content="New system prompt."),
                    HumanMessage(content="Second message."),
                ]
            },
            config=config,
        )

        # Graph must complete and produce an AI response.
        ai_messages = [m for m in result["messages"] if m.type == "ai"]
        assert len(ai_messages) >= 1, "Graph should have produced at least one AIMessage"

        # Only the latest static prompt survives in the persisted state; the
        # stale copy is tombstoned out so checkpointed threads stay bounded.
        system_messages = [m for m in result["messages"] if m.type == "system"]
        non_memory = [
            m for m in system_messages if not m.additional_kwargs.get("memory_message", False)
        ]
        assert len(non_memory) == 1, (
            f"Exactly the latest non-memory system prompt should persist; found {len(non_memory)}"
        )
        assert "New system prompt." in str(non_memory[0].content)

        # The conversation itself is never pruned.
        human_contents = [str(m.content) for m in result["messages"] if m.type == "human"]
        assert "First message." in human_contents
        assert "Second message." in human_contents

    # ------------------------------------------------------------------
    # 3. Tool routing
    # ------------------------------------------------------------------

    async def test_tool_routing_to_tool_node(self, comms_graph_with_tool_call):
        """A call_executor tool call must route through should_continue to DynamicToolNode."""
        config = _thread_config()

        result = await comms_graph_with_tool_call.ainvoke(
            {"messages": [HumanMessage(content="Check the weather for me")]},
            config=config,
        )

        messages = result["messages"]
        tool_messages = [m for m in messages if isinstance(m, ToolMessage)]

        assert len(tool_messages) >= 1, (
            "Graph should have produced a ToolMessage after routing to tool node"
        )
        # The tool call ID must match what our fake LLM emitted.
        tool_call_ids = {tm.tool_call_id for tm in tool_messages}
        assert "call_executor_001" in tool_call_ids, (
            f"Expected ToolMessage with tool_call_id='call_executor_001', got ids: {tool_call_ids}"
        )

    async def test_tool_routing_then_final_response(self, comms_graph_with_tool_call):
        """After tool execution, should_continue must route the final plain-text reply to END."""
        config = _thread_config()

        result = await comms_graph_with_tool_call.ainvoke(
            {"messages": [HumanMessage(content="What is the weather?")]},
            config=config,
        )

        messages = result["messages"]
        ai_messages = [m for m in messages if isinstance(m, AIMessage)]
        tool_messages = [m for m in messages if isinstance(m, ToolMessage)]

        # First AI message: tool call
        assert any(getattr(m, "tool_calls", None) for m in ai_messages), (
            "First AI message should contain tool_calls"
        )

        # ToolMessage from DynamicToolNode
        assert len(tool_messages) >= 1

        # Final AI message: plain text
        final_ai = [m for m in ai_messages if not getattr(m, "tool_calls", None)]
        assert len(final_ai) >= 1, "Expected a final plain-text AI response after tool execution"

    # ------------------------------------------------------------------
    # 4. State structure
    # ------------------------------------------------------------------

    async def test_state_structure_has_expected_fields(self, comms_graph_simple):
        """aget_state() must return a snapshot with the bigtool State's declared fields."""
        config = _thread_config()

        await comms_graph_simple.ainvoke(
            {"messages": [HumanMessage(content="Hi")]},
            config=config,
        )

        snapshot = await comms_graph_simple.aget_state(config)
        values = snapshot.values

        # Core fields required by the production State schema
        assert "messages" in values, "State must contain 'messages'"
        assert "selected_tool_ids" in values, "State must contain 'selected_tool_ids'"

        # messages must be a list
        assert isinstance(values["messages"], list)

    async def test_state_accumulates_across_turns(self, comms_graph_simple):
        """Calling ainvoke twice on the same thread_id must accumulate messages."""
        config = _thread_config()

        await comms_graph_simple.ainvoke(
            {"messages": [HumanMessage(content="First turn")]},
            config=config,
        )
        state_after_first = await comms_graph_simple.aget_state(config)
        count_after_first = len(state_after_first.values["messages"])

        # Re-seed the LLM with a fresh response for the second turn.
        # Because FakeMessagesListChatModel is stateful (it pops from its queue),
        # we rebuild the graph fixture for the second call by simply calling again.
        await comms_graph_simple.ainvoke(
            {"messages": [HumanMessage(content="Second turn")]},
            config=config,
        )
        state_after_second = await comms_graph_simple.aget_state(config)
        count_after_second = len(state_after_second.values["messages"])

        assert count_after_second > count_after_first, (
            "Messages should accumulate across turns via InMemorySaver checkpointing"
        )

    async def test_different_thread_ids_are_isolated(self, comms_graph_simple):
        """Two different thread_ids must have independent state on the same compiled graph."""
        config_a = _thread_config()
        config_b = _thread_config()

        await comms_graph_simple.ainvoke(
            {"messages": [HumanMessage(content="Message from thread A")]},
            config=config_a,
        )
        await comms_graph_simple.ainvoke(
            {"messages": [HumanMessage(content="Message from thread B")]},
            config=config_b,
        )

        state_a = await comms_graph_simple.aget_state(config_a)
        state_b = await comms_graph_simple.aget_state(config_b)

        msgs_a = [m.content for m in state_a.values["messages"] if isinstance(m, HumanMessage)]
        msgs_b = [m.content for m in state_b.values["messages"] if isinstance(m, HumanMessage)]

        assert "Message from thread A" in msgs_a
        assert "Message from thread B" not in msgs_a
        assert "Message from thread B" in msgs_b
        assert "Message from thread A" not in msgs_b

    # ------------------------------------------------------------------
    # 5. follow_up_actions_node runs internal logic (not over-mocked)
    # ------------------------------------------------------------------

    async def test_memory_node_called_via_end_graph_hooks(self):
        """follow_up_actions_node (end_graph_hook) must fire and write to the stream when a turn ends."""
        store_mock = _make_catalog_store_mock()
        fake_llm = create_fake_llm(["All done!"])

        writer_calls: list[Any] = []

        def capturing_writer(data: Any) -> None:
            writer_calls.append(data)

        io_patches = _follow_up_node_io_patches(
            writer_fn=capturing_writer,
            follow_up=FollowUpActions(actions=["Do A", "Do B", "Do C", "Do D"]),
            capabilities=UserIntegrationCapabilities(tool_names=["call_executor"]),
        )

        with _apply_all_patches(store_mock, io_patches):
            async with build_comms_graph(chat_llm=fake_llm, in_memory_checkpointer=True) as graph:
                config = _thread_config()
                await graph.ainvoke(
                    {"messages": [HumanMessage(content="Hi, summarise my day")]},
                    config=config,
                )

        # follow_up_actions_node always calls writer({"main_response_complete": True})
        # and then writer({"follow_up_actions": [...]}) — so writer_calls must be
        # non-empty, proving the end_graph_hook ran.
        assert len(writer_calls) >= 1, (
            "follow_up_actions_node (end_graph_hook) should have called the stream writer "
            "at least once, but writer_calls is empty"
        )

        keys_written = {
            k for call in writer_calls for k in (call if isinstance(call, dict) else {})
        }
        assert "main_response_complete" in keys_written or "follow_up_actions" in keys_written, (
            f"Expected follow_up_actions_node to write 'main_response_complete' or "
            f"'follow_up_actions'; got keys: {keys_written}"
        )

    async def test_follow_up_node_internal_logic_runs_for_real(self):
        """follow_up_actions_node's internal message slicing and guards must execute for real."""
        store_mock = _make_catalog_store_mock()
        # Give the main agent enough responses for two human messages
        fake_llm = create_fake_llm(["Response A", "Response B", "Response C"])

        received_actions: list[list[str]] = []

        def capturing_writer(data: Any) -> None:
            if isinstance(data, dict) and "follow_up_actions" in data:
                received_actions.append(data["follow_up_actions"])

        io_patches = _follow_up_node_io_patches(
            writer_fn=capturing_writer,
            follow_up=_VALID_FOLLOW_UP,
        )

        with _apply_all_patches(store_mock, io_patches):
            async with build_comms_graph(chat_llm=fake_llm, in_memory_checkpointer=True) as graph:
                config = _thread_config()
                # Two messages so len(messages) >= 2 — the node won't early-exit
                await graph.ainvoke(
                    {
                        "messages": [
                            HumanMessage(content="First question"),
                            HumanMessage(content="Second question"),
                        ]
                    },
                    config=config,
                )

        # The parser ran and produced the expected actions list
        assert len(received_actions) >= 1, (
            "follow_up_actions_node should have written follow_up_actions "
            "(internal PydanticOutputParser path ran)"
        )
        flat = [a for batch in received_actions for a in batch]
        assert len(flat) >= 1, "Parser should have produced at least one action"

    # ------------------------------------------------------------------
    # 6. Error path coverage
    # ------------------------------------------------------------------

    async def test_node_exception_propagates_correctly(self):
        """A pre_model_hook exception must propagate out of ainvoke as its original type, unswallowed."""
        store_mock = _make_catalog_store_mock()
        fake_llm = create_fake_llm(["Should not be reached"])

        sentinel = RuntimeError("injected-filter-messages-failure")

        io_patches = _follow_up_node_io_patches()

        with _apply_all_patches(
            store_mock,
            io_patches,
            extra_patches=[
                patch(
                    "app.override.langgraph_bigtool.create_agent.execute_hooks",
                    side_effect=sentinel,
                ),
            ],
        ):
            async with build_comms_graph(chat_llm=fake_llm, in_memory_checkpointer=True) as graph:
                config = _thread_config()
                with pytest.raises(RuntimeError) as exc_info:
                    await graph.ainvoke(
                        {"messages": [HumanMessage(content="Trigger the error")]},
                        config=config,
                    )

        # The exception must be exactly the RuntimeError we injected, not a
        # generic Exception wrapping it — this ensures the type is not swallowed.
        assert exc_info.type is RuntimeError, (
            f"Expected RuntimeError to propagate unchanged, got {exc_info.type}"
        )
        assert "injected-filter-messages-failure" in str(exc_info.value), (
            "Original exception message must be preserved in the propagated error"
        )

    async def test_comms_agent_handles_empty_messages(self):
        """Sending an empty messages list must not crash the graph."""
        store_mock = _make_catalog_store_mock()
        fake_llm = create_fake_llm(["Graceful empty response"])

        io_patches = _follow_up_node_io_patches()

        with _apply_all_patches(store_mock, io_patches):
            async with build_comms_graph(chat_llm=fake_llm, in_memory_checkpointer=True) as graph:
                config = _thread_config()
                # An empty messages list — must not crash; graph may return
                # normally or raise a meaningful validation error, but must
                # NOT raise a bare IndexError or KeyError from the node logic.
                try:
                    result = await graph.ainvoke(
                        {"messages": []},
                        config=config,
                    )
                    # If it completes without error, the result must still carry
                    # a messages key (state contract is preserved).
                    assert "messages" in result, (
                        "State contract broken: 'messages' key missing after empty input"
                    )
                except (KeyError, IndexError) as exc:
                    pytest.fail(
                        f"Graph crashed with {type(exc).__name__} on empty messages input: {exc}"
                    )

    async def test_comms_agent_handles_malformed_tool_call(self):
        """A malformed tool call must return an error ToolMessage, not crash the graph."""
        # The fake LLM emits a tool call with an empty args dict — call_executor
        # requires a "task" argument, so this is intentionally malformed.
        malformed_tool_call = {
            "name": "call_executor",
            "args": {},  # missing required "task" field
            "id": "malformed_call_001",
            "type": "tool_call",
        }
        fake_llm = create_fake_llm_with_tool_calls([malformed_tool_call, "I encountered an issue."])
        store_mock = _make_catalog_store_mock()

        io_patches = _follow_up_node_io_patches()

        with _apply_all_patches(store_mock, io_patches):
            async with build_comms_graph(chat_llm=fake_llm, in_memory_checkpointer=True) as graph:
                config = _thread_config()
                # Must not raise — error should be surfaced as a ToolMessage
                result = await graph.ainvoke(
                    {"messages": [HumanMessage(content="Do the malformed task")]},
                    config=config,
                )

        messages = result["messages"]
        tool_messages = [m for m in messages if isinstance(m, ToolMessage)]

        # The graph must have produced a ToolMessage for the malformed call,
        # proving the error was returned to the caller rather than crashing.
        assert len(tool_messages) >= 1, (
            "Malformed tool call should produce a ToolMessage (error surfaced to caller), "
            "not a crash"
        )
        ids_seen = {tm.tool_call_id for tm in tool_messages}
        assert "malformed_call_001" in ids_seen, (
            f"Expected ToolMessage for malformed_call_001; got IDs: {ids_seen}"
        )

    async def test_comms_agent_timeout_handling(self, no_model_fallback, single_llm_attempt):
        """A TimeoutError from the LLM call must propagate to the caller with its original type intact."""
        store_mock = _make_catalog_store_mock()

        # The LLM raises TimeoutError immediately when invoked
        timeout_error = TimeoutError("LLM request timed out")

        class TimeoutFakeLLM(BindableToolsFakeModel):
            async def ainvoke(
                self,
                input: LanguageModelInput,  # noqa: A002 - overrides langchain Runnable.ainvoke's contract
                config: RunnableConfig | None = None,
                *,
                stop: list[str] | None = None,
                **kwargs: object,
            ) -> AIMessage:
                raise timeout_error

        fake_llm = TimeoutFakeLLM(responses=[])

        io_patches = _follow_up_node_io_patches()

        with _apply_all_patches(store_mock, io_patches):
            async with build_comms_graph(chat_llm=fake_llm, in_memory_checkpointer=True) as graph:
                config = _thread_config()
                with pytest.raises((asyncio.TimeoutError, TimeoutError)) as exc_info:
                    await graph.ainvoke(
                        {"messages": [HumanMessage(content="Trigger timeout")]},
                        config=config,
                    )

        # Verify the original exception type is preserved (not swallowed or re-typed)
        assert issubclass(exc_info.type, (asyncio.TimeoutError, TimeoutError)), (
            f"Expected TimeoutError to propagate, got {exc_info.type}. "
            "The graph must not swallow or re-type timeout errors."
        )


def _search_call(call_id: str, query: str) -> ToolCall:
    return ToolCall(name="web_search_tool", args={"query_text": query}, id=call_id)


def _search_patches(search: AsyncMock) -> list:
    return [
        # The approval gate resolves a per-user policy from Postgres; every call clears it here.
        patch(
            "app.agents.middleware.hil_approval.decide_tool_call",
            new_callable=AsyncMock,
            return_value=None,
        ),
        patch("app.agents.tools.webpage_tool.perform_search", search),
        patch(
            "app.agents.tools.webpage_tool.current_stream_writer",
            return_value=lambda _: None,
        ),
    ]


def _search_result() -> WebSearchResult:
    return WebSearchResult(web=[], images=[], answer="an answer", query="q")


async def _run_comms(
    responses: list[BaseMessage], search: AsyncMock, configurable: dict[str, Any]
) -> dict[str, ToolMessage]:
    """Run the real comms graph on one turn after an earlier interrupted one; return its tool results by call id."""
    earlier_turn = [
        HumanMessage(content="Current time: 09:00", id=f"e0{TURN_CONTEXT_ID_SUFFIX}:0"),
        HumanMessage(content="[#1] what's new today?", id="e1"),
        HumanMessage(content=ABSORBED_NOTE, id=f"e1{ABSORBED_NOTE_SUFFIX}"),
        AIMessage(content="Here's the news.", id="a1"),
    ]
    this_turn = [
        HumanMessage(content="Current time: 10:00", id=f"e2{TURN_CONTEXT_ID_SUFFIX}:0"),
        HumanMessage(content="[#2] compare three laptops", id="e2"),
    ]
    fake_llm = BindableToolsFakeModel(responses=responses)
    with _apply_all_patches(
        _make_catalog_store_mock(), _follow_up_node_io_patches(), _search_patches(search)
    ):
        async with build_comms_graph(chat_llm=fake_llm, in_memory_checkpointer=True) as graph:
            result = await graph.ainvoke(
                {"messages": [*earlier_turn, *this_turn]},
                config={"configurable": {"thread_id": str(uuid4()), **configurable}},
            )
    return {
        message.tool_call_id: message
        for message in result["messages"]
        if isinstance(message, ToolMessage)
    }


@pytest.mark.integration
class TestCommsLookupsCloseOnInterruption:
    """Comms looks up freely until the user sends a new message mid-run; then lookups close."""

    async def test_an_uninterrupted_run_does_three_lookup_rounds(self) -> None:
        search = AsyncMock(return_value=_search_result())
        results = await _run_comms(
            [
                AIMessage(
                    content="", tool_calls=[_search_call("s1", "a"), _search_call("s2", "b")]
                ),
                AIMessage(content="", tool_calls=[_search_call("s3", "c")]),
                AIMessage(content="", tool_calls=[_search_call("s4", "d")]),
                AIMessage(content="Here is the comparison."),
            ],
            search,
            {},
        )

        assert [results[call].status for call in ("s1", "s2", "s3", "s4")] == ["success"] * 4
        searched = [call.kwargs["query"] for call in search.await_args_list]
        # One round's searches run at the same time, so either may start first.
        assert (sorted(searched[:2]), searched[2:]) == (["a", "b"], ["c", "d"])

    async def test_a_message_absorbed_mid_run_closes_lookups_and_the_model_answers_and_hands_off(
        self,
    ) -> None:
        run_id = str(uuid4())
        side_question = [
            HumanMessage(
                content="[#3] what's 15% of 240?", id="e3", additional_kwargs={LOG_SEQ: 3}
            ),
            HumanMessage(content=ABSORBED_NOTE, id=f"e3{ABSORBED_NOTE_SUFFIX}"),
        ]

        async def search_while_the_user_writes(query: str, count: int) -> WebSearchResult:
            del count
            if query == "a":
                feed(run_id, side_question)
            return _search_result()

        search = AsyncMock(side_effect=search_while_the_user_writes)
        hand_off = ToolCall(
            name="call_executor",
            args={"task": "Compare three laptops", "for_messages": [2]},
            id="x1",
        )
        open_feed(run_id)
        try:
            results = await _run_comms(
                [
                    AIMessage(content="", tool_calls=[_search_call("s1", "a")]),
                    AIMessage(content="", tool_calls=[_search_call("s2", "b")]),
                    AIMessage(
                        content="36.",
                        tool_calls=[
                            ToolCall(name="answered", args={"message_ids": [3]}, id="n1"),
                            hand_off,
                        ],
                    ),
                    AIMessage(content="On it."),
                ],
                search,
                {"comms_run": run_id},
            )
        finally:
            close_feed(run_id)

        assert results["s1"].status == "success"
        assert (results["s2"].status, results["s2"].content) == ("error", LOOKUPS_CLOSED)
        assert [call.kwargs["query"] for call in search.await_args_list] == ["a"]
        assert results["n1"].status == "success"
        assert results["x1"].content != LOOKUPS_CLOSED


_WORKERS_AI_REQUEST = httpx.Request("POST", "https://api.cloudflare.com/client/v4/accounts/a/ai/v1")


class _RefusingModel(BindableToolsFakeModel):
    """A chat model whose provider answers every call with one error, counting the attempts."""

    refusal: Any
    attempts: list[int] = Field(default_factory=list)

    async def ainvoke(
        self,
        input: LanguageModelInput,  # noqa: A002 - overrides langchain Runnable.ainvoke's contract
        config: RunnableConfig | None = None,
        *,
        stop: list[str] | None = None,
        **kwargs: object,
    ) -> AIMessage:
        self.attempts.append(1)
        raise self.refusal


class TestWorkersAiFailuresThroughTheCommsGraph:
    """A comms turn on a Workers AI lane, with Gemini configured as the next provider."""

    @staticmethod
    async def _turn(refusal: Exception) -> tuple[list[int], str]:
        """Run one turn on a refusing Workers AI lane; return its attempts and the reply's text."""
        workers_ai = _RefusingModel(responses=[], refusal=refusal)
        llm = workers_ai.configurable_alternatives(
            ConfigurableField(id="provider"),
            default_key=LLMProviderName.CLOUDFLARE,
            prefix_keys=False,
            gemini=BindableToolsFakeModel(responses=[AIMessage(content="from gemini")]),
        )
        lane = ModelLane(
            provider=LLMProviderName.CLOUDFLARE,
            model="@cf/vendor/model",
            reasoning=None,
            provider_pin=None,
        )
        config = RunnableConfig(
            configurable=_thread_config(
                {**lane.binding_keys(), LANE_FIELD_ID: lane.to_configurable()}
            )["configurable"]
        )
        with (
            _apply_all_patches(_make_catalog_store_mock(), _follow_up_node_io_patches()),
            patch.object(
                lane_module, "chat_route", lambda _current: (LLMProviderName.GEMINI, "gemini-x")
            ),
            patch.object(tenacity.wait_exponential_jitter, "__call__", lambda *_: 0.0),
        ):
            async with build_comms_graph(chat_llm=llm, in_memory_checkpointer=True) as graph:
                result = await graph.ainvoke(
                    {"messages": [HumanMessage(content="hello")]}, config=config
                )
        return workers_ai.attempts, str(result["messages"][-1].content)

    @pytest.mark.regression
    async def test_a_rate_limit_is_tried_once_and_the_next_provider_answers(self) -> None:
        attempts, reply = await self._turn(
            RateLimitError(
                "rate limiting",
                response=httpx.Response(429, request=_WORKERS_AI_REQUEST),
                body=None,
            )
        )

        assert len(attempts) == 1
        assert reply == "from gemini"

    async def test_a_server_error_keeps_its_retries_before_the_next_provider_answers(self) -> None:
        attempts, reply = await self._turn(
            InternalServerError(
                "upstream error",
                response=httpx.Response(500, request=_WORKERS_AI_REQUEST),
                body=None,
            )
        )

        assert len(attempts) == LLM_RETRY_MAX_ATTEMPTS
        assert reply == "from gemini"
