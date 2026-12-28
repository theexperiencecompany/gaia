"""Bot Models

Pydantic models for bot chat, sessions, and related operations.
"""

from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.constants.chat import CHAT_MESSAGE_MAX_CHARS, TemporaryChat
from app.constants.integrations import IntegrationStatus
from app.constants.platform_links import Platform
from app.models.document_models import StoredDocument
from app.models.field_types import NonBlankStr
from app.models.message_models import FileData
from app.schemas.common import ResponseModel

# Shared field docs — the same platform identity fields recur across the
# request/response models below, so their descriptions live in one place.
_PLATFORM_DESC = "Platform name (discord, telegram, etc.)"
_PLATFORM_USER_ID_DESC = "User's ID on the platform"
_USERNAME_DESC = "Username on the platform"
_DISPLAY_NAME_DESC = "Display name on the platform"


class BotChatRequest(BaseModel):
    """Request model for bot chat messages."""

    message: str = Field(
        ..., description="User's message text", min_length=1, max_length=CHAT_MESSAGE_MAX_CHARS
    )
    platform: str = Field(..., description="Platform name (discord, slack, etc.)")
    platform_user_id: str = Field(..., description=_PLATFORM_USER_ID_DESC, min_length=1)
    channel_id: str | None = Field(default=None, description="Channel/group ID (None for DM)")
    is_dm: bool = Field(
        default=False,
        description=(
            "Whether this conversation is a direct message. Discord and Slack DM "
            "channel ids differ from the user id, so the server cannot tell a DM "
            "from a channel without this."
        ),
    )
    file_ids: list[str] | None = Field(
        default=None,
        description="IDs of files attached to this message (uploaded via /api/v1/upload).",
    )
    file_data: list[FileData] | None = Field(
        default=None,
        description=(
            "Full metadata for attached files. Mirrors the web chat payload so "
            "the agent can resolve URL/filename without an extra DB lookup."
        ),
    )
    platform_message_id: str | None = Field(
        default=None,
        description=(
            "Platform-native id of the user's message (WhatsApp wamid, Telegram "
            "message_id, Discord id, Slack ts). Persisted on the saved user "
            "message so a later background reaction can anchor to it."
        ),
    )

    @field_validator("platform")
    @classmethod
    def validate_platform(cls, v: str) -> str:
        """Reject values that are not registered platform names."""
        if not Platform.is_valid(v):
            raise ValueError(f"Invalid platform '{v}'")
        return v


class BotAuthStatusResponse(ResponseModel):
    """Response model for bot authentication status check."""

    authenticated: bool = Field(..., description="Whether user is linked to GAIA")
    platform: str = Field(..., description="Platform name")
    platform_user_id: str = Field(..., description="User's platform ID")
    user_id: str | None = Field(
        None,
        description=(
            "Stable GAIA user id when linked, else null. Bots key PostHog on this "
            "so their events land on the same profile as web and API events."
        ),
    )


class LinkedUsersResponse(BaseModel):
    """Response model for the list of platform_user_ids linked on a platform."""

    platform_user_ids: list[str] = Field(
        default_factory=list,
        description="platform_user_ids of accounts linked to the platform.",
    )


class CreateLinkTokenRequest(BaseModel):
    """Request model for creating a secure platform link token."""

    platform: str = Field(..., description=_PLATFORM_DESC)
    platform_user_id: str = Field(..., description=_PLATFORM_USER_ID_DESC, min_length=1)
    username: str | None = Field(default=None, description=_USERNAME_DESC)
    display_name: str | None = Field(default=None, description=_DISPLAY_NAME_DESC)

    @field_validator("platform")
    @classmethod
    def validate_platform(cls, v: str) -> str:
        """Reject values that are not registered platform names."""
        if not Platform.is_valid(v):
            raise ValueError(f"Invalid platform '{v}'")
        return v


class CreateLinkTokenResponse(BaseModel):
    """Response model for the created link token."""

    token: str = Field(..., description="Secure link token")
    auth_url: str = Field(..., description="Full auth URL for the user to visit")


class LinkOfferAnswerRequest(BaseModel):
    """Names the platform account that answered GAIA's question about linking it."""

    platform: str = Field(..., description=_PLATFORM_DESC)
    platform_user_id: str = Field(..., description=_PLATFORM_USER_ID_DESC, min_length=1)

    @field_validator("platform")
    @classmethod
    def validate_platform(cls, v: str) -> str:
        """Reject values that are not registered platform names."""
        if not Platform.is_valid(v):
            raise ValueError(f"Invalid platform '{v}'")
        return v


