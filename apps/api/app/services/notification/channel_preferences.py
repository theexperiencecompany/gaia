from collections.abc import Mapping

from app.constants.email import EmailTopic
from app.constants.notifications import DEFAULT_CHANNEL_PREFERENCES, NotificationChannel
from app.db.repositories.users import user_repository
from app.models.notification.notification_models import EmailTopicPreferences
from app.models.user_models import UserDocument


def normalize_channel_preferences(prefs: Mapping[str, object] | None) -> dict[str, bool]:
    """Apply default channel settings and coerce values to booleans."""
    source = prefs or {}
    return {
        channel: bool(source.get(channel, default_enabled))
        for channel, default_enabled in DEFAULT_CHANNEL_PREFERENCES.items()
    }


async def fetch_channel_preferences(user_id: str) -> dict[str, bool]:
    """Fetch and normalize per-user channel preference flags from the user row."""
    user = await user_repository.get(user_id)
    raw_prefs = user.notification_channel_prefs if user else None
    return normalize_channel_preferences(raw_prefs)


async def fetch_email_topics(user_id: str) -> EmailTopicPreferences:
    """Return which sorts of email a user left on."""
    user = await user_repository.get(user_id)
    return EmailTopicPreferences.model_validate((user and user.email_topic_prefs) or {})


def wants_email(user: UserDocument, topic: EmailTopic) -> bool:
    """Whether the person left email, and this topic of it, on."""
    channels = normalize_channel_preferences(user.notification_channel_prefs)
    return channels[NotificationChannel.EMAIL] and (user.email_topic_prefs or {}).get(topic, True)
