"""A finish_task called in the same step as the run's last actions.

A whole model step used to follow the last action only to say it was done. An action's
answer rarely changes that, so the ending may share its step: it holds once every action
beside it succeeded. What they returned joins the result, which was written before it. An
action that can need the user's approval is the exception: written before it, a result said
"approval requested" of a to-do that was then deleted.
"""

from collections.abc import Mapping, Sequence
from typing import NamedTuple

from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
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
    BOUNDED_FAST_FINISH_READ_TOOLS,
    FINISH_ACTION_RESULT_MAX_CHARS,
    FINISH_BESIDE_FAILED,
    FINISH_BESIDE_GATED,
    FINISH_BESIDE_HELD_BACK,
    FINISH_BESIDE_OTHER_CALLS,
    FINISH_BESIDE_RETURNED,
    STEP_LIST_TOOLS,
    TOOLS_RUN_FOR_THEIR_OUTPUT,
)
from app.models.workflow_execution_models import build_result_digest
from app.services.hil.classification import is_tool_destructive, mcp_destructive_hint
from app.services.hil.policy import asks_every_time
from app.services.hil.tool_key import mcp_tool_identity


class _Acted(NamedTuple):
    """An action beside the finish_task: what really ran, and its answer, None when it has none."""

    name: str
    args: Mapping[str, object]
    result: ToolMessage | None


def _acted_beside(step: AIMessage, messages: Sequence[AnyMessage]) -> list[_Acted]:
    results: dict[str | None, ToolMessage] = {
        message.tool_call_id: message for message in messages if isinstance(message, ToolMessage)
    }
    acted: list[_Acted] = []
    for made in step.tool_calls:
        call: ToolCall = made
        if call["name"] != FINISH_TASK_NAME:
            name, args = effective_call(call)
            acted.append(_Acted(name, args, results.get(call["id"])))
    return acted


def _is_bounded_clean_read(acted: _Acted) -> bool:
    """Return True when acted is an allowlisted state-dump read whose answer fits inline without offload."""
    if acted.name not in BOUNDED_FAST_FINISH_READ_TOOLS or acted.result is None:
        return False
    text = extract_text_content(acted.result.content)
    return len(text) <= FINISH_ACTION_RESULT_MAX_CHARS and "/workspace/tool-outputs/" not in text


async def _unread_answer(acted: _Acted, user_id: str | None) -> str | None:
    """Name what the result could not know when it was written beside this action; None when nothing."""
    found = await find_tool(user_id, acted.name)
    if acted.name in TOOLS_RUN_FOR_THEIR_OUTPUT:
        return FINISH_BESIDE_OTHER_CALLS
    if await reads_only(found) and not _is_bounded_clean_read(acted):
        return FINISH_BESIDE_OTHER_CALLS
    tool = found.tool if found is not None else None
    if asks_every_time(acted.name, acted.args) or await is_tool_destructive(
        acted.name,
        tool.description if tool is not None else "",
        destructive_hint=mcp_destructive_hint(tool),
        mcp_tool=mcp_tool_identity(tool),
    ):
        return FINISH_BESIDE_GATED.format(tool=acted.name)
    return None


# Setup/scaffolding tools whose prior presence does not make a run multi-step work.
_SETUP_ONLY_TOOLS = frozenset(
    {
        "activate_integration",
        "retrieve_tools",
        "get_tool_schema",
        "plan_tasks",
        "update_tasks",
        FINISH_TASK_NAME,
    }
)


# Heavy/research tools whose findings must be synthesized in a dedicated finish_task turn.
_MULTI_STEP_SYNTHESIS_TOOLS = frozenset(
    {
        "bash",
        "browser_open",
        "browser_python",
        "web_search_tool",
        "fetch_webpages",
        "deep_research",
        "read",
        "write",
        "edit",
        "create_artifact",
        "batch_read",
        "run_read_script",
    }
)
_MAX_PRIOR_LIGHT_WORK_TOOLS = 2


def _current_run_messages(messages: Sequence[AnyMessage]) -> Sequence[AnyMessage]:
    last_human_idx = max(
        (idx for idx, msg in enumerate(messages) if isinstance(msg, HumanMessage)),
        default=-1,
    )
    return messages[last_human_idx + 1 :]


def _has_prior_work_tools(step: AIMessage, messages: Sequence[AnyMessage]) -> bool:
    """Return True when prior turns in THIS run require a dedicated finish_task synthesis step."""
    step_ids = {call["id"] for call in step.tool_calls if call.get("id")}
    prior_work = 0
    for msg in _current_run_messages(messages):
        if (
            not isinstance(msg, ToolMessage)
            or msg.tool_call_id in step_ids
            or (msg.name or "") in _SETUP_ONLY_TOOLS
        ):
            continue
        if (msg.name or "") in _MULTI_STEP_SYNTHESIS_TOOLS:
            return True
        prior_work += 1
        if prior_work > _MAX_PRIOR_LIGHT_WORK_TOOLS:
            return True
    return False


async def beside_problem(
    step: AIMessage, messages: Sequence[AnyMessage], user_id: str | None
) -> str | None:
    """Name why the finish_task in step may not stand on the calls beside it; None when it may."""
    if step.invalid_tool_calls:
        broken: InvalidToolCall = step.invalid_tool_calls[0]
        return FINISH_BESIDE_FAILED.format(tool=broken["name"])
    if _has_prior_work_tools(step, messages):
        return FINISH_BESIDE_OTHER_CALLS
    for acted in _acted_beside(step, messages):
        if acted.result is None or tool_call_failed(acted.result):
            return FINISH_BESIDE_FAILED.format(tool=acted.name)
        if answered_by_the_gate(acted.result):
            return FINISH_BESIDE_HELD_BACK.format(tool=acted.name)
        if (unread := await _unread_answer(acted, user_id)) is not None:
            return unread
    return None


def returned_beside(step: AIMessage, messages: Sequence[AnyMessage]) -> str:
    """Return what this run's actions came back with, for the result to carry; "" for none."""
    step_ids = {call["id"] for call in step.tool_calls if call.get("id")}
    prior_lines = [
        f"- {msg.name}: {_digest(msg)}"
        for msg in _current_run_messages(messages)
        if isinstance(msg, ToolMessage)
        and msg.tool_call_id not in step_ids
        and msg.name
        and msg.name not in _SETUP_ONLY_TOOLS
        and msg.name not in STEP_LIST_TOOLS
    ]
    current_lines = [
        f"- {acted.name}: {_digest(acted.result)}"
        for acted in _acted_beside(step, messages)
        if acted.name not in STEP_LIST_TOOLS and acted.result is not None
    ]
    lines = [*prior_lines, *current_lines]
    return FINISH_BESIDE_RETURNED.format(results="\n".join(lines)) if lines else ""


def _digest(result: ToolMessage) -> str:
    return build_result_digest(extract_text_content(result.content), FINISH_ACTION_RESULT_MAX_CHARS)
