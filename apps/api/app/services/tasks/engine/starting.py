"""Starting runs: one scan finds what is due, and each start is one transaction.

A start locks its task, checks it is still due, moves the trigger's clock on, writes the run and
owes the worker its job, all together. Two schedulers, a crash between any two steps or a time
moved a moment ago can therefore neither start a run twice nor lose one.
"""

from dataclasses import dataclass
from datetime import datetime

from app.constants.tasks import (
    EVENT_KINDS,
    TASK_APPROVALS_AT_ONCE,
    TASK_CHAT_BUSY_WAIT,
    TASK_RUN_EVENTS_MAX,
    TASK_RUN_PICKUP,
    TASK_START_BATCH,
    RunCause,
    TaskAssignee,
    TaskDelivery,
    TriggerKind,
    TriggerSetter,
    TriggerStatus,
)
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.outbox_models import Owed, TaskRunStart
from app.models.task_models import (
    DueTrigger,
    TaskAnswer,
    TaskDocument,
    TaskEventDocument,
    TaskRunDocument,
    TaskTriggerDocument,
    TaskTriggerUpdate,
)
from app.models.workflow_execution_models import RunEndReason
from app.services.system_workflows.registry import behaviour_of
from app.services.tasks.clocks import next_time
from app.services.tasks.engine.one_by_one import one_by_one
from app.services.tasks.engine.reminding import ring
from app.services.tasks.errors import rule_broken, task_not_found
from app.services.tasks.keeping_up import count, state_changed
from app.services.tasks.listeners import let_go
from shared.py.analytics.catalog.tasks import TaskRan
from shared.py.ids import new_object_id

_CAUSES = {
    TriggerKind.AT: RunCause.SCHEDULE,
    TriggerKind.SCHEDULE: RunCause.SCHEDULE,
    TriggerKind.EVENT: RunCause.EVENT,
    TriggerKind.WEBHOOK: RunCause.WEBHOOK,
    TriggerKind.TASK: RunCause.TASK,
}


@dataclass(frozen=True, slots=True)
class _Start:
    """Why a run starts: what fired it, the failed run it tries again, or the answers it goes on with."""

    cause: RunCause
    trigger: TaskTriggerDocument | None = None
    scheduled_for: datetime | None = None
    retry_of: TaskRunDocument | None = None
    answers: tuple[TaskEventDocument, ...] = ()


async def start_due(now: datetime) -> int:
    """Start everything whose time has come: answers first, then triggers, then retries. Return how many."""
    answers = await task_event_repository.due_answers(now, limit=TASK_START_BATCH)
    started = await one_by_one(answers, _start_answer, now)
    triggers = await task_trigger_repository.due(now, limit=TASK_START_BATCH)
    started += await one_by_one(triggers, _start_trigger, now)
    failed = await task_run_repository.due_retries(now, limit=TASK_START_BATCH)
    return started + await one_by_one(failed, _start_retry, now)


@unit_of_work
async def run_now(user_id: str, task_id: str, now: datetime) -> TaskRunDocument:
    """Start a task because the user asked, taking along any events already waiting.

    One that failed over an answer, or had no AI usage left for it, goes on with that, so what they
    already said yes to is not asked again.
    """
    task = await task_repository.lock(task_id, user_id=user_id)
    if task is None:
        raise task_not_found(task_id)
    if task.assignee is not TaskAssignee.GAIA:
        raise rule_broken("Only GAIA's tasks can run")
    if task.completed_at is not None:
        raise rule_broken("This task is done. Reopen it to run it again")
    if await task_run_repository.live(task_id) is not None:
        raise rule_broken("It's already running")
    left = await task_event_repository.oldest_given_back(task_id, now + TASK_CHAT_BUSY_WAIT)
    if left is not None:
        return await _go_on_with(task, left, now)
    triggers = (await task_trigger_repository.for_tasks(user_id, [task_id])).get(task_id, [])
    for trigger in triggers:
        # Started early, a one-off's date is now; a look GAIA planned stands until the run plans another.
        is_its_date = trigger.kind is TriggerKind.AT and trigger.set_by is TriggerSetter.USER
        if is_its_date and trigger.next_fire_at is not None:
            fired = _moved_on(trigger, None, now, is_missed=False)
            await task_trigger_repository.update(
                trigger.id, user_id=user_id, update=fired.model_copy(update={"run_at": now})
            )
    return await _open(task, _Start(RunCause.MANUAL), now)


