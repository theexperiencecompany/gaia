"""Request and response schemas for bot card preparation and interactive taps."""

from enum import StrEnum

from pydantic import BaseModel, Field, JsonValue

from app.constants.chat import ConversationSource
from app.schemas.common import ResponseModel


class BotCardEntry(BaseModel):
    """A single card entry exchanged between a bot follower and the API."""

    tool_name: str = Field(min_length=1, max_length=64)
    data: JsonValue = None


class BotCardPrepareRequest(BaseModel):
    """Bot request to enrich a card entry with connect links or interactive action tokens."""

    platform: ConversationSource
    platform_user_id: str = Field(min_length=1)
    conversation_id: str | None = None
    tool_name: str = Field(min_length=1, max_length=64)
    data: JsonValue = None


class BotCardPrepareResponse(ResponseModel):
    """Prepared card entry ready for a bot renderer."""

    tool_name: str
    data: JsonValue = None


class BotCardActionRequest(BaseModel):
    """A user tapped a button on a bot card; the button carried action_id."""

    platform: ConversationSource
    platform_user_id: str = Field(min_length=1)
    action_id: str = Field(min_length=1, max_length=64)


class BotCardActionOutcome(StrEnum):
    """How a tap ended, so the bot can tell the user and update the card."""

    DONE = "done"
    ALREADY_DONE = "already_done"
    EXPIRED = "expired"
    FAILED = "failed"


class BotCardActionResult(ResponseModel):
    """What the bot shows after a tap: the outcome, a short user-facing line, and the card to redraw."""

    outcome: BotCardActionOutcome
    message: str
    #: The tapped card as it now stands, for the bot to redraw in place; None
    #: when nothing on it changed (an expired or failed tap).
    card: BotCardEntry | None = None
    #: The tapped message as it now reads, without buttons, when it was text and no card.
    text: str | None = None
