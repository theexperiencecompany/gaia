"""Phone push: an approval request wakes the user's phones, with approve and deny buttons."""

from typing import override

from app.constants.notifications import (
    APPROVAL_PUSH_CATEGORY,
    CHANNEL_TYPE_PUSH,
    PUSH_SEND_JOB_PREFIX,
    PUSH_SEND_TASK,
    DeliveryChannelType,
)
from app.db.repositories.device_tokens import device_token_repository
from app.models.notification.details_models import ApprovalNotification
from app.models.notification.notification_models import (
    ChannelDeliveryStatus,
    NotificationRequest,
    NotificationSourceEnum,
)
from app.models.push_models import PushMessage
from app.services.notification.channels.base import ChannelAdapter
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job


class PushChannelAdapter(ChannelAdapter[PushMessage]):
    """Queues the notification for every phone the user registered."""

    @property
    @override
    def channel_type(self) -> DeliveryChannelType:
        return CHANNEL_TYPE_PUSH

    @override
    def can_handle(self, notification: NotificationRequest) -> bool:
        """Return True for an approval request only: the phone is woken for nothing else."""
        return notification.source is NotificationSourceEnum.APPROVAL

    @override
    async def transform(self, notification: NotificationRequest) -> PushMessage:
        """Carry the notification id and the approval it asks for, so a tap opens it."""
        details = notification.details
        if not isinstance(details, ApprovalNotification):
            raise TypeError(f"push notification {notification.id} carries no approval details")
        return PushMessage(
            notification_id=notification.id,
            user_id=notification.user_id,
            title=notification.content.title,
            body=notification.content.body,
            category_id=APPROVAL_PUSH_CATEGORY,
            data={
                "notification_id": notification.id,
                "type": APPROVAL_PUSH_CATEGORY,
                "conversation_id": details.conversation_id,
                "approval_id": details.approval_id,
            },
        )

    @override
    async def deliver(self, content: PushMessage, user_id: str) -> ChannelDeliveryStatus:
        """Hand the push to the job that sends it and retries; a skip when the user has no phone."""
        if not await device_token_repository.list_active_tokens(user_id):
            return self._skipped("push: no registered device")
        await enqueue_worker_job(
            await RedisPoolManager.get_pool(),
            PUSH_SEND_TASK,
            content,
            _job_id=f"{PUSH_SEND_JOB_PREFIX}{content.notification_id}",
        )
        return self._success()
