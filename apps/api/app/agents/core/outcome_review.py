"""The executor's declared outcome, checked against the tool calls that actually ran.

Deterministic on purpose: the model grading its own run is the failure this
exists to catch, so the evidence is what ran, never what the run says. The
evidence is the delegation's thread plus the work records a fold took out of
it, and the run's work list; finish_gate refuses an ending they do not back.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import NamedTuple

from langchain_core.messages import AIMessage, AnyMessage, HumanMessage, ToolCall, ToolMessage
from pydantic import BaseModel, ValidationError
from pydantic_core import ErrorDetails

from app.agents.core.delegation_window import current_delegation, running_turn_start
from app.agents.core.run_progress import call_key
from app.agents.llm.multimodal import extract_text_content, has_media_blocks
from app.agents.tools.execute.unwrap import execute_call_note, unwrap_execute_call
from app.agents.tools.step_tools import Step, open_steps
from app.constants.agents import (
    CONTINUING_AGENT_TAGS,
    OUTCOME_COMPLETE_TOOL,
    OUTCOME_LISTENING_ARGS,
    OUTCOME_OWNER_ARG,
    OUTCOME_WAKING_ARGS,
    TASK_ITEMS_ARGS,
    TASK_REARM_TAG,
    TASK_RUN_TAGS,
    TASK_STAYS_TAG,
    TASK_WAKES_AGAIN_TAG,
    OutcomeState,
    leading_agent_tag,
)
from app.constants.general import ASK_USER_TOOL_NAME, FINISH_TASK_NAME
from app.constants.hil import HIL_STATUS_KWARG
from app.constants.llm import (
    COMPLETION_NON_WORK_TOOLS,
    COMPLETION_PROMISE_MARKERS,
    EMPTY_MODEL_REPLY,
    LOOP_GUARD_POINTER_KWARG,
    OPENING_STEP_METADATA_KEY,
)
from app.constants.tasks import TaskAssignee
from app.models.task_record_models import RunRecord
from app.override.langgraph_bigtool.utils import State, WorkRecord

#: WorkRecord lives beside State, which holds it; callers still read it from here.
__all__ = ["WorkRecord"]

_NO_RECORD = (
    "a run of a task ends with finish_task and its record: log, now_true, and done, check_again or "
    "failed when nothing else starts the task again"
)
_RECORD_OF_NO_TASK = (
    "record is for a run of a task, and this is not one: leave it out, and keep notes on a task "
    "with update_tasks"
)


@dataclass(frozen=True)
class _Work:
    """One successful work call and its result's text."""

    call: ToolCall
    result: str
    artifact: object | None = None
    has_media: bool = False
    #: The gate answered instead of the tool: the call is waiting on the user or was refused, so nothing ran.
    held_back: bool = False


def answered_by_the_gate(message: ToolMessage) -> bool:
    """Return whether the approval gate answered in the tool's place: pending, declined or failed, nothing ran."""
    return HIL_STATUS_KWARG in message.additional_kwargs


def is_successful_work(message: AnyMessage) -> bool:
    """Return whether this is a work result that came back without error."""
    return (
        isinstance(message, ToolMessage)
        and message.status != "error"
        and message.name not in COMPLETION_NON_WORK_TOOLS
    )


def _live_work(messages: Sequence[AnyMessage]) -> list[_Work]:
    """Return the run's own work calls among messages whose results came back without error, in order."""
    results = {
        m.tool_call_id: (
            extract_text_content(m.content),
            m.artifact,
            has_media_blocks(m.content),
            answered_by_the_gate(m),
        )
        for m in messages
        if isinstance(m, ToolMessage)
        and is_successful_work(m)
        and m.additional_kwargs.get(LOOP_GUARD_POINTER_KWARG) is not True
    }
    work: list[_Work] = []
    for message in messages:
        if not isinstance(message, AIMessage):
            continue
        opened_by_code = bool(message.response_metadata.get(OPENING_STEP_METADATA_KEY))
        call: ToolCall
        for call in message.tool_calls:
            if call["id"] is None or (result := results.get(call["id"])) is None:
                continue
            # An app code opened is no work yet; one that asked to be connected is the whole answer.
            if opened_by_code and result[1] is not None:
                continue
            work.append(_Work(call, result[0], result[1], result[2], result[3]))
    return work


