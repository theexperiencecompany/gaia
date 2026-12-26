"""A finish_task called in the same step as the run's last actions.

A whole model step used to follow the last action only to say it was done. An action's
answer rarely changes that, so the ending may share its step: it holds once every action
beside it succeeded. What they returned joins the result, which was written before it.
"""

from collections.abc import Sequence
from typing import NamedTuple

from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    InvalidToolCall,
    ToolCall,
    ToolMessage,
)

from app.agents.core.outcome_review import answered_by_the_gate, effective_call
from app.agents.core.subagents.call_record import tool_call_failed
from app.agents.llm.multimodal import extract_text_content
from app.agents.tools.execute.effect import reads_only
from app.agents.tools.execute.resolver import find_tool
from app.constants.general import FINISH_TASK_NAME
from app.constants.llm import (
    FINISH_ACTION_RESULT_MAX_CHARS,
    FINISH_BESIDE_FAILED,
    FINISH_BESIDE_HELD_BACK,
    FINISH_BESIDE_OTHER_CALLS,
    FINISH_BESIDE_RETURNED,
    STEP_LIST_TOOLS,
    TOOLS_RUN_FOR_THEIR_OUTPUT,
)
from app.models.workflow_execution_models import build_result_digest


class _Acted(NamedTuple):
    """An action beside the finish_task: what really ran, and its answer, None when it has none."""

    name: str
    result: ToolMessage | None


def _acted_beside(step: AIMessage, messages: Sequence[AnyMessage]) -> list[_Acted]:
    results = {
        message.tool_call_id: message for message in messages if isinstance(message, ToolMessage)
    }
    acted: list[_Acted] = []
    for made in step.tool_calls:
        call: ToolCall = made
        if call["name"] != FINISH_TASK_NAME:
            name, _args = effective_call(call)
            acted.append(_Acted(name, results.get(call["id"] or "")))
    return acted


async def _answers_something(name: str, user_id: str | None) -> bool:
    """Return whether the tool is called for what it returns, which the result was written without."""
    return name in TOOLS_RUN_FOR_THEIR_OUTPUT or await reads_only(await find_tool(user_id, name))


async def beside_problem(
    step: AIMessage, messages: Sequence[AnyMessage], user_id: str | None
) -> str | None:
    """Name why the finish_task in step may not stand on the calls beside it; None when it may."""
    if step.invalid_tool_calls:
        broken: InvalidToolCall = step.invalid_tool_calls[0]
        return FINISH_BESIDE_FAILED.format(tool=broken["name"])
    for acted in _acted_beside(step, messages):
        if acted.result is None or tool_call_failed(acted.result):
            return FINISH_BESIDE_FAILED.format(tool=acted.name)
        if answered_by_the_gate(acted.result):
            return FINISH_BESIDE_HELD_BACK.format(tool=acted.name)
        if await _answers_something(acted.name, user_id):
            return FINISH_BESIDE_OTHER_CALLS
    return None


def returned_beside(step: AIMessage, messages: Sequence[AnyMessage]) -> str:
    """Return what the actions beside a finish_task came back with, for the result to carry; "" for none."""
    lines = [
        f"- {acted.name}: {_digest(acted.result)}"
        for acted in _acted_beside(step, messages)
        if acted.name not in STEP_LIST_TOOLS and acted.result is not None
    ]
    return FINISH_BESIDE_RETURNED.format(results="\n".join(lines)) if lines else ""


def _digest(result: ToolMessage) -> str:
    return build_result_digest(extract_text_content(result.content), FINISH_ACTION_RESULT_MAX_CHARS)
