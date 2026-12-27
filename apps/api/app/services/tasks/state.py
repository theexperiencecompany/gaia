"""Where a task stands, worked out from what is stored; no column ever repeats it."""

from collections.abc import Collection, Sequence
from datetime import datetime
from operator import itemgetter
from typing import Final

from app.constants.tasks import (
    EVENT_KINDS,
    TIDY_EVERY,
    WATCH_BLIND_GRACE,
    TaskAssignee,
    TaskDelivery,
    TaskNeed,
    TaskState,
    TriggerKind,
    TriggerSetter,
    TriggerStatus,
)
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import (
    LatestRun,
    TaskApp,
    TaskAsk,
    TaskDocument,
    TaskTriggerDocument,
    TaskWatch,
)

#: Kinds that start a task again and again, so it never finishes by itself.
_STANDING = frozenset({TriggerKind.SCHEDULE, TriggerKind.EVENT, TriggerKind.WEBHOOK})
RUNNING = "running"


def is_repeating(triggers: Sequence[TaskTriggerDocument]) -> bool:
    """Whether the user asked for it again and again, on a clock or whenever something happens."""
    return any(t.set_by is TriggerSetter.USER and t.kind in _STANDING for t in triggers)


def starts_again(triggers: Collection[TaskTriggerDocument]) -> bool:
    """Whether something is sure to start the task again: a repeat, a watch, or a listener with no end."""
    return any(
        trigger.status is TriggerStatus.ACTIVE
        and (
            trigger.kind in (TriggerKind.SCHEDULE, TriggerKind.WATCH)
            or (
                trigger.kind in EVENT_KINDS
                and trigger.max_fires is None
                and (trigger.expires_at is None or trigger.set_by is TriggerSetter.USER)
            )
        )
        for trigger in triggers
    )


def has_nothing_left(triggers: Collection[TaskTriggerDocument]) -> bool:
    """Whether everything that could start the task is used up; one only the user starts never had any."""
    return bool(triggers) and all(trigger.status is TriggerStatus.ENDED for trigger in triggers)


def state_of(
    task: TaskDocument,
    triggers: Sequence[TaskTriggerDocument],
    run: LatestRun | None,
    now: datetime,
    *,
    is_held: bool,
    is_answered: bool = False,
) -> TaskState:
    """Say where a task stands; the first line that fits wins. One just answered is GAIA's to go on with.

    is_held: something on it waits for the user, now or once what they put off comes back, or for AI
    usage to go on with what they answered.
    """
    if task.completed_at is not None or (task.done_until is not None and task.done_until > now):
        return TaskState.DONE
    if task.paused_at is not None:
        return TaskState.PAUSED
    if task.assignee is TaskAssignee.USER:
        return TaskState.OPEN
    is_under_way = run is not None and run.status == RUNNING
    if is_under_way or (is_answered and not is_held):
        return TaskState.RUNNING
    if is_held or task.waiting_on is not None:
        return TaskState.WAITING
    if is_repeating(triggers):
        return TaskState.STANDING
    live = {t.kind for t in triggers if t.status is not TriggerStatus.ENDED}
    if live & {TriggerKind.WATCH, TriggerKind.TASK, TriggerKind.EVENT}:
        return TaskState.WAITING
    return TaskState.SCHEDULED if TriggerKind.AT in live else TaskState.ON_DEMAND


def closes_at(task: TaskDocument) -> datetime | None:
    """Return when GAIA closes a task nobody touches; None when it did not ask, or somebody acted on it since."""
    asked = task.tidy_asked_at
    if asked is None or task.completed_at is not None or task.activity_at > asked:
        return None
    return asked + TIDY_EVERY


#: What waits for an app the user has to sign in to.
APP_NEEDS: Final = frozenset({TaskNeed.CONNECT, TaskNeed.RECONNECT})


def need_of(
    task: TaskDocument,
    triggers: Sequence[TaskTriggerDocument],
    apps: Sequence[TaskApp],
    ask: TaskAsk | None,
    now: datetime,
) -> TaskNeed | None:
    """Say what a task needs from the user, if anything. One they switched off or finished asks for nothing."""
    if task.completed_at is not None:
        return ask.kind if ask is not None and ask.kind is TaskNeed.READ else None
    if task.paused_at is not None and task.pause_reason is None:
        return None
    if ask is not None:
        return ask.kind
    blind = (t.watch.blind_since for t in triggers if t.watch is not None)
    if any(since is not None and now - since >= WATCH_BLIND_GRACE for since in blind):
        return TaskNeed.BLIND
    if any(t.kind is TriggerKind.TASK and t.after_task_id is None for t in triggers):
        return TaskNeed.BROKEN_LINK
    missing = [app for app in apps if not app.is_connected]
    is_deaf = any(
        t.kind is TriggerKind.EVENT and t.status is TriggerStatus.PAUSED for t in triggers
    )
    if (
        is_deaf
        or task.pause_reason is DeactivationReason.INTEGRATION_EXPIRED
        or any(app.is_expired for app in missing)
    ):
        return TaskNeed.RECONNECT
    if missing or task.pause_reason is DeactivationReason.INTEGRATION_NEVER_CONNECTED:
        return TaskNeed.CONNECT
    return None


def longest_blind(
    triggers: Sequence[TaskTriggerDocument],
) -> tuple[TaskTriggerDocument, TaskWatch] | None:
    """Return the watch that has not seen its source for the longest; None when all can."""
    blind = [
        (trigger.watch.blind_since, trigger, trigger.watch)
        for trigger in triggers
        if trigger.watch is not None and trigger.watch.blind_since is not None
    ]
    if not blind:
        return None
    _, trigger, watch = min(blind, key=itemgetter(0))
    return trigger, watch


def delivery_of(task: TaskDocument, triggers: Sequence[TaskTriggerDocument]) -> TaskDelivery | None:
    """How the user hears about it: None for a to-do with no date, the brief for a date with no time."""
    if task.assignee is TaskAssignee.GAIA:
        return task.delivery
    if is_repeating(triggers):
        return task.delivery
    if task.due_on is None:
        return None
    if task.delivery is TaskDelivery.NOW and task.due_time is None:
        return TaskDelivery.BRIEF
    return task.delivery
