"""An app's event finding the tasks that listen for it, and what each does about it."""

import asyncio
from datetime import datetime, timedelta
import hashlib
import json

from app.constants.integrations import EVENT_ACCOUNT_ID_KEY
from app.constants.notifications import NotificationKind
from app.constants.task_work import THREAD_QUIET_DAYS, TaskCompleter
from app.constants.tasks import TriggerStatus
from app.constants.triggers import GMAIL_THREAD_MAIL_TRIGGER_NAMES
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.app_event_models import AppEvent
from app.models.external_ref_models import ExternalRefSource
from app.models.notification.details_models import TaskNotification
from app.models.notification.notification_models import NotificationSourceEnum, notification_id
from app.models.outbox_models import Owed, TellOwed
from app.models.task_models import (
    TaskDocument,
    TaskTriggerDocument,
    TaskTriggerUpdate,
    TaskUpdate,
)
from app.models.tell_models import Tell, WatchFired
from app.models.trigger_subscription_models import ConditionOperator, SubscriptionAction
from app.services.analytics_service import capture
from app.services.tasks.engine.arriving import Pace, receive
from app.services.tasks.engine.closing import close
from app.services.triggers.condition_matching import conditions_match, resolve_payload_value
from app.services.triggers.trigger_gate import (
    GateBypass,
    GatedJob,
    GateHold,
    GateRun,
    GateSkip,
    automation_text,
    decide_gate,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.catalog.tasks import TaskTriggerFired
from shared.py.analytics.context import analytics_context, worker_context
from shared.py.wide_events import log

#: The subject a listener with a plain cooldown holds off: everything it hears.
_ANYTHING = "*"


async def hear(event: AppEvent, now: datetime) -> int:
    """Offer an event to every trigger that listens for it; return how many acted.

    One trigger that breaks does not keep the event from the others; the failure is raised once
    all have been offered it, so the job tries again, and the key keeps the rest from hearing twice.
    """
    listening = await task_trigger_repository.listening(
        event.trigger_name,
        user_id=event.user_id,
        provider_trigger_id=event.provider_trigger_id,
    )
    wanted = [trigger for trigger in listening if _wants(trigger, event, now)]
    log.set_ns("task_event", heard_by=len(listening), wanted_by=len(wanted))
    with analytics_context(worker_context(Trigger.INTEGRATION_TRIGGER)):
        results = await asyncio.gather(
            *(offer(trigger, event, now) for trigger in wanted), return_exceptions=True
        )
    broken = [result for result in results if isinstance(result, Exception)]
    if broken:
        raise ExceptionGroup(f"{len(broken)} of {len(wanted)} listeners broke", broken)
    return sum(result is True for result in results)


def _wants(trigger: TaskTriggerDocument, event: AppEvent, now: datetime) -> bool:
    """Whether the event is from the instance and account a trigger listens to, and meets its conditions."""
    if (
        trigger.provider_trigger_ids
        and event.provider_trigger_id not in trigger.provider_trigger_ids
    ):
        return False
    if trigger.expires_at is not None and trigger.expires_at <= now:
        return False
    if trigger.account_id is not None and (
        event.payload.get(EVENT_ACCOUNT_ID_KEY) != trigger.account_id
    ):
        return False
    return conditions_match(event.trigger_name, trigger.conditions, event.payload, trigger.match)


async def offer(trigger: TaskTriggerDocument, event: AppEvent, now: datetime) -> bool:
    """Ask a trigger's Only if, then act; False when it was turned away, held off or heard before."""
    # pragma: no mutate start — the database holds a trigger and its task to one user
    task = await task_repository.get(trigger.task_id, user_id=trigger.user_id)
    # pragma: no mutate end
    if task is None:
        return False
    verdict = await decide_gate(
        trigger.gate,
        GatedJob(
            id=trigger.id,
            user_id=trigger.user_id,
            automation=automation_text(task.title, task.body),
            tracked_threads=_threads(task, trigger),
        ),
        trigger_name=event.trigger_name,
        payload=event.payload,
    )
    if isinstance(verdict, GateSkip):
        return False
    acted = await _act(task, trigger, event, verdict, now)
    if acted:
        capture(
            UserId(trigger.user_id),
            TaskTriggerFired(
                trigger_name=event.trigger_name,
                action=trigger.action.value,
                condition_count=len(trigger.conditions),
                final_fire=trigger.max_fires is not None
                and trigger.fire_count + 1 >= trigger.max_fires,
            ),
        )
    return acted


def _threads(task: TaskDocument, trigger: TaskTriggerDocument) -> frozenset[str]:
    """Return the mail threads a task owns or its trigger is pinned to: mail there is a conversation."""
    pinned = {
        str(condition.value)
        for condition in trigger.conditions
        if condition.field_name == "thread_id" and condition.operator is ConditionOperator.EQUALS
    }
    if own := _own_thread(task):
        pinned.add(own)
    return frozenset(pinned)


def _own_thread(task: TaskDocument) -> str | None:
    is_mail = task.external_ref_source is ExternalRefSource.GMAIL_THREAD
    return task.external_ref_id if is_mail else None


@unit_of_work
async def _act(
    task: TaskDocument,
    trigger: TaskTriggerDocument,
    event: AppEvent,
    verdict: GateRun | GateHold | GateBypass,
    now: datetime,
) -> bool:
    """Do what the trigger is for, all or nothing: a repeat it held off by a broken action is free again."""
    if not await _may_fire(trigger, event, now):
        return False
    if (
        event.trigger_name in GMAIL_THREAD_MAIL_TRIGGER_NAMES
        and (thread := _own_thread(task)) is not None
        and resolve_payload_value(event.payload, "thread_id") == thread
    ):
        # New mail gives the thread another week before it is let go.
        await task_repository.update(
            task.id,
            user_id=task.user_id,
            update=TaskUpdate(expires_at=now + timedelta(days=THREAD_QUIET_DAYS)),
        )
    match trigger.action:
        case SubscriptionAction.COMPLETE:
            return await _finish(task, now)
        case SubscriptionAction.NOTIFY:
            return await _tell(task, trigger, event, now)
        case SubscriptionAction.EXECUTE | SubscriptionAction.UNBLOCK:
            return await receive(
                trigger,
                event.key,
                event.payload,
                now,
                Pace(
                    is_urgent=event.is_timed and not isinstance(verdict, GateHold),
                    interrupts_because=verdict.reason if isinstance(verdict, GateBypass) else None,
                    not_before=verdict.until if isinstance(verdict, GateHold) else None,
                ),
            )


async def _may_fire(trigger: TaskTriggerDocument, event: AppEvent, now: datetime) -> bool:
    """Take the slot of what the event is about, when the trigger holds off repeats of one subject."""
    if (repeat := trigger.repeat_cooldown) is not None:
        about = [resolve_payload_value(event.payload, name) for name in repeat.key_fields]
        subject = hashlib.sha256(json.dumps(about, default=str).encode()).hexdigest()
        # The same event again is receive()'s to turn away, not a repeat of its subject.
        return await task_trigger_repository.hold_off(
            trigger.id, subject, now, timedelta(seconds=repeat.seconds)
        )
    if trigger.action is SubscriptionAction.NOTIFY and trigger.cooldown_seconds:
        return await task_trigger_repository.hold_off(
            trigger.id, _ANYTHING, now, timedelta(seconds=trigger.cooldown_seconds)
        )
    return True


async def _finish(task: TaskDocument, now: datetime) -> bool:
    """Mark the task done, because the event is what it was waiting for."""
    stored = await task_repository.lock(task.id, user_id=task.user_id)
    if stored is None or stored.completed_at is not None:
        return False
    await close(stored, TaskCompleter.TRIGGER, now)
    return True


@unit_of_work
async def _tell(
    task: TaskDocument, trigger: TaskTriggerDocument, event: AppEvent, now: datetime
) -> bool:
    """Say it happened, without a run; the message is keyed by the event, so it is said once."""
    fires = trigger.fire_count + 1
    is_spent = trigger.max_fires is not None and fires >= trigger.max_fires
    await task_trigger_repository.update(
        trigger.id,
        user_id=trigger.user_id,
        update=TaskTriggerUpdate(
            fire_count=fires,
            last_event_at=now,
            status=TriggerStatus.ENDED if is_spent else TriggerStatus.ACTIVE,
        ),
    )
    said = Tell(
        id=notification_id(task.user_id, "task_event", f"{trigger.id}:{event.key}"),
        user_id=task.user_id,
        facts=(WatchFired(task=task.title),),
        source=NotificationSourceEnum.TODO_TRIGGER,
        details=TaskNotification(kind=NotificationKind.TASK, task_id=task.id),
    )
    await outbox_repository.add(
        [Owed(payload=TellOwed(tell=said), key=said.id)], user_id=task.user_id
    )
    return True
