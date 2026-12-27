"""A run once a worker has it: taking it, keeping it alive, and closing it exactly once.

Closing settles everything the run held in one transaction: its events, its retry, a start it
gave up, and the tasks that follow it. A worker that dies is found by its lapsed lease.
"""

from datetime import datetime

from app.constants.task_work import (
    MAX_NEXT_CHECK_AHEAD,
    OPEN_STATE_REPAIR_CHECK,
    TaskCompleter,
    WaitingOn,
)
from app.constants.tasks import (
    READ_QUESTION,
    TASK_EVENT_TRIES,
    TASK_RETRY_AFTER,
    TASK_RUN_LEASE,
    TASK_RUN_PICKUP,
    TASK_RUN_SUMMARY_MAX_CHARS,
    TASK_START_BATCH,
    ResultKind,
    RunCause,
    TriggerKind,
    TriggerSetter,
    TriggerStatus,
)
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.memory.user_time import resolve_user_timezone
from app.models.task_ask_models import KeptAsk
from app.models.task_models import (
    RunResult,
    TaskDocument,
    TaskRunDocument,
    TaskRunUpdate,
    TaskTriggerDocument,
    TaskTriggerUpdate,
    TaskUpdate,
)
from app.models.task_record_models import RunRecord, moment_of
from app.models.workflow_execution_models import RunEndReason, RunMode
from app.services.question_service import settle_asked_back, show_with_question
from app.services.scheduler_metrics import (
    ScheduledTaskKind,
    ScheduledTaskOutcome,
    observe_lateness,
    observe_outcome,
)
from app.services.tasks.clocks import spread_offset
from app.services.tasks.engine.arriving import tell_followers
from app.services.tasks.engine.asking import stop_asking
from app.services.tasks.engine.closing import close
from app.services.tasks.engine.failing import owe_the_bad_news, why_it_broke
from app.services.tasks.engine.next_look import gaias_check, look_at
from app.services.tasks.engine.one_by_one import one_by_one
from app.services.tasks.keeping_up import state_changed
from app.services.tasks.record import keep_record
from app.services.tasks.state import has_nothing_left, is_repeating, starts_again
from app.utils.general_utils import clip_text
from shared.py.wide_events import log

#: Runs that go on from one event with a time of its own.
_OWN_TIME = frozenset({RunCause.RESUME, RunCause.WATCH})
#: What the user asked for a number of times: once those are used up, the task is done.
_SAID_HOW_OFTEN = frozenset({TriggerKind.SCHEDULE, TriggerKind.WATCH})


async def begin(run_id: str, now: datetime) -> TaskRunDocument | None:
    """Take a run for this worker; None when another worker has it or it is over."""
    run = await task_run_repository.begin(run_id, now=now, lease_expires_at=now + TASK_RUN_LEASE)
    if run is not None and run.scheduled_for is not None and run.attempt == 1:
        observe_lateness(ScheduledTaskKind.TASK, run.scheduled_for, now)
    return run


async def stay_alive(run_id: str, now: datetime) -> bool:
    """Renew a run's lease; False tells its worker to stop, because the run was closed without it."""
    return await task_run_repository.renew(run_id, now + TASK_RUN_LEASE)


async def hand_over(run_id: str, now: datetime) -> bool:
    """Keep a run open for the job that continues it; False when it was closed meanwhile."""
    return await task_run_repository.renew(run_id, now + TASK_RUN_PICKUP)


@unit_of_work
async def finish(run: TaskRunDocument, result: RunResult, now: datetime) -> bool:
    """Close a run and settle what it held; False when it was already closed."""
    task = await task_repository.lock(run.task_id, user_id=run.user_id)
    if task is None:
        return False
    triggers = (await task_trigger_repository.for_tasks(run.user_id, [run.task_id])).get(
        run.task_id, []
    )
    retry_at = _retry_at(run, result, task, triggers, now)
    end = TaskRunUpdate(
        status=result.status,
        end_reason=result.end_reason,
        # A run that never began is over the moment it started.
        completed_at=run.started_at if result.status == "skipped" else now,
        lease_expires_at=None,
        retry_at=retry_at,
        changed_something=result.changed_something and result.status != "skipped",
        summary=result.summary,
        told=clip_text(result.told, TASK_RUN_SUMMARY_MAX_CHARS) if result.told else None,
        error_message=result.error_message,
        trace=result.trace,
        conversation_id=result.conversation_id,
        delivery=result.delivery,
    )
    if result.run_mode is not None:
        end = end.model_copy(update={"run_mode": result.run_mode})
    if result.is_waiting:
        # Its calls stop where it asked, so no playbook is written from them.
        end = end.model_copy(update={"task_hash": None})
        await show_with_question(task, result.made)
    if await task_run_repository.close(run.id, end) is None:
        return False
    if result.status != "skipped":
        await task_repository.touch(run.task_id)
    if result.status == "skipped":
        await _undo_start(run, task, triggers, result, now)
    else:
        await _settle_events(run, task, result, retry_at, now)
        await settle_asked_back(task.id, task.user_id, is_done=result.status == "success")
        if retry_at is None:
            await owe_the_bad_news(task, run, result, runs_again=starts_again(triggers))
    if run.cause is RunCause.RESUME and task.is_live:
        # What came in while it waited for the user no longer has to wait.
        await task_trigger_repository.wake(
            await task_event_repository.waiting_triggers([task.id]), now
        )
    await _settle_task(run, task, triggers, result, now)
    _count_it(result)
    state_changed(task.user_id)
    return True


