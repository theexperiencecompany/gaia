"""Where a task's messages go when the user named an app for them."""

from app.constants.notifications import NotificationChannel
from app.models.notification.notification_models import ChannelConfig


def named_channels(channel: NotificationChannel | None) -> list[ChannelConfig]:
    """Name the inbox heads-up and the task's own channel; none named lets routing find the user."""
    if channel is None:
        return []
    named = dict.fromkeys((NotificationChannel.INAPP, channel))
    return [ChannelConfig(channel_type=channel_type) for channel_type in named]
