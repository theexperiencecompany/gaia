"""The user's chat-channel priority, as the settings API sends and receives it."""

from typing import Literal, get_args

from pydantic import BaseModel, Field, field_validator

from app.models.chat_models import BOT_CONVERSATION_SOURCES, ConversationSource

#: The places a priority list may contain: the bot platforms and the phone. A proactive
#: message has to reach the user where they are, so the web app isn't included. Spelled
#: out for the OpenAPI schema; CHAT_CHANNEL_VALUES below pins it to the sources.
ChatChannel = Literal["mobile", "whatsapp", "telegram", "discord", "slack", "imessage"]

CHAT_CHANNEL_VALUES: frozenset[str] = frozenset(
    s.value for s in (*BOT_CONVERSATION_SOURCES, ConversationSource.MOBILE)
)
if set(get_args(ChatChannel)) != CHAT_CHANNEL_VALUES:
    raise RuntimeError("ChatChannel must list exactly the bot platforms and the phone")


class ChannelPriorityList(BaseModel):
    """An ordered list of places — GAIA reaches the user on the first usable one."""

    priority: list[ChatChannel] = Field(..., min_length=1)

    @field_validator("priority")
    @classmethod
    def _known_platforms_once_each(cls, value: list[ChatChannel]) -> list[ChatChannel]:
        """Collapse repeats to the first place; the Literal already rejects unknowns.

        A repeat is not a user intent — the second mention can never be reached —
        so it is dropped rather than rejected, and the caller gets back the list
        that was actually stored.
        """
        return list(dict.fromkeys(value))


class ChatChannelOrder(ChannelPriorityList):
    """The order as settings show it, with whether a phone can be reached now."""

    phone_reachable: bool
    #: The chat app GAIA messages the user on today, when a phone would take its place; None when none would.
    phone_replaces: ChatChannel | None = None
