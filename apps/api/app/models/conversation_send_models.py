"""The wire shapes of the conversation runtime's surfaces: a send, its acknowledgement, one event."""

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from app.constants.chat import CHAT_MESSAGE_MAX_CHARS, ConversationSource, TemporarySend
from app.models.bot_models import BotDelivery, BotSessionDocument, MessageReaction, PartialReply
from app.models.conversation_screen_models import ScreenStreamFrame
from app.models.execute_models import ApprovalLink
from app.models.message_models import SelectedCalendarEventData, SelectedWorkflowData
from app.schemas.common import ResponseModel
from shared.py.analytics.catalog.properties import Identifier
from shared.py.conversation_wire import ReplyToMessageData


class SendMessageRequest(BaseModel):
    """A user message sent into a conversation; message_id is minted by the client and makes a resend a no-op."""

    message_id: str = Field(min_length=1, max_length=128)
    text: str = Field(max_length=CHAT_MESSAGE_MAX_CHARS)
    reply_to: str | None = None
    file_ids: list[str] = Field(default_factory=list)
    voice: bool = False
    # Every message of a temporary chat says so: the first opens it, the rest only continue it, so
    # one sent after the chat ended is refused instead of opening an ordinary chat.
    temporary: TemporarySend | None = None
    selected_tool: Identifier | None = None
    tool_category: Identifier | None = None
    selected_workflow: SelectedWorkflowData | None = None
    selected_calendar_event: SelectedCalendarEventData | None = None
    # The replied-to message's content, which the turn quotes; reply_to is its id.
    reply_to_message: ReplyToMessageData | None = None

    @model_validator(mode="after")
    def _one_reply_target(self) -> "SendMessageRequest":
        if self.reply_to_message is not None and self.reply_to not in (
            None,
            self.reply_to_message.id,
        ):
            raise ValueError("reply_to and reply_to_message.id name different messages")
        return self


class RetryMessageRequest(BaseModel):
    """Answer the user message target again in place; message_id is minted by the client and makes a resend a no-op."""

    message_id: str = Field(min_length=1, max_length=128)
    target: str = Field(min_length=1, max_length=128)


class BargeInRequest(BaseModel):
    """The user spoke over a voice reply, having heard its text up to heard_through characters."""

    reply_id: str = Field(min_length=1, max_length=128)
    heard_through: int = Field(ge=0)


class BargeInAccepted(ResponseModel):
    """The barge-in is durable at seq; a resend for the same reply returns the first seq."""

    conversation_id: str
    seq: int


class MessageAccepted(ResponseModel):
    """The message is durable at seq; its reply arrives on the conversation's events stream."""

    conversation_id: str
    message_id: str
    seq: int


class BotMessageAccepted(MessageAccepted):
    """A bot message accepted, with the token the bot follows the events stream with.

    after_seq, partial_reply and owed_reactions are where the follow starts: the session's delivery
    cursor while it still owes anything, else just before the message.
    """

    session_token: str
    after_seq: int = Field(ge=0)
    partial_reply: PartialReply | None = None
    owed_reactions: list[MessageReaction] = Field(default_factory=list)


class ActiveBotConversation(ResponseModel):
    """A bot session's conversation to follow: its events after after_seq, the bot's delivered-through cursor.

    partial_reply names the reply just past it that the bot had sent only its first bubbles of, so a
    restarted follower sends the rest and repeats none; owed_reactions are the reactions it has
    not placed yet, on messages at or below after_seq too.
    """

    conversation_id: str
    platform_user_id: str
    channel_id: str | None
    is_dm: bool
    after_seq: int = Field(ge=0)
    partial_reply: PartialReply | None = None
    owed_reactions: list[MessageReaction] = Field(default_factory=list)

    @classmethod
    def of(cls, session: BotSessionDocument, delivery: BotDelivery) -> "ActiveBotConversation":
        """Return the follow of session's conversation from delivery."""
        return cls(
            conversation_id=session.conversation_id,
            platform_user_id=session.platform_user_id,
            channel_id=session.channel_id,
            is_dm=session.channel_id is None,
            after_seq=delivery.delivered_seq,
            partial_reply=delivery.partial_reply,
            owed_reactions=delivery.reactions_to_place,
        )


class BotToFollow(ResponseModel):
    """One event of the stream a platform's bot reads: first everything it owes, then each conversation woken.

    None ends the stream: another process of the same bot connected after this one and took over.
    """

    conversations: list[ActiveBotConversation] | None


class BotDeliveryReport(BaseModel):
    """What a bot follower put on the platform: every item through delivered_seq, plus partial_reply.

    placed_reactions are the reactions it placed (or sent as text) since its last report.
    """

    platform: ConversationSource
    delivered_seq: int = Field(ge=0)
    partial_reply: PartialReply | None = None
    placed_reactions: list[MessageReaction] = Field(default_factory=list)


class BotDeliveryRecorded(ResponseModel):
    """Whether the report moved the cursor; False for one behind what is already recorded."""

    recorded: bool


class ConversationEvent(ResponseModel):
    """One frame on a conversation's events stream: the screen, a patch to it, or a live delta."""

    frame: ScreenStreamFrame


class _AskAnswer(BaseModel):
    conversation_id: str
    seq: int
    # All GAIA has said to the message so far; empty while it has said nothing yet.
    reply: str


class AskReplied(_AskAnswer):
    """GAIA answered an outside app's message and finished all the work it caused."""

    status: Literal["replied"] = "replied"


class AskPending(_AskAnswer):
    """GAIA is still answering an outside app's message, or its work waits on the user's approval."""

    status: Literal["pending"] = "pending"
    # The approvals the message's work waits on, each with the GAIA page the user decides it on.
    approvals: list[ApprovalLink]


class AskFailed(_AskAnswer):
    """GAIA did not carry out an outside app's message: a failure, or a Stop."""

    status: Literal["failed"] = "failed"
    failure: str


AskAnswer = AskReplied | AskPending | AskFailed


class AskRefusal(StrEnum):
    """Why an outside app's ask was refused: it named nothing it may read, or the user's usage is spent."""

    # No conversation with that id was started by this app.
    UNKNOWN_CONVERSATION = "unknown_conversation"
    # The conversation holds no message an outside app asked at that seq.
    UNKNOWN_MESSAGE = "unknown_message"
    # The user's message quota or cost budget is spent until it resets.
    USAGE_LIMIT = "usage_limit"
