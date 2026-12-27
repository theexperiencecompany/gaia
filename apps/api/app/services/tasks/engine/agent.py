"""Doing a run's work with GAIA's agent, in the task's own chat."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from app.agents.core.background.executor_runner import end_paused_work, hold_paused_work
from app.agents.core.background.todo_run import (
    ExecutorBusyError,
    FinishedTodoRun,
    PausedTodoRun,
    TodoRunCancelledError,
    TodoRunFailedError,
    TodoRunRequest,
    TodoRunStuckError,
    run_on_executor,
)
from app.agents.tools.execute.effect import reads_only
from app.agents.tools.execute.resolver import resolve_tool
from app.agents.tools.run_record import read_run_record
from app.constants.hil import HIL_EXEMPT_TOOLS
from app.constants.integrations import GMAIL_INTEGRATION_ID
from app.constants.task_work import TaskWakeKind
from app.constants.tasks import (
    CONTINUE_TASK_RUN,
    GOT_STUCK,
    TASK_CHAT_BUSY_WAIT,
    TASK_RUN_LONGEST,
    TASK_RUN_SUMMARY_MAX_CHARS,
    RunCause,
    TaskDelivery,
)
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.conversation_log_models import TodoRun
from app.models.external_ref_models import ExternalRefSource
from app.models.playbook_models import PlaybookDocument
from app.models.task_models import (
    RunResult,
    TaskAnswer,
    TaskDocument,
    TaskEventDocument,
    TaskRunDocument,
    TaskTriggerDocument,
)
from app.models.todo_wake_models import TodoRunWake
from app.models.typed_answer import TypedAnswer
from app.models.workflow_execution_models import RecordedCall, RunEndReason
from app.models.workflow_models import TriggerType
from app.services.conversation_service import get_or_create_task_conversation
from app.services.hil.their_words import words_for_task
from app.services.quiet_hours import message_class
from app.services.tasks.engine.approved import StoppedMidwayError, in_short, notes_of
from app.services.tasks.engine.delivering import as_read, deliver
from app.services.tasks.engine.prompt import brief_run, how_to_end
from app.services.tasks.engine.shortcuts import (
    Replayed,
    replay,
    trusted_playbook,
)
from app.services.tasks.made_files import files_made
from app.services.tasks.state import is_repeating, starts_again
from app.utils.auth_utils import require_owner
from app.utils.general_utils import clip_text
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from shared.py.analytics.context import current_analytics_context

#: What of a user's a task can be about that is in their Gmail.
_IN_GMAIL = (
    ExternalRefSource.GMAIL_THREAD,
    ExternalRefSource.INBOX_DESK,
    ExternalRefSource.MAIL_QUESTION,
)
_WAKES = {RunCause.MANUAL: TaskWakeKind.MANUAL}
_TRIGGER_TYPES = {
    RunCause.MANUAL: TriggerType.MANUAL,
    RunCause.SCHEDULE: TriggerType.SCHEDULE,
}


async def do_with_agent(
    task: TaskDocument, run: TaskRunDocument, events: Sequence[TaskEventDocument]
) -> RunResult | None:
    """Brief the agent on the task and run it; None when it goes on in a later job."""
    triggers = await _triggers(task)
    if run.cause is RunCause.RESUME:
        return await _go_on_with_answer(task, run, events, triggers)
    chat_id, playbook = await _ready(task, run, events, is_repeating(triggers))
    named = _named(task, run, events, triggers)
    already_ran: list[str] = []
    if playbook is not None:
        try:
            replayed = await replay(playbook, task, run, events, named, chat_id)
        except ExecutorBusyError:
            return await _chat_is_busy(run, None)
        except TodoRunCancelledError:
            return await _broke_off(run, chat_id, RunEndReason.STOPPED_BY_USER, "You stopped it")
        if isinstance(replayed, Replayed):
            return await _done(task, replayed.finished, replayed.trace, is_repeating=True)
        already_ran.append(replayed)
    words = "\n\n".join([await brief_run(task, run, events), *already_ran])
    return await _run(task, run, _Brief(words, named, chat_id, is_repeating(triggers)))


@unit_of_work
async def _ready(
    task: TaskDocument, run: TaskRunDocument, events: Sequence[TaskEventDocument], repeats: bool
) -> tuple[str, PlaybookDocument | None]:
    """Return the chat a run works in, made on its first, and the playbook that may do it."""
    chat_id = await get_or_create_task_conversation(task.user_id, task.id, task.title)
    return chat_id, await trusted_playbook(task, run, events) if repeats else None


async def _go_on_with_answer(
    task: TaskDocument,
    run: TaskRunDocument,
    events: Sequence[TaskEventDocument],
    triggers: Sequence[TaskTriggerDocument],
) -> RunResult | None:
    """Hand the user's answers to the run that asked, or to a new one when none did."""
    answers = [TaskAnswer.model_validate(event.payload) for event in events]
    answer, asked_in = answers[0], answers[0].conversation_id
    chat_id = asked_in or await get_or_create_task_conversation(task.user_id, task.id, task.title)
    try:
        notes = "\n\n".join(await notes_of(run, answers))
    except StoppedMidwayError as stopped:
        return await _broke_off(
            run, chat_id, RunEndReason.STOPPED_BY_USER, "You stopped it", str(stopped)
        )
    approved = [each.approved for each in answers if each.approved is not None]
    return await _run(
        task,
        run,
        _Brief(
            words=f"{notes}\n\n{how_to_end(task, triggers)}"
            if asked_in is not None
            else await brief_run(task, run, [], opens_with=answer),
            todo_run=_named(
                task,
                run,
                [],
                triggers,
                approved=in_short(approved) or None,
                answered=answer.answered.words if answer.answered is not None else None,
            ),
            chat_id=chat_id,
            is_repeating=is_repeating(triggers),
            goes_on=asked_in is not None,
            answered=answer.answered,
        ),
    )


