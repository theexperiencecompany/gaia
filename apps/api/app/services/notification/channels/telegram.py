"""Telegram notification channel adapter.

Publishes the message to the Telegram outbound queue; the Telegram bot process
consumes it, converts to Telegram HTML, and sends.
"""

from typing import override

from app.models.chat_models import ConversationSource
from app.services.notification.channels.external import ExternalPlatformAdapter


class TelegramChannelAdapter(ExternalPlatformAdapter):
    """Publishes notifications to the user's linked Telegram account's queue."""

    @property
    @override
    def platform(self) -> ConversationSource:
        return ConversationSource.TELEGRAM