@unit_of_work
async def _start_answer(answer: TaskEventDocument, now: datetime) -> bool:
    """Start the run an answer continues; False when the task is busy or another scheduler was first."""
    task = await task_repository.lock(answer.task_id, user_id=answer.user_id)
    stored = await task_event_repository.get(answer.id, user_id=answer.user_id)
    if task is None or stored is None or stored.run_id is not None or stored.handled_at is not None:
        return False
    if await task_run_repository.live(task.id) is not None:
        return False
    if task.id in await approval_ledger_repository.answered_tasks(task.user_id):
        # One yes to many calls is kept call by call: the run waits for the last, and takes them all.
        return False
    await _go_on_with(task, stored, now)
    return True


@unit_of_work
async def _go_on_with(
    task: TaskDocument, answer: TaskEventDocument, now: datetime
) -> TaskRunDocument:
    """Start the run an answer, or a change a watch saw, is for."""
    trigger = (
        await task_trigger_repository.get(answer.trigger_id, user_id=task.user_id)
        if answer.trigger_id is not None
        else None
    )
    cause = RunCause.RESUME if trigger is None else RunCause.WATCH
    answers = (answer,) if trigger is not None else await _given_together(answer)
    return await _open(task, _Start(cause, trigger=trigger, answers=answers), now)


async def _given_together(first: TaskEventDocument) -> tuple[TaskEventDocument, ...]:
    """Return an answer with every other one its run can go on with, so one yes to many calls is one run."""
    said = TaskAnswer.model_validate(first.payload)
    waiting = await task_event_repository.waiting_answers(
        first.task_id, limit=TASK_APPROVALS_AT_ONCE
    )
    return (
        first,
        *(
            each
            for each in waiting
            if each.id != first.id and TaskAnswer.model_validate(each.payload).goes_with(said)
        ),
    )


@unit_of_work
async def _start_trigger(due: DueTrigger, now: datetime) -> bool:
    """Start one due trigger's run; False when it is no longer due or its task is busy."""
    task = await task_repository.lock(due.task_id, user_id=due.user_id)
    trigger = await task_trigger_repository.get(due.id, user_id=due.user_id)
    if task is None or trigger is None or trigger.next_fire_at is None:
        return False
    if trigger.next_fire_at > now:
        return False
    if task.assignee is TaskAssignee.USER:
        await _come_round(task, trigger, due.timezone, now)
        return False
    is_busy = await task_run_repository.live(task.id) is not None
    if is_busy and trigger.kind is not TriggerKind.SCHEDULE:
        return False
    occurrence = None if trigger.kind in EVENT_KINDS else trigger.next_fire_at
    moved = _moved_on(trigger, due.timezone, now, is_busy)
    await task_trigger_repository.update(trigger.id, user_id=trigger.user_id, update=moved)
    if moved.status is TriggerStatus.ENDED:
        await let_go([trigger])
    if is_busy:
        await _write_missed(task, trigger, now)
        return False
    start = _Start(_CAUSES[trigger.kind], trigger=trigger, scheduled_for=occurrence)
    await _open(task, start, now)
    return True


@unit_of_work
async def _come_round(
    task: TaskDocument, trigger: TaskTriggerDocument, timezone: str | None, now: datetime
) -> None:
    """Bring the user's own repeating to-do round again, ringing unless they already did it for today."""
    due_at = trigger.next_fire_at or now
    await task_trigger_repository.update(
        trigger.id,
        user_id=trigger.user_id,
        update=_moved_on(trigger, timezone, now, is_missed=False),
    )
    is_ticked = task.done_until is not None and task.done_until > now
    if not is_ticked and task.delivery is TaskDelivery.NOW:
        await ring(task, due_at, now)


