"""Discord notification channel adapter.

Publishes the message to the Discord outbound queue; the Discord bot process
consumes it and sends to the user's DM.
"""

from typing import override

from app.models.chat_models import ConversationSource
from app.services.notification.channels.external import ExternalPlatformAdapter


class DiscordChannelAdapter(ExternalPlatformAdapter):
    """Publishes notifications to the user's linked Discord account's queue."""

    @property
    @override
    def platform(self) -> ConversationSource:
        return ConversationSource.DISCORD
