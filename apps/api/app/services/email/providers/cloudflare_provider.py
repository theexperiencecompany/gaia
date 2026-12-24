"""Cloudflare Email Sending adapter (https://developers.cloudflare.com/email-service/)."""

from email.utils import parseaddr
from http import HTTPStatus

import httpx
from pydantic import BaseModel, ValidationError

from app.agents.tools.execute.effect_claims import (
    EffectClaim,
    EffectInterrupted,
    StoredEffect,
    call_digest,
)
from app.config.settings import settings
from app.models.email_models import EmailMessage
from app.services.outbox.errors import EffectGivenUpError
from app.utils.configured import configured
from shared.py.wide_events import log

_SEND_URL = "https://api.cloudflare.com/client/v4/accounts/{account_id}/email/sending/send"
_TIMEOUT_SECONDS = 30.0
_EFFECT = "cloudflare_email"
#: Every recipient bounced or complained before, so Cloudflare will not mail them again.
_RECIPIENT_SUPPRESSED = 10205
#: Raised before the request leaves, so Cloudflare never saw the email.
_NEVER_ASKED = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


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

    async def send(self, message: EmailMessage) -> None:
        """Send once per idempotency key; raises when Cloudflare refused or never answered."""
        claim = EffectClaim(
            scope=_EFFECT,
            call_id=message.idempotency_key,
            call_digest=call_digest(_EFFECT, message.model_dump(), None),
        )
        try:
            if await claim.take() is not None:
                return
            reply = await self._ask(message)
        except _NEVER_ASKED:
            await claim.release()
            raise
        except (EffectInterrupted, httpx.TransportError, ValidationError) as lost:
            # Released so that a person who has checked can run the row again.
            await claim.release()
            raise EffectGivenUpError(
                "no answer from Cloudflare, so the email may have gone out; "
                "look for it in the Email Sending activity log before sending it again"
            ) from lost
        except Exception:
            await claim.release()
            raise
        await claim.keep(StoredEffect.of(_EFFECT, reply, None))

    async def _ask(self, message: EmailMessage) -> str | None:
        """Return the id Cloudflare gave the email, or None when it will not mail this recipient."""
        account_id = configured(settings.CLOUDFLARE_EMAIL_ACCOUNT_ID, "CLOUDFLARE_EMAIL_ACCOUNT_ID")
        token = configured(settings.CLOUDFLARE_EMAIL_API_TOKEN, "CLOUDFLARE_EMAIL_API_TOKEN")
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
            response = await client.post(
                _SEND_URL.format(account_id=account_id),
                json=_body(message),
                headers={"Authorization": f"Bearer {token}"},
            )
        reply = _Reply.model_validate_json(response.content)
        if reply.result is not None:
            log.set(cloudflare_message_id=reply.result.message_id)
            if reply.result.permanent_bounces or reply.result.suppressed_recipients:
                log.warning("email.recipient_unreachable")
            return reply.result.message_id
        if any(refusal.code == _RECIPIENT_SUPPRESSED for refusal in reply.errors):
            log.warning("email.recipient_suppressed")
            return None
        reasons = ", ".join(f"{refusal.code} {refusal.message}" for refusal in reply.errors)
        refused = f"Cloudflare refused the email ({response.status_code}): {reasons}"
        if response.status_code == HTTPStatus.BAD_REQUEST:
            raise EffectGivenUpError(refused)
        raise RuntimeError(refused)
