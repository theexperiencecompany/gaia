"""POST /api/v1/webhook/email/undelivered: who may report, and what the alert is given."""

from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest

from app.api.v1.endpoints import webhook_email
from app.config.settings import settings
from app.constants.delivery_alerts import DeliveryFailureKind
from app.constants.notifications import NotificationChannel
from app.core.exception_handlers import register_exception_handlers
from app.schemas.delivery_failures import DeliveryFailure
from tests.helpers import last_await

URL = "/api/v1/webhook/email/undelivered"
TOKEN = "shared-token"  # pragma: allowlist secret
DELIVERY_ID = "a" * 64
REPORT = {
    "delivery_id": DELIVERY_ID,
    "code": "E_ACCOUNT_SUSPENDED",
    "detail": "Email Sending is paused.",
}


@pytest.fixture
def queued() -> AsyncMock:
    return AsyncMock()


@pytest.fixture
async def client(queued: AsyncMock) -> AsyncGenerator[AsyncClient]:
    app = FastAPI()
    register_exception_handlers(app)
    app.include_router(webhook_email.router, prefix="/api/v1")
    with (
        patch.object(settings, "EMAIL_WORKER_TOKEN", TOKEN),
        patch.object(webhook_email, "queue_delivery_failure", queued),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as ac:  # NOSONAR
            yield ac


async def test_an_unsent_email_is_queued_for_the_delivery_alerts(
    client: AsyncClient, queued: AsyncMock
) -> None:
    response = await client.post(URL, json=REPORT, headers={"Authorization": f"Bearer {TOKEN}"})

    assert response.status_code == 202
    (failure,) = last_await(queued).args
    # Read back the way the alerting job does: from JSON, off the queue.
    stored = DeliveryFailure.model_validate_json(failure.model_dump_json())
    assert stored.platform is NotificationChannel.EMAIL
    assert stored.kind is DeliveryFailureKind.SEND_FAILED
    assert (stored.error_code, stored.error_message) == (REPORT["code"], REPORT["detail"])
    assert (stored.envelope_id, stored.reporter) == (DELIVERY_ID, "email-worker")


@pytest.mark.parametrize("header", ["", "Bearer wrong", TOKEN, f"Bearer {TOKEN}x"])
async def test_anyone_else_is_refused(client: AsyncClient, queued: AsyncMock, header: str) -> None:
    response = await client.post(URL, json=REPORT, headers={"Authorization": header})

    assert response.status_code == 401
    queued.assert_not_awaited()


@pytest.mark.parametrize("header", ["Bearer None", "Bearer ", "Bearer undefined", ""])
async def test_nobody_may_report_where_no_token_is_set(
    client: AsyncClient, queued: AsyncMock, header: str
) -> None:
    with patch.object(settings, "EMAIL_WORKER_TOKEN", None):
        response = await client.post(URL, json=REPORT, headers={"Authorization": header})

    assert response.status_code == 401
    queued.assert_not_awaited()
