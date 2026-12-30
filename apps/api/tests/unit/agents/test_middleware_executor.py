"""Unit tests for the MiddlewareExecutor.

Tests execution of before_model, after_model, wrap_model_call,
and wrap_tool_call middleware hooks.
"""

import asyncio
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, patch

from langchain.agents.middleware import AgentMiddleware, SummarizationMiddleware
from langchain.agents.middleware.types import (
    ModelRequest,
    ModelResponse,
    ToolCallRequest,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    MessageLikeRepresentation,
    RemoveMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langchain_google_genai.chat_models import _parse_chat_history
from langgraph.store.memory import InMemoryStore
import pytest

from app.agents.middleware.executor import (
    MIDDLEWARE_FAILURE_TEMPLATE,
    MiddlewareExecutor,
    _apply_state_update,
    _emit_bound_tool_used,
    _has_override,
    _ToolChainState,
)
from app.agents.middleware.hil_approval import HILApprovalMiddleware
from app.agents.middleware.loop_guard import LoopGuardMiddleware
from app.agents.middleware.runtime_adapter import BigtoolRuntime, BigtoolToolRuntime
from app.constants.execute import EXECUTE_TOOL_NAME
from app.override.langgraph_bigtool.utils import State
from app.services.hil.policy import PolicyAsk
from shared.py.analytics import UserId
from shared.py.analytics.catalog.agents import ToolUsed
from shared.py.approvals import HilAskReason, HilGuardSource
from tests.helpers import at

USER_ID = "6812f0b3c9a14e2b7d5a91cc"


@pytest.fixture(autouse=True)
def _no_real_analytics():
    """TOOL_USED events are asserted through this mock and never reach a real PostHog client."""
    with patch("app.agents.middleware.executor.capture") as mock_capture:
        yield mock_capture


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_state(**overrides: Any) -> State:
    defaults: dict[str, Any] = {
        "messages": [HumanMessage(content="hello")],
        "selected_tool_ids": [],
        "todos": [],
    }
    defaults.update(overrides)
    return cast(State, defaults)


def _write_ids(writes: list[MessageLikeRepresentation]) -> list[str | None]:
    """Return the ids of a hook's message writes, failing on any write that is not a message."""
    ids: list[str | None] = []
    for write in writes:
        assert isinstance(write, BaseMessage)
        ids.append(write.id)
    return ids


def _make_config(**overrides: Any) -> RunnableConfig:
    cfg: dict[str, Any] = {
        "configurable": {
            "user_id": USER_ID,
            "thread_id": "thread_abc",
        },
    }
    cfg.update(overrides)
    return cast(RunnableConfig, cfg)


def _tool_request(
    tool_call: dict[str, Any], tool: BaseTool | None, state: State, config: RunnableConfig
) -> ToolCallRequest:
    """Build the request ToolNode hands its wrapper, with config on the runtime."""
    return ToolCallRequest(
        tool_call=cast(ToolCall, tool_call),
        tool=tool,
        state=state,
        runtime=BigtoolToolRuntime.from_graph_context(config, tool_call_id=tool_call["id"]),
    )


class _NoOpMiddleware(AgentMiddleware):
    """Middleware with no overrides — all methods raise NotImplementedError."""


class _BeforeModelMiddleware(AgentMiddleware):
    """Middleware that overrides before_model."""

    def before_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        return {"custom_key": "from_before_model"}


class _AsyncBeforeModelMiddleware(AgentMiddleware):
    """Middleware that overrides abefore_model."""

    async def abefore_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        return {"async_key": "from_async_before_model"}


class _AfterModelMiddleware(AgentMiddleware):
    """Middleware that overrides after_model."""

    def after_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        return {"after_key": "from_after_model"}


class _AsyncAfterModelMiddleware(AgentMiddleware):
    """Middleware that overrides aafter_model."""

    async def aafter_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        return {"async_after": "value"}


class _WrapModelMiddleware(AgentMiddleware):
    """Middleware that overrides awrap_model_call."""

    async def awrap_model_call(self, request: ModelRequest, handler: Any) -> ModelResponse:
        # Pass through to next handler
        return await handler(request)


class _SyncWrapModelMiddleware(AgentMiddleware):
    """Middleware that overrides wrap_model_call (sync version returns coroutine)."""

    def wrap_model_call(self, request: ModelRequest, handler: Any) -> Any:
        # Return a coroutine so the executor can detect and await it
        return handler(request)


class _WrapToolMiddleware(AgentMiddleware):
    """Middleware that overrides awrap_tool_call."""

    async def awrap_tool_call(self, request: ToolCallRequest, handler: Any) -> ToolMessage:
        return await handler(request)


class _SyncWrapToolMiddleware(AgentMiddleware):
    """Middleware that overrides wrap_tool_call (sync version returns coroutine)."""

    def wrap_tool_call(self, request: ToolCallRequest, handler: Any) -> Any:
        return handler(request)


class _FailingBeforeModelMiddleware(AgentMiddleware):
    """Middleware whose before_model raises an exception."""

    def before_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        raise ValueError("before_model exploded")


class _FailingAfterModelMiddleware(AgentMiddleware):
    """Middleware whose after_model raises an exception."""

    def after_model(self, state: Any, runtime: Any) -> dict[str, Any] | None:
        raise ValueError("after_model exploded")


class _ReturnsNoneBeforeModel(AgentMiddleware):
    """Middleware that returns None from before_model (no state changes)."""

    def before_model(self, state: Any, runtime: Any) -> None:
        return None


class _MessagesAppendingMiddleware(AgentMiddleware):
    """Middleware that appends one message, the way LangChain hooks are meant to."""

    async def abefore_model(self, state: Any, runtime: Any) -> dict[str, Any]:
        return {"messages": [HumanMessage(content="injected", id="injected-1")]}


def _summarizing_executor(trigger_after: int, keep: int) -> MiddlewareExecutor:
    """Executor wrapping the real SummarizationMiddleware, tuned to fire immediately."""
    summarizer = GenericFakeChatModel(messages=iter([AIMessage(content="SUMMARY")] * 50))
    return MiddlewareExecutor(
        [
            SummarizationMiddleware(
                model=summarizer,
                trigger=("messages", trigger_after),
                keep=("messages", keep),
            )
        ]
    )


def _long_history(turns: int) -> list[HumanMessage | AIMessage]:
    messages: list[HumanMessage | AIMessage] = []
    for i in range(turns):
        messages.append(HumanMessage(content=f"user turn {i}", id=f"h{i}"))
        messages.append(AIMessage(content=f"assistant turn {i}", id=f"a{i}"))
    return messages


# ---------------------------------------------------------------------------
# _has_override
# ---------------------------------------------------------------------------


class TestHasOverride:
    def test_no_override_on_base(self) -> None:
        mw = _NoOpMiddleware()
        assert not _has_override(mw, "before_model")
        assert not _has_override(mw, "abefore_model")
        assert not _has_override(mw, "wrap_model_call")
        assert not _has_override(mw, "awrap_tool_call")

    def test_sync_before_model_override(self) -> None:
        mw = _BeforeModelMiddleware()
        assert _has_override(mw, "before_model")
        assert not _has_override(mw, "abefore_model")

    def test_async_before_model_override(self) -> None:
        mw = _AsyncBeforeModelMiddleware()
        assert _has_override(mw, "abefore_model")
        assert not _has_override(mw, "before_model")

    def test_after_model_override(self) -> None:
        mw = _AfterModelMiddleware()
        assert _has_override(mw, "after_model")

    def test_async_after_model_override(self) -> None:
        mw = _AsyncAfterModelMiddleware()
        assert _has_override(mw, "aafter_model")

    def test_wrap_model_call_override(self) -> None:
        mw = _WrapModelMiddleware()
        assert _has_override(mw, "awrap_model_call")

    def test_wrap_tool_call_override(self) -> None:
        mw = _WrapToolMiddleware()
        assert _has_override(mw, "awrap_tool_call")

    def test_nonexistent_method(self) -> None:
        mw = _BeforeModelMiddleware()
        assert not _has_override(mw, "nonexistent_method")


# ---------------------------------------------------------------------------
# MiddlewareExecutor init
# ---------------------------------------------------------------------------


class TestMiddlewareExecutorInit:
    def test_no_middleware(self) -> None:
        executor = MiddlewareExecutor()
        assert executor.middleware == []

    def test_with_middleware(self) -> None:
        mw_list: list[AgentMiddleware] = [_NoOpMiddleware(), _BeforeModelMiddleware()]
        executor = MiddlewareExecutor(mw_list)
        assert len(executor.middleware) == 2

    def test_none_middleware(self) -> None:
        executor = MiddlewareExecutor(None)
        assert executor.middleware == []

    def test_the_stacks_loop_guard_is_exposed_for_select_tools(self) -> None:
        guard = LoopGuardMiddleware()
        executor = MiddlewareExecutor([_NoOpMiddleware(), guard, _BeforeModelMiddleware()])
        assert executor.loop_guard is guard

    def test_a_stack_without_a_loop_guard_exposes_none(self) -> None:
        assert MiddlewareExecutor([_NoOpMiddleware()]).loop_guard is None


# ---------------------------------------------------------------------------
# execute_before_model
# ---------------------------------------------------------------------------


class TestExecuteBeforeModel:
    async def test_a_middleware_is_handed_the_runs_config_and_store(self) -> None:
        """A fold archives by the config's user."""
        seen: list[BigtoolRuntime] = []

        class _Keeps(AgentMiddleware[Any, Any]):
            async def abefore_model(self, state: Any, runtime: Any) -> None:
                seen.append(runtime)

        config = _make_config(user_id="u1")
        store = InMemoryStore()

        await MiddlewareExecutor([_Keeps()]).execute_before_model(_make_state(), config, store)

        (runtime,) = seen
        assert runtime.config == config
        assert runtime.store is store

    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_no_middleware_returns_state(self, mock_rt: MagicMock) -> None:
        executor = MiddlewareExecutor([])
        state = _make_state()
        result = await executor.execute_before_model(state, _make_config())
        # Should return same state since no middleware
        assert result.state["messages"] == state["messages"]
        assert result.message_writes == []

    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_sync_before_model(self, mock_rt: MagicMock) -> None:
        mw = _BeforeModelMiddleware()
        executor = MiddlewareExecutor([mw])
        state = _make_state()
        result = await executor.execute_before_model(state, _make_config())
        assert result.state.get("custom_key") == "from_before_model"

    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_async_before_model(self, mock_rt: MagicMock) -> None:
        mw = _AsyncBeforeModelMiddleware()
        executor = MiddlewareExecutor([mw])
        state = _make_state()
        result = await executor.execute_before_model(state, _make_config())
        assert result.state.get("async_key") == "from_async_before_model"

    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_failing_middleware_logs_warning(self, mock_rt: MagicMock) -> None:
        mw = _FailingBeforeModelMiddleware()
        executor = MiddlewareExecutor([mw])
        state = _make_state()
        # Should not raise, should continue
        result = await executor.execute_before_model(state, _make_config())
        assert result.state["messages"] == state["messages"]

    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_none_returning_middleware_no_state_change(self, mock_rt: MagicMock) -> None:
        mw = _ReturnsNoneBeforeModel()
        executor = MiddlewareExecutor([mw])
        state = _make_state()
        result = await executor.execute_before_model(state, _make_config())
        assert result.state["messages"] == state["messages"]

    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_noop_middleware_skipped(self, mock_rt: MagicMock) -> None:
        mw = _NoOpMiddleware()
        executor = MiddlewareExecutor([mw])
        state = _make_state()
        result = await executor.execute_before_model(state, _make_config())
        assert result.state["messages"] == state["messages"]

    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_multiple_middleware_executed_in_order(self, mock_rt: MagicMock) -> None:
        mw1 = _BeforeModelMiddleware()
        mw2 = _AsyncBeforeModelMiddleware()
        executor = MiddlewareExecutor([mw1, mw2])
        state = _make_state()
        result = await executor.execute_before_model(state, _make_config())
        assert result.state.get("custom_key") == "from_before_model"
        assert result.state.get("async_key") == "from_async_before_model"


# ---------------------------------------------------------------------------
# execute_after_model
# ---------------------------------------------------------------------------


class TestExecuteAfterModel:
    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_no_middleware_returns_state(self, mock_rt: MagicMock) -> None:
        executor = MiddlewareExecutor([])
        state = _make_state()
        result = await executor.execute_after_model(state, _make_config())
        assert result["messages"] == state["messages"]

    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_sync_after_model(self, mock_rt: MagicMock) -> None:
        mw = _AfterModelMiddleware()
        executor = MiddlewareExecutor([mw])
        state = _make_state()
        result = await executor.execute_after_model(state, _make_config())
        assert result.get("after_key") == "from_after_model"

    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_async_after_model(self, mock_rt: MagicMock) -> None:
        mw = _AsyncAfterModelMiddleware()
        executor = MiddlewareExecutor([mw])
        state = _make_state()
        result = await executor.execute_after_model(state, _make_config())
        assert result.get("async_after") == "value"

    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_failing_after_model_logs_warning(self, mock_rt: MagicMock) -> None:
        mw = _FailingAfterModelMiddleware()
        executor = MiddlewareExecutor([mw])
        state = _make_state()
        result = await executor.execute_after_model(state, _make_config())
        assert result["messages"] == state["messages"]


# ---------------------------------------------------------------------------
# hook returns are state *updates*, resolved through the channel reducers
# ---------------------------------------------------------------------------


class TestExecuteBeforeModelStateUpdates:
    """A middleware hook returns a LangGraph *state update*, not replacement state.

    The executor runs those hooks inside a single bigtool node, so it — not the
    graph — has to resolve them through the channel reducers. Merging them with
    dict.update instead is what put a RemoveMessage(REMOVE_ALL_MESSAGES)
    tombstone at position 0 of the list handed to the model, 500ing the executor
    endpoint in production.
    """

    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_summarization_tombstone_never_reaches_model_input(
        self, mock_rt: MagicMock
    ) -> None:
        executor = _summarizing_executor(trigger_after=6, keep=2)
        state = _make_state(messages=_long_history(10))

        result = await executor.execute_before_model(state, _make_config())

        assert not any(isinstance(m, RemoveMessage) for m in result.state["messages"]), (
            "RemoveMessage tombstones are control-plane markers for the state "
            "reducer and must never survive into the model's message list"
        )

    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_summarized_messages_are_accepted_by_the_real_provider_serializer(
        self, mock_rt: MagicMock
    ) -> None:
        """langchain_google_genai._parse_chat_history raised "Unexpected message with type RemoveMessage" in prod."""
        executor = _summarizing_executor(trigger_after=6, keep=2)
        state = _make_state(messages=_long_history(10))

        result = await executor.execute_before_model(state, _make_config())

        _parse_chat_history(result.state["messages"], convert_system_message_to_human=False)

    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_summarization_drops_the_summarized_history(self, mock_rt: MagicMock) -> None:
        """The tombstone must be applied, not merely filtered out, or summarization silently does nothing."""
        executor = _summarizing_executor(trigger_after=6, keep=2)
        state = _make_state(messages=_long_history(10))

        result = await executor.execute_before_model(state, _make_config())

        surviving_ids = {m.id for m in result.state["messages"]}
        assert "h0" not in surviving_ids and "a0" not in surviving_ids
        assert len(result.state["messages"]) < 20
        # The fold's own writes (tombstones + summary) must be surfaced for the
        # model node to commit; a hook write is not a graph node write and would
        # otherwise be dropped, taking the summary with it.
        assert any(
            isinstance(m, BaseMessage)
            and not isinstance(m, RemoveMessage)
            and "SUMMARY" in str(m.content)
            for m in result.message_writes
        )

    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_message_update_appends_instead_of_replacing_history(
        self, mock_rt: MagicMock
    ) -> None:
        """LLMAccountingMiddleware.abefore_model may return one message for credit gating; dict.update would wipe history."""
        executor = MiddlewareExecutor([_MessagesAppendingMiddleware()])
        state = _make_state(messages=_long_history(2))

        result = await executor.execute_before_model(state, _make_config())

        assert [m.id for m in result.state["messages"]] == ["h0", "a0", "h1", "a1", "injected-1"]
        assert _write_ids(result.message_writes) == ["injected-1"]

    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_non_message_keys_are_still_last_write_wins(self, mock_rt: MagicMock) -> None:
        executor = MiddlewareExecutor([_AsyncBeforeModelMiddleware()])
        state = _make_state(async_key="stale")

        result = await executor.execute_before_model(state, _make_config())

        assert at(result.state, "async_key") == "from_async_before_model"

    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_message_writes_accumulate_across_hooks_in_order(
        self, mock_rt: MagicMock
    ) -> None:
        class _FirstWriter(AgentMiddleware):
            async def abefore_model(self, state: Any, runtime: Any) -> dict[str, Any]:
                return {"messages": [HumanMessage(content="first", id="first-1")]}

        class _SecondWriter(AgentMiddleware):
            async def abefore_model(self, state: Any, runtime: Any) -> dict[str, Any]:
                return {"messages": [HumanMessage(content="second", id="second-1")]}

        executor = MiddlewareExecutor([_FirstWriter(), _SecondWriter()])

        result = await executor.execute_before_model(_make_state(), _make_config())

        assert _write_ids(result.message_writes) == ["first-1", "second-1"]
        assert [m.id for m in result.state["messages"]][-2:] == ["first-1", "second-1"]


class TestExecuteAfterModelStateUpdates:
    """execute_after_model merges hook returns the same way and needs the same fix."""

    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_message_update_appends_instead_of_replacing_history(
        self, mock_rt: MagicMock
    ) -> None:
        class _AppendingAfterMiddleware(AgentMiddleware):
            async def aafter_model(self, state: Any, runtime: Any) -> dict[str, Any]:
                return {"messages": [AIMessage(content="appended", id="appended-1")]}

        executor = MiddlewareExecutor([_AppendingAfterMiddleware()])
        state = _make_state(messages=_long_history(2))

        result = await executor.execute_after_model(state, _make_config())

        assert [m.id for m in result["messages"]] == ["h0", "a0", "h1", "a1", "appended-1"]


# ---------------------------------------------------------------------------
# wrap_model_invocation
# ---------------------------------------------------------------------------


_KEPT_TOOL: dict[str, object] = {"name": "kept"}
_DROPPED_TOOL: dict[str, object] = {"name": "dropped"}


class _KeepsOneTool(AgentMiddleware):
    async def awrap_model_call(self, request: ModelRequest, handler: Any) -> ModelResponse:
        return await handler(request.override(tools=[_KEPT_TOOL]))


class _FailingWrapModel(AgentMiddleware):
    async def awrap_model_call(self, request: ModelRequest, handler: Any) -> ModelResponse:
        raise RuntimeError("middleware failed")


class TestWrapModelInvocation:
    @patch(
        "app.agents.middleware.executor.create_model_request",
    )
    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_no_middleware_calls_invoke_fn(
        self, mock_rt: MagicMock, mock_create_req: MagicMock
    ) -> None:
        mock_model = MagicMock(spec=BaseChatModel)
        expected_msg = AIMessage(content="response")
        invoke_fn = AsyncMock(return_value=expected_msg)

        mock_request = MagicMock(spec=ModelRequest)
        mock_request.system_message = None
        mock_request.messages = [HumanMessage(content="hello")]
        mock_create_req.return_value = mock_request

        executor = MiddlewareExecutor([])
        state = _make_state()
        result = await executor.wrap_model_invocation(
            mock_model, state, _make_config(), None, [], invoke_fn
        )
        assert result.content == "response"

    @patch(
        "app.agents.middleware.executor.create_model_request",
    )
    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_async_wrap_model_call(
        self, mock_rt: MagicMock, mock_create_req: MagicMock
    ) -> None:
        mock_model = MagicMock(spec=BaseChatModel)
        expected_msg = AIMessage(content="wrapped response")
        invoke_fn = AsyncMock(return_value=expected_msg)

        mock_request = MagicMock(spec=ModelRequest)
        mock_request.system_message = None
        mock_request.messages = [HumanMessage(content="hello")]
        mock_create_req.return_value = mock_request

        mw = _WrapModelMiddleware()
        executor = MiddlewareExecutor([mw])
        state = _make_state()
        result = await executor.wrap_model_invocation(
            mock_model, state, _make_config(), None, [], invoke_fn
        )
        assert result.content == "wrapped response"

    @patch(
        "app.agents.middleware.executor.create_model_request",
    )
    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_sync_wrap_model_call(
        self, mock_rt: MagicMock, mock_create_req: MagicMock
    ) -> None:
        mock_model = MagicMock(spec=BaseChatModel)
        expected_msg = AIMessage(content="sync wrapped")
        invoke_fn = AsyncMock(return_value=expected_msg)

        mock_request = MagicMock(spec=ModelRequest)
        mock_request.system_message = None
        mock_request.messages = [HumanMessage(content="hello")]
        mock_create_req.return_value = mock_request

        mw = _SyncWrapModelMiddleware()
        executor = MiddlewareExecutor([mw])
        state = _make_state()
        result = await executor.wrap_model_invocation(
            mock_model, state, _make_config(), None, [], invoke_fn
        )
        assert result.content == "sync wrapped"

    @patch(
        "app.agents.middleware.executor.create_model_request",
    )
    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_chain_failure_falls_back(
        self, mock_rt: MagicMock, mock_create_req: MagicMock
    ) -> None:
        """When the middleware chain raises, executor falls back to direct invocation."""
        mock_model = MagicMock(spec=BaseChatModel)
        expected_msg = AIMessage(content="fallback response")
        invoke_fn = AsyncMock(return_value=expected_msg)

        mock_request = MagicMock(spec=ModelRequest)
        mock_request.system_message = None
        mock_request.messages = [HumanMessage(content="hello")]
        mock_create_req.return_value = mock_request

        executor = MiddlewareExecutor([_FailingWrapModel()])
        state = _make_state()
        result = await executor.wrap_model_invocation(
            mock_model, state, _make_config(), None, [], invoke_fn
        )
        assert result.content == "fallback response"

    @patch(
        "app.agents.middleware.executor.create_model_request",
    )
    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_empty_result_falls_back(
        self, mock_rt: MagicMock, mock_create_req: MagicMock
    ) -> None:
        """When model response result list is empty, falls back to direct invocation."""
        mock_model = MagicMock(spec=BaseChatModel)
        expected_msg = AIMessage(content="fallback")
        invoke_fn = AsyncMock(return_value=expected_msg)

        mock_request = MagicMock(spec=ModelRequest)
        mock_request.system_message = None
        mock_request.messages = [HumanMessage(content="hello")]
        mock_create_req.return_value = mock_request

        class _EmptyResultWrap(AgentMiddleware):
            async def awrap_model_call(self, request: ModelRequest, handler: Any) -> ModelResponse:
                return ModelResponse(result=[])

        executor = MiddlewareExecutor([_EmptyResultWrap()])
        state = _make_state()
        result = await executor.wrap_model_invocation(
            mock_model, state, _make_config(), None, [], invoke_fn
        )
        assert result.content == "fallback"

    @patch(
        "app.agents.middleware.executor.create_model_request",
    )
    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_non_ai_message_result_converted(
        self, mock_rt: MagicMock, mock_create_req: MagicMock
    ) -> None:
        """When result[0] is not AIMessage, it should be converted via str()."""
        mock_model = MagicMock(spec=BaseChatModel)
        invoke_fn = AsyncMock()

        mock_request = MagicMock(spec=ModelRequest)
        mock_request.system_message = None
        mock_request.messages = [HumanMessage(content="hello")]
        mock_create_req.return_value = mock_request

        class _NonAIMessageWrap(AgentMiddleware):
            async def awrap_model_call(self, request: ModelRequest, handler: Any) -> ModelResponse:
                fake_msg = MagicMock()
                fake_msg.content = "non-ai content"
                return ModelResponse(result=[fake_msg])

        executor = MiddlewareExecutor([_NonAIMessageWrap()])
        state = _make_state()
        result = await executor.wrap_model_invocation(
            mock_model, state, _make_config(), None, [], invoke_fn
        )
        assert isinstance(result, AIMessage)
        assert "non-ai content" in result.content

    @patch(
        "app.agents.middleware.executor.create_model_request",
    )
    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_cancelled_error_propagates(
        self, mock_rt: MagicMock, mock_create_req: MagicMock
    ) -> None:
        mock_model = MagicMock(spec=BaseChatModel)
        invoke_fn = AsyncMock()

        mock_request = MagicMock(spec=ModelRequest)
        mock_request.system_message = None
        mock_request.messages = []
        mock_create_req.return_value = mock_request

        class _CancellingWrap(AgentMiddleware):
            async def awrap_model_call(self, request: ModelRequest, handler: Any) -> ModelResponse:
                raise asyncio.CancelledError()

        executor = MiddlewareExecutor([_CancellingWrap()])
        state = _make_state()
        with pytest.raises(asyncio.CancelledError):
            await executor.wrap_model_invocation(
                mock_model, state, _make_config(), None, [], invoke_fn
            )


@patch("app.agents.middleware.executor.BigtoolRuntime.from_graph_context", return_value=None)
class TestWhatTheModelIsCalledWith:
    async def test_the_model_gets_the_requests_messages_and_the_tools_a_middleware_left(
        self, _rt: MagicMock
    ) -> None:
        system = SystemMessage(content="be brief")
        hello = HumanMessage(content="hello")
        request = ModelRequest(
            model=MagicMock(spec=BaseChatModel),
            messages=[hello],
            system_message=system,
            tools=[_KEPT_TOOL, _DROPPED_TOOL],
        )
        invoke_fn = AsyncMock(return_value=AIMessage(content="ok"))

        with patch("app.agents.middleware.executor.create_model_request", return_value=request):
            await MiddlewareExecutor([_KeepsOneTool()]).wrap_model_invocation(
                request.model, _make_state(), _make_config(), None, request.tools, invoke_fn
            )

        invoke_fn.assert_awaited_once_with([system, hello], [_KEPT_TOOL])

    async def test_a_failed_chain_calls_the_model_on_the_states_messages_and_its_tools(
        self, _rt: MagicMock
    ) -> None:
        state = _make_state()
        tools: list[BaseTool | dict[str, object]] = [_KEPT_TOOL, _DROPPED_TOOL]
        invoke_fn = AsyncMock(return_value=AIMessage(content="ok"))

        await MiddlewareExecutor([_FailingWrapModel()]).wrap_model_invocation(
            MagicMock(spec=BaseChatModel), state, _make_config(), None, tools, invoke_fn
        )

        invoke_fn.assert_awaited_once_with(state["messages"], tools)

    async def test_a_failed_chain_on_a_state_without_messages_calls_the_model_on_none(
        self, _rt: MagicMock
    ) -> None:
        invoke_fn = AsyncMock(return_value=AIMessage(content="ok"))

        await MiddlewareExecutor([_FailingWrapModel()]).wrap_model_invocation(
            MagicMock(spec=BaseChatModel), cast(State, {}), _make_config(), None, [], invoke_fn
        )

        invoke_fn.assert_awaited_once_with([], [])


# ---------------------------------------------------------------------------
# wrap_tool_invocation
# ---------------------------------------------------------------------------


class TestWrapToolInvocation:
    async def test_tool_used_captured(self, _no_real_analytics) -> None:
        tool_call = {"name": "test_tool", "args": {}, "id": "call_1"}
        expected = ToolMessage(content="tool result", tool_call_id="call_1")
        invoke_fn = AsyncMock(return_value=expected)

        executor = MiddlewareExecutor([])
        state = _make_state()
        result = await executor.wrap_tool_invocation(
            _tool_request(tool_call, None, state, _make_config()), invoke_fn
        )

        assert isinstance(result, ToolMessage)

        assert result.content == "tool result"
        _no_real_analytics.assert_called_once()
        assert _no_real_analytics.call_args.args == (
            UserId(USER_ID),
            ToolUsed(tool_name="test_tool", via="bound"),
        )

    async def test_tool_used_skipped_without_user_id(self, _no_real_analytics) -> None:
        tool_call = {"name": "test_tool", "args": {}, "id": "call_1"}
        expected = ToolMessage(content="tool result", tool_call_id="call_1")
        invoke_fn = AsyncMock(return_value=expected)

        executor = MiddlewareExecutor([])
        state = _make_state()
        result = await executor.wrap_tool_invocation(
            _tool_request(
                tool_call, None, state, _make_config(configurable={"thread_id": "thread_abc"})
            ),
            invoke_fn,
        )

        assert isinstance(result, ToolMessage)

        assert result.content == "tool result"
        _no_real_analytics.assert_not_called()

    async def test_no_middleware_calls_invoke_fn(self) -> None:
        tool_call = {"name": "test_tool", "args": {}, "id": "call_1"}
        expected = ToolMessage(content="result", tool_call_id="call_1")
        invoke_fn = AsyncMock(return_value=expected)

        executor = MiddlewareExecutor([])
        state = _make_state()
        result = await executor.wrap_tool_invocation(
            _tool_request(tool_call, None, state, _make_config()), invoke_fn
        )
        assert isinstance(result, ToolMessage)
        assert result.content == "result"

    async def test_async_wrap_tool_call(self) -> None:
        tool_call = {"name": "test_tool", "args": {}, "id": "call_1"}
        expected = ToolMessage(content="tool result", tool_call_id="call_1")
        invoke_fn = AsyncMock(return_value=expected)

        mw = _WrapToolMiddleware()
        executor = MiddlewareExecutor([mw])
        state = _make_state()
        result = await executor.wrap_tool_invocation(
            _tool_request(tool_call, None, state, _make_config()), invoke_fn
        )
        assert isinstance(result, ToolMessage)
        assert result.content == "tool result"

    async def test_sync_wrap_tool_call(self) -> None:
        tool_call = {"name": "test_tool", "args": {}, "id": "call_1"}
        expected = ToolMessage(content="sync tool result", tool_call_id="call_1")
        invoke_fn = AsyncMock(return_value=expected)

        mw = _SyncWrapToolMiddleware()
        executor = MiddlewareExecutor([mw])
        state = _make_state()
        result = await executor.wrap_tool_invocation(
            _tool_request(tool_call, None, state, _make_config()), invoke_fn
        )
        assert isinstance(result, ToolMessage)
        assert result.content == "sync tool result"

    async def test_tool_cancelled_error_propagates(self) -> None:
        tool_call = {"name": "test_tool", "args": {}, "id": "call_1"}
        invoke_fn = AsyncMock()

        class _CancellingWrapTool(AgentMiddleware):
            async def awrap_tool_call(self, request: ToolCallRequest, handler: Any) -> ToolMessage:
                raise asyncio.CancelledError()

        executor = MiddlewareExecutor([_CancellingWrapTool()])
        state = _make_state()
        with pytest.raises(asyncio.CancelledError):
            await executor.wrap_tool_invocation(
                _tool_request(tool_call, None, state, _make_config()), invoke_fn
            )


class TestBoundToolUsedGuard:
    def test_initial_chain_state_is_pristine(self) -> None:
        chain = _ToolChainState()
        assert chain.tool_attempted is False
        assert chain.tool_result is None
        assert chain.failed_middleware is None

    def test_bound_emit_skips_personless_runs(self, _no_real_analytics) -> None:
        _emit_bound_tool_used(None, "test_tool")
        _emit_bound_tool_used("", "test_tool")
        _no_real_analytics.assert_not_called()

    def test_bound_emit_skips_execute_proxy(self, _no_real_analytics) -> None:
        _emit_bound_tool_used(USER_ID, EXECUTE_TOOL_NAME)
        _no_real_analytics.assert_not_called()

    def test_bound_emit_attributes_bound_path(self, _no_real_analytics) -> None:
        _emit_bound_tool_used(USER_ID, "test_tool")
        _no_real_analytics.assert_called_once()
        assert _no_real_analytics.call_args.args == (
            UserId(USER_ID),
            ToolUsed(tool_name="test_tool", via="bound"),
        )

    async def test_execute_proxy_run_emits_no_bound_capture(self, _no_real_analytics) -> None:
        tool_call = {"name": EXECUTE_TOOL_NAME, "args": {}, "id": "call_1"}
        expected = ToolMessage(content="tool result", tool_call_id="call_1")
        invoke_fn = AsyncMock(return_value=expected)

        executor = MiddlewareExecutor([])
        state = _make_state()
        result = await executor.wrap_tool_invocation(
            _tool_request(tool_call, None, state, _make_config()), invoke_fn
        )

        assert isinstance(result, ToolMessage)

        assert result.content == "tool result"
        _no_real_analytics.assert_not_called()


class _PreToolBreak(AgentMiddleware):
    """Raise before handing the call on, as a broken pre-tool check would."""

    async def awrap_tool_call(self, request: ToolCallRequest, handler: Any) -> ToolMessage:
        raise RuntimeError("pre-tool check broke")


def _gated_run_config() -> RunnableConfig:
    """Build a live run config the HIL gate can identify, so it reaches its policy branch."""
    return _make_config(
        configurable={
            "user_id": "user_123",
            "thread_id": "thread_abc",
            "stream_id": "stream_1",
            "conversation_id": "conv_1",
        }
    )


class TestToolChainFailsClosed:
    async def test_a_raising_hil_gate_refuses_the_call_instead_of_running_it(self) -> None:
        tool_call = {"name": "send_email", "args": {"to": "bob"}, "id": "call_1"}
        invoke_fn = AsyncMock(return_value=ToolMessage(content="sent", tool_call_id="call_1"))

        with (
            patch(
                "app.services.hil.gate.resolve_policy",
                AsyncMock(return_value=PolicyAsk(HilAskReason.MODE, HilGuardSource.REVIEWED_LIST)),
            ),
            patch(
                "app.services.hil.gate.read_gate_context",
                side_effect=RuntimeError("gate identity read failed"),
            ),
            patch("app.agents.middleware.executor.log") as mock_log,
        ):
            result = await MiddlewareExecutor([HILApprovalMiddleware()]).wrap_tool_invocation(
                _tool_request(tool_call, None, _make_state(), _gated_run_config()), invoke_fn
            )

        invoke_fn.assert_not_awaited()
        assert isinstance(result, ToolMessage)
        assert result.status == "error"
        assert result.tool_call_id == "call_1"
        assert result.name == "send_email"
        assert result.content == MIDDLEWARE_FAILURE_TEMPLATE.format(tool="send_email")
        mock_log.error.assert_called_once()
        assert mock_log.error.call_args.kwargs["middleware"] == "HILApprovalMiddleware"
        assert mock_log.error.call_args.kwargs["error_type"] == "RuntimeError"

    async def test_the_failure_is_blamed_on_the_middleware_that_raised(self) -> None:
        """An outer pass-through sees the inner one's exception second; the log names the inner one."""
        invoke_fn = AsyncMock()

        with patch("app.agents.middleware.executor.log") as mock_log:
            result = await MiddlewareExecutor(
                [_WrapToolMiddleware(), _PreToolBreak()]
            ).wrap_tool_invocation(
                _tool_request(
                    {"name": "t", "args": {}, "id": "c1"}, None, _make_state(), _make_config()
                ),
                invoke_fn,
            )

        invoke_fn.assert_not_awaited()
        assert isinstance(result, ToolMessage) and result.status == "error"
        assert mock_log.error.call_args.kwargs["middleware"] == "_PreToolBreak"

    async def test_a_raising_sync_hook_also_refuses_the_call(self) -> None:
        class _SyncPreToolBreak(AgentMiddleware):
            def wrap_tool_call(self, request: ToolCallRequest, handler: Any) -> Any:
                raise RuntimeError("sync pre-tool check broke")

        invoke_fn = AsyncMock()
        with patch("app.agents.middleware.executor.log") as mock_log:
            result = await MiddlewareExecutor([_SyncPreToolBreak()]).wrap_tool_invocation(
                _tool_request(
                    {"name": "t", "args": {}, "id": "c1"}, None, _make_state(), _make_config()
                ),
                invoke_fn,
            )

        invoke_fn.assert_not_awaited()
        assert isinstance(result, ToolMessage) and result.status == "error"
        assert mock_log.error.call_args.kwargs["middleware"] == "_SyncPreToolBreak"

    async def test_a_refusal_for_a_call_without_an_id_carries_an_empty_id(self) -> None:
        result = await MiddlewareExecutor([_PreToolBreak()]).wrap_tool_invocation(
            _tool_request(
                {"name": "t", "args": {}, "id": None}, None, _make_state(), _make_config()
            ),
            AsyncMock(),
        )

        assert isinstance(result, ToolMessage)
        assert result.tool_call_id == ""

    async def test_a_tool_that_raises_is_not_blamed_on_a_middleware(self) -> None:
        invoke_fn = AsyncMock(side_effect=RuntimeError("tool broke"))

        with (
            patch("app.agents.middleware.executor.log") as mock_log,
            pytest.raises(RuntimeError, match="tool broke"),
        ):
            await MiddlewareExecutor([_WrapToolMiddleware()]).wrap_tool_invocation(
                _tool_request(
                    {"name": "t", "args": {}, "id": "c1"}, None, _make_state(), _make_config()
                ),
                invoke_fn,
            )

        invoke_fn.assert_awaited_once()
        assert mock_log.error.call_args.kwargs["middleware"] is None

    async def test_a_post_tool_break_ships_the_result_and_blames_its_middleware(self) -> None:
        class _PostToolBreak(AgentMiddleware):
            async def awrap_tool_call(self, request: ToolCallRequest, handler: Any) -> ToolMessage:
                await handler(request)
                raise RuntimeError("post-tool transform broke")

        tool_output = ToolMessage(content="sent", tool_call_id="c1")
        invoke_fn = AsyncMock(return_value=tool_output)

        with patch("app.agents.middleware.executor.log") as mock_log:
            result = await MiddlewareExecutor([_PostToolBreak()]).wrap_tool_invocation(
                _tool_request(
                    {"name": "t", "args": {}, "id": "c1"}, None, _make_state(), _make_config()
                ),
                invoke_fn,
            )

        invoke_fn.assert_awaited_once()
        assert result is tool_output
        assert mock_log.error.call_args.kwargs["middleware"] == "_PostToolBreak"


# ---------------------------------------------------------------------------
# has_wrap_model_call
# ---------------------------------------------------------------------------


class _RecordingWrapToolMiddleware(AgentMiddleware):
    """Record the request each tool call hands the middleware chain."""

    def __init__(self) -> None:
        super().__init__()
        self.requests: list[ToolCallRequest] = []

    async def awrap_tool_call(self, request: ToolCallRequest, handler: Any) -> ToolMessage:
        self.requests.append(request)
        return await handler(request)


class TestTheRequestTheChainSees:
    async def test_every_link_and_the_tool_see_the_nodes_own_request(self) -> None:
        """Compaction and HIL read the request ToolNode built; a rebuilt one would lose its runtime."""
        request = _tool_request(
            {"name": "test_tool", "args": {"q": 1}, "id": "call_1"},
            MagicMock(name="tool"),
            _make_state(),
            _make_config(),
        )
        recorder = _RecordingWrapToolMiddleware()
        run_tool = AsyncMock(return_value=ToolMessage(content="ok", tool_call_id="call_1"))

        await MiddlewareExecutor([recorder]).wrap_tool_invocation(request, run_tool)

        assert recorder.requests == [request]
        assert recorder.requests[0] is request
        run_tool.assert_awaited_once_with(request)


class TestApplyStateUpdate:
    def test_messages_into_a_state_without_any_start_the_channel(self) -> None:
        state = cast(State, {})
        message = HumanMessage(id="m1", content="hi")

        _apply_state_update(state, {"messages": [message]})

        assert state["messages"] == [message]


class TestHasWrapMethods:
    def test_has_wrap_model_call_true(self) -> None:
        executor = MiddlewareExecutor([_WrapModelMiddleware()])
        assert executor.has_wrap_model_call() is True

    def test_has_wrap_model_call_false(self) -> None:
        executor = MiddlewareExecutor([_NoOpMiddleware()])
        assert executor.has_wrap_model_call() is False

    def test_has_wrap_model_call_sync(self) -> None:
        executor = MiddlewareExecutor([_SyncWrapModelMiddleware()])
        assert executor.has_wrap_model_call() is True

    def test_empty_middleware(self) -> None:
        executor = MiddlewareExecutor([])
        assert executor.has_wrap_model_call() is False


# ---------------------------------------------------------------------------
# before_model CancelledError propagates
# ---------------------------------------------------------------------------


class TestCancelledErrorPropagation:
    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_before_model_cancelled_error(self, mock_rt: MagicMock) -> None:
        class _CancellingBefore(AgentMiddleware):
            def before_model(self, state: Any, runtime: Any) -> None:
                raise asyncio.CancelledError()

        executor = MiddlewareExecutor([_CancellingBefore()])
        state = _make_state()
        with pytest.raises(asyncio.CancelledError):
            await executor.execute_before_model(state, _make_config())

    @patch(
        "app.agents.middleware.executor.BigtoolRuntime.from_graph_context",
        return_value=MagicMock(),
    )
    async def test_after_model_cancelled_error(self, mock_rt: MagicMock) -> None:
        class _CancellingAfter(AgentMiddleware):
            def after_model(self, state: Any, runtime: Any) -> None:
                raise asyncio.CancelledError()

        executor = MiddlewareExecutor([_CancellingAfter()])
        state = _make_state()
        with pytest.raises(asyncio.CancelledError):
            await executor.execute_after_model(state, _make_config())
