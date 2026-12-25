"""Interfaces email provider adapters implement."""

from collections.abc import Collection
from typing import Protocol

from app.models.email_models import EmailMessage


class EmailProvider(Protocol):
    async def is_configured(self) -> bool:
        """Whether this deployment holds what the provider needs to send."""
        ...

    async def send(self, message: EmailMessage) -> bool:
        """Hand over one message; a repeat of its idempotency key within 24 hours sends nothing.

        False when the provider will not mail this recipient, which asking again cannot change.
        Raises on failure, for the outbox to retry; EffectGivenUpError when asking again
        cannot help or could mail someone twice.
        """
        ...

    async def forget(self, address: str, sent_keys: Collection[str]) -> None:
        """Delete what is kept of an address: its do-not-mail entry, and any claim on the emails sent under these keys.

        Raises when something stays. The provider's own log of sent mail cannot be deleted; it expires.
        """
        ...


class MarketingContactsProvider(Protocol):
    """Keeps the marketing audience, whichever provider sends the email."""

    async def add_contact(self, user_email: str, user_name: str | None = None) -> None: ...

    async def remove_contact(self, user_email: str) -> None: ...