@unit_of_work
async def _settle_task(
    run: TaskRunDocument,
    task: TaskDocument,
    triggers: list[TaskTriggerDocument],
    result: RunResult,
    now: datetime,
) -> None:
    """Say what a closed run means for its task: who hears of it, and whether it ends or goes on."""
    if task.completed_at is not None:
        # It was ticked off while this run went on, which may have asked for something since.
        await stop_asking(task, run.id)
    is_over = result.status == "success" and not result.is_waiting
    if task.completed_at is not None or (is_over and is_repeating(triggers)):
        await tell_followers(task.user_id, task.id, run.id, now)
    if result.record is not None:
        await keep_record(task, result.record, now)
    record = result.record
    if task.completed_at is not None:
        return
    if result.ends_task or (record is not None and record.done is not None):
        if await approval_ledger_repository.undelivered_of_task(task.user_id, task.id):
            # Not finished while a mail the user said yes to reached nobody: that waits for them now.
            return
        await close(task, TaskCompleter.SYSTEM if result.ends_task else TaskCompleter.GAIA, now)
        await _leave_to_read(task, result)
    elif record is not None and record.check_again is not None:
        await _look_again_as_said(task, triggers, record, record.check_again, now)
    elif result.status == "success":
        await _plan_what_is_next(task, triggers, now, is_waiting=result.is_waiting)


async def _leave_to_read(task: TaskDocument, result: RunResult) -> None:
    """Have what a finished task made wait under Needs you; a subtask's result is its parent's to use."""
    record = result.record
    if record is None or record.leaves is not ResultKind.READING or record.ready is None:
        return
    if result.told is None or task.parent_id is not None:
        return
    await task_ask_repository.keep(
        KeptAsk(
            task_id=task.id,
            user_id=task.user_id,
            happened=record.ready,
            question=READ_QUESTION,
            result=result.told,
            files=result.made,
        )
    )


@unit_of_work
async def _look_again_as_said(
    task: TaskDocument,
    triggers: list[TaskTriggerDocument],
    record: RunRecord,
    check_again: str,
    now: datetime,
) -> None:
    """Plan the next look a run asked for in its record; one the user switched off meanwhile gets none."""
    if not task.is_live:
        return
    zone = (await resolve_user_timezone(task.user_id)).tzinfo
    at = max(now, min(moment_of(check_again, now, zone), now + MAX_NEXT_CHECK_AHEAD))
    await look_at(task, at, triggers)
    await task_repository.update(
        task.id,
        user_id=task.user_id,
        update=TaskUpdate(waiting_on=record.waits_on, waiting_for=record.waiting_for),
    )


def _count_it(result: RunResult) -> None:
    """Count how the run went; one the user stopped is no failure."""
    if result.status == "skipped":
        return
    outcome = ScheduledTaskOutcome.OK
    if result.status == "stopped":
        outcome = ScheduledTaskOutcome.STOPPED
    if result.end_reason is RunEndReason.INTERRUPTED:
        outcome = ScheduledTaskOutcome.REAPED
    elif result.status == "failed":
        outcome = ScheduledTaskOutcome.FAILED
    observe_outcome(ScheduledTaskKind.TASK, outcome)


def is_safe_to_repeat(run: TaskRunDocument) -> bool:
    """Whether a run that broke off midway may simply be done again; a fixed job checks before it writes."""
    return run.run_mode is RunMode.JOB


async def close_lost(now: datetime) -> int:
    """Close the runs whose worker went quiet; return how many.

    One no worker ever took did nothing, so it is tried again, and so is a fixed job. Any other
    that had begun may have sent or changed something, so it is not.
    """
    quiet = await task_run_repository.lost(now, limit=TASK_START_BATCH)
    return await one_by_one(quiet, _close_if_lost, now)


@unit_of_work
async def _close_if_lost(run: TaskRunDocument, now: datetime) -> bool:
    await task_repository.lock(run.task_id, user_id=run.user_id)
    stored = await task_run_repository.get(run.id, user_id=run.user_id)
    if stored is None or stored.lease_expires_at is None or stored.lease_expires_at >= now:
        return False
    return await finish(
        stored,
        RunResult(
            status="failed",
            end_reason=RunEndReason.INTERRUPTED,
            changed_something=stored.begun_at is not None and not is_safe_to_repeat(stored),
            summary=why_it_broke(RunEndReason.INTERRUPTED),
        ),
        now,
    )


