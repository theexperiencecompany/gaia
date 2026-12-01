"""A secret request as stored: who it asks, for what, and until when. It never holds a value."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.schemas.vault import SecretRequestTarget


class SecretRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    user_id: str
    target: SecretRequestTarget
    #: Why the agent asks, in one line the page shows ("to sign in to GitHub for you").
    reason: str
    conversation_id: str | None = None
    #: Sent as a short link to a chat app, whose chat is told when a save is refused.
    by_link: bool = False
    expires_at: datetime


class SecretLinkBinding(BaseModel):
    """Whose request a one-time secret link opens."""

    model_config = ConfigDict(frozen=True)

    user_id: str
    request_id: str
