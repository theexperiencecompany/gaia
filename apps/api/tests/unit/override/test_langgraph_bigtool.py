"""Tests for app.override.langgraph_bigtool.create_agent."""

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import replace
from inspect import iscoroutinefunction
import math
import re
from types import SimpleNamespace
from typing import Any, ClassVar, Protocol, cast, runtime_checkable
from unittest.mock import AsyncMock, MagicMock, PropertyMock, call, patch

import fakeredis
import httpx
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import ConfigurableField, Runnable, RunnableBinding, RunnableConfig
from langchain_core.tools import BaseTool, StructuredTool, tool
from langchain_openai import ChatOpenAI
from langchain_openrouter import ChatOpenRouter
from langgraph._internal._config import DEFAULT_RECURSION_LIMIT
from langgraph._internal._runnable import RunnableCallable
from langgraph.graph import END, StateGraph
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore
from langgraph.types import Send
from openai import RateLimitError
from pydantic import SecretStr, ValidationError
import pytest
import tenacity

from app.agents.core.comms_ledger import close_ledger, open_ledger
from app.agents.llm import lane as lane_module
from app.agents.llm.client import _sim_llm
from app.agents.llm.lane import ModelLane
from app.agents.middleware.executor import BeforeModelResult
from app.agents.tools import run_record
from app.agents.tools.comms_turn_tools import turn_ending
from app.agents.tools.run_record import read_run_record
from app.constants.agents import AgentTag, wrap_agent_payload
from app.constants.chat import ConversationSource
from app.constants.comms import REACT_TOOL_NAME
from app.constants.general import FINISH_TASK_NAME
from app.constants.llm import (
    AGENT_RECURSION_LIMIT,
    FINISH_BESIDE_OTHER_CALLS,
    FINISH_GATE_REFUSAL,
    LANE_FIELD_ID,
    LLM_LABEL_METADATA_KEY,
    LLM_RETRY_MAX_ATTEMPTS,
    OPENAI_AGENT_MODEL_NAME,
    OPENAI_PROMPT_CACHE_KEY_MAX_CHARS,
    RECURSION_WRAPUP_MIN_STEPS,
    RECURSION_WRAPUP_REMAINING_FRACTION,
    WORKFLOW_SUBAGENT_RECURSION_LIMIT,
    LLMProviderName,
)
from app.models.agent_models import AgentConfigurable
from app.models.workflow_execution_models import RecordedCall
from app.override.langgraph_bigtool import create_agent as create_agent_module
from app.override.langgraph_bigtool.agent_config import (
    AgentConfig,
    HookConfig,
    ToolRetrievalConfig,
    TurnEnding,
)
from app.override.langgraph_bigtool.create_agent import (
    FINISH_AFTER_ACTIONS_NODE,
    REJECT_UNBOUND_TOOLS_NODE,
    FinishTaskInput,
    _after_finish_task,
    _after_model_result,
    _after_tools,
    _agent_sticky_key,
    _AgentDeps,
    _bind_session_id,
    _end_graph_hooks_node,
    _executable_calls,
    _extract_middleware,
    _fallback_config,
    _get_bound_tool_names,
    _last_tool_calling_message,
    _log_message_preview,
    _maybe_inject_wrapup,
    _place_loaded_tools,
    _prepare_fallback,
    _resolve_retrieval_result,
    _retrieval_call_kwargs,
    _select_tools_node,
    _tool_node,
    _tools_to_bind,
    _wire_edges,
    afinish_task_node,
    areject_unbound_tools,
    create_agent,
    finish_task_node,
    nudge_continue_node,
    reject_unbound_tools,
)
from app.override.langgraph_bigtool.utils import RetrieveToolsResult, State
from shared.py.conversation_wire import NEW_MESSAGE_BREAKER
from tests._harness.openai_responses import RecordedResponsesApi
from tests.helpers import last_await, present

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

#: LangGraph's default limit, which a node always finds in its config.
_RECURSION_LIMIT = 25


@tool
def dummy_tool_a(query: str) -> str:
    """Return a fixed result for registry tests."""
    return "result_a"


@tool
def dummy_tool_b(query: str) -> str:
    """Return a second fixed result for registry tests."""
    return "result_b"


@tool
def late_tool(query: str) -> str:
    """Return a fixed result; loaded mid-run."""
    return f"late {query}"


@tool
def later_tool(query: str) -> str:
    """Return a fixed result; loaded after late_tool."""
    return f"later {query}"


# A model call binds tools only when the agent has some: an empty tools array is a 400.
_BINDS_TOOL_A = ToolRetrievalConfig(disable_retrieve_tools=True, initial_tool_ids=["dummy_tool_a"])


def _make_tool_registry(*tools_list: BaseTool) -> dict[str, BaseTool]:
    return {t.name: t for t in tools_list}


def _make_llm() -> MagicMock:
    llm = MagicMock()
    configured = MagicMock()
    bound = MagicMock()
    bound.invoke.return_value = AIMessage(content="hello")
    bound.ainvoke = AsyncMock(return_value=AIMessage(content="hello"))
    # ainvoke_llm/invoke_llm wrap the bound model in with_llm_retry first.
    configured.bind_tools.return_value = bound
    llm.with_config.return_value = configured
    return llm


def _openrouter_wire_runnable() -> MagicMock:
    """Build a MagicMock that is_openrouter_wire recognizes as OpenRouter-wire.

    _bind_session_id binds the sticky key only onto such a client (spec
    ChatOpenRouter with openrouter_api_base unset); a plain MagicMock is not
    one, so binding would otherwise be skipped and .bind never observed.
    """
    runnable = MagicMock(spec=ChatOpenRouter)
    runnable.openrouter_api_base = None
    return runnable


def _make_openrouter_wire_llm() -> MagicMock:
    """Like _make_llm, but the tool-bound runnable is OpenRouter-wire.

    So _bind_session_id actually binds the sticky key instead of (correctly)
    skipping a non-OpenRouter endpoint.
    """
    llm = MagicMock()
    configured = MagicMock()
    bound = MagicMock(spec=ChatOpenRouter)
    bound.openrouter_api_base = None
    bound.invoke.return_value = AIMessage(content="hello")
    bound.ainvoke = AsyncMock(return_value=AIMessage(content="hello"))
    # Binding the session id returns a NEW runnable, and that is the one the call
    # is actually made on — so it stays the same configured double.
    bound.bind.return_value = bound
    configured.bind_tools.return_value = bound
    llm.with_config.return_value = configured
    return llm


def _make_config(**configurable: Any) -> RunnableConfig:
    """Return a node's config as the runtime hands it over, recursion_limit always set."""
    return {"configurable": configurable, "recursion_limit": _RECURSION_LIMIT}


@runtime_checkable
class _ModelNode(Protocol):
    """The two entry points the agent node exposes, named locally.

    LangGraph types node.runnable as a union that does not statically carry
    func / afunc; naming only what is used here gives the calls real types.
    """

    def func(self, state: State, config: RunnableConfig, *, store: BaseStore) -> State: ...

    async def afunc(self, state: State, config: RunnableConfig, *, store: BaseStore) -> State: ...


@runtime_checkable
class _SyncToolCallsNode(Protocol):
    """Sync entry of a node routed tool calls: select_tools (config too) or reject_unbound_tools."""

    def func(
        self, tool_calls: Sequence[Mapping[str, object]], *config: RunnableConfig, store: BaseStore
    ) -> State: ...


@runtime_checkable
class _AsyncToolCallsNode(Protocol):
    """Async twin of _SyncToolCallsNode; a coroutine-only select_tools has no sync entry."""

    async def afunc(
        self, tool_calls: Sequence[Mapping[str, object]], *config: RunnableConfig, store: BaseStore
    ) -> State: ...


def _agent_runnable(builder: StateGraph) -> _ModelNode:
    """Return the agent node's runnable — what actually calls the model."""
    runnable = builder.nodes["agent"].runnable
    assert isinstance(runnable, _ModelNode)
    return runnable


def _sync_tool_calls_node(builder: StateGraph, node_name: str) -> _SyncToolCallsNode:
    runnable = builder.nodes[node_name].runnable
    assert isinstance(runnable, _SyncToolCallsNode)
    return runnable


def _async_tool_calls_node(builder: StateGraph, node_name: str) -> _AsyncToolCallsNode:
    runnable = builder.nodes[node_name].runnable
    assert isinstance(runnable, _AsyncToolCallsNode)
    return runnable


def _make_state(
    messages: Sequence[AnyMessage] | None = None,
    selected_tool_ids: Sequence[str] | None = None,
    todos: Sequence[dict[str, Any]] | None = None,
    remaining_steps: int = _RECURSION_LIMIT,
) -> State:
    """Build a complete State — every channel the node's signature promises.

    remaining_steps defaults to a fresh run's full budget so the recursion
    notice stays out of these tests; pass a lower value to exercise it.
    """
    # cast, like _maybe_inject_wrapup in the module under test: langgraph_bigtool
    # ships no py.typed, so its State base resolves to Any and ty sees an
    # ordinary class rather than a TypedDict a literal could satisfy.
    return cast(
        "State",
        {
            "messages": list(messages or []),
            "selected_tool_ids": list(selected_tool_ids or []),
            "todos": list(todos or []),
            "intent": None,
            "integration_usernames": {},
            "remaining_steps": remaining_steps,
        },
    )


# ---------------------------------------------------------------------------
# create_agent — basic construction
# ---------------------------------------------------------------------------