@unit_of_work
async def _plan_what_is_next(
    task: TaskDocument, triggers: list[TaskTriggerDocument], now: datetime, *, is_waiting: bool
) -> None:
    """Finish a task that has nothing left to start it, or plan another look at it.

    Only after a run that went well: one that broke off may have sent something, so it waits for
    the user rather than being done over.
    """
    if not task.is_live or not has_nothing_left(triggers):
        return
    if await task_event_repository.is_anything_waiting(task.id):
        return
    if is_waiting:
        # Its question stays until it is answered, and picks for them before its last day.
        return
    if any(t.kind in _SAID_HOW_OFTEN and t.set_by is TriggerSetter.USER for t in triggers):
        # The user said how often, and that has happened.
        await close(task, TaskCompleter.GAIA, now)
        return
    # The run was told to finish the task or say when to look again, so it forgot. Each look
    # that changes nothing doubles the wait for the next.
    earlier = gaias_check(triggers)
    looks = earlier.fire_count if earlier and task.waiting_on is WaitingOn.UNPLANNED else 0
    await look_at(
        task,
        now
        + min(OPEN_STATE_REPAIR_CHECK * 2**looks, MAX_NEXT_CHECK_AHEAD)
        + spread_offset(task.id),
        triggers,
    )
    await task_repository.update(
        task.id, user_id=task.user_id, update=TaskUpdate(waiting_on=WaitingOn.UNPLANNED)
    )
    log.warning("tasks.left_with_no_next_step", task_id=task.id, looks=looks)


def _retry_at(
    run: TaskRunDocument,
    result: RunResult,
    task: TaskDocument,
    triggers: list[TaskTriggerDocument],
    now: datetime,
) -> datetime | None:
    """Return when a failed run is tried again; None once trying is unsafe, used up or pointless."""
    if result.status != "failed" or result.changed_something or run.cause in _OWN_TIME:
        # An answer or a change that is given back brings its own next time.
        return None
    if result.record is not None and result.record.check_again is not None:
        # It said itself when to look again.
        return None
    if run.attempt > len(TASK_RETRY_AFTER) or not task.is_live:
        return None
    again = now + TASK_RETRY_AFTER[run.attempt - 1]
    repeats = [t.next_fire_at for t in triggers if t.kind is TriggerKind.SCHEDULE]
    # The next scheduled run is a fresh try of its own.
    return None if any(at is not None and at <= again for at in repeats) else again


@unit_of_work
async def _settle_events(
    run: TaskRunDocument,
    task: TaskDocument,
    result: RunResult,
    retry_at: datetime | None,
    now: datetime,
) -> None:
    """Let go of a finished run's events, or hand them on when it failed without touching anything."""
    if result.status == "failed" and not result.changed_something:
        await task_event_repository.give_back(
            run.id, now + TASK_RETRY_AFTER[0], max_tries=TASK_EVENT_TRIES
        )
        waiting = await task_event_repository.waiting_triggers([task.id])
        if waiting and retry_at is None and task.is_live:
            # The run is out of tries but some of its events came late and are not.
            await task_trigger_repository.wake(waiting, now + TASK_RETRY_AFTER[0])
    await task_event_repository.handled(run.id, now)


@unit_of_work
async def _undo_start(
    run: TaskRunDocument,
    task: TaskDocument,
    triggers: list[TaskTriggerDocument],
    result: RunResult,
    now: datetime,
) -> None:
    """Put back what a run that never ran had used up: its events, and a one-time or last start."""
    await task_event_repository.give_back(run.id, result.again_at or now + TASK_RETRY_AFTER[0])
    at = result.again_at if task.is_live else None
    # What a watch saw comes back at its own time; the watch itself never stopped looking.
    started_by = None if run.cause in _OWN_TIME else run.trigger_id
    trigger = next((t for t in triggers if t.id == started_by), None)
    if trigger is not None and trigger.kind is not TriggerKind.SCHEDULE:
        fires = max(trigger.fire_count - 1, 0)
        is_spent = trigger.max_fires is not None and fires >= trigger.max_fires
        await task_trigger_repository.update(
            trigger.id,
            user_id=trigger.user_id,
            update=TaskTriggerUpdate(
                status=TriggerStatus.ENDED if is_spent else TriggerStatus.ACTIVE,
                fire_count=fires,
                next_fire_at=at if trigger.kind is TriggerKind.AT else None,
            ),
        )
    elif trigger is not None and at is not None and result.end_reason is RunEndReason.OVERLAPPED:
        # Its chat was busy for a moment: this time still counts, unless the next comes first.
        if trigger.next_fire_at is not None and at < trigger.next_fire_at:
            await task_trigger_repository.wake([trigger.id], at)
    if at is not None:
        await task_trigger_repository.wake(
            await task_event_repository.waiting_triggers([task.id]), at
        )