class OfferLinkCodeRequest(LinkOfferAnswerRequest):
    """A web-minted one-tap code as a platform account presented it; kept until that account answers."""

    code: str = Field(..., description="Single-use code minted by the web")
    username: str | None = Field(default=None, description=_USERNAME_DESC)
    display_name: str | None = Field(default=None, description=_DISPLAY_NAME_DESC)
    first_message: str | None = Field(
        None,
        description=(
            "What the user actually sent alongside the code, with the code "
            "stripped. Absent on Telegram, where the deep link carries no text: "
            "a tap is not a message and none is stored."
        ),
    )


class OfferLinkCodeResponse(ResponseModel):
    """Which GAIA account a code would link, for the bot to ask about."""

    account_email: str | None = Field(
        ...,
        description=(
            "Masked email of the GAIA account the code belongs to. Null when this "
            "platform account is already linked, so there is nothing to ask."
        ),
    )


class DeclineLinkCodeResponse(ResponseModel):
    """What declining a link found."""

    declined: bool = Field(..., description="Whether a link was waiting for this account's answer")


class RedeemLinkCodeResponse(ResponseModel):
    """Response model for a redeemed one-tap link code."""

    linked: bool = Field(..., description="Whether the platform account is now linked")
    delivered: bool = Field(
        ...,
        description=(
            "Whether GAIA's first contact is on its way on the outbound queue. "
            "When false the bot owes the user the bubbles in first_contact."
        ),
    )
    first_contact: list[str] = Field(
        default_factory=list,
        description=(
            "Ordered bubbles the bot must send itself because delivery failed. "
            "Empty whenever delivered is true, because sending them then would say "
            "everything twice."
        ),
    )


class BotSessionRequest(BaseModel):
    """Names one bot session: a platform user in a DM or in one channel."""

    platform: str = Field(..., description="Platform name (discord, slack, etc.)")
    platform_user_id: str = Field(..., description=_PLATFORM_USER_ID_DESC, min_length=1)
    channel_id: str | None = Field(None, description="Channel/group ID (None for DM)")
    is_dm: bool = Field(
        False,
        description=(
            "Whether this conversation is a direct message. Discord and Slack DM "
            "channel ids differ from the user id, so the server cannot tell a DM "
            "from a channel without this."
        ),
    )

    @field_validator("platform")
    @classmethod
    def validate_platform(cls, v: str) -> str:
        """Reject values that are not registered platform names."""
        if not Platform.is_valid(v):
            raise ValueError(f"Invalid platform '{v}'")
        return v


class ResetSessionRequest(BotSessionRequest):
    """Starts a fresh conversation in a bot session; a temporary one when it says which kind."""

    temporary: TemporaryChat | None = Field(
        None, description="Start a temporary chat of this kind; None starts an ordinary one"
    )


class ResetSessionResponse(BaseModel):
    """Response model for a bot session reset."""

    success: bool = Field(..., description="Whether the session reset succeeded")
    conversation_id: str = Field(..., description="The new conversation ID")
    deleted_temporary: bool = Field(
        False, description="Whether the conversation left was a temporary one, now deleted"
    )


class LinkTokenRecord(BaseModel):
    """The Redis hash ``create_link_token`` writes for a pending platform link.

    Validated immediately after ``HGETALL`` returns the raw hash (see the API
    CLAUDE.md Type Safety rules on external boundaries). ``platform_user_id``
    defaults to empty so a hash missing it is rejected by the link route as
    invalid token data rather than failing validation.
    """

    platform: str = Field(..., description=_PLATFORM_DESC)
    platform_user_id: str = Field("", description=_PLATFORM_USER_ID_DESC)
    username: str | None = Field(default=None, description=_USERNAME_DESC)
    display_name: str | None = Field(default=None, description=_DISPLAY_NAME_DESC)

    @field_validator("platform")
    @classmethod
    def validate_platform(cls, v: str) -> str:
        """Reject values that are not registered platform names."""
        if not Platform.is_valid(v):
            raise ValueError(f"Invalid platform '{v}'")
        return v


