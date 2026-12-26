"""Whether a task's last run did not work, and what GAIA does about it, read from what the engine has planned."""

from collections.abc import Sequence
from datetime import datetime

from app.constants.tasks import (
    EVENT_KINDS,
    AfterFailure,
    TriggerKind,
    TriggerSetter,
    TriggerStatus,
)
from app.models.task_models import LatestRun, TaskDocument, TaskTriggerDocument
from app.schemas.tasks import TaskFailure

_FAILED = "failed"
#: A watch keeps looking at its own times, but the task only starts when it sees something.
_HAPPENS = EVENT_KINDS | {TriggerKind.WATCH}


def failure_of(
    task: TaskDocument,
    triggers: Sequence[TaskTriggerDocument],
    run: LatestRun | None,
    given_back_at: datetime | None,
) -> TaskFailure | None:
    """Return why a task's newest run did not work and what comes next; None when it worked, or is off or over."""
    if run is None or run.status != _FAILED or not task.is_live:
        return None
    after, at = _next(triggers, run, given_back_at)
    return TaskFailure(
        run_id=run.id,
        at=run.completed_at or run.started_at,
        why=run.summary,
        after=after,
        after_at=at,
        may_be_half_done=run.changed_something,
        is_unseen=run.id != task.seen_run_id,
    )


def _next(
    triggers: Sequence[TaskTriggerDocument], run: LatestRun, given_back_at: datetime | None
) -> tuple[AfterFailure, datetime | None]:
    """Return what the engine has planned soonest: another try, the task's own next time, or nothing."""
    active = [trigger for trigger in triggers if trigger.status is TriggerStatus.ACTIVE]
    planned = [
        (AfterFailure.TRIES_AGAIN, run.retry_at),
        (AfterFailure.TRIES_AGAIN, given_back_at),
        *(
            (_said_of(trigger), trigger.next_fire_at)
            for trigger in active
            if trigger.kind is not TriggerKind.WATCH
        ),
    ]
    timed = [(at, after) for after, at in planned if at is not None]
    if timed:
        at, after = min(timed)
        return after, at
    if any(trigger.kind in _HAPPENS for trigger in active):
        return AfterFailure.WHEN_IT_HAPPENS, None
    return AfterFailure.STOPPED, None


def _said_of(trigger: TaskTriggerDocument) -> AfterFailure:
    """Name what a start with a time is: the user's own is the task coming round, any other is GAIA going on."""
    is_theirs = trigger.set_by is TriggerSetter.USER and trigger.kind not in EVENT_KINDS
    return AfterFailure.COMES_ROUND if is_theirs else AfterFailure.TRIES_AGAIN
