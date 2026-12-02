"""The executor's declared outcome, checked against the tool calls that actually ran.

Deterministic on purpose: the model grading its own run is the failure this
exists to catch, so the evidence is what ran, never what the run says.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import re

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolCall, ToolMessage
from pydantic import BaseModel

from app.agents.core.delegation_window import current_delegation
from app.agents.tools.execute.unwrap import unwrap_execute_call
from app.constants.agents import (
    OUTCOME_COMPLETE_TOOL,
    OUTCOME_SCHEDULE_ARGS,
    OUTCOME_SUBSCRIBE_TOOL,
    OUTCOME_TRACKED_TODO_TOOLS,
    TODO_REARM_TAG,
    TODO_WAKES_AGAIN_TAG,
    OutcomeState,
)
from app.constants.browser import BROWSER_STARTED_LEAD
from app.constants.execute import TICKET_EXECUTED_RECEIPT
from app.constants.general import FINISH_TASK_NAME
from app.constants.llm import COMPLETION_NON_WORK_TOOLS
from app.override.langgraph_bigtool.utils import State
from app.utils.multimodal import extract_text_content
from shared.py.approvals import ActionResult


def is_successful_work(message: AnyMessage) -> bool:
    """Return whether this is a work result that came back without error."""
    return (
        isinstance(message, ToolMessage)
        and message.status != "error"
        and message.name not in COMPLETION_NON_WORK_TOOLS
    )


def _successful_calls(delegation: Sequence[AnyMessage]) -> list[ToolCall]:
    """Return this delegation's work calls whose results came back without error, in order."""
    answered = {
        m.tool_call_id for m in delegation if isinstance(m, ToolMessage) and is_successful_work(m)
    }
    return [
        call
        for m in delegation
        if isinstance(m, AIMessage)
        for call in m.tool_calls
        if _is_answered(call, answered)
    ]


def _is_answered(call: ToolCall, answered: set[str]) -> bool:
    return call["id"] in answered


def _effective_call(call: ToolCall) -> tuple[str, Mapping[str, object]]:
    """Return the tool a call really ran, seen through the execute proxy."""
    return unwrap_execute_call(call["name"], call["args"])


def _wakes_later(call: ToolCall) -> bool:
    """Return whether this successful call leaves something that wakes GAIA again."""
    name, args = _effective_call(call)
    if name in OUTCOME_TRACKED_TODO_TOOLS:
        return any(args.get(key) for key in OUTCOME_SCHEDULE_ARGS)
    return False


#: browser_task's started answer, bare or as the approve ticket's receipt of it; anchored, so a
#: refusal that merely echoes the phrase (a rejected URL) is never read as a start.
_REDEEMED_RECEIPT = (
    re.escape(TICKET_EXECUTED_RECEIPT)
    .replace(re.escape("{approval_id}"), "[^']+")
    .replace(re.escape("{action}"), re.escape(ActionResult.EXECUTED.value))
)
_BROWSER_STARTED = re.compile(rf"^(?:{_REDEEMED_RECEIPT})?{re.escape(BROWSER_STARTED_LEAD)} \(job ")


def _starts_a_browser_job(message: AnyMessage) -> bool:
    return is_successful_work(message) and bool(
        _BROWSER_STARTED.match(extract_text_content(message.content))
    )


def _started_a_browser_job(delegation: Sequence[AnyMessage]) -> bool:
    """Return whether a call in this delegation started a browser job, whose result wakes GAIA."""
    return any(_starts_a_browser_job(m) for m in delegation)


def _only_started_a_browser_job(delegation: Sequence[AnyMessage]) -> bool:
    """Return whether this delegation's only work, failed calls included, was starting browser jobs."""
    work = [
        m
        for m in delegation
        if isinstance(m, ToolMessage) and m.name not in COMPLETION_NON_WORK_TOOLS
    ]
    return bool(work) and all(_starts_a_browser_job(m) for m in work)


def _keeps_a_todo_awake(call: ToolCall) -> bool:
    """Return whether this call closes a todo or gives it its next check."""
    return _effective_call(call)[0] == OUTCOME_COMPLETE_TOOL or _wakes_later(call)


def _briefed_with(delegation: Sequence[AnyMessage], tag: str) -> bool:
    task = delegation[0] if delegation else None
    if not isinstance(task, HumanMessage):
        return False
    return any(line.strip() == tag for line in extract_text_content(task.content).splitlines())


