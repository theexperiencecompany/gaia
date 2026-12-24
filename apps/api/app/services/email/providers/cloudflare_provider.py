"""Cloudflare adapter: hands each email to GAIA's email Worker (apps/email-worker), which sends it."""

from uuid import uuid4

import httpx
from pydantic import BaseModel

from app.config.settings import settings
from app.services.email.models import EmailMessage
from app.utils.configured import configured
from shared.py.retry import OWN_API, is_retryable_status, retrying
from shared.py.wide_events import log

_TIMEOUT_SECONDS = 15.0


class _AcceptedEmail(BaseModel):
    """The Worker's 202: the email is stored and its delivery has this id."""

    id: str


def _may_pass_on_a_retry(error: BaseException) -> bool:
    if isinstance(error, httpx.HTTPStatusError):
        return is_retryable_status(error.response.status_code)
    return isinstance(error, httpx.TransportError)


def _log_retry(attempt: int, error: BaseException) -> None:
    log.warning("email.worker_retry", attempt=attempt, error_type=type(error).__name__)


class CloudflareEmailProvider:
    """EmailProvider backed by the email Worker, which owns delivery once it has accepted an email."""

    async def is_configured(self) -> bool:
        return bool(settings.EMAIL_WORKER_URL and settings.EMAIL_WORKER_TOKEN)

    async def send(self, message: EmailMessage) -> None:
        """Hand the email to the Worker, asking again under the same key while it cannot answer."""
        url = configured(settings.EMAIL_WORKER_URL, "EMAIL_WORKER_URL")
        token = configured(settings.EMAIL_WORKER_TOKEN, "EMAIL_WORKER_TOKEN")
        headers = {
            "Authorization": f"Bearer {token}",
            # Chosen once per email, so an answer lost on the way never becomes a second copy.
            "Idempotency-Key": message.idempotency_key or uuid4().hex,
        }
        body = message.model_dump(exclude={"idempotency_key"}, exclude_none=True)
        async with httpx.AsyncClient(timeout=_TIMEOUT_SECONDS) as client:
            async for attempt in retrying(OWN_API, _may_pass_on_a_retry, _log_retry):
                with attempt:
                    response = await client.post(f"{url}/emails", json=body, headers=headers)
                    response.raise_for_status()
                    accepted = _AcceptedEmail.model_validate_json(response.content)
                    log.set(email_delivery_id=accepted.id)