async def go_on_with_agent(
    paused: PausedTodoRun,
    task: TaskDocument,
    run: TaskRunDocument,
    _events: object,
) -> RunResult | None:
    """Go on with a run that went past its time slot, from the step it stopped at."""
    return await _run(
        task,
        run,
        _Brief(
            words=paused.task,
            todo_run=paused.todo_run,
            chat_id=paused.conversation_id,
            is_repeating=is_repeating(await _triggers(task)),
            paused=paused,
            answered=paused.answered,
        ),
    )


@dataclass(frozen=True, slots=True)
class _Brief:
    """What the agent is told to do, and the chat it does it in."""

    words: str
    todo_run: TodoRun
    chat_id: str
    is_repeating: bool
    #: The run this one picks up from the step it stopped at.
    paused: PausedTodoRun | None = None
    #: Keep what the chat's last run had in mind.
    goes_on: bool = False
    #: What the user typed to this run.
    answered: TypedAnswer | None = None


async def _run(
    task: TaskDocument,
    run: TaskRunDocument,
    brief: _Brief,
) -> RunResult | None:
    """Run the brief in its chat, and say how it went; None when it goes on in a later job."""
    is_handed_on = False

    async def _hand_on(left: PausedTodoRun) -> None:
        nonlocal is_handed_on
        await _continue_later(left)
        is_handed_on = True

    try:
        finished = await run_on_executor(
            TodoRunRequest(
                user=await require_owner(task.user_id),
                todo_run=brief.todo_run,
                task=brief.words,
                conversation_id=brief.chat_id,
                fresh_thread=brief.paused is None and not brief.goes_on,
                continues=brief.paused,
                apps_read_only=task.reads_only_from_apps,
                integration_ids=_apps_of(task, await _triggers(task)),
                task_run_id=run.id,
                their_words=await words_for_task(task),
                answered=brief.answered,
                on_paused=_hand_on,
            )
        )
    except ExecutorBusyError:
        return await _chat_is_busy(run, brief.paused)
    except TodoRunCancelledError:
        return await _broke_off(run, brief.chat_id, RunEndReason.STOPPED_BY_USER, "You stopped it")
    except TodoRunFailedError as failed:
        why = GOT_STUCK if isinstance(failed, TodoRunStuckError) else None
        return await _broke_off(run, brief.chat_id, RunEndReason.AGENT_ERROR, str(failed), why)
    if is_handed_on:
        return None
    if finished is None:
        return RunResult(
            status="success",
            is_waiting=True,
            summary="Waiting for your approval",
            trace=await read_run_record(run.id),
            conversation_id=brief.chat_id,
        )
    trace = await read_run_record(run.id)
    return await _done(task, finished, trace, is_repeating=brief.is_repeating)


async def _done(
    task: TaskDocument,
    finished: FinishedTodoRun,
    trace: list[RecordedCall],
    *,
    is_repeating: bool,
) -> RunResult:
    """Deliver what a run found and close it as done; one that says it failed is not told before it is given up."""
    record = finished.record
    if record is not None and record.failed is not None:
        return RunResult(
            status="failed",
            end_reason=RunEndReason.AGENT_ERROR,
            changed_something=await _changed(task.user_id, trace),
            summary=record.failed,
            trace=trace,
            conversation_id=finished.conversation_id,
            record=record,
        )
    delivery = await _tell(task, finished, is_repeating=is_repeating)
    chat_id = finished.conversation_id
    return RunResult(
        status="success",
        is_waiting=finished.asked,
        summary=clip_text(finished.result_text.strip(), TASK_RUN_SUMMARY_MAX_CHARS) or None,
        trace=trace,
        conversation_id=chat_id,
        delivery=delivery,
        told=None if delivery is None else await as_read(task.user_id, finished.write_up),
        made=await files_made(task.user_id, chat_id, finished.cards, finished.image),
        record=record,
    )


