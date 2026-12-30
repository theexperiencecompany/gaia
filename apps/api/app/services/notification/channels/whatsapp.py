"""WhatsApp notification channel adapter: posts into the user's WhatsApp chat, which the WhatsApp bot delivers."""

from typing import override

from app.models.chat_models import ConversationSource
from app.services.notification.channels.external import ExternalPlatformAdapter


class WhatsAppChannelAdapter(ExternalPlatformAdapter):
    """Publishes notifications to the user's linked WhatsApp account."""

    @property
    @override
    def platform(self) -> ConversationSource:
        return ConversationSource.WHATSAPP
