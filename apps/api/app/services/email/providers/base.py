"""Interfaces email provider adapters implement."""

from typing import Protocol

from app.services.email.models import EmailMessage


class EmailProvider(Protocol):
    async def is_configured(self) -> bool:
        """Whether this deployment holds what the provider needs to send."""
        ...

    async def send(self, message: EmailMessage) -> None:
        """Hand over one message; a repeat of its idempotency key within 24 hours sends nothing.

        Raises on failure: whether to retry or give up belongs to callers.
        """
        ...


class MarketingContactsProvider(Protocol):
    """Keeps the marketing audience, whichever provider sends the email."""

    async def add_contact(self, user_email: str, user_name: str | None = None) -> None: ...
