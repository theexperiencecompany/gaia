from fastapi import HTTPException, Request
from standardwebhooks.webhooks import Webhook, WebhookVerificationError

from app.config.settings import settings
from app.constants.composio_webhooks import WEBHOOK_ID_HEADER
from app.constants.log_tags import LogTag
from shared.py.wide_events import log


async def verify_composio_webhook_signature(request: Request) -> str:
    """Admit a genuine, recent Composio delivery and return its webhook-id; anything else is a 401."""
    # A blank key is one anyone can sign with, so without a secret nothing is genuine.
    secret = settings.COMPOSIO_WEBHOOK_SECRET
    if not secret or not secret.strip():
        log.error(f"{LogTag.COMPOSIO} COMPOSIO_WEBHOOK_SECRET is unset; refusing the delivery")
        raise HTTPException(status_code=401, detail="Invalid webhook signature")

    body = await request.body()
    try:
        # Composio signs with the secret's raw bytes; a str would be base64-decoded first.
        Webhook(secret.encode()).verify(body, dict(request.headers))
    # The library lets a header or body it cannot decode out as a ValueError.
    except (WebhookVerificationError, ValueError) as e:
        log.warning(f"{LogTag.COMPOSIO} Webhook delivery refused", error=str(e))
        raise HTTPException(status_code=401, detail="Invalid webhook signature") from e

    return request.headers[WEBHOOK_ID_HEADER]