@unit_of_work
async def _start_retry(failed: TaskRunDocument, now: datetime) -> bool:
    """Try a failed run again; False when something newer already ran."""
    task = await task_repository.lock(failed.task_id, user_id=failed.user_id)
    stored = await task_run_repository.get(failed.id, user_id=failed.user_id)
    if task is None or stored is None or stored.retry_at is None:
        return False
    if await task_run_repository.live(task.id) is not None:
        return False
    await _open(task, _Start(stored.cause, retry_of=stored), now)
    return True


@unit_of_work
async def _open(
    task: TaskDocument,
    start: _Start,
    now: datetime,
) -> TaskRunDocument:
    """Write a live run holding every waiting event, and owe a worker its job."""
    trigger, retry_of = start.trigger, start.retry_of
    await task_run_repository.drop_retry(task.id)
    run = await task_run_repository.create(
        TaskRunDocument(
            id=new_object_id(),
            user_id=task.user_id,
            task_id=task.id,
            trigger_id=retry_of.trigger_id if retry_of else trigger.id if trigger else None,
            cause=start.cause,
            status="running",
            scheduled_for=retry_of.scheduled_for if retry_of else start.scheduled_for,
            started_at=now,
            lease_expires_at=now + TASK_RUN_PICKUP,
            attempt=retry_of.attempt + 1 if retry_of else 1,
            retry_of_id=retry_of.id if retry_of else None,
        )
    )
    state_changed(task.user_id)
    count(
        task.user_id, TaskRan(trigger_type=start.cause.value, is_system=task.system_key is not None)
    )
    if start.answers:
        await task_event_repository.take_answers([each.id for each in start.answers], run.id)
    else:
        await task_event_repository.take(task.id, run.id, limit=TASK_RUN_EVENTS_MAX)
        await task_trigger_repository.settle_events(task.id)
        if task.is_live:
            # More than one run can read: the rest go to the run after this one.
            await task_trigger_repository.wake(
                await task_event_repository.waiting_triggers([task.id]), now
            )
    await outbox_repository.add(
        [
            Owed(
                payload=TaskRunStart(run_id=run.id, queue=behaviour_of(task.system_key).queue),
                key=run.id,
            )
        ],
        user_id=task.user_id,
    )
    return run


async def _write_missed(task: TaskDocument, trigger: TaskTriggerDocument, now: datetime) -> None:
    """Record a repeat that came round while the last one was still running."""
    await task_run_repository.create(
        TaskRunDocument(
            id=new_object_id(),
            user_id=task.user_id,
            task_id=task.id,
            trigger_id=trigger.id,
            cause=RunCause.SCHEDULE,
            status="skipped",
            end_reason=RunEndReason.OVERLAPPED,
            scheduled_for=trigger.next_fire_at,
            started_at=now,
            completed_at=now,
            changed_something=False,
        )
    )


def _moved_on(
    trigger: TaskTriggerDocument, timezone: str | None, now: datetime, is_missed: bool
) -> TaskTriggerUpdate:
    """Return where a trigger stands once it has fired: its next time, or its end."""
    fires = trigger.fire_count + (not is_missed)
    upcoming = (
        next_time(trigger.cron, timezone, now, trigger.weeks) if trigger.cron is not None else None
    )
    is_spent = (
        trigger.kind is TriggerKind.AT
        or (trigger.max_fires is not None and fires >= trigger.max_fires)
        or (
            trigger.expires_at is not None
            and trigger.expires_at <= (upcoming if upcoming is not None else now)
        )
    )
    return TaskTriggerUpdate(
        fire_count=fires,
        next_fire_at=None if is_spent else upcoming,
        status=TriggerStatus.ENDED if is_spent else TriggerStatus.ACTIVE,
    )
