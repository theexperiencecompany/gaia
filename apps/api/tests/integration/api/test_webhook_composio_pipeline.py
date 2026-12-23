"""End-to-end webhook delivery pipeline: signed HTTP delivery to workflow queueing / expiry."""

import asyncio
import base64
from collections.abc import Iterator
import hashlib
import hmac as hmac_mod
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from httpx import AsyncClient
import pytest

from app.config.settings import settings
from app.constants.integrations import IntegrationStatus
from app.constants.tasks import HEAR_APP_EVENT
from app.models.integration_models import IntegrationAccount, UserIntegrationDocument
from shared.py.wide_events import spawn_logged_task
from tests.helpers import last_await

ENDPOINT = "/api/v1/webhook/composio"
MODULE = "app.api.v1.endpoints.webhook_composio"

TEST_SECRET = "hermetic-webhook-secret"
USER_ID = "507f1f77bcf86cd799439011"
WORKFLOW_ID = "wf_pipeline_001"

# A real Composio auth config from oauth_config.py — the expiry path must
# resolve the integration through the REAL config, not a mocked lookup.
CALENDAR_AUTH_CONFIG_ID = "ac_exqcpnLvCzGJ"


def _sign(body: bytes, webhook_id: str, timestamp: str, secret: str) -> str:
    """Sign a body using the exact scheme app/utils/webhook_utils.py verifies."""
    signed = webhook_id.encode() + b"." + timestamp.encode() + b"." + body
    digest = hmac_mod.new(secret.encode(), signed, hashlib.sha256).digest()
    return f"v1,{base64.b64encode(digest).decode()}"


def _signed_headers(body: dict[str, Any], webhook_id: str, secret: str = TEST_SECRET) -> dict:
    payload = json.dumps(body).encode()
    timestamp = "1700000000"
    return {
        "content-type": "application/json",
        "webhook-id": webhook_id,
        "webhook-timestamp": timestamp,
        "webhook-signature": _sign(payload, webhook_id, timestamp, secret),
    }


def _gmail_delivery() -> dict:
    return {
        "type": "gmail_new_gmail_message",
        "timestamp": "2026-08-10T05:44:33Z",
        "data": {
            "connection_id": "conn-1",
            "connection_nano_id": "nano-1",
            "trigger_nano_id": "ti_nano",
            "trigger_id": "uuid-1",
            "user_id": USER_ID,
            "payload": {"message_id": "msg-1", "message_text": "hello"},
        },
    }


def _gmail_sent_delivery() -> dict:
    """GMAIL_EMAIL_SENT_TRIGGER at toolkit 20261105_00: recipients is one comma-separated string."""
    return {
        "type": "gmail_email_sent_trigger",
        "timestamp": "2026-09-27T05:44:33Z",
        "data": {
            "connection_id": "conn-1",
            "connection_nano_id": "nano-1",
            "trigger_nano_id": "ti_sent_nano",
            "trigger_id": "uuid-2",
            "user_id": USER_ID,
            "thread_id": "thread-1",
            "message_id": "msg-sent-1",
            "sender": "me@example.com",
            "recipients": "alice@acme.com, bob@acme.com",
            "to": "alice@acme.com",
            "cc": "bob@acme.com",
            "bcc": None,
            "subject": "Re: Invoice 4021",
            "message_timestamp": "2026-09-27T05:44:00Z",
            "payload": {},
        },
    }


def _expired_connection_delivery() -> dict:
    return {
        "id": "msg_847cdfcd",
        "type": "composio.connected_account.expired",
        "timestamp": "2026-08-10T05:44:33Z",
        "data": {
            "id": "ca_xxxxxxxxxxxx",
            "user_id": USER_ID,
            "status": "EXPIRED",
            "status_reason": "refresh_token_revoked",
            "is_disabled": False,
            "toolkit": {"slug": "GOOGLECALENDAR"},
            "auth_config": {
                "id": CALENDAR_AUTH_CONFIG_ID,
                "auth_scheme": "OAUTH2",
                "is_composio_managed": True,
                "is_disabled": False,
            },
            "state": {"authScheme": "OAUTH2", "val": {"status": "EXPIRED"}},
            "data": {},
            "params": {},
            "created_at": "2026-05-02T09:12:44Z",
            "updated_at": "2026-08-10T05:44:33Z",
        },
    }


@pytest.fixture
def _webhook_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    """Blank the real secret set by the hermetic fence and sign against a known one."""
    monkeypatch.setattr(settings, "COMPOSIO_WEBHOOK_SECRET", TEST_SECRET)


@pytest.fixture
def _redis():
    """Dedupe seam: every key is unclaimed unless a test says otherwise."""
    redis = MagicMock()
    redis.client.set = AsyncMock(return_value=True)
    with patch(f"{MODULE}.redis_cache", redis):
        yield redis


@pytest.fixture
def _spawned():
    """Keep spawn_logged_task REAL but hand back its tasks so each test can await them."""
    spawned: list[asyncio.Task] = []

    def _recording_spawn(operation: str, coro: Any, **ctx: Any) -> asyncio.Task:
        task = spawn_logged_task(operation, coro, **ctx)
        spawned.append(task)
        return task

    with patch(f"{MODULE}.spawn_logged_task", side_effect=_recording_spawn):
        yield spawned


