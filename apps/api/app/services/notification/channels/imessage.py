"""iMessage notification channel adapter: posts into the user's iMessage chat, which the iMessage bot delivers."""

from typing import override

from app.models.chat_models import ConversationSource
from app.services.notification.channels.external import ExternalPlatformAdapter


class ImessageChannelAdapter(ExternalPlatformAdapter):
    """Publishes notifications to the user's linked iMessage account."""

    @property
    @override
    def platform(self) -> ConversationSource:
        return ConversationSource.IMESSAGE
