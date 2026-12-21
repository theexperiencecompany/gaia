"""The one notification a finished workflow run sends.

It lives in its own module to keep the executor runner free of a circular
import on workflow_tasks (which imports the agent stack).
"""

from dataclasses import dataclass

from app.constants.chat import CONVERSATION_PATH
from app.constants.notifications import (
    LinkPurpose,
    NotificationChannel,
    NotificationKind,
    ProactiveMessageClass,
)
from app.models.notification.details_models import WorkflowCompletedNotification
from app.models.notification.notification_models import (
    ChannelConfig,
    NotificationContent,
    NotificationRequest,
    NotificationSourceEnum,
    NotificationStatus,
    NotificationType,
    notification_id,
)
from app.models.tell_models import TellLink
from app.services.analytics_service import capture
from app.services.delivery.chat_channel import proactive_destination
from app.services.notification.link_buttons import link_button
from app.services.notification_service import notification_service
from shared.py.analytics import UserId
from shared.py.analytics.catalog.workflows import WorkflowResultDelivered


@dataclass(frozen=True, slots=True)
class WorkflowRunResult:
    """What one finished run hands its notification: which run, where it ran, what it said."""

    execution_id: str
    conversation_id: str
    #: The run's reply, as GAIA wrote it: the whole message, title and body alike.
    text: str
    message_class: ProactiveMessageClass
    #: The workflow's delivery channel; None sends it where the user is reached now.
    channel: NotificationChannel | None = None
    #: The run's own page, a button under the result; None when no link is live.
    run_url: str | None = None


async def notify_workflow_result(
    *, workflow_id: str, workflow_title: str, user_id: str, run: WorkflowRunResult
) -> str:
    """Tell the user a run finished with the run's own reply; its chat and its page are buttons.

    The inbox titles it by the workflow's name. Keyed by the execution, so a retried run
    delivery sends nothing twice. Returns the notification's id.
    """
    links = [
        TellLink(
            purpose=LinkPurpose.ANSWER_IN_CHAT,
            url=CONVERSATION_PATH.format(conversation_id=run.conversation_id),
        )
    ]
    if run.run_url is not None:
        links.append(TellLink(purpose=LinkPurpose.OPEN_RUN, url=run.run_url))
    notified = await notification_service.notify(
        NotificationRequest(
            id=notification_id(user_id, "workflow_result", run.execution_id),
            user_id=user_id,
            source=NotificationSourceEnum.WORKFLOW_COMPLETED,
            type=NotificationType.SUCCESS,
            content=NotificationContent(
                title=workflow_title,
                body=run.text,
                actions=[link_button(link) for link in links],
            ),
            details=WorkflowCompletedNotification(
                kind=NotificationKind.WORKFLOW_COMPLETED,
                workflow_id=workflow_id,
                conversation_id=run.conversation_id,
            ),
            message=run.text,
            message_class=run.message_class,
            channels=_named_channels(run.channel),
        )
    )
    capture(
        UserId(user_id),
        WorkflowResultDelivered(
            workflow_id=workflow_id,
            outcome="delivered"
            if notified.record.status is NotificationStatus.DELIVERED
            else "undelivered",
            platform=notified.chat_app.value if notified.chat_app else None,
            **proactive_destination(notified.target),
        ),
    )
    return notified.record.id


def _named_channels(channel: NotificationChannel | None) -> list[ChannelConfig]:
    """Name the inbox heads-up and the workflow's own channel; none named lets routing find the user."""
    if channel is None:
        return []
    named = dict.fromkeys((NotificationChannel.INAPP, channel))
    return [ChannelConfig(channel_type=channel_type) for channel_type in named]
