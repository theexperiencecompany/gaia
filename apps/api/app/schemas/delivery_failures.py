"""Schemas for reporting a message a user should have received and did not."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field

from app.constants.chat import BOT_CONVERSATION_SOURCES, ConversationSource
from app.constants.delivery_alerts import DeliveryFailureKind
from app.constants.notifications import NotificationChannel
from app.schemas.common import ResponseModel


def _bot_platform(platform: ConversationSource) -> ConversationSource:
    if platform not in BOT_CONVERSATION_SOURCES:
        raise ValueError(f"{platform.value} is not a messaging-platform bot")
    return platform


BotPlatform = Annotated[ConversationSource, AfterValidator(_bot_platform)]


class _LostMessage(BaseModel):
    """What is known about one message that did not arrive, whoever reports it."""

    kind: DeliveryFailureKind
    reason: str = Field(
        pattern=r"^[a-z][a-z0-9_]*$",
        max_length=64,
        description="Closed snake_case failure code, e.g. destination_blocked or platform_error.",
    )
    error_code: str | None = Field(
        default=None, max_length=64, description="The platform's own error code, e.g. 130497."
    )
    error_message: str | None = Field(
        default=None, max_length=500, description="The platform's description of the error."
    )
    destination_id: str | None = Field(
        default=None,
        min_length=1,
        max_length=256,
        description="Platform-native recipient (a user id, or a channel id when is_channel); "
        "absent when the lost message could not be read.",
    )
    is_channel: bool = False
    country: str | None = Field(
        default=None, pattern=r"^[A-Z]{2}$", description="Recipient country, ISO 3166-1 alpha-2."
    )
    envelope_id: str | None = Field(default=None, max_length=128)
    platform_message_id: str | None = Field(default=None, max_length=256)
    occurred_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class DeliveryFailureReport(_LostMessage):
    """A bot's report of a message it could not deliver."""

    platform: BotPlatform


class UndeliveredEmailReport(BaseModel):
    """The email Worker's report of an email it will not send."""

    delivery_id: str = Field(
        pattern=r"^[a-f0-9]{64}$", description="The Workflow instance that held the email."
    )
    code: str = Field(
        min_length=1, max_length=64, description="Cloudflare's error code, or unknown."
    )
    detail: str = Field(max_length=500, description="Cloudflare's words, without any address.")


class DeliveryFailure(_LostMessage):
    """One lost message, from any reporter; what the alerting job records."""

    platform: BotPlatform | Literal[NotificationChannel.EMAIL]
    user_id: str | None = None
    reporter: str = Field(min_length=1, max_length=64)


class DeliveryFailureAccepted(ResponseModel):
    """The report was queued for alerting."""

    status: Literal["queued"] = "queued"
