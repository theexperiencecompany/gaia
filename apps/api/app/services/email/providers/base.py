"""Interfaces email provider adapters implement."""

from typing import Protocol

from app.models.email_models import EmailMessage


class EmailProvider(Protocol):
    async def is_configured(self) -> bool:
        """Whether this deployment holds what the provider needs to send."""
        ...

    async def send(self, message: EmailMessage) -> None:
        """Hand over one message; a repeat of its idempotency key within 24 hours sends nothing.

        Raises on failure, for the outbox to retry; EffectGivenUpError when asking again
        cannot help or could mail someone twice.
        """
        ...


class MarketingContactsProvider(Protocol):
    """Keeps the marketing audience, whichever provider sends the email."""

    async def add_contact(self, user_email: str, user_name: str | None = None) -> None: ...
