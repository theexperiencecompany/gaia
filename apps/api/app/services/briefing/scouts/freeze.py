"""Match a scout report's steps back to the calls its learn run made.

A scout freezes calls its learn run really made, so each step names one of them:
the same tool, with args the recorded call agrees with. The matched calls are the
sources validate_playbook checks the steps' results and $steps shapes against.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, ToolCall, ToolMessage
from pydantic import JsonValue

from app.models.playbook_models import ForEachStep, ToolStep, is_ask_slot, is_time_slot
from app.models.workflow_execution_models import parse_result
from app.services.workflow.playbook.parser import RecordedResult, rendered_args
from app.services.workflow.playbook.placeholders import PLACEHOLDER_TOKEN


@dataclass(frozen=True, slots=True)
class LearnCall:
    """One answered call of the learn run: the tool, its args and its parsed answer."""

    tool_name: str
    args: Mapping[str, Any]
    result: object


def learn_calls(messages: Sequence[BaseMessage]) -> list[LearnCall]:
    """Return the run's answered tool calls, failed ones included, in call order."""
    answers: dict[str, object] = {}
    for message in messages:
        if isinstance(message, ToolMessage) and message.tool_call_id:
            content = message.content
            answers[message.tool_call_id] = parse_result(
                content if isinstance(content, str) else json.dumps(content, default=str)
            )
    calls: list[LearnCall] = []
    for message in messages:
        if not isinstance(message, AIMessage):
            continue
        tool_calls: list[ToolCall] = message.tool_calls
        for call in tool_calls:
            call_id = call["id"]
            if call["name"] and call_id is not None and call_id in answers:
                calls.append(
                    LearnCall(
                        tool_name=call["name"], args=dict(call["args"]), result=answers[call_id]
                    )
                )
    return calls


def recorded_steps(
    steps: Sequence[ToolStep | ForEachStep], calls: Sequence[LearnCall]
) -> list[ToolStep | ForEachStep]:
    """Return the steps, each naming an operation no call ran replaced by the recorded call that ran it.

    A wrapper server (PostHog's exec-read) runs every operation through one tool, and a report may
    name the operation instead of that tool. The call it means carries the operation's name and
    every key and value the step gives. Each call answers one step: the step fewest calls could
    answer picks first, each taking the last one left; the call freezes exactly as recorded.
    """
    ran = {call.tool_name for call in calls}
    carrying = {
        position: _carrying(step, calls)
        for position, step in enumerate(steps)
        if step.tool not in ran and isinstance(step, ToolStep)
    }
    taken: set[int] = set()
    chosen: dict[int, LearnCall] = {}
    for position in sorted(carrying, key=lambda p: len(carrying[p])):
        left = [index for index in carrying[position] if index not in taken]
        if left:
            taken.add(left[-1])
            chosen[position] = calls[left[-1]]
    return [
        ToolStep(id=step.id, tool=chosen[position].tool_name, args=dict(chosen[position].args))
        if position in chosen
        else step
        for position, step in enumerate(steps)
    ]


def _carrying(step: ToolStep, calls: Sequence[LearnCall]) -> list[int]:
    """Return the indexes of the calls whose args carry the step's operation and every arg it gives."""
    needles = [step.tool, *_arg_needles(step.args)]
    return [
        index
        for index, call in enumerate(calls)
        if all(needle in json.dumps(call.args) for needle in needles)
    ]


def _arg_needles(args: Mapping[str, JsonValue]) -> list[str]:
    """Return each arg's name and scalar value as it reads inside JSON text.

    A nested value is matched by its name alone: a wrapper re-renders it in its own spacing.
    """
    scalars = [
        value if isinstance(value, str) else json.dumps(value)
        for value in args.values()
        if not isinstance(value, Mapping | list)
    ]
    return [*args, *scalars]


def freeze_sources(
    steps: Sequence[ToolStep | ForEachStep], calls: Sequence[LearnCall]
) -> list[RecordedResult] | str:
    """Return the call each step froze, in step order, or why steps match none.

    Among the calls that agree with a step the last wins, and a call answers one step only.
    """
    used: set[int] = set()
    sources: list[RecordedResult] = []
    problems: list[str] = []
    for position, step in enumerate(steps):
        agreeing = [
            index
            for index, call in enumerate(calls)
            if index not in used and call.tool_name == step.tool and _args_agree(step, call)
        ]
        if not agreeing:
            problems.append(f"steps[{position}]: {_unmatched(step, calls, used)}")
            continue
        used.add(agreeing[-1])
        call = calls[agreeing[-1]]
        sources.append(RecordedResult(args=call.args, result=call.result))
    return "; ".join(problems) if problems else sources


def _args_agree(step: ToolStep | ForEachStep, call: LearnCall) -> bool:
    return all(
        key in call.args and _agrees(value, call.args[key]) for key, value in step.args.items()
    )


def _unmatched(step: ToolStep | ForEachStep, calls: Sequence[LearnCall], used: set[int]) -> str:
    """Return why no recorded call answers to this step: none made, all frozen already, or other args."""
    same_tool = [(index, call) for index, call in enumerate(calls) if call.tool_name == step.tool]
    if not same_tool:
        return (
            f"{step.tool} did not run in this run; a playbook freezes calls "
            "that ran and produced their result — run it, or drop the step"
        )
    left = [call for index, call in same_tool if index not in used]
    if not left:
        return (
            f"{step.tool} ran {len(same_tool)} time(s) in this run and earlier steps froze "
            "every one of them; a step cannot replay a call the run did not make — drop "
            "this step, or run it again"
        )
    return (
        f"{step.tool} ran {len(same_tool)} time(s) in this run, but never with these args "
        f"(the last call used {rendered_args(left[-1].args)}); freeze the call that ran, "
        "with the args that produced its result, or run it with these args"
    )


def _agrees(step_value: object, recorded_value: object) -> bool:
    """Whether a step's value could be the recorded one: a slot or a bare placeholder is anything."""
    if is_ask_slot(step_value) or is_time_slot(step_value):
        return True
    if isinstance(step_value, str):
        if PLACEHOLDER_TOKEN.fullmatch(step_value):
            return True
        if PLACEHOLDER_TOKEN.search(step_value):
            return isinstance(recorded_value, str)
        return step_value == recorded_value
    if isinstance(step_value, Mapping):
        return isinstance(recorded_value, Mapping) and all(
            key in recorded_value and _agrees(item, recorded_value[key])
            for key, item in step_value.items()
        )
    if isinstance(step_value, list):
        if not isinstance(recorded_value, list) or len(step_value) != len(recorded_value):
            return False
        # strict only restates the length check above, so no input reaches it.
        pairs = zip(step_value, recorded_value, strict=True)  # pragma: no mutate
        return all(_agrees(a, b) for a, b in pairs)
    return step_value == recorded_value
