"""Provider-agnostic message model for outbound platform email."""

from uuid import uuid4

from pydantic import BaseModel, Field


class EmailMessage(BaseModel):
    """One outbound email, provider-agnostic; headers carry e.g. List-Unsubscribe.

    A sender that can run again for the same email names it with idempotency_key;
    left out, the message is one email however often handing it over is retried.
    """

    sender: str
    to: list[str]
    subject: str
    html: str
    reply_to: str | None = None
    headers: dict[str, str] | None = None
    idempotency_key: str = Field(default_factory=lambda: uuid4().hex, min_length=1)