class LinkTokenInfoResponse(ResponseModel):
    """Response model for the link-token confirmation page's display metadata."""

    platform: str = Field(..., description="Platform name")
    username: str | None = Field(default=None, description=_USERNAME_DESC)
    display_name: str | None = Field(default=None, description=_DISPLAY_NAME_DESC)


class UnlinkAccountResponse(BaseModel):
    """Response model for unlinking a platform account."""

    success: bool = Field(..., description="Whether the account was unlinked")


class TranscribeAudioResponse(BaseModel):
    """Response model for a transcribed bot audio clip."""

    text: str = Field(..., description="Transcript of the audio clip")


class IntegrationInfo(ResponseModel):
    """Integration information for bot settings."""

    name: str = Field(..., description="Integration name")
    logo_url: str | None = Field(None, description="Integration logo URL")
    status: IntegrationStatus = Field(..., description="Integration connection status")


class BotSettingsResponse(ResponseModel):
    """Response model for user settings. When authenticated=False only that field is relevant."""

    authenticated: bool = Field(..., description="Whether user is linked")
    user_name: str | None = Field(None, description="User's display name (null if not set)")
    account_created_at: datetime | None = Field(
        None, description="Account creation time (null if not available)"
    )
    profile_image_url: str | None = Field(
        None, description="User's profile image URL (null if not set)"
    )
    connected_integrations: list[IntegrationInfo] = Field(
        default_factory=list,
        description="List of connected integrations (empty if none)",
    )


class PartialReply(BaseModel):
    """A reply a bot follower had put only part of on the platform.

    bubbles are final; open_message_ids are the platform messages of the next bubble, still being
    written, which a restarted follower finishes by editing instead of posting again.
    """

    model_config = ConfigDict(frozen=True)

    reply_id: str = Field(min_length=1)
    bubbles: int = Field(ge=0)
    open_message_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _something_delivered(self) -> "PartialReply":
        if self.bubbles == 0 and not self.open_message_ids:
            raise ValueError("a partial reply has a final bubble or an open message")
        return self


class MessageReaction(BaseModel):
    """GAIA's emoji on one user message, by the message's id."""

    model_config = ConfigDict(frozen=True)

    message_id: str = Field(min_length=1)
    emoji: str = Field(min_length=1)


class OwedReaction(MessageReaction):
    """A reaction the bot has not placed yet, and when it was logged: one owed too long is dropped."""

    owed_at: datetime


class BotDelivery(BaseModel):
    """How far a session's bot delivered its conversation: every item through delivered_seq, plus partial_reply.

    owed_seq is the newest entry logged for the bot to render; a session whose delivered_seq is
    behind it has something a restarted bot must still send. A reaction amends its message in
    place, at no seq of its own, so the ones the bot has not placed yet are owed_reactions.
    """

    model_config = ConfigDict(frozen=True)

    delivered_seq: int = Field(ge=0)
    partial_reply: PartialReply | None = None
    owed_seq: int = Field(default=0, ge=0)
    owed_reactions: list[OwedReaction] = Field(default_factory=list)

    @property
    def reactions_to_place(self) -> list[MessageReaction]:
        """The owed reactions as a follow takes them: which emoji goes on which message."""
        return [
            MessageReaction(message_id=owed.message_id, emoji=owed.emoji)
            for owed in self.owed_reactions
        ]

    @property
    def owes(self) -> bool:
        """Whether the bot has something logged for it, a cut reply or a reaction, still to put on the platform."""
        return (
            self.owed_seq > self.delivered_seq
            or self.partial_reply is not None
            or bool(self.owed_reactions)
        )


class BotSessionDocument(StoredDocument):
    """A bot chat session: the mapping from a platform conversation to a GAIA conversation_id.

    Keyed by a unique session_key. updated_at is the session's last use, the clock its
    retention runs on.
    """

    session_key: NonBlankStr
    conversation_id: str
    platform: Platform
    platform_user_id: str
    channel_id: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime | None = None
    # None until the conversation logs something its bot renders; reset when the session is repointed.
    delivery: BotDelivery | None = None

    @property
    def in_group(self) -> bool:
        """Whether this is a group or channel chat: a DM is keyed with no channel, or its user's own id."""
        return self.channel_id not in (None, self.platform_user_id)


class BotSessionUpdate(BaseModel):
    """Bot sessions are claimed via an atomic upsert, never typed-updated."""

    model_config = ConfigDict(extra="forbid")
