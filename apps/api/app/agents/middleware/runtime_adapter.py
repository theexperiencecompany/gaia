"""
Runtime Adapter - Bridges langgraph_bigtool State with LangChain Runtime.

LangChain's AgentMiddleware expects a Runtime object with specific attributes.
This module creates adapters that provide the expected interface while working
with our langgraph_bigtool-based agent state.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from langchain.agents.middleware.types import (
    AgentState,
    ModelRequest,
)
from langchain.tools import ToolRuntime
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AnyMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.runtime import Runtime
from langgraph.store.base import BaseStore
from langgraph.types import StreamWriter

from app.agents.core.outcome_review import WorkRecord
from app.agents.llm.wire import ModelRunnable
from app.agents.tools.step_tools import Step
from app.override.langgraph_bigtool.utils import State

#: The run's own model as it was bound for the request that ended with these messages, no tool
#: callable: a request that extends them reads them from the provider's prompt cache.
ModelAt = Callable[[Sequence[AnyMessage]], ModelRunnable]


def _noop_stream_writer(_: object) -> None:
    """Default stream writer used when graph stream writer is unavailable."""
    return


class GaiaAgentState(AgentState[object], total=False):
    """AgentState plus the graph state keys GAIA's own middleware reads."""

    verbatim_message_ids: list[str]
    todos: list[Step]
    work_log: list[WorkRecord]
    opens_with: list[str]


def to_agent_state(state: State) -> GaiaAgentState:
    """Convert graph state into LangChain AgentState-compatible shape."""
    agent_state = GaiaAgentState(messages=list(state.get("messages", [])))
    if "verbatim_message_ids" in state:
        agent_state["verbatim_message_ids"] = state["verbatim_message_ids"]
    if "todos" in state:
        agent_state["todos"] = state["todos"]
    if "work_log" in state:
        agent_state["work_log"] = state["work_log"]
    if "opens_with" in state:
        agent_state["opens_with"] = state["opens_with"]
    jump_to = state.get("jump_to")
    if jump_to in {"tools", "model", "end"}:
        agent_state["jump_to"] = jump_to
    if "structured_response" in state:
        agent_state["structured_response"] = state["structured_response"]
    return agent_state


@dataclass(frozen=True)
class BigtoolRuntime(Runtime[Any]):  # ty: ignore[invalid-frozen-dataclass-subclass]  # Runtime is frozen, through keyword arguments ty cannot read
    """
    Runtime adapter for langgraph_bigtool integration.

    Provides the interface expected by LangChain AgentMiddleware.before_model
    and AgentMiddleware.after_model hooks.

    Attributes:
        context: Optional context object (can be used for custom data)
        store: The langgraph BaseStore instance
        stream_writer: Optional stream writer for output
        previous: Previous state (if any)
        config: The RunnableConfig from the graph invocation
        model_at: The run's own model, for a before_model hook that asks it something
    """

    config: RunnableConfig | None = None
    model_at: ModelAt | None = None

    @classmethod
    def from_graph_context(
        cls,
        config: RunnableConfig,
        store: BaseStore | None = None,
        context: object = None,
        stream_writer: StreamWriter = _noop_stream_writer,
        previous: object = None,
        model_at: ModelAt | None = None,
    ) -> "BigtoolRuntime":
        """Create runtime from graph invocation context."""
        return cls(
            context=context,
            store=store,
            stream_writer=stream_writer,
            previous=previous,
            config=config,
            model_at=model_at,
        )


@dataclass
class BigtoolToolRuntime(ToolRuntime[None, dict[str, Any]]):
    """
    Tool-specific runtime adapter for wrap_tool_call middleware.

    Provides context needed during tool execution wrapping.

    Attributes:
        context: Optional context object
        store: The langgraph BaseStore instance
        config: The RunnableConfig from the graph invocation
        tool_name: Name of the tool being executed
    """

    tool_name: str | None = None

    @classmethod
    def from_graph_context(
        cls,
        config: RunnableConfig,
        store: BaseStore | None = None,
        tool_name: str | None = None,
        tool_call_id: str | None = None,
    ) -> "BigtoolToolRuntime":
        """Create tool runtime with defaults suitable for middleware wrappers."""
        return cls(
            state={},
            context=None,
            config=config,
            stream_writer=_noop_stream_writer,
            tool_call_id=tool_call_id,
            store=store,
            tool_name=tool_name,
        )


def create_model_request(
    model: BaseChatModel,
    state: State,
    runtime: BigtoolRuntime,
    tools: Sequence[BaseTool | dict[str, object]],
    system_message: SystemMessage | None = None,
) -> ModelRequest:
    """Create a ModelRequest from langgraph_bigtool context, for wrap_model_call middleware."""
    messages = list(state.get("messages", []))

    # Extract system message if present
    extracted_system = None
    non_system_messages: list[Any] = []
    for msg in messages:
        if isinstance(msg, SystemMessage):
            if extracted_system is None:
                extracted_system = msg
            else:
                # Extra system frames must ride in the message list — the
                # final handler prepends only ``system_message``, so dropping
                # them here would erase dynamic context and memory recall.
                non_system_messages.append(msg)
        else:
            non_system_messages.append(msg)

    # Use provided system_message or extracted one
    final_system = system_message or extracted_system

    # ModelRequest.state follows LangChain's AgentState schema.
    agent_state = to_agent_state(state)
    tools_for_request: list[BaseTool | dict[str, Any]] = [tool for tool in tools]

    return ModelRequest(
        model=model,
        messages=non_system_messages if final_system else messages,
        system_message=final_system,
        tool_choice=None,
        tools=tools_for_request,
        response_format=None,
        state=agent_state,
        runtime=runtime,
        model_settings={},
    )
