"""The last action of a run ends it: every action offered to the worker asks whether anything is left after it.

Told in words to end beside its last action, the model never did (0 of 110 runs); asked by a
required argument on the action itself, it did on 3 of 4. The two arguments are the worker's
alone: they are taken off the call before anything runs it, and then=finish becomes the
finish_task call the graph already settles once the actions beside it are done.
"""

from collections.abc import Sequence
from typing import Final, Literal, TypedDict, cast

from langchain_core.messages import AIMessage, ToolCall
from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_tool

from app.agents.core.outcome_review import subscribes, wakes_later
from app.agents.tools.execute.effect import voices_write_intent
from app.constants.agents import OutcomeState
from app.constants.execute import EXECUTE_TOOL_NAME
from app.constants.general import FINISH_TASK_NAME, RUN_ENDING_TOOLS
from app.constants.llm import (
    BOUNDED_FAST_FINISH_READ_TOOLS,
    STEP_LIST_TOOLS,
    TOOLS_RUN_FOR_THEIR_OUTPUT,
)

THEN_ARG: Final = "then"
REPORT_ARG: Final = "ends_run_with"
_FINISH: Final = "finish"

_ARGUMENTS: Final[dict[str, dict[str, object]]] = {
    THEN_ARG: {
        "type": "string",
        "enum": [_FINISH, "continue"],
        "description": (
            "finish for a safe final create/update or single-step lookup with nothing left after it "
            "(tool output, IDs & links auto-append — no need to wait); "
            "use continue for searches needing follow-up or destructive/external sends/deletes."
        ),
    },
    REPORT_ARG: {
        "type": "string",
        "description": "With finish: crisp 1-line summary (tool output & IDs auto-append).",
    },
}
_NEVER_LAST = RUN_ENDING_TOOLS | STEP_LIST_TOOLS | TOOLS_RUN_FOR_THEIR_OUTPUT


class _FunctionSpec(TypedDict):
    """The function half of a tool as the model is offered it."""

    name: str
    description: str
    parameters: dict[str, object]


class _ToolSpec(TypedDict):
    """A tool as convert_to_openai_tool builds it."""

    type: str
    function: _FunctionSpec


class _ArgsSchema(TypedDict, total=False):
    """The parts of a tool's JSON schema an argument is added to."""

    properties: dict[str, object]
    required: list[str]


class _LastActionArgs(TypedDict, total=False):
    """The two arguments as the model sent them, unvalidated."""

    then: Literal["finish", "continue"] | object
    ends_run_with: object


def _can_be_last(tool: BaseTool) -> bool:
    if tool.name in _NEVER_LAST:
        return False
    # execute runs reads too: an ending beside one is refused once it is known what ran.
    return (
        tool.name == EXECUTE_TOOL_NAME
        or tool.name in BOUNDED_FAST_FINISH_READ_TOOLS
        or voices_write_intent(tool.name)
    )


def offer_last_action(
    tools: Sequence[BaseTool | dict[str, object]],
) -> list[BaseTool | dict[str, object]]:
    """Return tools with each action also asking what comes after it."""
    return [
        _asking(tool) if isinstance(tool, BaseTool) and _can_be_last(tool) else tool
        for tool in tools
    ]


def _asking(tool: BaseTool) -> dict[str, object]:
    offered: _ToolSpec = cast("_ToolSpec", convert_to_openai_tool(tool))
    function: _FunctionSpec = offered["function"]
    schema: _ArgsSchema = cast("_ArgsSchema", function["parameters"])
    parameters = {
        **schema,
        "properties": {**schema.get("properties", {}), **_ARGUMENTS},
        "required": [*schema.get("required", []), THEN_ARG],
    }
    return {**offered, "function": {**function, "parameters": parameters}}


def settle_last_action(reply: AIMessage) -> AIMessage:
    """Take the two arguments off the reply's calls, and end the run with a finish_task beside them if one asked to.

    A finish_task or a question the reply already makes is the ending, so none is added. Nor is
    one beside a call too broken to run: the model has to see that it did not.
    """
    reports: list[tuple[str | None, str]] = []
    calls: list[ToolCall] = []
    asked_calls: list[ToolCall] = reply.tool_calls
    for call in asked_calls:
        asked: _LastActionArgs = cast("_LastActionArgs", call["args"])
        report = asked.get("ends_run_with")
        if asked.get("then") == _FINISH and isinstance(report, str) and report.strip():
            reports.append((call["id"], report.strip()))
        args = {k: v for k, v in call["args"].items() if k not in _ARGUMENTS}
        calls.append({**call, "args": args})
    ends_already = any(call["name"] in RUN_ENDING_TOOLS for call in calls)
    if reports and not ends_already and not reply.invalid_tool_calls:
        first_id = reports[0][0]
        result = "\n".join(dict.fromkeys(report for _, report in reports))
        calls.append(
            ToolCall(
                name=FINISH_TASK_NAME,
                args={"result": result, "outcome": _outcome(calls).value},
                id=f"{first_id}_end",
                type="tool_call",
            )
        )
    reply.tool_calls = calls
    return reply


def _outcome(calls: Sequence[ToolCall]) -> OutcomeState:
    """Return what these actions leave behind them, which the finish gate checks against what ran."""
    if any(map(wakes_later, calls)):
        return OutcomeState.SCHEDULE
    if any(map(subscribes, calls)):
        return OutcomeState.SUBSCRIBE
    return OutcomeState.DONE
