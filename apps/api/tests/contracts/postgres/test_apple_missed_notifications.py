"""What Apple could not deliver, fetched from Apple and applied as if it had arrived.

Real: Apple's client library up to the network, the signature check, the billing writer and
Postgres. Apple's answers are a stand-in's, signed with its own certificate chain.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import cast
from unittest.mock import AsyncMock, MagicMock, patch

from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, NoEncryption, PrivateFormat
import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.apple_signing import FakeApple, ms, notice, transaction, trusted_apple
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.test_payment_webhook_claim import _rows

from app.config.deployment import DeploymentKind, baseline_profile
from app.models.webhook_models import WebhookProcessingStatus
from app.services.payments import subscription_events
from app.services.payments.apple import products
from app.services.payments.apple.account_token import account_token
from app.services.payments.apple.missed_notifications import replay_missed_notifications
from shared.py.ids import new_object_id

NOW = datetime.now(UTC).replace(microsecond=0)
HISTORY = "https://api.storekit.apple.com/inApps/v1/notifications/history"
PROCESSED, IGNORED = WebhookProcessingStatus.PROCESSED, WebhookProcessingStatus.IGNORED


@pytest.fixture
def apple() -> Iterator[FakeApple]:
    profile = baseline_profile(DeploymentKind.PRODUCTION)
    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()).decode()
    with (
        trusted_apple() as trusted,
        patch.object(type(products.settings), "deployment", profile),
        patch.object(products.settings, "APPLE_IAP_PRIVATE_KEY", pem),
        patch.object(products.settings, "APPLE_IAP_KEY_ID", "KEY1"),
        patch.object(products.settings, "APPLE_IAP_ISSUER_ID", "issuer-1"),
        patch.object(subscription_events, "_after_activation", AsyncMock()),
        patch.object(subscription_events, "_after_transition", AsyncMock()),
        patch("app.services.payments.charges.capture"),
        patch("app.services.payments.webhook_delivery.schedule_account_sync", MagicMock()),
    ):
        yield trusted


def _missed(apple: FakeApple, user_id: str, kind: str, status: int, minute: int) -> dict[str, str]:
    bought = transaction(
        appAccountToken=str(account_token(user_id)),
        purchaseDate=ms(NOW),
        expiresDate=ms(NOW + timedelta(days=30)),
        signedDate=ms(NOW + timedelta(minutes=minute)),
    )
    signed = notice(
        apple, kind, status, uuid=f"missed-{kind}", signedTransactionInfo=apple.sign(bought)
    )
    return {"signedPayload": signed}


async def test_every_page_of_what_was_missed_lands_and_a_second_run_changes_nothing(
    pg_engine: AsyncEngine, make_user: MakeUser, apple: FakeApple
) -> None:
    user_id = await make_user(new_object_id())
    pages: dict[str | None, dict[str, object]] = {
        None: {
            "notificationHistory": [_missed(apple, user_id, "SUBSCRIBED", 1, 1)],
            "hasMore": True,
            "paginationToken": "page-2",
        },
        "page-2": {
            "notificationHistory": [_missed(apple, user_id, "EXPIRED", 2, 2)],
            "hasMore": False,
        },
    }
    asked: list[object] = []

    async def answer(_: object, method: str, url: str, **sent: object) -> httpx.Response:
        assert (method, url) == ("POST", HISTORY)
        asked.append(sent["json"])
        token = httpx.QueryParams(cast("dict[str, list[str]]", sent["params"])).get(
            "paginationToken"
        )
        return httpx.Response(200, json=pages[token])

    with patch.object(httpx.AsyncClient, "request", answer):
        first = await replay_missed_notifications(NOW)
        second = await replay_missed_notifications(NOW)

    assert (first, second) == ({PROCESSED: 2}, {IGNORED: 2})
    assert await _rows(pg_engine, "SELECT user_id, status FROM subscriptions") == [
        (user_id, "expired")
    ]
    assert (
        asked
        == [
            {
                "startDate": ms(NOW - timedelta(days=14)),
                "endDate": ms(NOW),
                "onlyFailures": True,
            }
        ]
        * 4
    )


async def test_nothing_is_asked_where_pro_is_not_sold_through_apple(apple: FakeApple) -> None:
    with (
        patch.object(products.settings, "APPLE_APP_ID", None),
        patch.object(httpx.AsyncClient, "request", AsyncMock()) as asked,
    ):
        assert (await replay_missed_notifications(NOW)).total() == 0
    asked.assert_not_awaited()


@pytest.mark.parametrize(
    "unset", ["APPLE_IAP_PRIVATE_KEY", "APPLE_IAP_KEY_ID", "APPLE_IAP_ISSUER_ID"]
)
async def test_selling_without_the_key_fails_loudly(apple: FakeApple, unset: str) -> None:
    with (
        patch.object(products.settings, unset, None),
        pytest.raises(RuntimeError, match="missed notifications cannot be fetched"),
    ):
        await replay_missed_notifications(NOW)
