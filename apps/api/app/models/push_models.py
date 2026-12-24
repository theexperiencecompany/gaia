"""A push on its way to a user's phones, and what Expo answers about it."""

from pydantic import BaseModel, ConfigDict, Field

from app.constants.push_policy import (
    Loudness,
    PushCategory,
    PushChannel,
    PushKind,
    PushScreen,
)
from app.models.arq_payload import ArqPayload
from app.models.tell_models import Tell


class PushData(BaseModel):
    """What the app reads off a tapped push: ids and where to go, never words or a secret."""

    model_config = ConfigDict(frozen=True)

    notification_id: str
    #: The account it is for; a phone signed in to another one opens nothing.
    user_id: str
    kind: PushKind
    opens: PushScreen
    conversation_id: str | None = None
    approval_id: str | None = None
    #: The task it is about; the one a reminder's Snooze puts off.
    task_id: str | None = None
    #: The live browser a browser step opens.
    link: str | None = None


class PushMessage(ArqPayload):
    """One push before it is addressed: the send job reads the user's phones when it runs."""

    model_config = ConfigDict(frozen=True)

    #: None lets iOS head it with the app's name.
    title: str | None
    body: str
    loudness: Loudness
    sound: bool
    category: PushCategory
    channel: PushChannel
    ttl_seconds: int
    data: PushData
    #: A newer push with the same one takes this one's place; None replaces only a resend of itself.
    replaces: str | None = None


class ReplyRing(ArqPayload):
    """A settled reply the user has not read yet, in a chat of GAIA's own apps."""

    model_config = ConfigDict(frozen=True)

    conversation_id: str
    user_id: str
    reply_id: str
    #: The reply to a message the user sent from their phone, rather than news of GAIA's own.
    answers_phone: bool
    failed: bool


class ApprovalRing(ArqPayload):
    """An approval waiting in a chat of GAIA's own apps, and the message that asks for it."""

    model_config = ConfigDict(frozen=True)

    approval_id: str
    conversation_id: str
    tell: Tell


class PushTickets(ArqPayload):
    """The tickets Expo gave one push, by id with the token each is for, to read the receipts of."""

    model_config = ConfigDict(frozen=True)

    notification_id: str
    user_id: str
    tokens: dict[str, str]


class ExpoErrorDetails(BaseModel):
    """Why Expo could not deliver one message, as its error code."""

    error: str | None = None


class ExpoTicket(BaseModel):
    """Whether Expo took one message; its id asks for the receipt later."""

    status: str
    id: str | None = None
    message: str | None = None
    details: ExpoErrorDetails | None = None


class ExpoTickets(BaseModel):
    """One ticket per message, in the order sent."""

    data: list[ExpoTicket]


class ExpoReceipt(BaseModel):
    """Whether Apple or Google took one message from Expo."""

    status: str
    message: str | None = None
    details: ExpoErrorDetails | None = None


class ExpoReceipts(BaseModel):
    """The receipts Expo has so far, by ticket id."""

    data: dict[str, ExpoReceipt] = Field(default_factory=dict)
