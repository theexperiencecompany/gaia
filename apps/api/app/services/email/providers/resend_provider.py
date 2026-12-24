"""Resend adapter (https://resend.com)."""

import asyncio
from http import HTTPStatus

import resend
from resend.exceptions import ResendError

from app.config.settings import settings
from app.constants.providers import CredentialProviderName
from app.services.email.models import EmailMessage
from app.services.providers.provider_credentials_service import (
    ProviderConfig,
    resolve as resolve_resend_config,
)
from shared.py.wide_events import log


class ResendEmailProvider:
    """EmailProvider backed by the Resend HTTP API."""

    async def _apply_api_key(self) -> None:
        """Point the Resend SDK global key at the active credential.

        Resolves store-first with env fallback on every call so a key saved at
        runtime applies without a restart.
        """
        config: ProviderConfig | None = await resolve_resend_config(CredentialProviderName.RESEND)
        api_key = config.api_key if config else None
        if not api_key:
            raise RuntimeError(
                "Resend is not configured: store a Resend credential in "
                "Settings or set RESEND_API_KEY to send email."
            )
        resend.api_key = api_key

    async def send(self, message: EmailMessage) -> None:
        """Deliver one message via Resend."""
        await self._apply_api_key()
        params: resend.Emails.SendParams = {
            "from": message.sender,
            "to": message.to,
            "subject": message.subject,
            "html": message.html,
        }
        if message.reply_to:
            params["reply_to"] = message.reply_to
        if message.headers:
            params["headers"] = message.headers
        options: resend.Emails.SendOptions | None = (
            {"idempotency_key": message.idempotency_key} if message.idempotency_key else None
        )
        # The Resend SDK is synchronous — run it in a thread to keep the event loop free.
        response: resend.Emails.SendResponse = await asyncio.to_thread(
            resend.Emails.send, params, options
        )
        # Resend's id is the only handle for tracing a delivery in its dashboard.
        log.set(resend_message_id=response["id"])

    async def add_contact(self, user_email: str, user_name: str | None = None) -> None:
        """Add a contact to the Resend audience. No-op when RESEND_AUDIENCE_ID is unset."""
        await self._apply_api_key()
        if not settings.RESEND_AUDIENCE_ID:
            return

        first_name = ""
        last_name = ""
        if user_name:
            name_parts = user_name.strip().split()
            first_name = name_parts[0] if name_parts else ""
            last_name = " ".join(name_parts[1:]) if len(name_parts) > 1 else ""

        params: resend.Contacts.CreateParams = {
            "email": user_email,
            "first_name": first_name,
            "last_name": last_name,
            "unsubscribed": False,
            "audience_id": settings.RESEND_AUDIENCE_ID,
        }
        await asyncio.to_thread(resend.Contacts.create, params)

    async def remove_contact(self, user_email: str) -> None:
        """Remove a contact from the Resend audience; one it no longer has is already gone."""
        await self._apply_api_key()
        if not settings.RESEND_AUDIENCE_ID:
            return
        try:
            await asyncio.to_thread(
                resend.Contacts.remove, audience_id=settings.RESEND_AUDIENCE_ID, email=user_email
            )
        except ResendError as error:
            if str(error.code) != str(HTTPStatus.NOT_FOUND.value):
                raise
