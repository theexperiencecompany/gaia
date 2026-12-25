"""Cloudflare Email Sending adapter (https://developers.cloudflare.com/email-service/)."""

from collections.abc import Collection
from email.utils import parseaddr
from http import HTTPStatus

import httpx
from pydantic import BaseModel, ValidationError

from app.agents.tools.execute.effect_claims import (
    EffectClaim,
    EffectInterrupted,
    StoredEffect,
    call_digest,
    forget_claims,
)
from app.config.settings import settings
from app.models.email_models import EmailMessage
from app.services.outbox.errors import EffectGivenUpError
from app.utils.configured import configured
from shared.py.wide_events import log

_SENDING_URL = "https://api.cloudflare.com/client/v4/accounts/{account_id}/email/sending"
_SUPPRESSIONS = "/suppressions"
_TIMEOUT_SECONDS = 30.0
_EFFECT = "cloudflare_email"
#: Every recipient bounced or complained before, so Cloudflare will not mail them again.
_RECIPIENT_SUPPRESSED = 10205
#: The email did not go out: Cloudflare refused it, or the request never left.
_NOT_SENT = (
    RuntimeError,
    EffectGivenUpError,
    httpx.ConnectError,
    httpx.ConnectTimeout,
    httpx.PoolTimeout,
)


class _Refusal(BaseModel):
    code: int
    message: str


class _Accepted(BaseModel):
    message_id: str
    permanent_bounces: list[str] = []
    suppressed_recipients: list[str] = []


class _Reply(BaseModel):
    """Cloudflare's answer: what it accepted, or why it did not."""

    result: _Accepted | None
    errors: list[_Refusal]


class _Suppression(BaseModel):
    """An address Cloudflare will not mail; it lets nobody delete a read-only one."""

    id: str
    read_only: bool


class _Page(BaseModel):
    next_cursor: str | None = None


class _Suppressions(BaseModel):
    result: list[_Suppression]
    result_info: _Page


def _client() -> httpx.AsyncClient:
    """Return a client for the account's Email Sending API."""
    account_id = configured(settings.CLOUDFLARE_EMAIL_ACCOUNT_ID, "CLOUDFLARE_EMAIL_ACCOUNT_ID")
    token = configured(settings.CLOUDFLARE_EMAIL_API_TOKEN, "CLOUDFLARE_EMAIL_API_TOKEN")
    return httpx.AsyncClient(
        base_url=_SENDING_URL.format(account_id=account_id),
        headers={"Authorization": f"Bearer {token}"},
        timeout=_TIMEOUT_SECONDS,
    )


def _address(value: str) -> str | dict[str, str]:
    """Return an address the way Cloudflare takes it: "Name <a@b>" as an object, a bare one as it is."""
    name, address = parseaddr(value)
    return {"address": address, "name": name} if name else value


def _body(message: EmailMessage) -> dict[str, object]:
    body: dict[str, object] = {
        "from": _address(message.sender),
        "to": message.to,
        "subject": message.subject,
        "html": message.html,
    }
    if message.reply_to:
        body["reply_to"] = _address(message.reply_to)
    if message.headers:
        body["headers"] = message.headers
    return body


class CloudflareEmailProvider:
    """EmailProvider backed by Cloudflare's REST API.

    Cloudflare cannot tell a repeat from a new email, so each one is claimed by its
    idempotency key before it is sent. A send cut off without an answer is given up on:
    the email may have gone out, and sending it again could mail someone twice.
    """

    async def is_configured(self) -> bool:
        return bool(settings.CLOUDFLARE_EMAIL_ACCOUNT_ID and settings.CLOUDFLARE_EMAIL_API_TOKEN)

    async def send(self, message: EmailMessage) -> bool:
        """Send once per idempotency key; raises when Cloudflare refused or never answered."""
        claim = EffectClaim(
            scope=_EFFECT,
            call_id=message.idempotency_key,
            call_digest=call_digest(_EFFECT, message.model_dump(), None),
        )
        try:
            if (earlier := await claim.take()) is not None:
                return earlier.output is not None
            message_id = await self._ask(message)
        except _NOT_SENT:
            await claim.release()
            raise
        except (EffectInterrupted, httpx.TransportError, ValidationError) as lost:
            # Released so that a person who has checked can run the row again.
            await claim.release()
            raise EffectGivenUpError(
                "no answer from Cloudflare, so the email may have gone out; "
                "look for it in the Email Sending activity log before sending it again"
            ) from lost
        await claim.keep(StoredEffect.of(_EFFECT, message_id, None))
        return message_id is not None

    async def forget(self, address: str, sent_keys: Collection[str]) -> None:
        """Drop the claims of the emails sent, and take the address off the suppression list."""
        await forget_claims(_EFFECT, sent_keys)
        async with _client() as client:
            for suppression in await self._suppressions(client, address):
                if suppression.read_only:
                    log.warning("email.suppression_read_only", suppression_id=suppression.id)
                    continue
                response = await client.delete(f"{_SUPPRESSIONS}/{suppression.id}")
                if response.status_code != HTTPStatus.NOT_FOUND:
                    response.raise_for_status()

    async def _suppressions(self, client: httpx.AsyncClient, address: str) -> list[_Suppression]:
        """Return every entry that blocks the address: one for the account, and one per sending domain."""
        found: list[_Suppression] = []
        query = {"email": address}
        while True:
            response = await client.get(_SUPPRESSIONS, params=query)
            response.raise_for_status()
            page = _Suppressions.model_validate_json(response.content)
            found += page.result
            if page.result_info.next_cursor is None:
                return found
            query = {"email": address, "cursor": page.result_info.next_cursor}

    async def _ask(self, message: EmailMessage) -> str | None:
        """Return the id Cloudflare gave the email, or None when it will not mail this recipient."""
        async with _client() as client:
            response = await client.post("/send", json=_body(message))
        reply = _Reply.model_validate_json(response.content)
        if reply.result is not None:
            log.set(cloudflare_message_id=reply.result.message_id)
            if reply.result.permanent_bounces or reply.result.suppressed_recipients:
                log.warning("email.recipient_unreachable")
            if reply.result.suppressed_recipients == message.to:
                return None
            return reply.result.message_id
        if any(refusal.code == _RECIPIENT_SUPPRESSED for refusal in reply.errors):
            log.warning("email.recipient_suppressed")
            return None
        reasons = ", ".join(f"{refusal.code} {refusal.message}" for refusal in reply.errors)
        refused = f"Cloudflare refused the email ({response.status_code}): {reasons}"
        if response.status_code == HTTPStatus.BAD_REQUEST:
            raise EffectGivenUpError(refused)
        raise RuntimeError(refused)
