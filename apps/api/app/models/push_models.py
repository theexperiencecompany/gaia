"""A push on its way to a user's phones, and what Expo answers about it."""

from pydantic import BaseModel, ConfigDict, Field

from app.models.arq_payload import ArqPayload
from app.models.field_types import WireJsonObject


class PushMessage(ArqPayload):
    """One push before it is addressed: the send job reads the user's phones when it runs."""

    model_config = ConfigDict(frozen=True)

    notification_id: str
    user_id: str
    title: str
    body: str
    category_id: str
    data: WireJsonObject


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