def _work_done(delegation: Sequence[AnyMessage], folded: Sequence[WorkRecord]) -> list[_Work]:
    """Return every successful work call of the delegation: the folded ones first, then the live ones."""
    return [
        *(
            _Work(r["call"], r["result"], r.get("artifact"), r.get("has_media", False))
            for r in folded
        ),
        *_live_work(delegation),
    ]


def record_folded_work(
    conversation: Sequence[AnyMessage], folded: Sequence[AnyMessage], kept: Sequence[WorkRecord]
) -> list[WorkRecord]:
    """Return the running request's work records once a fold removes folded from the thread.

    Records of an earlier request are dropped: they can never back this one.
    """
    start = running_turn_start(conversation)
    if start is None:
        return []
    request_id = conversation[start].id
    steps = {m.id for m in conversation[start + 1 :]}
    return [
        *(r for r in kept if r["request_id"] == request_id),
        *(
            _work_record(request_id, work)
            for work in _live_work([m for m in folded if m.id in steps])
        ),
    ]


def _work_record(request_id: str | None, work: _Work) -> WorkRecord:
    """Build the durable record of one folded work call, keeping a reusable artifact."""
    record: WorkRecord = {"request_id": request_id, "call": work.call, "result": work.result}
    if work.artifact is not None:
        record["artifact"] = work.artifact
    if work.has_media:
        record["has_media"] = True
    return record


def effective_call(call: ToolCall) -> tuple[str, Mapping[str, object]]:
    """Return the tool a call really ran, seen through the execute proxy."""
    return unwrap_execute_call(call["name"], call["args"])


def _leaves(call: ToolCall, waking: Mapping[str, tuple[str, ...]]) -> bool:
    """Return whether this successful call gave GAIA's own work one of the arguments that wake it."""
    name, args = effective_call(call)
    listed = TASK_ITEMS_ARGS.get(name)
    items = args if listed is None else args.get(listed)
    return any(
        item.get(OUTCOME_OWNER_ARG) != TaskAssignee.USER
        and any(item.get(key) for key in waking.get(name, ()))
        for item in (items if isinstance(items, list) else [items])
        if isinstance(item, Mapping)
    )


def wakes_later(call: ToolCall) -> bool:
    """Return whether this successful call leaves something that wakes GAIA again."""
    return _leaves(call, OUTCOME_WAKING_ARGS)


def _keeps_a_task_awake(call: ToolCall) -> bool:
    """Return whether this call finishes a task or gives it its next check."""
    return effective_call(call)[0] == OUTCOME_COMPLETE_TOOL or wakes_later(call)


def _briefed_with(delegation: Sequence[AnyMessage], tag: str) -> bool:
    task = delegation[0] if delegation else None
    if not isinstance(task, HumanMessage):
        return False
    return any(line.strip() == tag for line in extract_text_content(task.content).splitlines())


def _left_asleep(
    delegation: Sequence[AnyMessage], folded: Sequence[WorkRecord], record: RunRecord
) -> str | None:
    """Name how this run left its task with no next step, if it did.

    A run briefed with the re-arm tag has nothing else to wake it, so it must finish the task or
    say when to look next; one that failed leaves that to GAIA's retries. Creating a task without a
    next step is refused in code.
    """
    has_said = record.done or record.check_again or record.failed
    if has_said or not _briefed_with(delegation, TASK_REARM_TAG):
        return None
    if any(_keeps_a_task_awake(w.call) for w in _work_done(delegation, folded)):
        return None
    return (
        "the record leaves the task open with no next check, so nothing will look at it again: "
        "say done, check_again or failed"
    )


