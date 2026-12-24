"""A push on its way to a user's phones, and what Expo answers about it."""

from pydantic import BaseModel, ConfigDict, Field

from app.constants.notifications import NotificationKind
from app.constants.push_policy import Loudness, PushCategory, PushChannel, PushScreen
from app.models.arq_payload import ArqPayload


class PushData(BaseModel):
    """What the app reads off a tapped push: ids and where to go, never words or a secret."""

    model_config = ConfigDict(frozen=True)

    notification_id: str
    #: The account it is for; a phone signed in to another one opens nothing.
    user_id: str
    kind: NotificationKind
    opens: PushScreen
    conversation_id: str | None = None
    approval_id: str | None = None
    reminder_id: str | None = None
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
