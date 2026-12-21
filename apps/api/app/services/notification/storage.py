from app.constants.log_tags import LogTag
from app.constants.notifications import DeliveryChannelType
from app.db.repositories.notifications import notification_repository
from app.models.notification.notification_models import (
    NotificationContent,
    NotificationListFilters,
    NotificationRecord,
    NotificationStatus,
    NotificationUpdate,
)
from shared.py.wide_events import log


class NotificationStorage:
    """Notification storage — delegates persistence to notification_repository."""

    async def get_notification(
        self, notification_id: str, user_id: str | None
    ) -> NotificationRecord | None:
        """Retrieve a notification by ID with optional user validation."""
        return await notification_repository.get_for_user(notification_id, user_id)

    async def update_notification(self, notification_id: str, update: NotificationUpdate) -> None:
        """Set the notification's status and timestamps the update names."""
        log.set_ns("notification", notification_id=notification_id)
        log.info(
            f"{LogTag.NOTIFICATION} Updating notification with updates",
            notification_id=notification_id,
            updates=update.model_dump(mode="json", exclude_unset=True),
        )
        await notification_repository.update(notification_id, update)

    async def record_content(self, notification_id: str, content: NotificationContent) -> None:
        """Store the notification's content as it now stands (an action marked executed)."""
        await notification_repository.record_content(notification_id, content)

    async def get_user_notifications(
        self,
        user_id: str,
        *,
        filters: NotificationListFilters | None = None,
    ) -> list[NotificationRecord]:
        """Get user's notifications with optional filtering."""
        return await notification_repository.list_for_user(user_id, filters=filters)

    async def get_notification_count(
        self,
        user_id: str,
        status: NotificationStatus | None = None,
        channel_type: DeliveryChannelType | None = None,
    ) -> int:
        """Get count of notifications for a user with optional status filtering."""
        return await notification_repository.count_for_user(
            user_id, status=status, channel_type=channel_type
        )

    async def mark_all_read(
        self, user_id: str, channel_type: DeliveryChannelType | None = None
    ) -> int:
        """Mark every delivered notification for a user as read. Returns the count updated."""
        return await notification_repository.mark_all_read_for_user(
            user_id, channel_type=channel_type
        )