@dataclass(frozen=True)
class OutcomeReview:
    """The executor's declared outcome for a delegation, checked against what actually ran.

    declared is None when the run never called finish_task with an outcome; a
    plain-text stop is vetted by the finish gate instead, so it carries no
    problem. problem names why a declaration is not backed by this run's calls.
    """

    declared: OutcomeState | None
    problem: str | None
    #: The run's own word that it found nothing to tell the user; no call can back it.
    nothing_for_user: bool = False
    #: The question the run ended waiting on (ask_user); it declares no outcome.
    asked: str | None = None
    #: How a run of a task leaves it; None outside one, and when its declaration has a problem.
    record: RunRecord | None = None

    @property
    def verified(self) -> bool:
        return self.declared is not None and self.problem is None


#: A run with no finished thread to read: no outcome, no problem, no declaration.
NOT_REVIEWED = OutcomeReview(None, None)


class _FinishArgs(BaseModel):
    """The arguments of finish_task as the model sent them, valid or not."""

    outcome: object = None
    nothing_for_user: object = None
    record: object = None

    @classmethod
    def of(cls, call: ToolCall) -> _FinishArgs:
        return cls.model_validate(call["args"])

    @property
    def declared(self) -> OutcomeState | None:
        raw = self.outcome
        return OutcomeState(raw) if isinstance(raw, str) and raw in OutcomeState else None


def _finish_args(delegation: Sequence[AnyMessage]) -> _FinishArgs | None:
    """Return what the last finish_task call declared since the request was last continued; None when none did.

    One refused beside other calls declares nothing: its result was written before theirs.
    """
    refused = {
        m.tool_call_id for m in delegation if isinstance(m, ToolMessage) and m.status == "error"
    }
    for message in reversed(delegation):
        if _continues_the_request(message):
            break
        if not isinstance(message, AIMessage):
            continue
        calls: list[ToolCall] = message.tool_calls
        finishes = [call for call in calls if _is_finish_task(call)]
        if finishes:
            is_alone = len(finishes) == len(calls)
            finish: ToolCall = finishes[0]
            stands = is_alone or finish["id"] not in refused
            return _FinishArgs.of(finish) if stands else None
    return None


def _continues_the_request(message: AnyMessage) -> bool:
    return (
        isinstance(message, HumanMessage)
        and leading_agent_tag(extract_text_content(message.content)) in CONTINUING_AGENT_TAGS
    )


def _asked(delegation: Sequence[AnyMessage]) -> str | None:
    """Return the question the delegation ended on, None when it asked none or went on after it.

    The turn ends on its question whatever ran beside it, and the results come back in any order.
    """
    for message in reversed(delegation):
        if not isinstance(message, ToolMessage):
            return None
        if message.name == ASK_USER_TOOL_NAME and message.status != "error":
            return extract_text_content(message.content)
    return None


def _is_finish_task(call: ToolCall) -> bool:
    return call["name"] == FINISH_TASK_NAME


def review_outcome(
    delegation: Sequence[AnyMessage],
    folded: Sequence[WorkRecord] = (),
    todos: Sequence[Step] = (),
) -> OutcomeReview:
    """Check the declared outcome against this delegation's successful calls and its work list.

    A run that ended asking the user declares nothing: it waits, and its answer continues it. Nor
    does one that ended in plain text, which the finish gate let stop or wound down.
    """
    if (asked := _asked(delegation)) is not None:
        return OutcomeReview(None, None, asked=asked)
    finish = _finish_args(delegation)
    if finish is None:
        return NOT_REVIEWED
    record = _record_of(finish.record, delegation, folded)
    problem = (
        record
        if isinstance(record, str)
        else _unbacked(finish.declared, record, delegation, folded, todos)
    )
    return OutcomeReview(
        finish.declared,
        problem,
        finish.nothing_for_user is True,
        record=record if problem is None and isinstance(record, RunRecord) else None,
    )


