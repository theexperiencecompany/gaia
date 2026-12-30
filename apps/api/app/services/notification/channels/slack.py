"""Slack notification channel adapter: posts into the user's Slack chat, which the Slack bot delivers."""

from typing import override

from app.models.chat_models import ConversationSource
from app.services.notification.channels.external import ExternalPlatformAdapter


class SlackChannelAdapter(ExternalPlatformAdapter):
    """Publishes notifications to the user's linked Slack account."""

    @property
    @override
    def platform(self) -> ConversationSource:
        return ConversationSource.SLACK
