"""Composio deliveries are admitted only when signed with this deployment's secret."""

import base64
import hashlib
import hmac

from fastapi import HTTPException
import pytest
from starlette.requests import Request

from app.config.settings import settings
from app.utils.webhook_utils import verify_composio_webhook_signature

pytestmark = pytest.mark.unit

_BODY = b'{"type":"gmail_new_gmail_message"}'
_ID = "wh-1"
_TIMESTAMP = "1700000000"
_SECRET = "composio-secret"


def _signed_with(key: str) -> str:
    content = f"{_ID}.{_TIMESTAMP}.".encode() + _BODY
    return (
        "v1," + base64.b64encode(hmac.new(key.encode(), content, hashlib.sha256).digest()).decode()
    )


def _delivery(signature: str) -> Request:
    async def receive() -> dict[str, object]:
        return {"type": "http.request", "body": _BODY, "more_body": False}

    headers = {
        "webhook-id": _ID,
        "webhook-timestamp": _TIMESTAMP,
        "webhook-signature": signature,
    }
    return Request(
        {
            "type": "http",
            "headers": [
                (name.encode(), value.encode("latin-1")) for name, value in headers.items()
            ],
        },
        receive,
    )


async def test_a_delivery_signed_with_the_secret_is_admitted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "COMPOSIO_WEBHOOK_SECRET", _SECRET)
    assert await verify_composio_webhook_signature(_delivery(_signed_with(_SECRET))) == (_BODY, _ID)


@pytest.mark.regression
@pytest.mark.parametrize("secret", [None, "", "   "])
async def test_without_a_secret_no_signature_is_accepted(
    monkeypatch: pytest.MonkeyPatch, secret: str | None
) -> None:
    monkeypatch.setattr(settings, "COMPOSIO_WEBHOOK_SECRET", secret)
    with pytest.raises(HTTPException) as refused:
        await verify_composio_webhook_signature(_delivery(_signed_with(secret or "")))
    assert refused.value.status_code == 401
    assert refused.value.detail == "Invalid webhook signature"


@pytest.mark.parametrize(
    "signature",
    [
        "v1,forged",
        pytest.param("v1,forg\u00e9d", marks=pytest.mark.regression),
        _signed_with("other-secret"),
    ],
)
async def test_a_wrong_signature_is_refused(
    monkeypatch: pytest.MonkeyPatch, signature: str
) -> None:
    monkeypatch.setattr(settings, "COMPOSIO_WEBHOOK_SECRET", _SECRET)
    with pytest.raises(HTTPException) as refused:
        await verify_composio_webhook_signature(_delivery(signature))
    assert refused.value.status_code == 401
