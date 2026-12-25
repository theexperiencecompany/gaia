"""What the user hears about a reminder: their own words when it rings, one message of GAIA's if ignored."""

from datetime import UTC, datetime
from typing import Literal

from pydantic import AwareDatetime, BaseModel, Field

from app.agents.llm.client import StructuredCallOptions, ainvoke_structured, metered_config
from app.agents.prompts.task_prompts import IGNORED_REMINDER_PROMPT
from app.constants.notifications import NotificationKind, ProactiveMessageClass
from app.constants.tasks import REMINDER_REPLIES_READ
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.repositories.users import user_repository
from app.decorators.entitlements import capture_paywall_block, is_paid
from app.models.notification.details_models import TaskNotification
from app.models.notification.notification_models import (
    NotificationContent,
    NotificationRequest,
    NotificationSourceEnum,
    notification_id,
)
from app.models.outbox_models import TaskReminder
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import TaskDocument
from app.schemas.tasks import DueInput, TaskUpdateRequest
from app.services.account_deletion.lock import is_being_deleted
from app.services.analytics_service import capture
from app.services.delivery.chat_channel import ProactiveTarget, proactive_destination
from app.services.hil.utils import untrusted_fence
from app.services.notification_service import notification_service
from app.services.scheduler_metrics import (
    ScheduledTaskKind,
    ScheduledTaskOutcome,
    observe_outcome,
)
from app.services.tasks import writing
from app.services.tasks.engine.channels import named_channels
from app.services.tasks.engine.pausing import pause_for
from app.services.tasks.state import is_repeating
from app.utils.timezone import Timezone
from shared.py.analytics import UserId
from shared.py.analytics.catalog.tasks import TaskReminderRang
from shared.py.wide_events import log

#: The surface a reminder stopped by the paywall is counted under.
PAYWALL_FEATURE_REMINDER = "reminder"


class IgnoredReminder(BaseModel):
    """What the chat since a reminder rang says about it, and the message if it is still open."""

    verdict: Literal["done", "later", "still_open"] = Field(
        description="done: they said they did it or no longer need it. later: they asked for another time."
    )
    later_at: AwareDatetime | None = Field(
        description="For later: when to ring again, with its UTC offset. Otherwise null."
    )
    message: str | None = Field(
        description="For still_open: one short, natural line to send. Otherwise null."
    )


async def remind(owed: TaskReminder) -> None:
    """Send what a reminder owes, and count whether it could be sent."""
    try:
        is_sent = await _remind(owed)
    except Exception:
        observe_outcome(ScheduledTaskKind.REMINDER, ScheduledTaskOutcome.FAILED)
        raise
    if is_sent:
        observe_outcome(ScheduledTaskKind.REMINDER, ScheduledTaskOutcome.OK)


async def _remind(owed: TaskReminder) -> bool:
    """Say it, unless it was ticked, moved or switched off since it was marked, or its owner is leaving."""
    task = await task_repository.get(owed.task_id, user_id=owed.user_id)
    if task is None or not task.is_live or task.reminded_at != owed.rang_at:
        return False
    if await is_being_deleted(task.user_id):
        return False
    if not await is_paid(task.user_id):
        capture_paywall_block(task.user_id, PAYWALL_FEATURE_REMINDER)
        await pause_for(task, DeactivationReason.SUBSCRIPTION_LAPSED, datetime.now(UTC))
        return False
    if owed.is_follow_up:
        await _follow_up(task, owed)
        return True
    target = await _send(
        task,
        owed,
        "\n".join(part for part in (task.title, task.body) if part),
        # The user chose this time: quiet hours do not hold it.
        ProactiveMessageClass.USER_TIMED,
        card=task.body or await _when_it_rang(owed),
    )
    capture(
        UserId(task.user_id),
        TaskReminderRang(task_id=task.id, **proactive_destination(target)),
    )
    return True


