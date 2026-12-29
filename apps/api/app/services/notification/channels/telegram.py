"""Telegram notification channel adapter: posts into the user's Telegram chat, which the Telegram bot delivers."""

from typing import override

from app.models.chat_models import ConversationSource
from app.services.notification.channels.external import ExternalPlatformAdapter


class TelegramChannelAdapter(ExternalPlatformAdapter):
    """Publishes notifications to the user's linked Telegram account."""

    @property
    @override
    def platform(self) -> ConversationSource:
        return ConversationSource.TELEGRAM