async def _tell(
    task: TaskDocument, finished: FinishedTodoRun, *, is_repeating: bool
) -> TaskDelivery | None:
    """Deliver by the task as it stands now: the run itself may have changed how it is told."""
    now = await task_repository.get(task.id, user_id=task.user_id)
    return None if now is None else await deliver(now, finished, is_repeating=is_repeating)


async def _chat_is_busy(run: TaskRunDocument, paused: PausedTodoRun | None) -> RunResult | None:
    """Wait for whatever holds the task's chat: a new run starts over later, a paused one goes on later."""
    now = datetime.now(UTC)
    if paused is None:
        return RunResult(
            status="skipped",
            end_reason=RunEndReason.OVERLAPPED,
            changed_something=False,
            summary="Skipped: you were talking to GAIA in this task's chat",
            again_at=now + TASK_CHAT_BUSY_WAIT,
        )
    if now - run.started_at > TASK_RUN_LONGEST:
        await end_paused_work(
            paused.conversation_id, paused.user_id, paused.task_id, paused.paused_stream_id
        )
        raise TodoRunFailedError("its chat stayed busy, so it could never go on")
    await _continue_later(paused, TASK_CHAT_BUSY_WAIT)
    return None


async def _broke_off(
    run: TaskRunDocument, chat_id: str, reason: RunEndReason, error: str, why: str | None = None
) -> RunResult:
    """Close a run that did not finish, saying whether it is safe to try again; why is for the user to read."""
    trace = await read_run_record(run.id)
    return RunResult(
        status="stopped" if reason is RunEndReason.STOPPED_BY_USER else "failed",
        end_reason=reason,
        changed_something=await _changed(run.user_id, trace),
        summary=why,
        error_message=error,
        trace=trace,
        conversation_id=chat_id,
    )


async def _changed(user_id: str, trace: Sequence[RecordedCall]) -> bool:
    """Whether any call the run made could have sent or changed something; GAIA's own plumbing never does."""
    for name in {call.tool_name for call in trace} - HIL_EXEMPT_TOOLS:
        if not await reads_only(await resolve_tool(user_id, name)):
            return True
    return False


async def _continue_later(paused: PausedTodoRun, after: timedelta = timedelta(0)) -> None:
    """Queue the job that goes on with a run, holding its place in the chat until then."""
    await hold_paused_work(paused.conversation_id, paused.task_id, after)
    await enqueue_worker_job(
        await RedisPoolManager.get_pool(), CONTINUE_TASK_RUN, paused, _defer_by=after
    )


async def _triggers(task: TaskDocument) -> list[TaskTriggerDocument]:
    found = await task_trigger_repository.for_tasks(task.user_id, [task.id])
    return found.get(task.id, [])


def _apps_of(task: TaskDocument, triggers: Sequence[TaskTriggerDocument]) -> list[str]:
    """Return the integrations a task is about: its mail's, then those whose events start it.

    Its run opens holding them: 237 of 287 such runs in prod activated Gmail themselves.
    """
    named = [
        GMAIL_INTEGRATION_ID if task.external_ref_source in _IN_GMAIL else None,
        *(trigger.integration_id for trigger in triggers),
    ]
    return list(dict.fromkeys(app for app in named if app is not None))


def _named(
    task: TaskDocument,
    run: TaskRunDocument,
    events: Sequence[TaskEventDocument],
    triggers: Sequence[TaskTriggerDocument],
    *,
    approved: str | None = None,
    answered: str | None = None,
) -> TodoRun:
    """Name the run as its chat shows it: what woke it, and whether it is worth interrupting for."""
    names = {trigger.id: trigger.trigger_name or trigger.kind.value for trigger in triggers}
    woke = sorted({names[event.trigger_id] for event in events if event.trigger_id in names})
    kind = TaskWakeKind.TRIGGER if woke else _WAKES.get(run.cause, TaskWakeKind.SCHEDULE)
    if answered:
        kind = TaskWakeKind.ANSWER
    if approved:
        kind = TaskWakeKind.APPROVAL
    return TodoRun(
        todo_id=task.id,
        run_id=run.id,
        title=task.title,
        trigger_type=TriggerType.TODO_TRIGGER
        if woke
        else _TRIGGER_TYPES.get(run.cause, TriggerType.SCHEDULED_TODO),
        runs_once=not starts_again(triggers),
        wake=TodoRunWake(
            kind=kind,
            trigger_names=woke,
            approval_summary=approved,
            answered=answered,
        ),
        attribution=current_analytics_context().attribution,
        message_class=message_class(any(event.interrupts_because for event in events)),
    )