def todo_left_asleep(delegation: Sequence[AnyMessage]) -> str | None:
    """Name how this run left its tracked todo with no next step, if it did.

    A run briefed with the re-arm tag spent the check that woke it, so it must
    close the todo or set a new one. Creating a todo without one is refused in code.
    """
    if _briefed_with(delegation, TODO_REARM_TAG) and not any(
        _keeps_a_todo_awake(c) for c in _successful_calls(delegation)
    ):
        return "the todo was left open with no next check, so nothing will look at it again"
    return None


@dataclass(frozen=True)
class OutcomeReview:
    """The executor's declared outcome for a delegation, checked against what actually ran.

    declared is None when the run never called finish_task with an outcome; a
    plain-text stop is vetted by the completion nudge instead, so it carries no
    problem. problem names why a declaration is not backed by this run's calls.
    """

    declared: OutcomeState | None
    problem: str | None
    #: The run's own word that it found nothing to tell the user; no call can back it.
    nothing_for_user: bool = False
    #: Its only work started a browser job, whose own result is told later: nothing to say now.
    result_follows: bool = False

    @property
    def verified(self) -> bool:
        return self.declared is not None and self.problem is None


#: A run with no finished thread to read: no outcome, no problem, no declaration.
NOT_REVIEWED = OutcomeReview(None, None)


class _FinishArgs(BaseModel):
    """The arguments of finish_task as the model sent them, valid or not."""

    outcome: object = None
    nothing_for_user: object = None

    @classmethod
    def of(cls, call: ToolCall) -> _FinishArgs:
        return cls.model_validate(call["args"])

    @property
    def declared(self) -> OutcomeState | None:
        raw = self.outcome
        return OutcomeState(raw) if isinstance(raw, str) and raw in OutcomeState else None


def _finish_args(delegation: Sequence[AnyMessage]) -> _FinishArgs:
    """Return what the delegation's last finish_task call declared; nothing when it made none."""
    for message in reversed(delegation):
        if not isinstance(message, AIMessage):
            continue
        for call in message.tool_calls:
            if _is_finish_task(call):
                return _FinishArgs.of(call)
    return _FinishArgs()


def _is_finish_task(call: ToolCall) -> bool:
    return call["name"] == FINISH_TASK_NAME


def review_outcome(delegation: Sequence[AnyMessage]) -> OutcomeReview:
    """Check the declared outcome against this delegation's successful tool calls."""
    finish = _finish_args(delegation)
    problem = _unbacked(finish.declared, delegation)
    return OutcomeReview(
        finish.declared,
        problem,
        finish.nothing_for_user is True,
        result_follows=finish.declared is OutcomeState.SCHEDULE
        and problem is None
        and _only_started_a_browser_job(delegation),
    )


def _unbacked(declared: OutcomeState | None, delegation: Sequence[AnyMessage]) -> str | None:
    """Name why this delegation's successful calls do not back the declared outcome, if they do not."""
    asleep = todo_left_asleep(delegation)
    if declared is None or asleep:
        return asleep
    calls = _successful_calls(delegation)
    if declared is OutcomeState.DONE and not calls:
        return "done was declared but no work call succeeded"
    if (
        declared is OutcomeState.SCHEDULE
        and not _briefed_with(delegation, TODO_WAKES_AGAIN_TAG)
        and not any(_wakes_later(c) for c in calls)
        and not _started_a_browser_job(delegation)
    ):
        return "schedule was declared but no tracked todo was scheduled to wake GAIA"
    if declared is OutcomeState.SUBSCRIBE and not any(
        _effective_call(c)[0] == OUTCOME_SUBSCRIBE_TOOL for c in calls
    ):
        return "subscribe was declared but no trigger watch was set"
    return None


def outcome_unbacked(state: State) -> bool:
    """Return whether the run is ending on an outcome its own tool calls do not back."""
    return not review_outcome(current_delegation(state)).verified


def leaves_a_todo_asleep(state: State) -> bool:
    """Return whether the running delegation would leave a tracked todo with nothing to wake it."""
    return todo_left_asleep(current_delegation(state)) is not None


def review_run(messages: Sequence[AnyMessage]) -> OutcomeReview:
    """Review the delegation that ended a finished executor thread."""
    return review_outcome(current_delegation(State(messages=list(messages))))