def _record_of(
    sent: object, delegation: Sequence[AnyMessage], folded: Sequence[WorkRecord]
) -> RunRecord | str | None:
    """Read the record a task's run ends with, or say what is wrong with it; None outside such a run."""
    if not any(_briefed_with(delegation, tag) for tag in TASK_RUN_TAGS):
        return None if sent is None else _RECORD_OF_NO_TASK
    if sent is None:
        return _NO_RECORD
    try:
        record = RunRecord.model_validate(sent)
    except ValidationError as unreadable:
        errors: list[ErrorDetails] = unreadable.errors()
        return "the record cannot be read: " + "; ".join(
            f"{'.'.join(map(str, error['loc']))}: {error['msg']}" for error in errors
        )
    if record.done and record.check_again:
        return "the record says both done and check_again: a finished task is not looked at again"
    if record.done and record.failed:
        return "the record says both done and failed: a task that failed is not finished"
    if record.done and _briefed_with(delegation, TASK_STAYS_TAG):
        return "this task stays after a run, so its record cannot say done"
    return _left_asleep(delegation, folded, record) or record


def _unbacked(
    declared: OutcomeState | None,
    record: RunRecord | None,
    delegation: Sequence[AnyMessage],
    folded: Sequence[WorkRecord],
    todos: Sequence[Step],
) -> str | None:
    """Name why this delegation's evidence does not back the declared outcome, if it does not.

    A task's run that says it failed claims nothing, so nothing has to back it.
    """
    if declared is None or (record is not None and record.failed):
        return None
    work = _work_done(delegation, folded)
    calls = [w.call for w in work]
    if declared is OutcomeState.DONE and not calls:
        return "done was declared but no work call succeeded"
    if declared is OutcomeState.DONE and (still_open := open_steps(todos)):
        return "done was declared with work-list items still open: " + _named(still_open)
    if (
        declared is OutcomeState.SCHEDULE
        and not (record is not None and record.check_again)
        and not _briefed_with(delegation, TASK_WAKES_AGAIN_TAG)
        and not _briefed_with(delegation, TASK_STAYS_TAG)
        and not any(wakes_later(c) for c in calls)
    ):
        return "schedule was declared but no task of yours was left to wake you"
    if declared is OutcomeState.SUBSCRIBE and not any(
        _leaves(c, OUTCOME_LISTENING_ARGS) for c in calls
    ):
        return "subscribe was declared but no task of yours listens for anything"
    return None


def _named(todos: Sequence[Step]) -> str:
    return "; ".join(todo["content"] for todo in todos)


def _state_evidence(state: State) -> tuple[list[AnyMessage], list[WorkRecord], list[Step]]:
    """Return the running delegation, its folded work records and the run's work list."""
    delegation = current_delegation(state)
    request_id = delegation[0].id if delegation else None
    records: list[WorkRecord] = list(state.get("work_log") or [])
    return (
        delegation,
        [r for r in records if r["request_id"] == request_id],
        list(state.get("todos") or []),
    )


def review_state(state: State) -> OutcomeReview:
    """Review the delegation a thread's state is running, or ended on."""
    return review_outcome(*_state_evidence(state))


def work_calls(state: State) -> list[tuple[ToolCall, str]]:
    """Return the delegation's work calls that ran, folded ones included, each with its result's text."""
    delegation, folded, _ = _state_evidence(state)
    return [
        (work.call, work.result) for work in _work_done(delegation, folded) if not work.held_back
    ]


class SavedResult(NamedTuple):
    """What an earlier identical call returned, whether a fold took it away, and what ran since.

    later_tools are the tools the run's successful calls ran after it: a write among them
    can have changed what the saved result shows.
    """

    result: str
    folded: bool
    later_tools: frozenset[str]
    artifact: object | None = None
    has_media: bool = False


