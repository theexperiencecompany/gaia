"""Discord notification channel adapter: posts into the user's Discord chat, which the Discord bot delivers."""

from typing import override

from app.models.chat_models import ConversationSource
from app.services.notification.channels.external import ExternalPlatformAdapter


class DiscordChannelAdapter(ExternalPlatformAdapter):
    """Publishes notifications to the user's linked Discord account."""

    @property
    @override
    def platform(self) -> ConversationSource:
        return ConversationSource.DISCORD