async def _drain(spawned: list[asyncio.Task]) -> None:
    if spawned:
        await asyncio.wait_for(asyncio.gather(*spawned, return_exceptions=True), timeout=5)


class TestTriggerDeliveryToQueuedExecution:
    """A signed GMAIL_NEW_GMAIL_MESSAGE delivery must become a queued job that offers it to the tasks."""

    @pytest.fixture(autouse=True)
    def _single_account(self) -> Iterator[None]:
        """One account on record, so the event is not tagged with which inbox received it."""
        with patch(
            "app.services.integrations.integration_accounts.user_integration_repository.get_for_user",
            AsyncMock(return_value=None),
        ):
            yield

    async def test_a_sent_mail_delivery_reaches_only_what_listens_for_sent_mail(
        self,
        unauthenticated_client: AsyncClient,
        _webhook_secret: None,
        _redis: MagicMock,
        _spawned: list,
    ) -> None:
        """The user's own reply is the event a thread's task waits on; it must reach the tasks."""
        enqueue = AsyncMock()
        body = _gmail_sent_delivery()
        with (
            patch("app.services.triggers.base.RedisPoolManager.get_pool", AsyncMock()),
            patch("app.services.triggers.base.enqueue_worker_job", enqueue),
        ):
            response = await unauthenticated_client.post(
                ENDPOINT,
                content=json.dumps(body).encode(),
                headers=_signed_headers(body, "wh-e2e-sent-1"),
            )
            await _drain(_spawned)

        assert response.json()["message"] == "Webhook accepted"
        enqueue.assert_awaited_once()
        _pool, job, event = last_await(enqueue).args
        assert job == HEAR_APP_EVENT
        assert (event.trigger_name, event.provider_trigger_id, event.user_id) == (
            "gmail_email_sent",
            "ti_sent_nano",
            USER_ID,
        )
        assert event.payload["thread_id"] == "thread-1"


class TestConnectionExpiryDelivery:
    """A signed connected_account.expired delivery must resolve via real oauth_config and expire."""

    async def test_an_expired_calendar_account_runs_the_expiry_transition(
        self,
        unauthenticated_client: AsyncClient,
        _webhook_secret: None,
        _redis: MagicMock,
        _spawned: list,
        fake_redis: object,
    ) -> None:
        """The real expiry runs against the repository seam: the dead primary halts tasks."""
        record = UserIntegrationDocument(
            user_id=USER_ID,
            integration_id="googlecalendar",
            status=IntegrationStatus.CONNECTED,
            accounts=[
                IntegrationAccount(
                    id="acct_work",
                    connected_account_id="ca_xxxxxxxxxxxx",
                    label="work@acme.com",
                )
            ],
            primary_account_id="acct_work",
        )
        repository = MagicMock()
        repository.get_for_user = AsyncMock(return_value=record)
        repository.save_accounts = AsyncMock(
            side_effect=lambda user_id, integration_id, **f: record.model_copy(
                update={"status": f["status"], "accounts": f["accounts"]}
            )
        )
        pause = AsyncMock(return_value=["Standup prep"])
        announce = AsyncMock()
        body = _expired_connection_delivery()
        with (
            patch(
                "app.services.integrations.integration_accounts.user_integration_repository",
                repository,
            ),
            patch("app.services.integrations.integration_expiry.schedule_user_integrations_sync"),
            patch(f"{MODULE}.app_lost", pause),
            patch(f"{MODULE}.announce_account_expiry", announce),
        ):
            response = await unauthenticated_client.post(
                ENDPOINT,
                content=json.dumps(body).encode(),
                headers=_signed_headers(body, "wh-e2e-exp"),
            )
            await _drain(_spawned)

        assert response.status_code == 200
        assert response.json()["message"] == "Connection event accepted"

        saved = last_await(repository.save_accounts).kwargs
        assert saved["status"] == "expired"
        assert [a.status for a in saved["accounts"]] == ["expired"]
        # The integration's only account died, so what listens to any of its accounts stops too.
        pause.assert_awaited_once_with(
            USER_ID, "googlecalendar", record.accounts[0].id, is_primary=True, is_last=True
        )
        user_id, integration_id, expired, paused, reason = last_await(announce).args
        assert (user_id, integration_id, paused, reason) == (
            USER_ID,
            "googlecalendar",
            ["Standup prep"],
            "refresh_token_revoked",
        )
        assert expired.integration_expired is True

    async def test_an_unrecognised_toolkit_is_acked_without_touching_any_user(
        self,
        unauthenticated_client: AsyncClient,
        _webhook_secret: None,
        _redis: MagicMock,
        _spawned: list,
    ) -> None:
        pause = AsyncMock()
        expire = AsyncMock()
        body = _expired_connection_delivery()
        body["data"]["toolkit"]["slug"] = "SOME_TOOLKIT_WE_DO_NOT_HAVE"
        body["data"]["auth_config"]["id"] = "ac_unknown_config"
        with (
            patch(f"{MODULE}.app_lost", pause),
            patch(f"{MODULE}.expire_account", expire),
        ):
            response = await unauthenticated_client.post(
                ENDPOINT,
                content=json.dumps(body).encode(),
                headers=_signed_headers(body, "wh-e2e-unk"),
            )
            await _drain(_spawned)

        assert response.json()["message"] == "Unknown integration ignored"
        pause.assert_not_awaited()
        expire.assert_not_awaited()