class TestCreateAgent:
    def test_returns_state_graph(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        builder = create_agent(
            llm, registry, tools_config=ToolRetrievalConfig(disable_retrieve_tools=True)
        )

        assert isinstance(builder, StateGraph)

    def test_the_runtime_context_schema_reaches_the_graph(self) -> None:
        """Runtime context only arrives if the schema is declared on the StateGraph; dropped, nothing raises to say so."""
        from dataclasses import dataclass

        @dataclass
        class _Ctx:
            tenant: str

        builder = create_agent(
            _make_llm(),
            _make_tool_registry(dummy_tool_a),
            tools_config=ToolRetrievalConfig(disable_retrieve_tools=True),
            agent_config=AgentConfig(context_schema=_Ctx),
        )

        assert builder.context_schema is _Ctx

    def test_with_retrieve_tools_coroutine(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        async def my_coroutine(**kwargs: Any) -> list[str]:
            """Retrieve tools."""
            return ["dummy_tool_a"]

        builder = create_agent(
            llm,
            registry,
            tools_config=ToolRetrievalConfig(retrieve_tools_coroutine=my_coroutine),
        )

        assert isinstance(builder, StateGraph)

    def test_with_retrieve_tools_function(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        def my_func(**kwargs: Any) -> list[str]:
            """Retrieve tools."""
            return ["dummy_tool_a"]

        builder = create_agent(
            llm,
            registry,
            tools_config=ToolRetrievalConfig(retrieve_tools_function=my_func),
        )

        assert isinstance(builder, StateGraph)

    def test_with_both_retrieve_tools(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        def my_func(**kwargs: Any) -> list[str]:
            """Retrieve tools."""
            return ["dummy_tool_a"]

        async def my_coroutine(**kwargs: Any) -> list[str]:
            """Retrieve tools."""
            return ["dummy_tool_a"]

        builder = create_agent(
            llm,
            registry,
            tools_config=ToolRetrievalConfig(
                retrieve_tools_function=my_func,
                retrieve_tools_coroutine=my_coroutine,
            ),
        )

        assert isinstance(builder, StateGraph)

    def test_with_initial_tool_ids(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a, dummy_tool_b)

        builder = create_agent(
            llm,
            registry,
            tools_config=ToolRetrievalConfig(
                disable_retrieve_tools=True,
                initial_tool_ids=["dummy_tool_a"],
            ),
        )

        assert isinstance(builder, StateGraph)

    def test_with_end_graph_hooks(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        def my_hook(state: Any, config: Any, store: Any) -> Any:
            return state

        builder = create_agent(
            llm,
            registry,
            hooks_config=HookConfig(end_graph_hooks=[my_hook]),
        )

        assert isinstance(builder, StateGraph)

    def test_with_middleware(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        mw = MagicMock()
        mw.tools = [dummy_tool_a]

        builder = create_agent(
            llm,
            registry,
            tools_config=ToolRetrievalConfig(disable_retrieve_tools=True),
            agent_config=AgentConfig(middleware=[mw]),
        )

        assert isinstance(builder, StateGraph)

    def test_middleware_non_basetool_filtered(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        mw = MagicMock()
        mw.tools = [dummy_tool_a, "not_a_tool"]  # non-BaseTool filtered

        builder = create_agent(
            llm,
            registry,
            tools_config=ToolRetrievalConfig(disable_retrieve_tools=True),
            agent_config=AgentConfig(middleware=[mw]),
        )

        assert isinstance(builder, StateGraph)

    def test_middleware_without_tools_attr(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        mw = MagicMock(spec=[])  # no tools attribute

        builder = create_agent(
            llm,
            registry,
            tools_config=ToolRetrievalConfig(disable_retrieve_tools=True),
            agent_config=AgentConfig(middleware=[mw]),
        )

        assert isinstance(builder, StateGraph)


class TestCreateAgentDefaults:
    """The default ToolRetrievalConfig values must reach the retrieval tool.

    A drifted default (limit, namespace prefix) silently changes what the
    executor can retrieve on every turn — nothing fails — so the default
    configuration path is pinned through get_default_retrieval_tool's call.
    """

    def test_the_default_retrieval_settings_reach_get_default_retrieval_tool(self) -> None:
        from app.override.langgraph_bigtool.create_agent import create_agent

        def my_func(**kwargs: Any) -> list[str]:
            """Retrieve tools."""
            return []

        async def my_coroutine(**kwargs: Any) -> list[str]:
            """Retrieve tools."""
            return []

        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        with (
            patch(
                "app.override.langgraph_bigtool.create_agent.get_default_retrieval_tool",
                return_value=(my_func, my_coroutine),
            ) as mock_get_default,
            patch(
                "app.override.langgraph_bigtool.create_agent.get_store_arg", return_value="store"
            ),
        ):
            builder = create_agent(llm, registry)

        mock_get_default.assert_called_once_with(("tools",), limit=2, filter=None)
        # Enabling retrieval by default is observable in the graph wiring too.
        assert "select_tools" in builder.nodes

    def test_an_explicit_metadata_filter_is_forwarded_not_dropped(self) -> None:
        from app.override.langgraph_bigtool.create_agent import create_agent

        def my_func(**kwargs: Any) -> list[str]:
            """Retrieve tools."""
            return []

        async def my_coroutine(**kwargs: Any) -> list[str]:
            """Retrieve tools."""
            return []

        with (
            patch(
                "app.override.langgraph_bigtool.create_agent.get_default_retrieval_tool",
                return_value=(my_func, my_coroutine),
            ) as mock_get_default,
            patch(
                "app.override.langgraph_bigtool.create_agent.get_store_arg", return_value="store"
            ),
        ):
            create_agent(
                _make_llm(),
                _make_tool_registry(dummy_tool_a),
                tools_config=ToolRetrievalConfig(metadata_filter={"provider": "gmail"}),
            )

        assert mock_get_default.call_args.kwargs["filter"] == {"provider": "gmail"}


# ---------------------------------------------------------------------------
# Inner function tests via graph node extraction
# ---------------------------------------------------------------------------


class TestCallModel:
    """Test the call_model inner function behavior indirectly."""

    def test_sync_call_model_raises_with_middleware(self) -> None:
        """When middleware is configured, sync call_model should raise RuntimeError."""

        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)
        mw = MagicMock()
        mw.tools = []

        builder = create_agent(
            llm,
            registry,
            tools_config=ToolRetrievalConfig(disable_retrieve_tools=True),
            agent_config=AgentConfig(middleware=[mw]),
        )

        agent_node = _agent_runnable(builder)
        state = _make_state()
        config = _make_config()
        store = MagicMock()

        with pytest.raises(RuntimeError, match="sync execution was requested"):
            agent_node.func(state, config, store=store)

    def test_sync_call_model_without_middleware(self) -> None:
        """Sync call_model should work without middleware."""

        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        builder = create_agent(
            llm,
            registry,
            tools_config=ToolRetrievalConfig(disable_retrieve_tools=True),
        )

        agent_node = _agent_runnable(builder)
        state = _make_state()
        config = _make_config()
        store = MagicMock()

        result = agent_node.func(state, config, store=store)
        assert "messages" in result

    def test_sync_call_model_empty_response_gets_default(self) -> None:
        """Empty model response should get default content."""

        empty_response = AIMessage(content="", tool_calls=[])
        llm = MagicMock()
        configured = MagicMock()
        bound = MagicMock()
        bound.invoke.return_value = empty_response
        configured.bind_tools.return_value = bound
        llm.with_config.return_value = configured

        registry = _make_tool_registry(dummy_tool_a)
        builder = create_agent(llm, registry, tools_config=_BINDS_TOOL_A)

        agent_node = _agent_runnable(builder)
        state = _make_state()
        config = _make_config()
        store = MagicMock()

        result = agent_node.func(state, config, store=store)
        assert result["messages"][0].content == "Empty response from model."

    def test_sync_call_model_comms_agent_stores_reply_without_edge_breaks(self) -> None:
        llm = _make_llm()
        llm.with_config.return_value.bind_tools.return_value.invoke.return_value = AIMessage(
            content=f"{NEW_MESSAGE_BREAKER * 2}hello{NEW_MESSAGE_BREAKER * 3}"
        )
        builder = create_agent(
            llm,
            _make_tool_registry(dummy_tool_a),
            tools_config=_BINDS_TOOL_A,
            agent_config=AgentConfig(agent_name="comms_agent"),
        )

        result = _agent_runnable(builder).func(_make_state(), _make_config(), store=MagicMock())

        assert result["messages"][-1].content == "hello"

    def test_sync_call_model_other_agents_keep_their_breaks(self) -> None:
        reply = f"one{NEW_MESSAGE_BREAKER * 2}two{NEW_MESSAGE_BREAKER}"
        llm = _make_llm()
        llm.with_config.return_value.bind_tools.return_value.invoke.return_value = AIMessage(
            content=reply
        )
        builder = create_agent(
            llm,
            _make_tool_registry(dummy_tool_a),
            tools_config=_BINDS_TOOL_A,
            agent_config=AgentConfig(agent_name="executor_agent"),
        )

        result = _agent_runnable(builder).func(_make_state(), _make_config(), store=MagicMock())

        assert result["messages"][-1].content == reply

    def test_sync_call_model_comms_agent_leaves_non_string_content_alone(self) -> None:
        blocks: list[str | dict[str, str]] = [{"type": "text", "text": f"hi{NEW_MESSAGE_BREAKER}"}]
        llm = _make_llm()
        llm.with_config.return_value.bind_tools.return_value.invoke.return_value = AIMessage(
            content=blocks
        )
        builder = create_agent(
            llm,
            _make_tool_registry(dummy_tool_a),
            tools_config=_BINDS_TOOL_A,
            agent_config=AgentConfig(agent_name="comms_agent"),
        )

        result = _agent_runnable(builder).func(_make_state(), _make_config(), store=MagicMock())

        assert result["messages"][-1].content == blocks

    def test_sync_call_model_comms_agent_keeps_no_text_of_a_breaks_only_block_reply(self) -> None:
        """Regression: a fallback lane's block reply of bare breaks reached the thread verbatim, for later turns to copy."""
        reasoning = {"type": "reasoning", "reasoning": "nothing to add"}
        llm = _make_llm()
        # With no tools to bind, the node calls the bare model.
        llm.with_config.return_value.invoke.return_value = AIMessage(
            content=[reasoning, {"type": "text", "text": NEW_MESSAGE_BREAKER * 3998}]
        )
        builder = create_agent(
            llm,
            _make_tool_registry(),
            tools_config=ToolRetrievalConfig(disable_retrieve_tools=True),
            agent_config=AgentConfig(agent_name="comms_agent"),
        )

        result = _agent_runnable(builder).func(_make_state(), _make_config(), store=MagicMock())

        assert result["messages"][-1].content == [reasoning]


class TestAcallModel:
    @pytest.mark.asyncio
    async def test_acall_model_basic(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        builder = create_agent(llm, registry, tools_config=_BINDS_TOOL_A)

        agent_node = _agent_runnable(builder)
        state = _make_state()
        config = _make_config()
        store = MagicMock()

        result = await agent_node.afunc(state, config, store=store)
        assert "messages" in result

    @pytest.mark.asyncio
    async def test_the_provider_call_runs_under_the_runs_config_labelled_by_its_agent(
        self,
    ) -> None:
        llm = _make_llm()
        builder = create_agent(
            llm,
            _make_tool_registry(dummy_tool_a),
            tools_config=_BINDS_TOOL_A,
            agent_config=AgentConfig(agent_name="executor_agent"),
        )

        await _agent_runnable(builder).afunc(
            _make_state(), _make_config(thread_id="t-1"), store=MagicMock()
        )

        bound = llm.with_config.return_value.bind_tools.return_value
        sent = bound.ainvoke.await_args.kwargs["config"]
        assert sent["configurable"]["thread_id"] == "t-1"
        assert sent["metadata"][LLM_LABEL_METADATA_KEY] == "executor_agent"

    @pytest.mark.asyncio
    async def test_a_call_with_no_tools_goes_out_on_the_bare_model(self) -> None:
        """Workers AI answers a 400 to an empty tools array, so a tool-less call must bind none."""
        llm = _make_llm()
        configured = llm.with_config.return_value
        configured.ainvoke = AsyncMock(return_value=AIMessage(content="bare"))
        builder = create_agent(
            llm,
            _make_tool_registry(),
            tools_config=ToolRetrievalConfig(disable_retrieve_tools=True),
        )

        result = await _agent_runnable(builder).afunc(
            _make_state(), _make_config(), store=MagicMock()
        )

        configured.bind_tools.assert_not_called()
        assert result["messages"][-1].content == "bare"

    @pytest.mark.asyncio
    async def test_acall_model_with_middleware_hooks(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        mw = MagicMock()
        mw.tools = []

        summary = HumanMessage(content="condensed", id="summary-1")
        with patch("app.override.langgraph_bigtool.create_agent.MiddlewareExecutor") as mock_me_cls:
            mock_me = MagicMock()
            mock_me.execute_before_model = AsyncMock(
                return_value=BeforeModelResult(state=_make_state(), message_writes=[summary])
            )
            mock_me.has_wrap_model_call = MagicMock(return_value=False)
            mock_me.execute_after_model = AsyncMock(return_value=_make_state())
            mock_me_cls.return_value = mock_me

            builder = create_agent(
                llm,
                registry,
                tools_config=_BINDS_TOOL_A,
                agent_config=AgentConfig(middleware=[mw]),
            )
            agent_node = _agent_runnable(builder)
            state = _make_state()
            config = _make_config()
            store = MagicMock()
            result = await agent_node.afunc(state, config, store=store)
            # The before_model write commits AHEAD of the response, so the
            # thread reads in order; a dropped write is a lost summary.
            assert result["messages"][0] is summary
            assert result["messages"][-1].content == "hello"
            # config and store reach the middleware runtime verbatim; dropping
            # either would leave a hook unable to resolve per-user state.
            before_call = last_await(mock_me.execute_before_model)
            assert before_call.args[1] is config
            assert before_call.args[2] is store

    @pytest.mark.asyncio
    async def test_acall_model_empty_response(self) -> None:
        empty_response = AIMessage(content="", tool_calls=[])
        llm = MagicMock()
        configured = MagicMock()
        bound = MagicMock()
        bound.ainvoke = AsyncMock(return_value=empty_response)
        configured.bind_tools.return_value = bound
        llm.with_config.return_value = configured

        registry = _make_tool_registry(dummy_tool_a)
        builder = create_agent(llm, registry, tools_config=_BINDS_TOOL_A)

        agent_node = _agent_runnable(builder)
        state = _make_state()
        result = await agent_node.afunc(state, _make_config(), store=MagicMock())
        assert result["messages"][0].content == "Empty response from model."

    @pytest.mark.asyncio
    async def test_acall_model_comms_tool_call_with_only_breaks_is_stored_empty(self) -> None:
        llm = _make_llm()
        llm.with_config.return_value.bind_tools.return_value.ainvoke = AsyncMock(
            return_value=AIMessage(
                content=NEW_MESSAGE_BREAKER * 12,
                tool_calls=[{"name": "call_executor", "args": {"task": "x"}, "id": "tc-1"}],
            )
        )
        builder = create_agent(
            llm,
            _make_tool_registry(dummy_tool_a),
            tools_config=_BINDS_TOOL_A,
            agent_config=AgentConfig(agent_name="comms_agent"),
        )

        result = await _agent_runnable(builder).afunc(
            _make_state(), _make_config(), store=MagicMock()
        )

        assert result["messages"][-1].content == ""

    @pytest.mark.asyncio
    async def test_comms_history_never_ratchets_message_breaks(self) -> None:
        """Regression: a model echoing its last reply's break run plus one reached 3,998 breaks in prod."""
        break_run = re.compile(f"(?:{re.escape(NEW_MESSAGE_BREAKER)})+")

        async def echo_run_plus_one(
            messages: Sequence[AnyMessage], *_: object, **__: object
        ) -> AIMessage:
            last = next((m for m in reversed(messages) if isinstance(m, AIMessage)), None)
            runs = (
                break_run.findall(last.content)
                if last is not None and isinstance(last.content, str)
                else []
            )
            width = max((len(run) // len(NEW_MESSAGE_BREAKER) for run in runs), default=0)
            return AIMessage(
                content=NEW_MESSAGE_BREAKER * (width + 1),
                tool_calls=[{"name": "call_executor", "args": {"task": "x"}, "id": f"tc-{width}"}],
            )

        llm = _make_llm()
        llm.with_config.return_value.bind_tools.return_value.ainvoke = AsyncMock(
            side_effect=echo_run_plus_one
        )
        node = _agent_runnable(
            create_agent(
                llm,
                _make_tool_registry(dummy_tool_a),
                tools_config=_BINDS_TOOL_A,
                agent_config=AgentConfig(agent_name="comms_agent"),
            )
        )

        history: list[AnyMessage] = [HumanMessage(content="go")]
        for _ in range(5):
            result = await node.afunc(
                _make_state(messages=history), _make_config(), store=MagicMock()
            )
            history.append(result["messages"][-1])

        assert [m.content for m in history[1:]] == ["", "", "", "", ""]


# ---------------------------------------------------------------------------
# should_continue
# ---------------------------------------------------------------------------


class TestShouldContinue:
    def test_no_tool_calls_returns_end(self) -> None:
        from langgraph.graph import END

        llm = _make_llm()
        registry = _make_tool_registry()

        builder = create_agent(
            llm, registry, tools_config=ToolRetrievalConfig(disable_retrieve_tools=True)
        )

        msg = AIMessage(content="done")
        state = _make_state(messages=[msg])
        store = MagicMock()

        branch = builder.branches["agent"]["should_continue"]
        path = branch.path
        assert isinstance(path, RunnableCallable)
        edge_fn = present(path.func)
        result = edge_fn(state, {}, store=store)
        assert result == END

    def test_no_tool_calls_with_end_hooks(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry()

        def hook(state: Any, config: Any, store: Any) -> Any:
            return state

        builder = create_agent(
            llm,
            registry,
            hooks_config=HookConfig(end_graph_hooks=[hook]),
        )

        msg = AIMessage(content="done")
        state = _make_state(messages=[msg])
        store = MagicMock()

        branch = builder.branches["agent"]["should_continue"]
        path = branch.path
        assert isinstance(path, RunnableCallable)
        edge_fn = present(path.func)
        result = edge_fn(state, {}, store=store)
        assert result == "end_graph_hooks"

    def test_bound_tool_calls_routed_to_tools(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        builder = create_agent(
            llm,
            registry,
            tools_config=ToolRetrievalConfig(
                disable_retrieve_tools=True,
                initial_tool_ids=["dummy_tool_a"],
            ),
        )

        msg = AIMessage(
            content="",
            tool_calls=[{"id": "tc1", "name": "dummy_tool_a", "args": {}}],
        )
        state = _make_state(messages=[msg])
        store = MagicMock()

        # One task per call, so a call that pauses for approval leaves its completed
        # siblings alone (LangGraph persists their writes — see
        # tests/unit/agents/test_pause_checkpointing.py).
        path = builder.branches["agent"]["should_continue"].path
        assert isinstance(path, RunnableCallable)
        edge_fn = present(path.func)
        result = edge_fn(state, {}, store=store)
        assert isinstance(result, list)
        assert len(result) == 1
        assert isinstance(result[0], Send)
        assert result[0].node == "tools"
        assert result[0].arg["tool_call"]["name"] == "dummy_tool_a"

    def test_unbound_tool_calls_routed_to_reject(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        builder = create_agent(
            llm, registry, tools_config=ToolRetrievalConfig(disable_retrieve_tools=True)
        )

        msg = AIMessage(
            content="",
            tool_calls=[{"id": "tc1", "name": "unknown_tool", "args": {}}],
        )
        state = _make_state(messages=[msg])
        store = MagicMock()

        path = builder.branches["agent"]["should_continue"].path
        assert isinstance(path, RunnableCallable)
        edge_fn = present(path.func)
        result = edge_fn(state, {}, store=store)
        assert isinstance(result, list)
        rejects = [s for s in result if isinstance(s, Send) and s.node == REJECT_UNBOUND_TOOLS_NODE]
        assert len(rejects) == 1
        # The Send payload IS the node's argument: without the unbound calls the
        # node has nothing to answer and the model never learns why it stalled.
        assert rejects[0].arg == [
            {"id": "tc1", "name": "unknown_tool", "args": {}, "type": "tool_call"}
        ]

    def test_each_dispatched_send_carries_the_full_state_for_injection(self) -> None:
        """ToolNode reads InjectedState from the Send payload; a None'd state makes every parent-routed tool see no state at all."""
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        builder = create_agent(
            llm,
            registry,
            tools_config=ToolRetrievalConfig(
                disable_retrieve_tools=True,
                initial_tool_ids=["dummy_tool_a"],
            ),
        )

        msg = AIMessage(
            content="",
            tool_calls=[{"id": "tc1", "name": "dummy_tool_a", "args": {}}],
        )
        state = _make_state(messages=[msg])

        path = builder.branches["agent"]["should_continue"].path
        assert isinstance(path, RunnableCallable)
        edge_fn = present(path.func)
        result = edge_fn(state, {}, store=MagicMock())
        assert isinstance(result, list)

        assert len(result) == 1
        assert isinstance(result[0], Send)
        assert result[0].arg["state"] is state

    def test_a_winding_down_report_ends_the_run_instead_of_being_nudged(self) -> None:
        builder = create_agent(
            _make_llm(),
            _make_tool_registry(),
            tools_config=ToolRetrievalConfig(disable_retrieve_tools=True),
            hooks_config=HookConfig(require_finish_to_end=True),
        )
        state = _make_state(messages=[HumanMessage("do it"), AIMessage(content="I looped.")])
        path = builder.branches["agent"]["should_continue"].path
        assert isinstance(path, RunnableCallable)
        edge_fn = present(path.func)

        working = edge_fn(state, {"configurable": {}}, store=MagicMock())
        winding = edge_fn(state, {"configurable": {"winding_down": True}}, store=MagicMock())

        assert (working, winding) == ("nudge_continue", END)


# ---------------------------------------------------------------------------
# reject_unbound_tools
# ---------------------------------------------------------------------------


class TestAFinishBesideOtherCalls:
    """Regression: a finish in the same step as other calls ended the run, and they never ran."""

    @staticmethod
    def _route(*names: str, turn_ending: TurnEnding | None = None) -> Any:
        builder = create_agent(
            _make_llm(),
            _make_tool_registry(dummy_tool_a),
            tools_config=_BINDS_TOOL_A,
            hooks_config=HookConfig(turn_ending=turn_ending),
        )
        calls = [ToolCall(name=name, args={}, id=name) for name in names]
        route = builder.branches["agent"]["should_continue"].path
        assert isinstance(route, RunnableCallable) and route.func is not None
        state = _make_state(messages=[HumanMessage(content="go"), AIMessage("", tool_calls=calls)])
        return route.func(state, _make_config(), store=MagicMock())

    def test_the_other_calls_run_first_and_the_finish_waits_for_them(self) -> None:
        (tool_run,) = self._route(FINISH_TASK_NAME, "dummy_tool_a")

        assert (tool_run.node, tool_run.arg["tool_call"]["name"]) == ("tools", "dummy_tool_a")

    def test_an_unknown_tool_beside_a_finish_is_answered_too(self) -> None:
        finish, rejected = self._route(FINISH_TASK_NAME, "ghost_tool")

        assert finish.arg["refusal"] == FINISH_BESIDE_OTHER_CALLS
        assert (rejected.node, [call["name"] for call in rejected.arg]) == (
            REJECT_UNBOUND_TOOLS_NODE,
            ["ghost_tool"],
        )

    def test_a_finish_alone_ends_the_run(self) -> None:
        finish = self._route(FINISH_TASK_NAME)

        assert (finish.node, finish.arg["refusal"]) == (FINISH_TASK_NAME, None)

    def test_a_question_beside_it_ends_the_turn_so_the_finish_is_refused_at_once(self) -> None:
        """Whether a call is a question can depend on the run, so the check gets the run's config."""
        read_with: list[RunnableConfig] = []

        def ends(_message: AIMessage, config: RunnableConfig) -> str:
            read_with.append(config)
            return "asked"

        finish, asks = self._route(FINISH_TASK_NAME, "dummy_tool_a", turn_ending=ends)

        assert finish.arg["refusal"] == FINISH_BESIDE_OTHER_CALLS
        assert asks.node == "tools"
        assert read_with == [_make_config()]


class TestTheNodeThatEndsARunAfterItsActions:
    """A finish_task beside actions is answered once they ran, by the node the tools route to."""

    STEP = AIMessage(
        "",
        tool_calls=[
            ToolCall(name="dummy_tool_a", args={}, id="a"),
            ToolCall(name=FINISH_TASK_NAME, args={"result": "Added."}, id="f"),
        ],
    )
    STATE = _make_state([HumanMessage("go"), STEP, ToolMessage("Saved t-7.", tool_call_id="a")])
    ENDED = "Added.\n\nWhat the last actions returned:\n- dummy_tool_a: Saved t-7."

    @staticmethod
    async def _answer(state: State, *, gated: bool = False, **configurable: object) -> ToolMessage:
        builder = create_agent(
            _make_llm(),
            _make_tool_registry(dummy_tool_a),
            tools_config=_BINDS_TOOL_A,
            hooks_config=HookConfig(require_finish_to_end=gated),
        )
        node = builder.nodes[FINISH_AFTER_ACTIONS_NODE].runnable
        assert isinstance(node, RunnableCallable)
        update = await present(node.afunc)(state, _make_config(**configurable))
        (answer,) = cast("dict[str, list[ToolMessage]]", update)["messages"]
        assert (answer.name, answer.tool_call_id) == (FINISH_TASK_NAME, "f")
        return answer

    async def test_it_ends_with_the_result_and_what_the_actions_returned(self) -> None:
        with patch.object(create_agent_module, "beside_problem", AsyncMock(return_value=None)) as b:
            answer = await self._answer(self.STATE, user_id="u1")

        assert (answer.status, answer.content) == ("success", self.ENDED)
        b.assert_awaited_once_with(self.STEP, self.STATE["messages"], "u1")

    async def test_a_problem_beside_it_is_the_answer(self) -> None:
        failed = AsyncMock(return_value="it failed")
        with patch.object(create_agent_module, "beside_problem", failed):
            answer = await self._answer(self.STATE)

        assert (answer.status, answer.content) == (
            "error",
            FINISH_GATE_REFUSAL.format(problem="it failed"),
        )

    @pytest.mark.parametrize(
        ("gated", "winding_down", "refused"),
        [(True, False, True), (True, True, False), (False, False, False)],
        ids=["worker", "told-to-stop", "no-gate"],
    )
    async def test_the_outcome_is_checked_where_every_ending_is(
        self, gated: bool, winding_down: bool, refused: bool
    ) -> None:
        with (
            patch.object(create_agent_module, "beside_problem", AsyncMock(return_value=None)),
            patch.object(create_agent_module, "finish_gate", return_value="no proof") as gate,
        ):
            answer = await self._answer(self.STATE, gated=gated, winding_down=winding_down)

        assert answer.content == (
            FINISH_GATE_REFUSAL.format(problem="no proof") if refused else self.ENDED
        )
        assert gate.call_args_list == ([call(self.STATE)] if refused else [])

    async def test_the_problem_beside_it_is_named_before_the_outcomes(self) -> None:
        failed = AsyncMock(return_value="it failed")
        with (
            patch.object(create_agent_module, "beside_problem", failed),
            patch.object(create_agent_module, "finish_gate", return_value="no proof"),
        ):
            answer = await self._answer(self.STATE, gated=True)

        assert answer.content == FINISH_GATE_REFUSAL.format(problem="it failed")

    async def test_reaching_it_with_nothing_to_finish_is_a_bug_that_says_so(self) -> None:
        with pytest.raises(ValueError, match=r"^finish_after_actions ran with no step to finish$"):
            await self._answer(_make_state([HumanMessage("go")]))


class TestRejectUnboundTools:
    def test_the_node_is_registered_under_the_name_every_route_binds_to(self) -> None:
        """REJECT_UNBOUND_TOOLS_NODE holds the registered name and the router/edges in step; a rename that broke it fails here first."""
        builder = create_agent(
            _make_llm(),
            _make_tool_registry(),
            tools_config=ToolRetrievalConfig(disable_retrieve_tools=True),
        )

        assert REJECT_UNBOUND_TOOLS_NODE in builder.nodes

    def test_reject_unbound_tools_returns_error_messages(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry()

        builder = create_agent(
            llm, registry, tools_config=ToolRetrievalConfig(disable_retrieve_tools=True)
        )

        reject_node = _sync_tool_calls_node(builder, REJECT_UNBOUND_TOOLS_NODE)
        tool_calls = [{"id": "tc1", "name": "missing_tool"}]
        store = MagicMock()

        result = reject_node.func(tool_calls, store=store)
        assert len(result["messages"]) == 1
        assert "not bound" in result["messages"][0].content

    def test_the_rejection_message_is_pinned_verbatim(self) -> None:
        """The tool name must appear in both the prose and the retrieve_tools example, or the model's retry loops."""
        result = reject_unbound_tools([{"id": "tc1", "name": "missing_tool"}], store=MagicMock())

        (msg,) = result["messages"]
        assert msg.content == (
            "Tool 'missing_tool' is not bound. "
            "You must call retrieve_tools(exact_tool_names=['missing_tool']) "
            "to bind it before calling it."
        )
        assert msg.name == "missing_tool"
        assert msg.tool_call_id == "tc1"

    async def test_async_reject_delegates_with_the_store_it_was_given(self) -> None:
        store = MagicMock()
        calls = [{"id": "tc1", "name": "missing_tool"}]

        with patch(
            f"{_CREATE_AGENT_MODULE}.reject_unbound_tools", return_value={"messages": []}
        ) as sync_reject:
            result = await areject_unbound_tools(calls, store=store)

        sync_reject.assert_called_once_with(calls, store=store)
        assert result == {"messages": []}

    @pytest.mark.asyncio
    async def test_areject_unbound_tools(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry()

        builder = create_agent(
            llm, registry, tools_config=ToolRetrievalConfig(disable_retrieve_tools=True)
        )

        reject_node = _async_tool_calls_node(builder, REJECT_UNBOUND_TOOLS_NODE)
        tool_calls = [{"id": "tc1", "name": "missing_tool"}]
        store = MagicMock()

        result = await reject_node.afunc(tool_calls, store=store)
        assert len(result["messages"]) == 1


# ---------------------------------------------------------------------------
# select_tools (sync + async)
# ---------------------------------------------------------------------------


class TestSelectTools:
    def test_select_tools_with_dict_result(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        def my_func(**kwargs: object) -> RetrieveToolsResult:
            """Retrieve tools."""
            return {"tools_to_bind": ["dummy_tool_a"], "response": ["dummy_tool_a"]}

        builder = create_agent(
            llm, registry, tools_config=ToolRetrievalConfig(retrieve_tools_function=my_func)
        )

        select_node = _sync_tool_calls_node(builder, "select_tools")
        tool_calls = [{"id": "tc1", "args": {"query": "test"}}]
        config = _make_config()
        store = MagicMock()

        result = select_node.func(tool_calls, config, store=store)
        assert "messages" in result
        assert "selected_tool_ids" in result

    def test_select_tools_with_list_result(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        def my_func(**kwargs: Any) -> list:
            """Retrieve tools."""
            return ["dummy_tool_a"]

        builder = create_agent(
            llm, registry, tools_config=ToolRetrievalConfig(retrieve_tools_function=my_func)
        )

        select_node = _sync_tool_calls_node(builder, "select_tools")
        tool_calls = [{"id": "tc1", "args": {}}]
        config = _make_config()
        store = MagicMock()

        result = select_node.func(tool_calls, config, store=store)
        assert "dummy_tool_a" in result["selected_tool_ids"]

    def test_select_tools_filters_subagent_prefix(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        def my_func(**kwargs: Any) -> list:
            """Retrieve tools."""
            return ["dummy_tool_a", "subagent:gmail"]

        builder = create_agent(
            llm, registry, tools_config=ToolRetrievalConfig(retrieve_tools_function=my_func)
        )

        select_node = _sync_tool_calls_node(builder, "select_tools")
        tool_calls = [{"id": "tc1", "args": {}}]
        config = _make_config(user_id="u1")
        store = MagicMock()

        result = select_node.func(tool_calls, config, store=store)
        bind_ids = result["selected_tool_ids"]
        assert "subagent:gmail" not in bind_ids

    @pytest.mark.asyncio
    def test_a_sync_retrieval_records_only_what_the_model_asked_for(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The node injects the user id into the call; the record holds what the model sent."""
        client = fakeredis.FakeRedis(decode_responses=True)
        monkeypatch.setattr(run_record, "_sync_client", lambda: client)

        def my_func(**kwargs: Any) -> list:
            """Retrieve tools."""
            return ["dummy_tool_a"]

        builder = create_agent(
            _make_llm(),
            _make_tool_registry(dummy_tool_a),
            tools_config=ToolRetrievalConfig(retrieve_tools_function=my_func),
        )
        select_node = _sync_tool_calls_node(builder, "select_tools")
        config = _make_config(user_id="u1", stream_id="stream-select", workflow_id="wf-1")

        select_node.func([{"id": "tc1", "args": {"query": "mail"}}], config, store=MagicMock())

        records = client.lrange("run_record:stream-select", 0, -1)
        assert isinstance(records, list)
        (raw,) = records
        assert isinstance(raw, (str, bytes))
        assert RecordedCall.model_validate_json(raw).args == {"query": "mail"}

    async def test_an_async_retrieval_records_only_what_the_model_asked_for(
        self, fake_redis: Any
    ) -> None:
        """The node injects the user id into the call; the record holds what the model sent."""

        async def my_coro(**kwargs: Any) -> list:
            """Retrieve tools."""
            return ["dummy_tool_a"]

        builder = create_agent(
            _make_llm(),
            _make_tool_registry(dummy_tool_a),
            tools_config=ToolRetrievalConfig(retrieve_tools_coroutine=my_coro),
        )
        select_node = _async_tool_calls_node(builder, "select_tools")
        config = _make_config(user_id="u1", stream_id="stream-select", workflow_id="wf-1")

        await select_node.afunc(
            [{"id": "tc1", "args": {"query": "mail"}}], config, store=MagicMock()
        )

        assert [call.args for call in await read_run_record("stream-select")] == [{"query": "mail"}]

    async def test_aselect_tools(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        async def my_coro(**kwargs: Any) -> list:
            """Retrieve tools."""
            return ["dummy_tool_a"]

        builder = create_agent(
            llm, registry, tools_config=ToolRetrievalConfig(retrieve_tools_coroutine=my_coro)
        )

        select_node = _async_tool_calls_node(builder, "select_tools")
        tool_calls = [{"id": "tc1", "args": {}}]
        config = _make_config()
        store = MagicMock()

        result = await select_node.afunc(tool_calls, config, store=store)
        assert "dummy_tool_a" in result["selected_tool_ids"]

    @pytest.mark.asyncio
    async def test_aselect_tools_dict_result(self) -> None:
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        async def my_coro(**kwargs: object) -> RetrieveToolsResult:
            """Retrieve tools."""
            return {"tools_to_bind": ["dummy_tool_a"], "response": ["dummy_tool_a"]}

        builder = create_agent(
            llm, registry, tools_config=ToolRetrievalConfig(retrieve_tools_coroutine=my_coro)
        )

        select_node = _async_tool_calls_node(builder, "select_tools")
        tool_calls = [{"id": "tc1", "args": {}}]
        config = _make_config()
        store = MagicMock()

        result = await select_node.afunc(tool_calls, config, store=store)
        assert "dummy_tool_a" in result["selected_tool_ids"]


class TestBindSessionId:
    """The OpenRouter sticky-routing key, bound onto the tool-bound runnable.

    It pins a conversation to one upstream provider so the prompt cache chains
    across turns. Binding the wrong key, or silently not binding at all, costs
    the cache with nothing failing — so both halves are asserted here rather
    than through a graph run that would never notice either.
    """

    def test_a_configured_session_id_is_bound_onto_the_runnable(self) -> None:
        llm = _openrouter_wire_runnable()
        bound = _bind_session_id(
            llm, {"provider": LLMProviderName.OPENROUTER, "session_id": "conv-1"}
        )

        llm.bind.assert_called_once_with(session_id="conv-1")
        assert bound is llm.bind.return_value

    def test_no_session_id_leaves_the_runnable_exactly_as_it_was(self) -> None:
        llm = MagicMock()
        bound = _bind_session_id(llm, {"provider": LLMProviderName.OPENROUTER})

        llm.bind.assert_not_called()
        assert bound is llm

    def test_an_empty_session_id_is_not_bound(self) -> None:
        # Binding "" would pin every conversation to the same routing key.

        llm = MagicMock()
        bound = _bind_session_id(llm, {"provider": LLMProviderName.OPENROUTER, "session_id": ""})

        llm.bind.assert_not_called()
        assert bound is llm

    @pytest.mark.parametrize("provider", [LLMProviderName.OPENROUTER, LLMProviderName.CUSTOM])
    def test_only_an_openrouter_client_gets_the_sticky_key(self, provider: LLMProviderName) -> None:
        """session_id is unsupported on ChatOpenAI's AsyncCompletions.create, whatever lane name the run carries."""
        openrouter = _openrouter_wire_runnable()
        _bind_session_id(openrouter, {"provider": provider, "session_id": "conv-1"})
        openai_compatible = ChatOpenAI(
            model="m", api_key=SecretStr("sk-test"), base_url="https://inference.example/v1"
        ).bind_tools([])
        bound = _bind_session_id(openai_compatible, {"provider": provider, "session_id": "conv-1"})

        openrouter.bind.assert_called_once_with(session_id="conv-1")
        assert isinstance(bound, RunnableBinding)
        assert "session_id" not in bound.kwargs

    @pytest.mark.regression
    def test_an_opencode_client_gets_the_sticky_key_as_its_session_header(self) -> None:
        """OpenCode's gateway 400s MissingSessionID on a request without x-opencode-session."""
        opencode = ChatOpenAI(
            model="deepseek-v4.1-flash",
            api_key=SecretStr("sk-test"),
            base_url="https://opencode.ai/zen/go/v1",
        ).bind_tools([])

        bound = _bind_session_id(
            opencode, {"provider": LLMProviderName.CUSTOM, "session_id": "conv-1"}, "executor_agent"
        )

        assert isinstance(bound, RunnableBinding)
        assert bound.kwargs["extra_headers"] == {"x-opencode-session": "gaia-shared-executor_agent"}
        assert "prompt_cache_key" not in bound.kwargs

    @pytest.mark.asyncio
    @pytest.mark.parametrize("agent", ["comms_agent", "executor_agent"])
    async def test_a_real_model_call_carries_the_agent_s_own_key(self, agent: str) -> None:
        """Drives the actual model node so a dropped argument at the call site is caught, not just the helper in isolation."""

        llm = _make_openrouter_wire_llm()
        bound = llm.with_config.return_value.bind_tools.return_value
        builder = create_agent(
            llm,
            _make_tool_registry(dummy_tool_a),
            tools_config=_BINDS_TOOL_A,
            agent_config=AgentConfig(agent_name=agent),
        )

        await _agent_runnable(builder).afunc(
            _make_state(messages=[HumanMessage(content="hi")]),
            _make_config(provider=LLMProviderName.OPENROUTER, session_id="conv-1"),
            store=MagicMock(),
        )

        assert bound.bind.call_args.kwargs["session_id"] == f"conv-1-{agent}"

    def test_the_sync_model_path_carries_the_agent_s_key_too(self) -> None:
        """The sync and async model call sites drift independently; this catches a fix applied to only one of them."""

        llm = _make_openrouter_wire_llm()
        bound = llm.with_config.return_value.bind_tools.return_value
        builder = create_agent(
            llm,
            _make_tool_registry(dummy_tool_a),
            tools_config=_BINDS_TOOL_A,
            agent_config=AgentConfig(agent_name="comms_agent"),
        )

        _agent_runnable(builder).func(
            _make_state(messages=[HumanMessage(content="hi")]),
            _make_config(provider=LLMProviderName.OPENROUTER, session_id="conv-1"),
            store=MagicMock(),
        )

        assert bound.bind.call_args.kwargs["session_id"] == "conv-1-comms_agent"

    def test_the_sync_model_path_binds_the_assembled_tools(self) -> None:
        """If the tool list never reaches bind_tools, every turn comes back as plain text and nothing raises."""
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a, dummy_tool_b)
        builder = create_agent(
            llm,
            registry,
            tools_config=ToolRetrievalConfig(
                disable_retrieve_tools=True, initial_tool_ids=["dummy_tool_a", "dummy_tool_b"]
            ),
        )

        _agent_runnable(builder).func(
            _make_state(messages=[HumanMessage(content="hi")]),
            _make_config(),
            store=MagicMock(),
        )

        (bound_tools,) = llm.with_config.return_value.bind_tools.call_args.args
        assert [t.name for t in bound_tools] == ["dummy_tool_a", "dummy_tool_b"]

    def test_each_agent_class_gets_its_own_key_on_the_same_conversation(self) -> None:
        """Sharing the conversation's bare key put comms, the executor and subagents in one routing chain where they evicted each other."""

        keys = []
        for agent in ("comms_agent", "executor_agent", "gmail_agent"):
            llm = _openrouter_wire_runnable()
            _bind_session_id(
                llm, {"provider": LLMProviderName.OPENROUTER, "session_id": "conv-1"}, agent
            )
            keys.append(llm.bind.call_args.kwargs["session_id"])

        assert keys == ["conv-1-comms_agent", "conv-1-executor_agent", "conv-1-gmail_agent"]
        assert len(set(keys)) == len(keys)

    def test_the_conversation_still_separates_two_agents_of_the_same_name(self) -> None:
        """The agent name narrows the key; it must not replace the conversation, or two users' comms agents land in one chain."""

        first, second = _openrouter_wire_runnable(), _openrouter_wire_runnable()
        _bind_session_id(
            first, {"provider": LLMProviderName.OPENROUTER, "session_id": "conv-1"}, "comms_agent"
        )
        _bind_session_id(
            second, {"provider": LLMProviderName.OPENROUTER, "session_id": "conv-2"}, "comms_agent"
        )

        assert first.bind.call_args.kwargs["session_id"] == "conv-1-comms_agent"
        assert second.bind.call_args.kwargs["session_id"] == "conv-2-comms_agent"

    def test_openai_gets_the_agent_key_as_its_prompt_cache_key(self) -> None:
        """OpenAI keeps a chain's cached prefix on one machine via prompt_cache_key; session_id is not its field."""
        llm = ChatOpenAI(model="gpt-x", api_key=SecretStr("sk-test")).bind_tools([])
        bound = _bind_session_id(
            llm, {"provider": LLMProviderName.OPENAI, "session_id": "conv-1"}, "comms_agent"
        )

        assert isinstance(bound, RunnableBinding)
        assert bound.kwargs["prompt_cache_key"] == "conv-1-comms_agent"
        assert "session_id" not in bound.kwargs

    def test_a_key_past_openais_limit_is_digested_to_fit_and_stays_stable(self) -> None:
        """Regression: a brief's long session id made OpenAI 400 on a 69-character key."""
        llm = ChatOpenAI(model="gpt-x", api_key=SecretStr("sk-test")).bind_tools([])
        session = "briefing-daily-6ace8c80b48519a26eda057a-2026-10-14-1f2e3d"
        configurable: AgentConfigurable = {
            "provider": LLMProviderName.OPENAI,
            "session_id": session,
        }

        first = _bind_session_id(llm, configurable, "comms_agent")
        second = _bind_session_id(llm, configurable, "comms_agent")
        other_agent = _bind_session_id(llm, configurable, "executor_agent")

        assert isinstance(first, RunnableBinding) and isinstance(second, RunnableBinding)
        assert isinstance(other_agent, RunnableBinding)
        key = first.kwargs["prompt_cache_key"]
        assert len(key) <= 64
        assert key == second.kwargs["prompt_cache_key"]
        assert key != other_agent.kwargs["prompt_cache_key"]

    def test_a_key_exactly_at_openais_limit_is_sent_unchanged(self) -> None:
        llm = ChatOpenAI(model="gpt-x", api_key=SecretStr("sk-test")).bind_tools([])
        suffix = "-comms_agent"
        session = "s" * (OPENAI_PROMPT_CACHE_KEY_MAX_CHARS - len(suffix))
        configurable: AgentConfigurable = {
            "provider": LLMProviderName.OPENAI,
            "session_id": session,
        }

        bound = _bind_session_id(llm, configurable, "comms_agent")

        assert isinstance(bound, RunnableBinding)
        assert bound.kwargs["prompt_cache_key"] == f"{session}{suffix}"

    def test_a_custom_lane_aimed_at_openai_gets_the_prompt_cache_key(self) -> None:
        """DEV_LLM_* may point the custom lane at OpenAI's own API; the client, not the provider name, decides."""
        llm = ChatOpenAI(
            model="gpt-x", api_key=SecretStr("sk-test"), base_url="https://api.openai.com/v1"
        ).bind_tools([])
        bound = _bind_session_id(
            llm, {"provider": LLMProviderName.CUSTOM, "session_id": "conv-1"}, "comms_agent"
        )

        assert isinstance(bound, RunnableBinding)
        assert bound.kwargs["prompt_cache_key"] == "conv-1-comms_agent"
        assert "session_id" not in bound.kwargs

    def test_a_custom_lane_on_another_endpoint_gets_no_key(self) -> None:
        llm = ChatOpenAI(
            model="m", api_key=SecretStr("sk-test"), base_url="https://inference.example/v1"
        ).bind_tools([])
        bound = _bind_session_id(
            llm, {"provider": LLMProviderName.CUSTOM, "session_id": "conv-1"}, "comms_agent"
        )

        assert isinstance(bound, RunnableBinding)
        assert "prompt_cache_key" not in bound.kwargs
        assert "session_id" not in bound.kwargs

    def test_the_sim_stub_serving_the_openai_lane_gets_no_prompt_cache_key(self) -> None:
        """Under GAIA_SIM_MODE the openai lane is the OpenRouter-SDK stub client, whose send_async rejects the kwarg."""
        llm = _sim_llm().bind_tools([])
        bound = _bind_session_id(
            llm, {"provider": LLMProviderName.OPENAI, "session_id": "conv-1"}, "comms_agent"
        )

        assert isinstance(bound, RunnableBinding)
        assert "prompt_cache_key" not in bound.kwargs
        assert "session_id" not in bound.kwargs

    def test_openai_without_a_session_id_binds_no_cache_key(self) -> None:
        llm = MagicMock()
        bound = _bind_session_id(llm, {"provider": LLMProviderName.OPENAI}, "comms_agent")

        llm.bind.assert_not_called()
        assert bound is llm

    def test_gemini_is_left_alone(self) -> None:
        """session_id is an OpenRouter routing hint; Gemini has no stickiness to pin, so sending it is an unsupported argument."""

        llm = MagicMock()
        bound = _bind_session_id(llm, {"provider": LLMProviderName.GEMINI, "session_id": "conv-1"})

        llm.bind.assert_not_called()
        assert bound is llm

    def test_an_unrelated_configurable_key_is_not_mistaken_for_it(self) -> None:
        llm = MagicMock()
        bound = _bind_session_id(llm, {"thread_id": "conv-1"})

        llm.bind.assert_not_called()
        assert bound is llm


# ---------------------------------------------------------------------------
# provider failover
# ---------------------------------------------------------------------------


def _openrouter_lane() -> ModelLane:
    return ModelLane(
        provider=LLMProviderName.OPENROUTER,
        model="vendor/dead-model",
        reasoning={"effort": "low"},
        provider_pin={"provider": {"only": ["dead-vendor"]}},
    )


def _gemini_lane() -> ModelLane:
    return ModelLane(
        provider=LLMProviderName.GEMINI,
        model="gemini-x",
        reasoning=None,
        provider_pin=None,
    )


class _NamedChatModel(BaseChatModel):
    """A chat model that answers with its own name and binds tools as real clients do."""

    answer: str

    @property
    def _llm_type(self) -> str:
        return "named"

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: object = None,
        **kwargs: object,
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=self.answer))])

    def bind_tools(self, tools: Sequence[object], **kwargs: object) -> Runnable:
        return self.bind(tools=[getattr(t, "name", t) for t in tools])


def _next_is_gemini() -> Any:
    return patch.object(
        lane_module,
        "chat_route",
        lambda _current: (LLMProviderName.GEMINI, "gemini-x"),
    )


class TestFallbackPreparation:
    """The graph's provider failover.

    Falling back to get_default_llm() was inert in production: it was skipped
    whenever the run already selected the default model, and since every tier
    resolves to that model the graph had no fallback at all — one 402 from
    OpenRouter killed the whole turn on every execution path. The target is a
    different PROVIDER now, which is what these pin.
    """

    def test_a_run_with_no_lane_has_no_fallback_to_prepare(self) -> None:
        assert _prepare_fallback(_make_llm(), [dummy_tool_a], {}, {}) is None

    def test_no_other_configured_provider_means_no_fallback(self) -> None:
        configurable = cast(
            AgentConfigurable, {LANE_FIELD_ID: _openrouter_lane().to_configurable()}
        )

        with patch.object(lane_module, "chat_route", lambda _current: None):
            assert _prepare_fallback(_make_llm(), [dummy_tool_a], configurable, {}) is None

    def test_the_fallback_targets_the_next_provider_with_the_same_tools(self) -> None:
        llm = MagicMock()
        configured = MagicMock()
        bound = MagicMock()
        llm.with_config.return_value = configured
        configured.bind_tools.return_value = bound
        configurable = cast(
            AgentConfigurable, {LANE_FIELD_ID: _openrouter_lane().to_configurable()}
        )

        with _next_is_gemini():
            prepared = _prepare_fallback(llm, [dummy_tool_a], configurable, {})

        assert prepared is not None
        factory, fallback_lane = prepared
        assert fallback_lane.provider == LLMProviderName.GEMINI
        assert fallback_lane.model == "gemini-x"
        # Zero-arg factory: the per-turn, tool-list-sized binding must not happen
        # unless the primary actually fails.
        configured.bind_tools.assert_not_called()
        assert factory() is bound
        configured.bind_tools.assert_called_once_with([dummy_tool_a])

    def test_the_fallback_runs_on_the_fallback_lanes_provider_not_the_default(self) -> None:
        """Regression: bind_tools on the bare alternatives binds the default, so a fallback away from it re-ran the failed provider."""
        llm = _NamedChatModel(answer="openrouter").configurable_alternatives(
            ConfigurableField(id="provider"),
            default_key=LLMProviderName.OPENROUTER,
            prefix_keys=False,
            gemini=_NamedChatModel(answer="gemini"),
        )
        config = cast(
            RunnableConfig,
            {
                "configurable": {
                    **_openrouter_lane().binding_keys(),
                    LANE_FIELD_ID: _openrouter_lane().to_configurable(),
                }
            },
        )

        with _next_is_gemini():
            prepared = _prepare_fallback(
                llm, [dummy_tool_a], cast(AgentConfigurable, config["configurable"]), {}
            )

        assert prepared is not None
        factory, fallback_lane = prepared
        reply = factory().invoke(
            [HumanMessage(content="hi")], config=_fallback_config(config, fallback_lane)
        )
        assert isinstance(reply, AIMessage)
        assert reply.content == "gemini"

    def test_the_fallback_config_clears_the_failed_lanes_keys(self) -> None:
        """LangChain merges a passed config over a bound one, so the stale, just-failed provider's keys must be REMOVED, not merged."""
        config = {
            "configurable": {
                **_openrouter_lane().binding_keys(),
                "user_id": "u1",
            }
        }

        rebound = _fallback_config(cast(RunnableConfig, config), _gemini_lane())

        configurable = rebound["configurable"]
        assert configurable["provider"] == LLMProviderName.GEMINI
        assert configurable["model"] == "gemini-x"
        assert "model_kwargs" not in configurable
        assert "reasoning" not in configurable
        assert configurable["user_id"] == "u1"

    def test_a_config_carrying_no_configurable_still_gets_the_fallback_lane(self) -> None:
        rebound = _fallback_config({}, _gemini_lane())

        assert rebound["configurable"]["provider"] == LLMProviderName.GEMINI


class _RateLimitedChatModel(_NamedChatModel):
    """A chat model the provider answers with a 429 every time, counting the attempts."""

    attempts: ClassVar[list[int]] = []

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: object = None,
        **kwargs: object,
    ) -> ChatResult:
        self.attempts.append(1)
        request = httpx.Request("POST", "https://api.cloudflare.com/client/v4/accounts/a/ai/v1")
        raise RateLimitError(
            "rate limiting", response=httpx.Response(429, request=request), body=None
        )


class TestAWorkersAiRateLimitInTheAgentGraph:
    """The agent node's model call, sync and async, on a Workers AI lane the provider is rate limiting."""

    @pytest.fixture(autouse=True)
    def _fresh_attempts_without_backoff(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _RateLimitedChatModel.attempts.clear()
        monkeypatch.setattr(tenacity.wait_exponential_jitter, "__call__", lambda *_: 0.0)

    @staticmethod
    def _node() -> _ModelNode:
        llm = _RateLimitedChatModel(answer="workers-ai").configurable_alternatives(
            ConfigurableField(id="provider"),
            default_key=LLMProviderName.CLOUDFLARE,
            prefix_keys=False,
            gemini=_NamedChatModel(answer="gemini"),
        )
        builder = create_agent(llm, _make_tool_registry(dummy_tool_a), tools_config=_BINDS_TOOL_A)
        return _agent_runnable(builder)

    @staticmethod
    def _on_workers_ai() -> RunnableConfig:
        lane = ModelLane(
            provider=LLMProviderName.CLOUDFLARE,
            model="@cf/vendor/model",
            reasoning=None,
            provider_pin=None,
        )
        return _make_config(**lane.binding_keys(), **{LANE_FIELD_ID: lane.to_configurable()})

    @pytest.mark.regression
    async def test_the_turn_is_answered_by_the_fallback_after_one_attempt(self) -> None:
        with _next_is_gemini():
            result = await self._node().afunc(
                _make_state(), self._on_workers_ai(), store=MagicMock()
            )

        assert len(_RateLimitedChatModel.attempts) == 1
        assert result["messages"][-1].content == "gemini"

    @pytest.mark.regression
    def test_the_sync_turn_is_answered_by_the_fallback_after_one_attempt(self) -> None:
        with _next_is_gemini():
            result = self._node().func(_make_state(), self._on_workers_ai(), store=MagicMock())

        assert len(_RateLimitedChatModel.attempts) == 1
        assert result["messages"][-1].content == "gemini"

    async def test_with_no_other_provider_the_turn_keeps_its_retries(self) -> None:
        with (
            patch.object(lane_module, "chat_route", lambda _current: None),
            pytest.raises(RateLimitError),
        ):
            await self._node().afunc(_make_state(), self._on_workers_ai(), store=MagicMock())

        assert len(_RateLimitedChatModel.attempts) == LLM_RETRY_MAX_ATTEMPTS

    def test_with_no_other_provider_the_sync_turn_keeps_its_retries(self) -> None:
        with (
            patch.object(lane_module, "chat_route", lambda _current: None),
            pytest.raises(RateLimitError),
        ):
            self._node().func(_make_state(), self._on_workers_ai(), store=MagicMock())

        assert len(_RateLimitedChatModel.attempts) == LLM_RETRY_MAX_ATTEMPTS


class TestTheFallbackKeepsTheAgentsOwnChain:
    """The per-agent sticky key must survive a provider failover.

    The primary binds {session}-{agent} so comms, the executor and each
    subagent hold separate cache chains. ainvoke_llm used to recompute the
    fallback's key from config, which yields the BARE {session} — so the
    moment a provider hiccuped, every agent's fallback landed back in one
    shared chain and they resumed evicting each other, which is the exact
    failure the per-agent key was measured to fix (+19.2 points on comms).
    """

    def test_the_key_carries_the_agent_name(self) -> None:
        configurable = cast(
            AgentConfigurable,
            {"provider": LLMProviderName.OPENROUTER, "session_id": "conv-1"},
        )

        assert _agent_sticky_key(configurable, "comms_agent") == "conv-1-comms_agent"
        assert _agent_sticky_key(configurable, None) == "conv-1"

    def test_a_gemini_primary_still_hands_its_fallback_the_agent_key(self) -> None:
        """Gemini binds nothing itself, but its OpenRouter fallback must not drop back to the bare, shared session."""
        gemini = cast(
            AgentConfigurable, {"provider": LLMProviderName.GEMINI, "session_id": "conv-1"}
        )

        assert _agent_sticky_key(gemini, "comms_agent") == "conv-1-comms_agent"

    @pytest.mark.asyncio
    async def test_the_model_node_hands_that_key_to_the_fallback(self) -> None:
        """The wiring, not just the helper: whatever the primary binds must reach the fallback too."""

        llm = _make_llm()
        builder = create_agent(
            llm,
            _make_tool_registry(dummy_tool_a),
            tools_config=ToolRetrievalConfig(disable_retrieve_tools=True),
            agent_config=AgentConfig(agent_name="comms_agent"),
        )

        with patch(
            "app.override.langgraph_bigtool.create_agent.ainvoke_llm",
            new=AsyncMock(return_value=AIMessage(content="ok")),
        ) as invoked:
            await _agent_runnable(builder).afunc(
                _make_state(messages=[HumanMessage(content="hi")]),
                _make_config(provider=LLMProviderName.OPENROUTER, session_id="conv-1"),
                store=MagicMock(),
            )

        assert last_await(invoked).kwargs["options"].sticky_session_id == "conv-1-comms_agent"

    def test_the_sync_model_node_hands_that_key_over_too(self) -> None:
        """Both model call sites drift independently; a fallback lacking the key silently rejoins the shared chain."""
        llm = _make_llm()
        builder = create_agent(
            llm,
            _make_tool_registry(dummy_tool_a),
            tools_config=ToolRetrievalConfig(disable_retrieve_tools=True),
            agent_config=AgentConfig(agent_name="comms_agent"),
        )

        with patch(
            "app.override.langgraph_bigtool.create_agent.invoke_llm",
            return_value=AIMessage(content="ok"),
        ) as invoked:
            _agent_runnable(builder).func(
                _make_state(messages=[HumanMessage(content="hi")]),
                _make_config(provider=LLMProviderName.OPENROUTER, session_id="conv-1"),
                store=MagicMock(),
            )

        assert invoked.call_args.kwargs["options"].sticky_session_id == "conv-1-comms_agent"

    def _node_config(self) -> RunnableConfig:
        return _make_config(
            **_openrouter_lane().binding_keys(),
            **{LANE_FIELD_ID: _openrouter_lane().to_configurable()},
            session_id="conv-1",
            user_id="u1",
        )

    def _assert_rebound_onto_the_fallback_lane(self, options: Any) -> None:
        """Assert the fallback ran under its own lane's config with the run's keys — reusing the primary's config made failover a no-op."""
        rebound = options.fallback_config
        assert rebound is not None
        assert rebound["configurable"]["provider"] == LLMProviderName.GEMINI
        assert rebound["configurable"]["model"] == "gemini-x"
        assert rebound["configurable"]["user_id"] == "u1"
        # The dead lane's pins are cleared, not merged forward.
        assert "provider_pin" not in rebound["configurable"]
        # Named so the reply is priced as the model that served it, not the one that failed.
        assert options.fallback_model == "gemini-x"

    @pytest.mark.asyncio
    async def test_the_async_node_runs_the_fallback_under_the_fallback_lane(self) -> None:
        builder = create_agent(
            _make_llm(),
            _make_tool_registry(dummy_tool_a),
            tools_config=ToolRetrievalConfig(disable_retrieve_tools=True),
            agent_config=AgentConfig(agent_name="comms_agent"),
        )

        with (
            _next_is_gemini(),
            patch(
                "app.override.langgraph_bigtool.create_agent.ainvoke_llm",
                new=AsyncMock(return_value=AIMessage(content="ok")),
            ) as invoked,
        ):
            await _agent_runnable(builder).afunc(
                _make_state(messages=[HumanMessage(content="hi")]),
                self._node_config(),
                store=MagicMock(),
            )

        self._assert_rebound_onto_the_fallback_lane(last_await(invoked).kwargs["options"])

    def test_the_sync_node_runs_the_fallback_under_the_fallback_lane(self) -> None:
        """Both call sites, again: they drift independently."""
        builder = create_agent(
            _make_llm(),
            _make_tool_registry(dummy_tool_a),
            tools_config=ToolRetrievalConfig(disable_retrieve_tools=True),
            agent_config=AgentConfig(agent_name="comms_agent"),
        )

        with (
            _next_is_gemini(),
            patch(
                "app.override.langgraph_bigtool.create_agent.invoke_llm",
                return_value=AIMessage(content="ok"),
            ) as invoked,
        ):
            _agent_runnable(builder).func(
                _make_state(messages=[HumanMessage(content="hi")]),
                self._node_config(),
                store=MagicMock(),
            )

        self._assert_rebound_onto_the_fallback_lane(invoked.call_args.kwargs["options"])

    @pytest.mark.asyncio
    async def test_no_prepared_fallback_means_no_fallback_config_to_rebind(self) -> None:
        """With no second lane to fail over to, handing ainvoke_llm a fallback config would rebind the primary attempt."""
        builder = create_agent(
            _make_llm(),
            _make_tool_registry(dummy_tool_a),
            tools_config=ToolRetrievalConfig(disable_retrieve_tools=True),
            agent_config=AgentConfig(agent_name="comms_agent"),
        )

        with (
            patch.object(lane_module, "chat_route", lambda _current: None),
            patch(
                "app.override.langgraph_bigtool.create_agent.ainvoke_llm",
                new=AsyncMock(return_value=AIMessage(content="ok")),
            ) as invoked,
        ):
            await _agent_runnable(builder).afunc(
                _make_state(messages=[HumanMessage(content="hi")]),
                self._node_config(),
                store=MagicMock(),
            )

        assert last_await(invoked).kwargs["options"].fallback_config is None


# ---------------------------------------------------------------------------
# Small node/helper contracts — wrap-up notice, binding order, tool routing
# ---------------------------------------------------------------------------

_CREATE_AGENT_MODULE = "app.override.langgraph_bigtool.create_agent"


def _hyphenated_tool() -> BaseTool:
    def fn(query: str) -> str:
        """Return a tool whose registered name keeps an MCP-style hyphen."""
        return "ok"

    return StructuredTool.from_function(fn, name="web-search")


def _make_deps(
    retrieve_tools: BaseTool | None = None,
    middleware_tools: list[BaseTool] | None = None,
) -> Any:
    from app.override.langgraph_bigtool.create_agent import _AgentDeps

    return _AgentDeps(
        llm=_make_llm(),
        tool_registry=_make_tool_registry(dummy_tool_a, dummy_tool_b),
        agent_name="executor_agent",
        middleware_executor=None,
        middleware_tools=middleware_tools or [],
        retrieve_tools=cast("StructuredTool | None", retrieve_tools),
        store_arg=None,
        retrieve_tools_function=None,
        retrieve_tools_coroutine=None,
        initial_tool_ids=["dummy_tool_a"],
        pre_model_hooks=None,
        end_graph_hooks=None,
        require_finish_to_end=False,
        turn_ending=None,
    )


def _limited(recursion_limit: int) -> RunnableConfig:
    return {"configurable": {}, "recursion_limit": recursion_limit}


class TestMaybeInjectWrapupDirect:
    def test_a_config_without_a_limit_runs_on_langgraph_s_default(self) -> None:
        """LangGraph strips a limit equal to its default from a node's config; reading it must not raise."""
        window = math.ceil(DEFAULT_RECURSION_LIMIT * RECURSION_WRAPUP_REMAINING_FRACTION)
        inside = _maybe_inject_wrapup(_make_state(remaining_steps=window), {"configurable": {}})
        outside = _make_state(remaining_steps=window + 1)

        assert "almost out of steps" in inside["messages"][-1].content
        assert _maybe_inject_wrapup(outside, {"configurable": {}}) is outside

    def test_low_budget_appends_the_notice_as_a_trailing_human_message(self) -> None:
        state = _make_state(messages=[HumanMessage("keep going")], remaining_steps=3)

        result = _maybe_inject_wrapup(state, _make_config())

        notice = result["messages"][-1]
        assert isinstance(notice, HumanMessage)
        assert "almost out of steps" in notice.content
        assert "3 left" in notice.content
        # Original messages are preserved, not replaced.
        assert result["messages"][:-1] == list(state["messages"])

    def test_the_window_is_a_fraction_of_a_capped_run_s_limit(self) -> None:
        window = math.ceil(AGENT_RECURSION_LIMIT * RECURSION_WRAPUP_REMAINING_FRACTION)
        assert window > RECURSION_WRAPUP_MIN_STEPS, "the floor, not the fraction, would decide"

        at_edge = _maybe_inject_wrapup(
            _make_state(remaining_steps=window), _limited(AGENT_RECURSION_LIMIT)
        )
        outside = _make_state(remaining_steps=window + 1)

        assert "almost out of steps" in at_edge["messages"][-1].content
        assert _maybe_inject_wrapup(outside, _limited(AGENT_RECURSION_LIMIT)) is outside

    def test_a_segmented_run_is_never_told_it_is_out_of_steps(self) -> None:
        state = _make_state(remaining_steps=1)
        config: RunnableConfig = {"configurable": {"segmented": True}, "recursion_limit": 30}

        assert _maybe_inject_wrapup(state, config) is state

    def test_a_short_run_keeps_the_floor(self) -> None:
        """A fraction of a short capped run is one model turn, too few to answer in."""
        at_floor = _maybe_inject_wrapup(
            _make_state(remaining_steps=RECURSION_WRAPUP_MIN_STEPS),
            _limited(WORKFLOW_SUBAGENT_RECURSION_LIMIT),
        )
        outside = _make_state(remaining_steps=RECURSION_WRAPUP_MIN_STEPS + 1)

        assert "almost out of steps" in at_floor["messages"][-1].content
        assert _maybe_inject_wrapup(outside, _limited(WORKFLOW_SUBAGENT_RECURSION_LIMIT)) is outside

    def test_the_notice_text_is_pinned_verbatim(self) -> None:
        state = _make_state(remaining_steps=2)

        result = _maybe_inject_wrapup(state, _make_config())

        notice = result["messages"][-1]
        assert notice.content == (
            "[System notice: you are almost out of steps for this run "
            "(~2 left). Stop calling tools and give your final answer now. "
            "Summarize what you did, what you found and what remains to be done.]"
        )

    def test_a_state_without_a_messages_channel_still_gets_the_notice(self) -> None:
        state = cast("State", {"remaining_steps": 1})

        result = _maybe_inject_wrapup(state, _make_config())

        (notice,) = result["messages"]
        assert isinstance(notice, HumanMessage)

    def test_budget_above_threshold_returns_state_untouched(self) -> None:
        state = _make_state()

        assert _maybe_inject_wrapup(state, _make_config()) is state

    def test_non_integer_budget_returns_state_untouched(self) -> None:
        state = cast("State", {**_make_state(), "remaining_steps": "many"})

        assert _maybe_inject_wrapup(state, _make_config()) is state


class TestToolsToBindOrdering:
    def test_retrieve_tools_leads_and_stale_selected_ids_are_skipped(self) -> None:
        deps = _make_deps(retrieve_tools=dummy_tool_b)
        state = _make_state(selected_tool_ids=["ghost_id", "dummy_tool_a"])

        bound = _tools_to_bind(deps, state)

        # retrieve_tools first, then the initial tool; the stale id is skipped
        # and the selected id dedupes against the initial binding.
        assert [t.name for t in bound] == ["dummy_tool_b", "dummy_tool_a"]
        assert bound[0] is dummy_tool_b


class TestLoadedToolPlacement:
    """A tool loaded mid-run is offered after the message that ended the thread when it was first offered."""

    THREAD: ClassVar[list[AnyMessage]] = [
        HumanMessage(content="go", id="ask"),
        AIMessage(content="on it", id="reply"),
        ToolMessage(content="loaded", tool_call_id="c1", id="result"),
    ]

    @staticmethod
    def _deps() -> _AgentDeps:
        return replace(
            _make_deps(retrieve_tools=dummy_tool_b),
            tool_registry=_make_tool_registry(dummy_tool_a, dummy_tool_b, late_tool, later_tool),
        )

    def _placed(
        self, selected: list[str], earlier: dict[str, str], thread: list[AnyMessage] | None = None
    ) -> dict[str, str]:
        state = _make_state(
            messages=self.THREAD if thread is None else thread, selected_tool_ids=selected
        )
        return _place_loaded_tools(self._deps(), {**state, "tool_placements": earlier})

    def test_a_tool_is_placed_at_the_end_of_the_thread_when_it_is_first_offered(self) -> None:
        assert self._placed(["late_tool"], {}) == {"late_tool": "result"}

    def test_a_placed_tool_stays_where_it_was_as_the_thread_grows(self) -> None:
        assert self._placed(["late_tool", "later_tool"], {"late_tool": "ask"}) == {
            "late_tool": "ask",
            "later_tool": "result",
        }

    def test_a_tool_whose_message_was_folded_away_is_placed_at_the_end_again(self) -> None:
        assert self._placed(["late_tool"], {"late_tool": "gone"}) == {"late_tool": "result"}

    def test_a_fixed_tool_or_a_stale_id_is_never_placed(self) -> None:
        assert self._placed(["dummy_tool_a", "dummy_tool_b", "ghost_id"], {}) == {}

    def test_a_message_without_an_id_is_never_a_place(self) -> None:
        notice = HumanMessage(content="wrap up")

        assert self._placed(["late_tool"], {}, [*self.THREAD, notice]) == {"late_tool": "result"}
        assert self._placed(["late_tool"], {}, [notice]) == {}

    def test_a_thread_checkpointed_before_placements_existed_places_its_tools(self) -> None:
        state = _make_state(messages=self.THREAD, selected_tool_ids=["late_tool"])

        assert _place_loaded_tools(self._deps(), state) == {"late_tool": "result"}


def _loading_step() -> list[AnyMessage]:
    """Return a thread whose second step loaded late_tool, as the checkpoint holds it."""
    call = AIMessage(
        content="",
        id="call",
        tool_calls=[{"name": "retrieve_tools", "args": {}, "id": "c1"}],
    )
    return [
        SystemMessage(content="static rules", id="static"),
        HumanMessage(content="go", id="ask"),
        call,
        ToolMessage(content="Bound late_tool", tool_call_id="c1", id="result"),
    ]


def _offered(body: Mapping[str, Any]) -> tuple[list[str], list[tuple[int, list[str]]]]:
    """Return the tools a request opens with, and those it offers mid-thread with their place in the input."""
    placed = [
        (place, [tool["name"] for tool in item["tools"]])
        for place, item in enumerate(body["input"])
        if item.get("type") == "additional_tools"
    ]
    return [tool["name"] for tool in body["tools"]], placed


class TestALoadedToolIsSentWhereItWasLoaded:
    """The request the model node really sends, through the direct OpenAI client."""

    REGISTRY: ClassVar[dict[str, BaseTool]] = _make_tool_registry(
        dummy_tool_a, late_tool, later_tool
    )

    def _node(self, api: RecordedResponsesApi) -> _ModelNode:
        return _agent_runnable(
            create_agent(
                api.model(),
                self.REGISTRY,
                tools_config=_BINDS_TOOL_A,
            )
        )

    async def test_the_opening_tools_never_change_and_the_place_is_checkpointed(self) -> None:
        api = RecordedResponsesApi(["Done."])
        state = _make_state(messages=_loading_step(), selected_tool_ids=["late_tool"])
        node = self._node(api)

        update = await node.afunc(state, _make_config(), store=InMemoryStore())

        assert _offered(api.bodies[0]) == (["dummy_tool_a"], [(3, ["late_tool"])])
        assert update["tool_placements"] == {"late_tool": "result"}

    def test_step0_prebound_tools_still_pin_opening_app_tools_before_app_guide(self) -> None:
        """Even when Step-0 prebound tools exist before APP_GUIDE arrives, Step 1 pins opening tools before APP_GUIDE."""
        from app.agents.context.slots import APP_GUIDE_MARKER
        from app.constants.llm import OPENING_STEP_METADATA_KEY

        messages = [
            SystemMessage(content="static", id="s0"),
            SystemMessage(
                content="# App guide: todos",
                id="g1",
                additional_kwargs={APP_GUIDE_MARKER: "todos"},
            ),
            HumanMessage(content="add a todo", id="h1"),
            AIMessage(
                content="",
                id="a0",
                tool_calls=[
                    {
                        "name": "activate_integration",
                        "args": {"integration_id": "todos"},
                        "id": "c0",
                    }
                ],
                response_metadata={OPENING_STEP_METADATA_KEY: True},
            ),
            ToolMessage(content="active", tool_call_id="c0", id="t0"),
        ]
        state = cast(
            State,
            {
                **_make_state(messages=messages, selected_tool_ids=["later_tool", "late_tool"]),
                "tool_placements": {"later_tool": "h1"},
            },
        )
        placements = _place_loaded_tools(
            replace(
                _make_deps(retrieve_tools=dummy_tool_b),
                tool_registry=_make_tool_registry(
                    dummy_tool_a, dummy_tool_b, late_tool, later_tool
                ),
            ),
            state,
        )
        assert placements["late_tool"] == "g1"

    def test_the_sync_node_places_and_checkpoints_a_loaded_tool_alike(self) -> None:
        api = RecordedResponsesApi(["Done."])
        state = _make_state(messages=_loading_step(), selected_tool_ids=["late_tool"])

        with patch.object(
            create_agent_module, "invoke_llm", return_value=AIMessage(content="ok")
        ) as called:
            update = self._node(api).func(state, _make_config(), store=InMemoryStore())
        asyncio.run(called.call_args.args[0].ainvoke(state["messages"]))

        assert _offered(api.bodies[0]) == (["dummy_tool_a"], [(3, ["late_tool"])])
        assert update["tool_placements"] == {"late_tool": "result"}

    @pytest.mark.parametrize("entry", ["sync", "async"])
    async def test_a_fallback_onto_openai_is_told_the_same_places(self, entry: str) -> None:
        """The primary cannot take a placed tool; the lane it falls back to can."""
        api = RecordedResponsesApi(["Done."])
        state = _make_state(messages=_loading_step(), selected_tool_ids=["late_tool"])
        node, store = self._node(api), InMemoryStore()
        config = _make_config(**{LANE_FIELD_ID: _openrouter_lane().to_configurable()})
        reply = AIMessage(content="ok")
        with (
            patch.object(
                lane_module,
                "chat_route",
                lambda _current: (LLMProviderName.OPENAI, OPENAI_AGENT_MODEL_NAME),
            ),
            patch.object(create_agent_module, "invoke_llm", return_value=reply) as called,
            patch.object(
                create_agent_module, "ainvoke_llm", AsyncMock(return_value=reply)
            ) as acalled,
        ):
            if entry == "sync":
                node.func(state, config, store=store)
            else:
                await node.afunc(state, config, store=store)

        call = called.call_args if entry == "sync" else acalled.await_args
        assert call is not None
        await call.kwargs["fallback"]().ainvoke(state["messages"])
        assert _offered(api.bodies[0]) == (["dummy_tool_a"], [(3, ["late_tool"])])


class TestLogMessagePreviewDirect:
    @patch(f"{_CREATE_AGENT_MODULE}.log")
    def test_entries_carry_the_role_and_length_and_never_the_words(
        self, mock_log: MagicMock
    ) -> None:
        _log_message_preview(_make_state(messages=[HumanMessage("my divorce papers")]))

        (msg,), kwargs = mock_log.info.call_args
        assert msg == "acall_model message preview"
        assert kwargs["preview"] == [
            {"role": "HumanMessage", "content_length": len("my divorce papers")}
        ]

    @patch(f"{_CREATE_AGENT_MODULE}.log")
    def test_a_failing_message_is_swallowed_into_debug(self, mock_log: MagicMock) -> None:
        exploding = MagicMock(spec=AIMessage)
        type(exploding).content = PropertyMock(side_effect=RuntimeError("unreadable"))

        _log_message_preview(_make_state(messages=[exploding]))

        mock_log.info.assert_not_called()
        mock_log.debug.assert_called_once_with(
            "Failed to log message preview", error_type="RuntimeError", error="unreadable"
        )

    @patch(f"{_CREATE_AGENT_MODULE}.log")
    def test_only_the_last_six_messages_are_previewed(self, mock_log: MagicMock) -> None:
        messages = [HumanMessage("m" * i) for i in range(7)]

        _log_message_preview(_make_state(messages=messages))

        preview = mock_log.info.call_args.kwargs["preview"]
        assert [entry["content_length"] for entry in preview] == [1, 2, 3, 4, 5, 6]

    @patch(f"{_CREATE_AGENT_MODULE}.log")
    def test_a_state_without_messages_previews_an_empty_list(self, mock_log: MagicMock) -> None:
        _log_message_preview(cast("State", {}))

        mock_log.info.assert_called_once_with("acall_model message preview", preview=[])


class TestRetrievalCallKwargsDirect:
    def test_store_and_configured_user_id_are_injected_into_the_call(self) -> None:
        store = MagicMock()

        kwargs = _retrieval_call_kwargs(
            {"args": {"query": "calendar tools"}, "id": "c1"},
            "store_key",
            store,
            {"configurable": {"user_id": "user-123"}},
        )

        assert kwargs == {
            "query": "calendar tools",
            "store_key": store,
            "user_id": "user-123",
        }


class TestResolveRetrievalResultResponseText:
    def test_rendered_text_is_recorded_and_subagent_tools_are_filtered(self) -> None:
        response_texts: dict[str, str] = {}

        bind, response = _resolve_retrieval_result(
            {
                "tools_to_bind": ["cal", "subagent:research"],
                "response": ["cal"],
                "response_text": "Found your calendar tools.",
            },
            "call-1",
            response_texts,
        )

        assert bind == ["cal"]
        assert response == ["cal"]
        assert response_texts == {"call-1": "Found your calendar tools."}


class TestSelectToolsNodeGuard:
    def test_no_retrieval_source_configured_raises_at_node_construction(self) -> None:
        # The full sentence, anchored: this is the error the model reads when
        # retrieval is misconfigured, so any rewording is a contract change.
        with pytest.raises(
            ValueError,
            match=r"^One of retrieve_tools_function or retrieve_tools_coroutine must be provided\.$",
        ):
            _select_tools_node(_make_deps())


class TestFinishTaskNodeDirect:
    def test_result_value_becomes_the_tool_message_content(self) -> None:
        result = finish_task_node(
            FinishTaskInput(
                calls=[ToolCall(name=FINISH_TASK_NAME, args={"result": "done"}, id="call-1")],
                refusal=None,
            ),
        )

        (msg,) = result["messages"]
        assert isinstance(msg, ToolMessage)
        assert msg.content == "done"
        assert msg.tool_call_id == "call-1"
        assert msg.name == FINISH_TASK_NAME
        assert msg.status == "success"

    def test_a_refused_finish_answers_with_the_gates_reason_as_an_error(self) -> None:
        result = finish_task_node(
            FinishTaskInput(
                calls=[ToolCall(name=FINISH_TASK_NAME, args={"result": "done"}, id="call-1")],
                refusal="no work call succeeded",
            ),
        )

        (msg,) = result["messages"]
        assert msg.status == "error"
        assert msg.content == FINISH_GATE_REFUSAL.format(problem="no work call succeeded")

    def test_missing_result_is_no_answer_never_task_completed(self) -> None:
        result = finish_task_node(
            FinishTaskInput(
                calls=[ToolCall(name=FINISH_TASK_NAME, args={}, id="call-2")], refusal=None
            ),
        )

        assert result["messages"][0].content == ""

    async def test_async_twin_delegates_to_the_sync_impl(self) -> None:
        result = await afinish_task_node(
            FinishTaskInput(
                calls=[ToolCall(name=FINISH_TASK_NAME, args={"result": 7}, id="call-3")],
                refusal=None,
            ),
        )

        assert result["messages"][0].content == "7"


class TestNudgeContinueNode:
    def test_a_plain_stop_is_sent_back_with_the_gates_reason(self) -> None:
        result = nudge_continue_node(_make_state())

        (msg,) = result["messages"]
        assert isinstance(msg, HumanMessage)
        assert msg.content == wrap_agent_payload(
            AgentTag.FINISH_GATE, FINISH_GATE_REFUSAL.format(problem="no work call succeeded")
        )


class TestLastToolCallingMessageEdge:
    def test_no_ai_tool_call_in_history_returns_none(self) -> None:
        state = _make_state(messages=[HumanMessage("hi"), AIMessage(content="hello")])

        assert _last_tool_calling_message(state) is None


class TestGetBoundToolNamesSources:
    def test_collects_retrieval_selected_initial_and_middleware_tools(self) -> None:
        middleware_tool = MagicMock()
        middleware_tool.name = "spawn_subagent"
        deps = _make_deps(retrieve_tools=dummy_tool_b, middleware_tools=[middleware_tool])
        state = _make_state(selected_tool_ids=["dummy_tool_a", "ghost_id"])

        bound = _get_bound_tool_names(deps, state)

        assert bound == {"dummy_tool_b", "dummy_tool_a", "spawn_subagent"}


class TestExecutableCallsRouting:
    def test_no_tool_calling_message_dispatches_nothing(self) -> None:
        assert _executable_calls(_make_deps(), _make_state()) == []

    def test_retrieve_tools_calls_are_never_dispatched_to_the_tools_node(self) -> None:
        deps = _make_deps(retrieve_tools=dummy_tool_b)
        ai_msg = AIMessage(
            content="",
            tool_calls=[{"name": "dummy_tool_b", "args": {}, "id": "c1"}],
        )

        assert _executable_calls(deps, _make_state(messages=[ai_msg])) == []

    def test_hyphenated_bound_name_is_canonicalized_in_place(self) -> None:
        hyphen_tool = _hyphenated_tool()
        from app.override.langgraph_bigtool.create_agent import _AgentDeps

        deps = _AgentDeps(
            llm=_make_llm(),
            tool_registry={"web-search": hyphen_tool},
            agent_name="executor_agent",
            middleware_executor=None,
            middleware_tools=[],
            retrieve_tools=None,
            store_arg=None,
            retrieve_tools_function=None,
            retrieve_tools_coroutine=None,
            initial_tool_ids=["web-search"],
            pre_model_hooks=None,
            end_graph_hooks=None,
            require_finish_to_end=False,
            turn_ending=None,
        )
        ai_msg = AIMessage(
            content="",
            tool_calls=[
                {"name": "web_search", "args": {"query": "x"}, "id": "c1"},
                {"name": "unknown_tool", "args": {}, "id": "c2"},
            ],
        )

        runnable = _executable_calls(deps, _make_state(messages=[ai_msg]))

        assert [c["id"] for c in runnable] == ["c1"]
        assert runnable[0]["name"] == "web-search"

    def test_skipping_the_retrieve_call_does_not_stop_later_calls(self) -> None:
        """The retrieve_tools call is skipped, not terminal: calls after it in the same message must still reach the tools node."""
        deps = _make_deps(retrieve_tools=dummy_tool_b)
        ai_msg = AIMessage(
            content="",
            tool_calls=[
                {"name": "dummy_tool_b", "args": {}, "id": "c1"},
                {"name": "dummy_tool_a", "args": {}, "id": "c2"},
            ],
        )

        runnable = _executable_calls(deps, _make_state(messages=[ai_msg]))

        assert [c["id"] for c in runnable] == ["c2"]

    def test_a_hyphenated_call_name_matches_an_underscore_bound_tool(self) -> None:
        """LLMs echo MCP hyphenated names with underscores; the canonical map recovers them only when the call's OWN hyphens are replaced."""
        underscore_tool = _underscore_tool()
        deps = _AgentDeps(
            llm=_make_llm(),
            tool_registry={"web_search": underscore_tool},
            agent_name="executor_agent",
            middleware_executor=None,
            middleware_tools=[],
            retrieve_tools=None,
            store_arg=None,
            retrieve_tools_function=None,
            retrieve_tools_coroutine=None,
            initial_tool_ids=["web_search"],
            pre_model_hooks=None,
            end_graph_hooks=None,
            require_finish_to_end=False,
            turn_ending=None,
        )
        ai_msg = AIMessage(
            content="",
            tool_calls=[{"name": "web-search", "args": {"query": "x"}, "id": "c1"}],
        )

        runnable = _executable_calls(deps, _make_state(messages=[ai_msg]))

        assert len(runnable) == 1
        assert runnable[0]["name"] == "web_search"
        assert runnable[0]["id"] == "c1"


def _underscore_tool() -> BaseTool:
    def fn(query: str) -> str:
        """Return a tool whose registered name uses the canonical underscore form."""
        return "ok"

    return StructuredTool.from_function(fn, name="web_search")


class TestGetBoundToolNamesChannels:
    def test_selected_ids_are_read_from_their_own_channel(self) -> None:
        """Selections bind on top of the initial set; reading the wrong state key (or none) drops every retrieved tool from the bound set."""
        deps = _make_deps()
        state = _make_state(selected_tool_ids=["dummy_tool_b"])

        bound = _get_bound_tool_names(deps, state)

        assert bound == {"dummy_tool_a", "dummy_tool_b"}

    def test_a_missing_selected_channel_defaults_to_no_selections(self) -> None:
        deps = _make_deps()

        bound = _get_bound_tool_names(deps, cast("State", {}))

        assert bound == {"dummy_tool_a"}

    def test_middleware_tools_are_bound_by_their_names(self) -> None:
        deps = _AgentDeps(
            llm=_make_llm(),
            tool_registry={},
            agent_name="executor_agent",
            middleware_executor=None,
            middleware_tools=[_underscore_tool()],
            retrieve_tools=None,
            store_arg=None,
            retrieve_tools_function=None,
            retrieve_tools_coroutine=None,
            initial_tool_ids=[],
            pre_model_hooks=None,
            end_graph_hooks=None,
            require_finish_to_end=False,
            turn_ending=None,
        )

        bound = _get_bound_tool_names(deps, cast("State", {}))

        assert bound == {"web_search"}


class TestAfterModelResultMerge:
    def test_base_channels_are_excluded_and_hook_keys_are_merged(self) -> None:
        tombstone = HumanMessage("tombstone")
        response = AIMessage("reply")
        updated_state = cast(
            "State",
            {
                "messages": [HumanMessage("old")],
                "selected_tool_ids": ["a"],
                "todos": [{"id": "t1"}],
                "intent": "greet",
            },
        )

        result = _after_model_result([tombstone], [], response, updated_state)

        # Messages carry ONLY the tombstones + response (append reducer), and
        # selected_tool_ids is base state — everything else the hooks added
        # rides through.
        assert result == {
            "messages": [tombstone, response],
            "todos": [{"id": "t1"}],
            "intent": "greet",
        }

    def test_injected_messages_are_committed_ahead_of_the_response(self) -> None:
        """A pre-model hook cannot commit; it stages, and this node commits."""
        interjection = HumanMessage("also check spam")
        response = AIMessage("on it")

        result = _after_model_result([], [interjection], response, _make_state())

        assert result["messages"] == [interjection, response]

    def test_middleware_writes_are_committed_ahead_of_the_response(self) -> None:
        """A before_model hook's write (a summary) is not a graph node write; this node commits it."""
        summary = HumanMessage("condensed history")
        response = AIMessage("on it")

        result = _after_model_result([], [], response, _make_state(), middleware_writes=[summary])

        assert result["messages"] == [summary, response]

    def test_write_ordering_is_tombstones_then_injected_then_hooks_then_response(self) -> None:
        tombstone = HumanMessage("tombstone")
        interjection = HumanMessage("also check spam")
        summary = HumanMessage("condensed history")
        response = AIMessage("on it")

        result = _after_model_result(
            [tombstone], [interjection], response, _make_state(), middleware_writes=[summary]
        )

        assert result["messages"] == [tombstone, interjection, summary, response]


class TestModelNodeWiring:
    async def test_pre_model_hooks_reach_execute_hooks(self) -> None:
        hook = MagicMock(name="pre_model_hook")
        builder = create_agent(
            _make_llm(),
            _make_tool_registry(dummy_tool_a),
            tools_config=_BINDS_TOOL_A,
            hooks_config=HookConfig(pre_model_hooks=[hook]),
        )
        state = _make_state(messages=[HumanMessage("hi")])

        with patch(
            f"{_CREATE_AGENT_MODULE}.execute_hooks",
            new=AsyncMock(return_value=state),
        ) as execute:
            await _agent_runnable(builder).afunc(state, _make_config(), store=MagicMock())

        assert last_await(execute).args[0] == [hook]

    async def test_bind_tools_receives_the_initial_tool_list(self) -> None:
        """A None'd tool list binds nothing, so every call fails with unknown-tool errors downstream."""
        llm = _make_llm()
        builder = create_agent(
            llm,
            _make_tool_registry(dummy_tool_a),
            tools_config=ToolRetrievalConfig(
                disable_retrieve_tools=True,
                initial_tool_ids=["dummy_tool_a"],
            ),
        )

        await _agent_runnable(builder).afunc(
            _make_state(messages=[HumanMessage("hi")]), _make_config(), store=MagicMock()
        )

        bound = llm.with_config.return_value.bind_tools
        bound.assert_called_once_with([dummy_tool_a])

    async def test_the_post_wrapup_state_reaches_the_message_preview(self) -> None:
        builder = create_agent(
            _make_llm(),
            _make_tool_registry(dummy_tool_a),
            tools_config=_BINDS_TOOL_A,
        )
        state = _make_state(messages=[HumanMessage("hi")])

        with patch(f"{_CREATE_AGENT_MODULE}._log_message_preview") as preview:
            await _agent_runnable(builder).afunc(state, _make_config(), store=MagicMock())

        preview.assert_called_once_with(state)


class TestResolveRetrievalResultValidation:
    def test_an_output_missing_a_channel_is_rejected(self) -> None:
        """A retrieve_tools output missing a channel fails loud instead of silently binding nothing."""
        with pytest.raises(ValidationError, match="tools_to_bind"):
            _resolve_retrieval_result({"response": ["cal"]}, "call-1", {})

    def test_a_non_string_tool_id_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            _resolve_retrieval_result(
                {"tools_to_bind": ["cal", 42], "response": ["cal"]}, "call-1", {}
            )

    def test_an_output_that_is_neither_shape_is_rejected(self) -> None:
        with pytest.raises(ValidationError):
            _resolve_retrieval_result("cal", "call-1", {})


def _make_branch_deps(
    *,
    fn: Any = None,
    coro: Any = None,
    retrieve_tools: BaseTool | None = None,
    store_arg: str | None = None,
) -> Any:
    return _AgentDeps(
        llm=_make_llm(),
        tool_registry=_make_tool_registry(dummy_tool_a),
        agent_name="executor_agent",
        middleware_executor=None,
        middleware_tools=[],
        retrieve_tools=cast("StructuredTool | None", retrieve_tools),
        store_arg=store_arg,
        retrieve_tools_function=fn,
        retrieve_tools_coroutine=coro,
        initial_tool_ids=[],
        pre_model_hooks=None,
        end_graph_hooks=None,
        require_finish_to_end=False,
        turn_ending=None,
    )


class TestSelectToolsTwinWiring:
    """Which sync/async pair the node exposes, and what each half passes down."""

    @patch(f"{_CREATE_AGENT_MODULE}._retrieval_call_kwargs")
    def test_sync_twin_passes_call_store_arg_store_and_config(
        self, mock_call_kwargs: MagicMock
    ) -> None:
        retrieve_tools = MagicMock(name="retrieve_tools")
        retrieve_tools.invoke.return_value = ["dummy_tool_a"]
        deps = _make_branch_deps(retrieve_tools=retrieve_tools, store_arg="store")
        node = _select_tools_node(deps)
        tool_call = {"id": "c1", "args": {"query": "calendar"}}
        config = _make_config()
        store = MagicMock()
        mock_call_kwargs.return_value = {"query": "calendar", "store": store}

        assert isinstance(node, _SyncToolCallsNode)
        node.func([tool_call], config, store=store)

        mock_call_kwargs.assert_called_once_with(tool_call, "store", store, config)
        retrieve_tools.invoke.assert_called_once_with(
            {"query": "calendar", "store": store}, config=config
        )

    @patch(f"{_CREATE_AGENT_MODULE}._retrieval_call_kwargs")
    async def test_async_twin_passes_call_store_arg_store_and_config(
        self, mock_call_kwargs: MagicMock
    ) -> None:
        retrieve_tools = MagicMock(name="retrieve_tools")
        retrieve_tools.ainvoke = AsyncMock(return_value=["dummy_tool_a"])
        deps = _make_branch_deps(retrieve_tools=retrieve_tools, store_arg="store")
        node = _select_tools_node(deps)
        tool_call = {"id": "c1", "args": {"query": "calendar"}}
        config = _make_config()
        store = MagicMock()
        mock_call_kwargs.return_value = {"query": "calendar", "store": store}

        assert isinstance(node, _AsyncToolCallsNode)
        await node.afunc([tool_call], config, store=store)

        mock_call_kwargs.assert_called_once_with(
            {"name": retrieve_tools.name, "id": "c1", "args": {"query": "calendar"}},
            "store",
            store,
            config,
        )
        retrieve_tools.ainvoke.assert_awaited_once_with(
            {"query": "calendar", "store": store}, config=config
        )


class TestSelectToolsBranchSelection:
    def test_both_custom_twins_produce_a_runnablecallable_pair(self) -> None:
        def fn(**kwargs: Any) -> list[str]:
            """Retrieve tools."""
            return []

        async def coro(**kwargs: Any) -> list[str]:
            """Retrieve tools."""
            return []

        node = _select_tools_node(_make_branch_deps(fn=fn, coro=coro))

        assert isinstance(node, RunnableCallable)
        assert not iscoroutinefunction(node.func)
        assert iscoroutinefunction(node.afunc)
        # The sync twin really is the sync closure: it guards on retrieve_tools.
        with pytest.raises(RuntimeError, match="retrieve_tools is disabled"):
            present(node.func)([], _make_config(), store=MagicMock())

    def test_function_only_yields_the_plain_sync_closure(self) -> None:
        def fn(**kwargs: Any) -> list[str]:
            """Retrieve tools."""
            return []

        node = _select_tools_node(_make_branch_deps(fn=fn, retrieve_tools=dummy_tool_b))

        assert not isinstance(node, RunnableCallable)
        assert callable(node)
        assert not iscoroutinefunction(node)

    def test_coroutine_only_yields_the_plain_async_closure(self) -> None:
        async def coro(**kwargs: Any) -> list[str]:
            """Retrieve tools."""
            return []

        node = _select_tools_node(_make_branch_deps(coro=coro))

        assert not isinstance(node, RunnableCallable)
        assert iscoroutinefunction(node)


class TestEndGraphHooksNodeDirect:
    def test_sync_twin_runs_the_hooks_and_persists_only_changes(self) -> None:
        hook = MagicMock(side_effect=lambda state, config, store: state)
        node = _end_graph_hooks_node([hook])
        state = _make_state()

        result = present(node.func)(state, _make_config(), store=MagicMock())

        hook.assert_called_once()
        assert result == {}

    async def test_async_twin_runs_the_same_hooks(self) -> None:
        hook = MagicMock(side_effect=lambda state, config, store: state)
        node = _end_graph_hooks_node([hook])
        state = _make_state()

        result = await present(node.afunc)(state, _make_config(), store=MagicMock())

        assert iscoroutinefunction(node.afunc)
        assert result == {}


class TestFinishTaskNodeMissingId:
    def test_a_call_without_an_id_gets_an_empty_tool_call_id(self) -> None:
        result = finish_task_node(
            FinishTaskInput(
                calls=[ToolCall(name=FINISH_TASK_NAME, args={"result": "done"}, id=None)],
                refusal=None,
            ),
        )

        (msg,) = result["messages"]
        assert msg.tool_call_id == ""
        assert msg.content == "done"


class TestExtractMiddlewareDirect:
    def test_the_executor_is_built_from_this_middleware_list(self) -> None:
        mw = MagicMock(name="middleware")

        with patch(f"{_CREATE_AGENT_MODULE}.MiddlewareExecutor") as executor_cls:
            executor, tools = _extract_middleware([mw])

        executor_cls.assert_called_once_with([mw])
        assert executor is executor_cls.return_value
        assert tools == []

    def test_no_middleware_yields_no_executor_and_no_tools(self) -> None:
        executor, tools = _extract_middleware(None)

        assert executor is None
        assert tools == []


class TestToolNodeWiring:
    def test_the_dynamic_node_is_constructed_from_this_deps(self) -> None:
        executor = MagicMock(name="middleware_executor")
        deps = replace(_make_deps(middleware_tools=[dummy_tool_b]), middleware_executor=executor)

        with patch(f"{_CREATE_AGENT_MODULE}.DynamicToolNode") as dynamic_node:
            node = _tool_node(deps)

        dynamic_node.assert_called_once()
        args, kwargs = dynamic_node.call_args
        assert args == (deps.tool_registry,)
        assert kwargs == {"middleware_executor": executor, "middleware_tools": [dummy_tool_b]}
        assert node is dynamic_node.return_value


def _finish_path_map(builder: MagicMock) -> list[str]:
    """Return where the one branch out of the finish node may go."""
    (branch,) = [
        call
        for call in builder.add_conditional_edges.call_args_list
        if call.args[0] == FINISH_TASK_NAME
    ]
    return branch.kwargs["path_map"]


class TestWireEdgesPinning:
    def test_end_graph_hooks_node_is_registered_under_its_name_and_edge_label(self) -> None:
        hook = MagicMock(name="end_hook")
        deps = replace(_make_deps(), end_graph_hooks=[hook])
        sentinel_node = MagicMock(name="hooks_runnable")
        builder = MagicMock()

        with patch(
            f"{_CREATE_AGENT_MODULE}._end_graph_hooks_node", return_value=sentinel_node
        ) as factory:
            _wire_edges(builder, deps)

        factory.assert_called_once_with([hook])
        registered = [c.args for c in builder.add_node.call_args_list]
        assert ("end_graph_hooks", sentinel_node) in registered
        edges = [c.args for c in builder.add_edge.call_args_list]
        assert ("end_graph_hooks", END) in edges
        # The finish task routes THROUGH the hooks node before ending.
        assert _finish_path_map(builder) == ["agent", "end_graph_hooks"]
        path_map = builder.add_conditional_edges.call_args.kwargs["path_map"]
        assert "end_graph_hooks" in path_map

    def test_the_finish_branch_declares_both_destinations_it_can_return(self) -> None:
        """Blanked or dropped, LangGraph falls back to "any node in the graph", so the gate loop this branch guards is no longer pinned."""
        deps = replace(_make_deps(), require_finish_to_end=True)
        builder = MagicMock()

        _wire_edges(builder, deps)

        assert _finish_path_map(builder) == ["agent", "nudge_continue", END]

    def test_the_finish_branch_exits_through_the_hooks_node_when_there_is_one(self) -> None:
        """The exit half of that path_map is the hooks node, not END, when end-graph hooks are configured — the run's last writes happen there."""
        deps = replace(
            _make_deps(), require_finish_to_end=True, end_graph_hooks=[MagicMock(name="end_hook")]
        )
        builder = MagicMock()

        _wire_edges(builder, deps)

        assert _finish_path_map(builder) == ["agent", "nudge_continue", "end_graph_hooks"]

    def test_without_hooks_an_accepted_finish_goes_straight_to_end(self) -> None:
        builder = MagicMock()

        _wire_edges(builder, _make_deps())

        registered = [c.args for c in builder.add_node.call_args_list]
        assert all(name != "end_graph_hooks" for name, *_r in registered)
        assert _finish_path_map(builder) == ["agent", END]


def _ends_on_react(message: AIMessage, _config: RunnableConfig) -> str | None:
    return "ended" if any(call["name"] == "react" for call in message.tool_calls) else None


def _after_calls(*names: str) -> State:
    calls: list[ToolCall] = [
        {"name": name, "args": {}, "id": f"c{n}", "type": "tool_call"}
        for n, name in enumerate(names)
    ]
    return _make_state(
        messages=[
            AIMessage(content="", tool_calls=calls),
            *(ToolMessage(content="ok", tool_call_id=call["id"]) for call in calls),
        ]
    )


def _finish_refused_beside(name: str) -> State:
    [step, ran, _finished] = _after_calls(name, "finish_task")["messages"]
    refused = ToolMessage(content="no", tool_call_id="c1", name="finish_task", status="error")
    return _make_state(messages=[step, ran, refused])


class TestTheToolsNodeEndsATurnOnlyAfterACallThatEndsIt:
    def _branch(self, deps: _AgentDeps, after: str) -> tuple[Any, list[str]]:
        builder = MagicMock()
        _wire_edges(builder, deps)
        (branch,) = [
            call for call in builder.add_conditional_edges.call_args_list if call.args[0] == after
        ]
        return branch.args[1], branch.kwargs["path_map"]

    @pytest.mark.parametrize(
        ("hooks", "exit_node"), [(None, END), ([MagicMock(name="end_hook")], "end_graph_hooks")]
    )
    def test_a_turn_ending_call_exits_and_any_other_goes_back_to_the_model(
        self, hooks: list[Any] | None, exit_node: str
    ) -> None:
        deps = replace(_make_deps(), turn_ending=_ends_on_react, end_graph_hooks=hooks)

        route, path_map = self._branch(deps, "tools")

        assert path_map == ["agent", FINISH_AFTER_ACTIONS_NODE, exit_node]
        assert route(_after_calls("react"), {}) == exit_node
        assert route(_after_calls("web_search"), {}) == "agent"
        assert route(_make_state(messages=[HumanMessage(content="hi")]), {}) == "agent"

    @pytest.mark.parametrize(
        ("beside", "goes_to"), [("react", "end_turn"), ("web_search", "agent")]
    )
    def test_a_finish_refused_beside_a_question_leaves_the_ending_to_the_question(
        self, beside: str, goes_to: str
    ) -> None:
        """Regression: the run went back to work over its own question, then reported done."""
        config: RunnableConfig = {"configurable": {"thread_id": "t1"}}
        read_with: list[RunnableConfig] = []

        def ends(message: AIMessage, config: RunnableConfig) -> str | None:
            read_with.append(config)
            return _ends_on_react(message, config)

        state = _finish_refused_beside(beside)

        assert _after_finish_task("end_turn", nudges=False, turn_ending=ends)(state, config) == (
            goes_to
        )
        assert read_with == [config]

    def test_the_graphs_finish_node_ends_on_the_question_beside_it(self) -> None:
        route, path_map = self._branch(
            replace(_make_deps(), turn_ending=_ends_on_react), "finish_task"
        )

        assert path_map == ["agent", END]
        assert route(_finish_refused_beside("react"), {}) == END

    def test_a_refused_finish_goes_back_to_work_where_nothing_ends_a_turn(self) -> None:
        state = _finish_refused_beside("react")
        alone = _make_state(messages=state["messages"][-1:])

        assert _after_finish_task("end_turn", nudges=False, turn_ending=None)(state, {}) == "agent"
        assert (
            _after_finish_task("end_turn", nudges=False, turn_ending=_ends_on_react)(alone, {})
            == "agent"
        )

    def test_without_turn_endings_the_tools_node_returns_to_the_model_or_a_finish_beside_it(
        self,
    ) -> None:
        route, _path_map = self._branch(_make_deps(), "tools")

        assert route(_after_calls("web_search"), {}) == "agent"

    @pytest.mark.parametrize(
        ("called", "goes_to"),
        [
            (["dummy_tool_a", "finish_task"], FINISH_AFTER_ACTIONS_NODE),
            (["dummy_tool_a", "dummy_tool_b"], "agent"),
            (["dummy_tool_a"], "agent"),
            (["finish_task"], "agent"),
            (["dummy_tool_a", "ghost_tool", "finish_task"], "agent"),
        ],
        ids=["beside-an-action", "actions-only", "one-action", "alone", "beside-an-unknown-tool"],
    )
    def test_only_a_finish_beside_actions_that_all_run_is_settled_after_them(
        self, called: list[str], goes_to: str
    ) -> None:
        asked: list[tuple[AIMessage, RunnableConfig]] = []

        def ends(message: AIMessage, config: RunnableConfig) -> None:
            asked.append((message, config))

        config: RunnableConfig = {"configurable": {"thread_id": "t1"}}
        state = _after_calls(*called)
        route, _path_map = self._branch(replace(_make_deps(), turn_ending=ends), "tools")

        assert route(state, config) == goes_to
        assert asked == [(state["messages"][0], config)]

    def test_a_question_beside_a_finish_ends_the_turn_itself(self) -> None:
        def ends(_message: AIMessage, _config: RunnableConfig) -> str:
            return "asked"

        route, _path_map = self._branch(replace(_make_deps(), turn_ending=ends), "tools")
        assert route(_after_calls("dummy_tool_a", "finish_task"), {}) == END


class TestCreateAgentWiring:
    """Pin that every resolved value lands in deps and every factory-built node lands under its graph name."""

    def test_every_resolved_dependency_reaches_deps_and_every_node_its_name(self) -> None:
        def my_func(**kwargs: Any) -> list[str]:
            """Retrieve tools."""
            return []

        async def my_coro(**kwargs: Any) -> list[str]:
            """Retrieve tools."""
            return []

        pre_hook = MagicMock(name="pre_model_hook")
        end_hook = MagicMock(name="end_graph_hook")
        retry_sentinel = MagicMock(name="retry_policy")
        agent_runnable = MagicMock(name="agent_runnable")
        select_runnable = MagicMock(name="select_runnable")
        tools_runnable = MagicMock(name="tools_runnable")
        llm = _make_llm()
        registry = _make_tool_registry(dummy_tool_a)

        with (
            patch(
                f"{_CREATE_AGENT_MODULE}._AgentDeps",
                side_effect=lambda **kw: SimpleNamespace(**kw),
            ) as deps_cls,
            patch(f"{_CREATE_AGENT_MODULE}._model_node", return_value=agent_runnable),
            patch(f"{_CREATE_AGENT_MODULE}._select_tools_node", return_value=select_runnable),
            patch(f"{_CREATE_AGENT_MODULE}._tool_node", return_value=tools_runnable),
            patch(f"{_CREATE_AGENT_MODULE}._wire_edges"),
            patch(f"{_CREATE_AGENT_MODULE}.get_store_arg", return_value="store"),
            patch(f"{_CREATE_AGENT_MODULE}.RetryPolicy", return_value=retry_sentinel),
        ):
            builder = create_agent(
                llm,
                registry,
                tools_config=ToolRetrievalConfig(
                    retrieve_tools_function=my_func,
                    retrieve_tools_coroutine=my_coro,
                    initial_tool_ids=["dummy_tool_a"],
                ),
                hooks_config=HookConfig(
                    pre_model_hooks=[pre_hook],
                    end_graph_hooks=[end_hook],
                    require_finish_to_end=True,
                ),
                agent_config=AgentConfig(agent_name="executor_agent"),
            )
            deps = deps_cls.call_args.kwargs

        assert deps["llm"] is llm
        assert deps["tool_registry"] is registry
        assert deps["agent_name"] == "executor_agent"
        assert deps["middleware_executor"] is None
        assert deps["middleware_tools"] == []
        assert deps["store_arg"] == "store"
        assert deps["retrieve_tools_function"] is my_func
        assert deps["retrieve_tools_coroutine"] is my_coro
        assert deps["initial_tool_ids"] == ["dummy_tool_a"]
        assert deps["pre_model_hooks"] == [pre_hook]
        assert deps["end_graph_hooks"] == [end_hook]
        assert deps["require_finish_to_end"] is True

        # Every node is registered UNDER ITS NAME — an unnamed add_node makes
        # the node unreachable by routing and dies at compile time at best.
        assert "tools" in builder.nodes
        assert "reject_unbound_tools" in builder.nodes
        assert FINISH_TASK_NAME in builder.nodes

        finish = builder.nodes[FINISH_TASK_NAME].runnable
        assert isinstance(finish, RunnableCallable)
        assert finish.func is finish_task_node
        assert finish.afunc is afinish_task_node

        # Retrieval retries are deliberate (pure reads); dropping the policy
        # turns one transient pgvector hiccup into a failed run.
        assert builder.nodes["select_tools"].retry_policy is retry_sentinel


# ---------------------------------------------------------------------------
# the failover the model node actually hands the client
# ---------------------------------------------------------------------------


def _dead_openrouter_lane() -> ModelLane:
    return ModelLane(
        provider=LLMProviderName.OPENROUTER,
        model="vendor/dead-model",
        reasoning={"effort": "low"},
        provider_pin={"provider": {"only": ["dead-vendor"]}},
    )


def _lane_carrying_config() -> RunnableConfig:
    """Build a run whose lane HAS a next provider — the only shape with a fallback to hand down."""
    return _make_config(
        **{
            LANE_FIELD_ID: _dead_openrouter_lane().to_configurable(),
            **_dead_openrouter_lane().binding_keys(),
            "session_id": "conv-1",
        }
    )


#: What _fallback_config must produce for _lane_carrying_config: the run's own
#: keys, with every dead-lane key replaced by Gemini's. A leftover
#: model_kwargs/reasoning means the failed provider's routing rode onto the new one.
_EXPECTED_FALLBACK_CONFIG = {
    "configurable": {
        LANE_FIELD_ID: _dead_openrouter_lane().to_configurable(),
        "session_id": "conv-1",
        "provider": LLMProviderName.GEMINI,
        "model": "gemini-x",
    },
    "recursion_limit": _RECURSION_LIMIT,
}


class TestTheFallbackTheModelNodeHandsTheClient:
    """Both model call sites build the failover options themselves.

    What invoke_llm/ainvoke_llm receive is the whole contract: a factory that
    re-binds the SAME tools on the next provider, and a config with the dead
    lane's keys cleared. A blank, a swapped tuple slot or a dropped argument
    leaves the turn with no failover, and the primary's 402 is the only outcome.
    """

    def _next_is_gemini(self) -> Any:
        return patch.object(
            lane_module,
            "chat_route",
            lambda _current: (LLMProviderName.GEMINI, "gemini-x"),
        )

    def _builder(self, llm: MagicMock) -> StateGraph:
        return create_agent(
            llm,
            _make_tool_registry(dummy_tool_a),
            tools_config=_BINDS_TOOL_A,
            agent_config=AgentConfig(agent_name="comms_agent"),
        )

    def _assert_failover_is_whole(self, kwargs: Any, llm: MagicMock) -> None:
        # The tools the PRIMARY bound this turn — the fallback must re-bind that
        # same list, not a stale or empty one.
        selected = llm.with_config.return_value
        primary_tools = selected.bind_tools.call_args.args[0]

        fallback = kwargs["fallback"]
        assert fallback is not None
        # Zero-arg factory: the tool-list-sized re-binding must not have happened
        # yet, since the primary has not failed.
        assert selected.bind_tools.call_count == 1
        assert fallback() is selected.bind_tools.return_value
        assert selected.bind_tools.call_args.args[0] == primary_tools
        # Bound on the fallback lane's provider: bare, bind_tools binds the default.
        llm.bind_tools.assert_not_called()
        llm.with_config.assert_called_with(configurable=_EXPECTED_FALLBACK_CONFIG["configurable"])

        assert kwargs["options"].fallback_config == _EXPECTED_FALLBACK_CONFIG

    @pytest.mark.asyncio
    async def test_the_async_node_hands_over_the_factory_and_the_rebound_config(self) -> None:
        llm = _make_llm()
        builder = self._builder(llm)

        with (
            self._next_is_gemini(),
            patch(
                "app.override.langgraph_bigtool.create_agent.ainvoke_llm",
                new=AsyncMock(return_value=AIMessage(content="ok")),
            ) as invoked,
        ):
            await _agent_runnable(builder).afunc(
                _make_state(messages=[HumanMessage(content="hi")]),
                _lane_carrying_config(),
                store=MagicMock(),
            )

        self._assert_failover_is_whole(last_await(invoked).kwargs, llm)

    def test_the_sync_node_hands_over_the_factory_and_the_rebound_config(self) -> None:
        """The two call sites drift independently: a run falling back on whichever path lost its options has no second provider to reach."""
        llm = _make_llm()
        builder = self._builder(llm)

        with (
            self._next_is_gemini(),
            patch(
                "app.override.langgraph_bigtool.create_agent.invoke_llm",
                return_value=AIMessage(content="ok"),
            ) as invoked,
        ):
            _agent_runnable(builder).func(
                _make_state(messages=[HumanMessage(content="hi")]),
                _lane_carrying_config(),
                store=MagicMock(),
            )

        self._assert_failover_is_whole(invoked.call_args.kwargs, llm)

    @pytest.mark.asyncio
    async def test_a_run_with_no_next_provider_hands_over_no_failover_at_all(self) -> None:
        """The other side of the same branch: None, not a half-built failover that resolves back onto the provider that just failed."""
        llm = _make_llm()
        builder = self._builder(llm)

        with (
            patch.object(lane_module, "chat_route", lambda _current: None),
            patch(
                "app.override.langgraph_bigtool.create_agent.ainvoke_llm",
                new=AsyncMock(return_value=AIMessage(content="ok")),
            ) as invoked,
        ):
            await _agent_runnable(builder).afunc(
                _make_state(messages=[HumanMessage(content="hi")]),
                _lane_carrying_config(),
                store=MagicMock(),
            )

        assert last_await(invoked).kwargs["fallback"] is None
        assert last_await(invoked).kwargs["options"].fallback_config is None


class TestAfterTools:
    """A turn ends after the tools only when its turn-ending calls all went through."""

    @staticmethod
    def route(state: State, config: RunnableConfig) -> str:
        # Built per call: a route made at import would outlive the mutant under test.
        deps = replace(_make_deps(), turn_ending=turn_ending)
        return _after_tools(deps, "end_turn")(state, config)

    @staticmethod
    def _reacted(emoji: str, status: str) -> State:
        call = ToolCall(name=REACT_TOOL_NAME, args={"emoji": emoji, "message_id": 1}, id="r1")
        return _make_state(
            messages=[
                AIMessage(content="", tool_calls=[call]),
                ToolMessage(content="done", tool_call_id="r1", status=status),
            ]
        )

    def test_a_turn_ending_call_that_went_through_ends_the_turn(self) -> None:
        assert self.route(self._reacted("👍", "success"), {}) == "end_turn"

    def test_a_turn_ending_call_that_failed_goes_back_to_the_model(self) -> None:
        assert self.route(self._reacted("👍", "error"), {}) == "agent"

    def test_a_reaction_the_runs_surface_refuses_goes_back_to_the_model(self) -> None:
        telegram: RunnableConfig = {
            "configurable": {"conversation_source": ConversationSource.TELEGRAM.value}
        }
        assert self.route(self._reacted("🔎", "success"), telegram) == "agent"

    @staticmethod
    def _handed_off(content: str, status: str = "success") -> State:
        call = ToolCall(
            name="call_executor",
            args={
                "task": "Check calendar",
                "for_messages": [1],
                "acceptance_criteria": ["Events listed"],
                "desired_outcome": "Know schedule",
                "time_horizon": "one_shot",
            },
            id="e1",
        )
        return _make_state(
            messages=[
                AIMessage(content="", tool_calls=[call]),
                ToolMessage(
                    content=content, name="call_executor", tool_call_id="e1", status=status
                ),
            ]
        )

    def test_pure_call_executor_ends_the_turn(self) -> None:
        assert (
            self.route(self._handed_off("Handed to the executor (task_id: t1)."), {}) == "end_turn"
        )

    @pytest.mark.parametrize(
        ("content", "status"),
        [
            (
                "Error: Not dispatched: nothing new was asked. This turn reports work that already finished; tell the user its result and what they need to do. Start work only when they ask.",
                "success",
            ),
            (
                "Error: Not dispatched: the user stopped this request, or this turn was replaced by a newer one. Do not say the work is underway.",
                "success",
            ),
            ("Error: refused hand-off", "success"),
            ("Error: starting task failed: boom", "success"),
            ("Error: conversation context unavailable. Please try again.", "success"),
            ('{"ok": false, "error": "boom"}', "success"),
            ("Handed off", "error"),
        ],
    )
    def test_refused_or_errored_call_executor_goes_back_to_the_model(
        self, content: str, status: str
    ) -> None:
        assert self.route(self._handed_off(content, status=status), {}) == "agent"

    def test_call_executor_with_open_messages_or_owed_results_goes_back_to_the_model(self) -> None:
        open_ledger("open-msg-run", {2: "m2"})
        try:
            assert (
                self.route(
                    self._handed_off("Handed to the executor (task_id: t1)."),
                    {"configurable": {"comms_run": "open-msg-run"}},
                )
                == "agent"
            )
        finally:
            close_ledger("open-msg-run")

        open_ledger("owed-res-run", {}, results=[7])
        try:
            assert (
                self.route(
                    self._handed_off("Handed to the executor (task_id: t1)."),
                    {"configurable": {"comms_run": "owed-res-run"}},
                )
                == "agent"
            )
        finally:
            close_ledger("owed-res-run")


@pytest.mark.parametrize("configurable", [{"thread_id": "t-1"}, None], ids=["set", "absent"])
@pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
async def test_the_model_is_configured_with_the_runs_configurable(
    configurable: dict[str, str] | None, is_async: bool
) -> None:
    llm = _make_llm()
    builder = create_agent(llm, _make_tool_registry(dummy_tool_a), tools_config=_BINDS_TOOL_A)
    node = _agent_runnable(builder)
    config: RunnableConfig = {"recursion_limit": _RECURSION_LIMIT}
    if configurable is not None:
        config["configurable"] = configurable

    if is_async:
        await node.afunc(_make_state(), config, store=MagicMock())
    else:
        node.func(_make_state(), config, store=MagicMock())

    llm.with_config.assert_called_once_with(configurable=configurable or {})


def test_opening_selected_tools_pin_to_app_guide_while_mid_run_loads_pin_to_tail() -> None:
    """Opening tools pin before APP_GUIDE for cross-user caching; mid-run loads stay at tail."""
    from langchain_core.messages import SystemMessage

    from app.agents.context.slots import APP_GUIDE_MARKER, DYNAMIC_CONTEXT_MARKER
    from app.constants.llm import OPENING_STEP_METADATA_KEY
    from app.override.langgraph_bigtool.create_agent import _AgentDeps, _place_loaded_tools

    deps = _AgentDeps(
        llm=_make_llm(),
        tool_registry={"a": dummy_tool_a, "b": dummy_tool_b},
        agent_name="executor_agent",
        middleware_executor=None,
        middleware_tools=[],
        retrieve_tools=None,
        store_arg=None,
        retrieve_tools_function=None,
        retrieve_tools_coroutine=None,
        initial_tool_ids=[],
        pre_model_hooks=None,
        end_graph_hooks=None,
        require_finish_to_end=False,
        turn_ending=None,
    )
    opening_state: State = {
        "messages": [
            SystemMessage("static", id="s0"),
            SystemMessage("guide", id="g1", additional_kwargs={APP_GUIDE_MARKER: "todos"}),
            SystemMessage("user", id="d1", additional_kwargs={DYNAMIC_CONTEXT_MARKER: True}),
            HumanMessage("add milk", id="h1"),
            AIMessage("", id="open1", response_metadata={OPENING_STEP_METADATA_KEY: True}),
            ToolMessage("ok", tool_call_id="c1", id="t1"),
        ],
        "selected_tool_ids": ["a"],
    }
    first = _place_loaded_tools(deps, opening_state)
    assert first == {"dummy_tool_a": "g1"}

    mid_run_state: State = {
        "messages": [
            *opening_state["messages"],
            AIMessage("", id="ai2"),
            ToolMessage("loaded b", tool_call_id="c2", id="t2"),
        ],
        "selected_tool_ids": ["a", "b"],
        "tool_placements": first,
    }
    second = _place_loaded_tools(deps, mid_run_state)
    assert second == {"dummy_tool_a": "g1", "dummy_tool_b": "t2"}
