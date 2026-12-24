"""Putting off a reminder that just rang: it rings again a while later, once for each time it rang."""

from datetime import UTC, datetime

from app.constants.notifications import NotificationKind
from app.constants.tasks import REMINDER_SNOOZE, TaskAssignee
from app.db.repositories.notifications import notification_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.notification.details_models import TaskNotification
from app.models.notification.notification_models import NotificationRecord
from app.models.task_models import TaskDocument
from app.services.tasks.engine.telling import move, reminder_notice_id
from app.services.tasks.errors import reminder_not_rung
from app.services.tasks.keeping_up import count, words_changed
from app.services.tasks.state import is_repeating
from app.utils.timezone import Timezone
from shared.py.analytics.catalog.tasks import TaskReminderSnoozed
from shared.py.ids import object_id_from


@unit_of_work
async def snooze(user_id: str, task_id: str, notification_id: str, timezone: str) -> str:
    """Have a reminder ring again later and return the task that will, the same one however often it is asked.

    One that repeats keeps its schedule, so its extra ring is a reminder of its own.
    """
    task = await task_repository.lock(task_id, user_id=user_id)
    # pragma: no mutate start — the database holds a notice and its task to one user
    rang = await notification_repository.get_for_user(notification_id, user_id)
    # pragma: no mutate end
    if task is None or rang is None or not _is_ring_of(rang, task):
        raise reminder_not_rung(task_id)
    later = datetime.now(UTC) + REMINDER_SNOOZE
    triggers = await task_trigger_repository.for_tasks(user_id, [task.id])
    if is_repeating(triggers.get(task.id, [])):
        again_id = object_id_from(notification_id, rang.created_at)
        # pragma: no mutate start — the id is this ring's own, whoever asks
        earlier = await task_repository.get(again_id, user_id=user_id)
        # pragma: no mutate end
        if earlier is None:
            await task_repository.create(_once_more(task, again_id, later, timezone))
            count(user_id, TaskReminderSnoozed())
            words_changed(user_id, again_id)
        return again_id
    if not task.is_live:
        raise reminder_not_rung(task_id)
    if task.reminded_at is not None and notification_id in {
        reminder_notice_id(task, task.reminded_at, is_follow_up=late) for late in (False, True)
    }:
        await move(task, later)
        count(user_id, TaskReminderSnoozed())
    return task.id


def _is_ring_of(rang: NotificationRecord, task: TaskDocument) -> bool:
    about = rang.original_request.details
    return (
        isinstance(about, TaskNotification)
        and about.kind is NotificationKind.REMINDER
        and about.task_id == task.id
    )


def _once_more(task: TaskDocument, again_id: str, later: datetime, timezone: str) -> TaskDocument:
    """Return a reminder in the same words for one time."""
    local = later.astimezone(Timezone.parse_strict(timezone).tzinfo).replace(
        second=0, microsecond=0
    )
    return TaskDocument(
        id=again_id,
        user_id=task.user_id,
        assignee=TaskAssignee.USER,
        title=task.title,
        body=task.body,
        is_reminder=True,
        due_on=local.date(),
        due_time=local.time(),
        due_timezone=timezone,
        delivery_channel=task.delivery_channel,
        origin=task.origin,
        source_conversation_id=task.source_conversation_id,
    )
