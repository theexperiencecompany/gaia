"""Sending what a watch has to say, the way its task tells."""

from app.constants.briefing import BriefItemSource
from app.constants.notifications import TASKS_PATH, LinkPurpose, NotificationKind
from app.constants.tasks import TaskDelivery
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.notification.details_models import TaskNotification
from app.models.notification.notification_models import (
    NotificationContent,
    NotificationRequest,
    NotificationSourceEnum,
)
from app.models.outbox_models import WatchNews
from app.models.task_models import TaskDocument
from app.models.tell_models import TellLink
from app.models.workflow_models import TriggerType
from app.services.analytics_service import capture
from app.services.briefing.held import HeldSource, brief_carries_today, hold_for_brief
from app.services.conversation_service import get_or_create_task_conversation
from app.services.delivery.chat_channel import proactive_destination
from app.services.notification.link_buttons import link_button
from app.services.notification_service import notification_service
from app.services.tasks.engine.channels import named_channels
from shared.py.analytics import UserId
from shared.py.analytics.catalog.tasks import TaskResultDelivered


@unit_of_work
async def _hold(news: WatchNews, task: TaskDocument) -> None:
    chat_id = await get_or_create_task_conversation(news.user_id, task.id, task.title)
    source = HeldSource(BriefItemSource.TASK, task.id, task.title, chat_id)
    await hold_for_brief(news.user_id, source, [news.message])


async def send_news(news: WatchNews) -> None:
    """Send it now, hold it for today's brief, or leave it on the task alone, as the user chose."""
    task = await task_repository.get(news.task_id, user_id=news.user_id)
    if task is None or task.delivery is TaskDelivery.SILENT:
        return
    if task.delivery is TaskDelivery.BRIEF and await brief_carries_today(news.user_id):
        await _hold(news, task)
        return
    page = TellLink(
        purpose=LinkPurpose.WATCHED_PAGE if news.url else LinkPurpose.OPEN_TASK,
        url=news.url or f"{TASKS_PATH}/{task.id}",
    )
    notified = await notification_service.notify(
        NotificationRequest(
            id=news.id,
            user_id=news.user_id,
            source=NotificationSourceEnum.BACKGROUND_JOB,
            content=NotificationContent(
                title=news.title, body=news.message, actions=[link_button(page)]
            ),
            details=TaskNotification(kind=NotificationKind.TASK, task_id=task.id),
            message=news.message,
            conversation_id=task.source_conversation_id,
            channels=named_channels(task.delivery_channel),
        )
    )
    capture(
        UserId(news.user_id),
        TaskResultDelivered(
            delivered=any(channel.reached_user for channel in notified.record.channels),
            platform=notified.chat_app.value if notified.chat_app else None,
            trigger_type=TriggerType.TODO_TRIGGER.value,
            recurring=False,
            **proactive_destination(notified.target),
        ),
    )