def earlier_result(state: State, name: str, args: dict[str, object]) -> SavedResult | None:
    """Return the latest result this run's identical call came back with; None when none did.

    Calls are compared as the tool they really ran, seen through the execute proxy, and
    as the connected account they ran as.
    """
    delegation, folded, _ = _state_evidence(state)
    wanted = _identity(name, args)
    if _failed_since_its_last_success(delegation, wanted):
        return None
    done = _work_done(delegation, folded)
    for index, work in reversed(list(enumerate(done))):
        call: ToolCall = work.call
        if _identity(call["name"], call["args"]) == wanted:
            later = frozenset(effective_call(w.call)[0] for w in done[index + 1 :])
            return SavedResult(
                work.result,
                folded=index < len(folded),
                later_tools=later,
                artifact=work.artifact,
                has_media=work.has_media,
            )
    return None


def _failed_since_its_last_success(
    delegation: Sequence[AnyMessage], wanted: tuple[str, str, str | None]
) -> bool:
    """Return whether the identical call's latest outcome in the thread is a failure."""
    call_ids: set[str | None] = set()
    for message in delegation:
        if not isinstance(message, AIMessage):
            continue
        call: ToolCall
        for call in message.tool_calls:
            if _identity(call["name"], call["args"]) == wanted:
                call_ids.add(call["id"])
    succeeded = [
        is_successful_work(message)
        for message in delegation
        if isinstance(message, ToolMessage) and message.tool_call_id in call_ids
    ]
    return bool(succeeded) and not succeeded[-1]


def _identity(name: str, args: dict[str, object]) -> tuple[str, str, str | None]:
    """Name a call by the tool it really ran, its arguments and the account it ran as."""
    ran, ran_args = unwrap_execute_call(name, args)
    return ran, call_key(ran_args), execute_call_note(name, args, "account")


def reply_promises_future_work(message: AnyMessage | None) -> bool:
    """Return whether a final reply commits to work that will never happen."""
    if not isinstance(message, AIMessage):
        return False
    text = extract_text_content(message.content).lower()
    return any(marker in text for marker in COMPLETION_PROMISE_MARKERS)


def _says_nothing(reply: AIMessage) -> bool:
    """Return whether a reply only thought: its content then holds a reasoning block and no text."""
    text = extract_text_content(reply.content).strip()
    return not reply.tool_calls and text in ("", EMPTY_MODEL_REPLY)


def finish_gate(state: State) -> str | None:
    """Name why the executor may not end its run here, or None when it may.

    A finish_task is held to its declared outcome; a plain-text stop to its work
    list, its words and the work it did.
    """
    delegation, folded, todos = _state_evidence(state)
    # Not the last message: a finish_task beside actions is judged once their results are in.
    last = next((m for m in reversed(delegation) if isinstance(m, AIMessage)), None)
    finishes = [c for c in last.tool_calls if _is_finish_task(c)] if last is not None else []
    if len(finishes) > 1:
        return "finish_task was called more than once in one turn; call it once, with one outcome"
    if finishes:
        review = review_outcome(delegation, folded, todos)
        has_failed = review.record is not None and review.record.failed is not None
        if review.declared is None and not has_failed:
            return "finish_task declared no valid outcome"
        return review.problem
    return _plain_stop_problem(last, delegation, folded, todos)


def _plain_stop_problem(
    last: AIMessage | None,
    delegation: list[AnyMessage],
    folded: list[WorkRecord],
    todos: list[Step],
) -> str | None:
    """Name why a reply with no finish_task may not end the run; None when it may."""
    if last is not None and _says_nothing(last):
        return "the reply is empty, so the user would hear that the work failed"
    if still_open := open_steps(todos):
        return "work-list items are still open: " + _named(still_open)
    if reply_promises_future_work(last):
        return "the reply promises work that will never run"
    if any(_briefed_with(delegation, tag) for tag in TASK_RUN_TAGS):
        return _NO_RECORD
    if not _work_done(delegation, folded):
        return "no work call succeeded"
    return None
