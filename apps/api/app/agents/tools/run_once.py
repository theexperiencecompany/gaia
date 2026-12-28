"""Run a graph tool call at most once, however often its step is run again.

A step cut off by a deploy or a crash runs again from its checkpoint with the same tool call
ids. The tool node runs every call through here, so a new tool is covered without knowing it:
a call that may write is claimed (effect_claims) before it runs and answered from its kept
result after. A call that only reads just runs again.
"""

from collections.abc import Awaitable, Callable
from typing import cast

from langchain_core.messages import AIMessage, ToolCall, ToolMessage
from langgraph.errors import GraphBubbleUp
from langgraph.prebuilt.tool_node import ToolCallRequest
from langgraph.types import Command

from app.agents.tools.execute.effect_claims import (
    EffectClaim,
    EffectInterrupted,
    StoredEffect,
    call_digest,
    interrupted,
)
from app.constants.execute import EXECUTE_TOOL_NAME, RESUMABLE_TOOLS
from app.models.agent_models import AgentConfigurable, runtime_configurable
from app.models.execute_models import Exposure, ToolEffect
from app.override.langgraph_bigtool.utils import State
from app.services.hil.declared_effect import declared_effect
from shared.py.wide_events import log

ToolCallExecutor = Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[str]]]


async def run_once(
    request: ToolCallRequest, execute: ToolCallExecutor
) -> ToolMessage | Command[str]:
    """Run the call, or answer it with what its earlier run left: the result, or that its effect must be checked.

    A failure the tool reported gives the claim back. A cancel (a timeout, a stopping process)
    or a crash leaves it: whether the tool acted is unknown. A Command only changes graph
    state, which the rerun step still needs, so it is never kept.
    """
    claim = _claim(request)
    if claim is None:
        return await execute(request)
    call: ToolCall = request.tool_call
    earlier: StoredEffect | None = None
    try:
        earlier = await claim.take()
    except EffectInterrupted:
        if call["name"] not in RESUMABLE_TOOLS:
            cut = interrupted(call["name"], Exposure.INTERNAL)
            return _answer(request, f"Error: {cut.detail} {cut.hint}", failed=True)
    if earlier is not None:
        log.info("tool call answered from its earlier run", tool_name=call["name"])
        return _answer(request, earlier.output)
    try:
        result = await execute(request)
    except (Exception, GraphBubbleUp):
        await claim.release()
        raise
    if isinstance(result, ToolMessage) and result.status != "error":
        await claim.keep(StoredEffect.of(call["name"], result.content, None))
    else:
        await claim.release()
    return result


def _claim(request: ToolCallRequest) -> EffectClaim | None:
    """Return the call's claim; None when it may simply run again, or no thread could ever rerun it."""
    call: ToolCall = request.tool_call
    configurable: AgentConfigurable = runtime_configurable(request)
    thread_id, call_id = configurable.get("thread_id"), call["id"]
    if not thread_id or not call_id or request.tool is None:
        return None
    if call["name"] == EXECUTE_TOOL_NAME:
        # Its dispatch claims the call it proxies, under this same id.
        return None
    if declared_effect(request.tool) is ToolEffect.READ:
        return None
    # Some models number their calls anew in every message, so an id names a call only within one.
    return EffectClaim(
        scope=thread_id,
        call_id=f"{_asking_message_id(request)}:{call_id}",
        call_digest=call_digest(call["name"], call["args"], None),
    )


def _asking_message_id(request: ToolCallRequest) -> str:
    """Return the id of the model message that made the call, the same however often its step runs."""
    state: State = cast(State, request.state)
    # A step runs the calls of the newest model message; anything after it is a sibling's result.
    asking = next(
        message for message in reversed(state["messages"]) if isinstance(message, AIMessage)
    )
    return asking.id or ""


def _answer(request: ToolCallRequest, content: object, *, failed: bool = False) -> ToolMessage:
    call: ToolCall = request.tool_call
    return ToolMessage(
        content=cast("str | list[str | dict[object, object]]", content),
        tool_call_id=call["id"] or "",
        name=call["name"],
        status="error" if failed else "success",
    )
