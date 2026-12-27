"""Composio deliveries are admitted only when signed with this deployment's secret, and only while fresh."""

from datetime import UTC, datetime, timedelta

from fastapi import HTTPException
import pytest
from starlette.requests import Request

from app.config.settings import settings
from app.utils.webhook_utils import verify_composio_webhook_signature
from tests.helpers import composio_webhook_headers

pytestmark = pytest.mark.unit

_BODY = b'{"type":"gmail_new_gmail_message"}'
_ID = "wh-1"
_SECRET = "composio-secret"


def _delivery(headers: dict[str, str], body: bytes = _BODY) -> Request:
    async def receive() -> dict[str, object]:
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(
        {
            "type": "http",
            "headers": [
                (name.encode(), value.encode("latin-1")) for name, value in headers.items()
            ],
        },
        receive,
    )


async def _assert_refused(delivery: Request) -> None:
    with pytest.raises(HTTPException) as refused:
        await verify_composio_webhook_signature(delivery)
    assert refused.value.status_code == 401
    assert refused.value.detail == "Invalid webhook signature"


@pytest.fixture(autouse=True)
def _secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "COMPOSIO_WEBHOOK_SECRET", _SECRET)


@pytest.mark.parametrize("age", [timedelta(0), timedelta(minutes=4), timedelta(minutes=-4)])
async def test_a_recent_delivery_signed_with_the_secret_is_admitted(age: timedelta) -> None:
    headers = composio_webhook_headers(_BODY, _ID, _SECRET, sent_at=datetime.now(UTC) - age)
    assert await verify_composio_webhook_signature(_delivery(headers)) == _ID


@pytest.mark.regression
@pytest.mark.parametrize("age", [timedelta(minutes=6), timedelta(minutes=-6)])
async def test_a_genuine_delivery_from_outside_five_minutes_is_refused(age: timedelta) -> None:
    headers = composio_webhook_headers(_BODY, _ID, _SECRET, sent_at=datetime.now(UTC) - age)
    await _assert_refused(_delivery(headers))


@pytest.mark.regression
async def test_a_genuine_delivery_without_an_id_is_refused() -> None:
    """With no id there is nothing to recognise a second copy by."""
    await _assert_refused(_delivery(composio_webhook_headers(_BODY, "", _SECRET)))


@pytest.mark.regression
@pytest.mark.parametrize("secret", [None, "", "   "])
async def test_without_a_secret_no_signature_is_accepted(
    monkeypatch: pytest.MonkeyPatch, secret: str | None
) -> None:
    monkeypatch.setattr(settings, "COMPOSIO_WEBHOOK_SECRET", secret)
    await _assert_refused(_delivery(composio_webhook_headers(_BODY, _ID, secret or "")))


@pytest.mark.parametrize(
    "tampered",
    [
        {"webhook-signature": "v1,forged"},
        pytest.param({"webhook-signature": "v1,forg\u00e9d"}, marks=pytest.mark.regression),
        {"webhook-signature": "forged"},
        {"webhook-signature": ""},
        {"webhook-timestamp": "not-a-time"},
        {"webhook-id": "wh-2"},
    ],
)
async def test_a_delivery_whose_headers_do_not_match_its_signature_is_refused(
    tampered: dict[str, str],
) -> None:
    await _assert_refused(_delivery(composio_webhook_headers(_BODY, _ID, _SECRET) | tampered))


async def test_a_delivery_signed_with_another_secret_is_refused() -> None:
    await _assert_refused(_delivery(composio_webhook_headers(_BODY, _ID, "other-secret")))


@pytest.mark.parametrize("body", [b"\xff", b"not json"])
async def test_a_body_that_is_not_json_is_refused_not_raised(body: bytes) -> None:
    await _assert_refused(_delivery(composio_webhook_headers(body, _ID, _SECRET), body))