async def _when_it_rang(owed: TaskReminder) -> str:
    """Say what the card is when the reminder has no words but its title, which the card shows already."""
    user = await user_repository.get(owed.user_id)
    zone = Timezone.parse_strict(user.timezone if user is not None else None)
    return f"Reminder for {zone.format(owed.rang_at, '%I:%M %p')}"


async def _follow_up(task: TaskDocument, owed: TaskReminder) -> None:
    """Read what the user said since it rang: tick it, move it, or ask once more."""
    user = await user_repository.get(task.user_id)
    timezone = (user.timezone if user is not None else None) or Timezone.utc().value
    read = await _read_the_chat(task, owed.rang_at, timezone)
    log.set(reminder_follow_up={"task_id": task.id, "verdict": read.verdict})
    if read.verdict == "done":
        await writing.update_task(task.user_id, task.id, TaskUpdateRequest(is_done=True), timezone)
        return
    if read.verdict == "later":
        await move(task, read.later_at)
        return
    if read.message is None or not read.message.strip():
        raise ValueError(f"the follow-up to reminder {task.id} came back with no message")
    await _send(task, owed, read.message.strip(), ProactiveMessageClass.ROUTINE)


async def _read_the_chat(task: TaskDocument, rang_at: datetime, timezone: str) -> IgnoredReminder:
    said = await conversation_repository.said_since(
        task.user_id, rang_at, limit=REMINDER_REPLIES_READ
    )
    zone = Timezone.parse_strict(timezone)
    return await ainvoke_structured(
        IgnoredReminder,
        IGNORED_REMINDER_PROMPT.format(
            fence=untrusted_fence(),
            title=task.title,
            details=task.body or "(none)",
            rang_at=zone.format(rang_at, "%a %d %b, %H:%M"),
            now=datetime.now(zone.tzinfo).isoformat(timespec="minutes"),
            said="\n".join(f"- {line}" for line in said) or "(nothing)",
        ),
        label="task_reminder_follow_up",
        config=metered_config(task.user_id),
        options=StructuredCallOptions(schema_held=True),
    )


async def move(task: TaskDocument, later_at: datetime | None) -> None:
    """Move a one-time reminder to the time asked for; one that repeats just comes round again."""
    triggers = await task_trigger_repository.for_tasks(task.user_id, [task.id])
    if is_repeating(triggers.get(task.id, [])):
        return
    zone = task.due_timezone
    if zone is None or later_at is None or later_at <= datetime.now(UTC):
        raise ValueError(f"reminder {task.id} was to move, but not to a time still ahead")
    local = later_at.astimezone(Timezone.parse_strict(zone).tzinfo)
    await writing.update_task(
        task.user_id,
        task.id,
        TaskUpdateRequest(
            due=DueInput(on=local.date(), time=local.time().replace(second=0, microsecond=0))
        ),
        zone,
    )


def reminder_notice_id(task: TaskDocument, rang_at: datetime, *, is_follow_up: bool) -> str:
    """Return the id of the notification one ring of a reminder is, or its follow-up is."""
    kind = "follow_up" if is_follow_up else "ring"
    return notification_id(task.user_id, "task_reminder", f"{task.id}:{rang_at.isoformat()}:{kind}")


async def _send(
    task: TaskDocument,
    owed: TaskReminder,
    message: str,
    message_class: ProactiveMessageClass,
    card: str | None = None,
) -> ProactiveTarget | None:
    """Send a reminder's message, card being what the app shows under its title.

    Its id is this ring's, so an attempt made again sends nothing twice.
    """
    notified = await notification_service.notify(
        NotificationRequest(
            id=reminder_notice_id(task, owed.rang_at, is_follow_up=owed.is_follow_up),
            user_id=task.user_id,
            source=NotificationSourceEnum.AI_REMINDER,
            priority=1,
            content=NotificationContent(title=task.title, body=card or message),
            details=TaskNotification(kind=NotificationKind.REMINDER, task_id=task.id),
            message=message,
            message_class=message_class,
            conversation_id=task.source_conversation_id,
            channels=named_channels(task.delivery_channel),
        )
    )
    return notified.target
