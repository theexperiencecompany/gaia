"""End-to-end webhook delivery pipeline: signed HTTP delivery to workflow queueing / expiry."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
import json
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from httpx import AsyncClient
import pytest

from app.config.settings import settings
from app.constants.integrations import IntegrationStatus
from app.constants.workflows import WorkflowDelivery
from app.models.integration_models import IntegrationAccount, UserIntegrationDocument
from app.models.workflow_models import TriggerConfig, TriggerType, Workflow, WorkflowStep
from app.services.triggers.batching import PER_EMAIL_FALLBACK_WINDOW_SECONDS
from app.services.workflow.queue_service import WorkflowQueueService
from tests.composio_webhook_queue import WebhookQueue, webhook_queue
from tests.helpers import composio_webhook_headers, last_await

ENDPOINT = "/api/v1/webhook/composio"
MODULE = "app.api.v1.endpoints.webhook_composio"
TASKS = "app.workers.tasks.composio_webhook_tasks"
GMAIL_HANDLER_MODULE = "app.services.triggers.handlers.gmail"

TEST_SECRET = "hermetic-webhook-secret"
USER_ID = "507f1f77bcf86cd799439011"
WORKFLOW_ID = "wf_pipeline_001"

# A real Composio auth config from oauth_config.py — the expiry path must
# resolve the integration through the REAL config, not a mocked lookup.
CALENDAR_AUTH_CONFIG_ID = "ac_exqcpnLvCzGJ"


def _signed_headers(
    body: dict[str, Any],
    webhook_id: str,
    secret: str = TEST_SECRET,
    *,
    sent_at: datetime | None = None,
) -> dict[str, str]:
    return composio_webhook_headers(json.dumps(body).encode(), webhook_id, secret, sent_at=sent_at)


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


def _workflow(trigger_name: str = "gmail_new_message") -> Workflow:
    return Workflow(
        delivery=WorkflowDelivery.NOW,
        id=WORKFLOW_ID,
        user_id=USER_ID,
        title="Pipeline Workflow",
        prompt="Run this workflow",
        steps=[WorkflowStep(title="Step 1", description="Do something")],
        activated=True,
        trigger_config=TriggerConfig(
            type=TriggerType.INTEGRATION,
            trigger_name=trigger_name,
            composio_trigger_ids=[],
        ),
    )


@pytest.fixture
def _webhook_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    """Blank the real secret set by the hermetic fence and sign against a known one."""
    monkeypatch.setattr(settings, "COMPOSIO_WEBHOOK_SECRET", TEST_SECRET)


@pytest.fixture
def _redis():
    """Dedupe seam: every delivery is new unless a test says otherwise."""
    redis = MagicMock()
    redis.client.exists = AsyncMock(return_value=0)
    redis.client.set = AsyncMock(return_value=True)
    with patch(f"{MODULE}.redis_cache", redis):
        yield redis


@pytest.fixture
def _queue() -> Iterator[WebhookQueue]:
    """Hold the queued work until the test runs it through its real task."""
    with webhook_queue() as queue:
        yield queue


class TestTriggerDeliveryToQueuedExecution:
    """A signed GMAIL_NEW_GMAIL_MESSAGE delivery must become a queued workflow execution."""

    @pytest.fixture(autouse=True)
    def _single_account(self) -> Iterator[None]:
        """One account on record, so the event is not tagged with which inbox received it."""
        with patch(
            "app.services.integrations.integration_accounts.user_integration_repository.get_for_user",
            AsyncMock(return_value=None),
        ):
            yield

    @pytest.fixture(autouse=True)
    def _staying_owner(self) -> Iterator[None]:
        """Nobody here is deleting their account; a locked owner's workflows are skipped."""
        with patch("app.services.triggers.base.is_being_deleted", AsyncMock(return_value=False)):
            yield

    @pytest.fixture(autouse=True)
    def _noted_events(self) -> Iterator[AsyncMock]:
        """Record the per-workflow trigger count the handler stamps on every matched workflow."""
        noted = AsyncMock()
        with patch("app.services.triggers.base.workflow_repository.note_trigger_event", noted):
            yield noted

    async def test_a_signed_delivery_buffers_the_matched_workflow_for_a_batched_run(
        self,
        unauthenticated_client: AsyncClient,
        _webhook_secret: None,
        _redis: MagicMock,
        _queue: WebhookQueue,
        _noted_events: AsyncMock,
    ) -> None:
        """A delivery joins the daily batch; the per-event queue path once burned a day's budget in 3 min."""
        queue = AsyncMock()
        buffer = AsyncMock(return_value=True)
        body = _gmail_delivery()
        with (
            patch(
                f"{GMAIL_HANDLER_MODULE}.workflow_repository.find_active_integration_workflows",
                AsyncMock(return_value=[_workflow()]),
            ),
            # The poll-inbox strategy shares this event type but matches by
            # trigger id; no poll workflow exists in this scenario.
            patch(
                f"{GMAIL_HANDLER_MODULE}.workflow_repository.find_active_by_composio_trigger",
                AsyncMock(return_value=[]),
            ),
            patch(
                "app.services.triggers.base.get_signal_matching_context",
                AsyncMock(return_value="todo context"),
            ),
            patch("app.services.triggers.base.buffer_trigger_event", buffer),
            patch.object(WorkflowQueueService, "queue_workflow_execution", queue),
        ):
            response = await unauthenticated_client.post(
                ENDPOINT,
                content=json.dumps(body).encode(),
                headers=_signed_headers(body, "wh-e2e-1"),
            )
            await _queue.run()

        assert response.status_code == 200
        assert response.json()["message"] == "Webhook accepted"

        buffer.assert_awaited_once()
        workflow_id, user_id, data, window_seconds, context = last_await(buffer).args
        assert workflow_id == WORKFLOW_ID
        assert user_id == USER_ID
        assert data["payload"]["message_id"] == "msg-1"
        assert window_seconds == PER_EMAIL_FALLBACK_WINDOW_SECONDS
        # The stamp that tells the worker this run came from an integration
        # trigger, not a manual "run now".
        assert context["trigger_type"] == TriggerType.INTEGRATION.value
        assert context["tracked_todos_context"] == "todo context"
        _noted_events.assert_awaited_once_with([WORKFLOW_ID])
        queue.assert_not_awaited()

    async def test_a_signed_delivery_also_hands_the_event_to_subscribed_todos(
        self,
        unauthenticated_client: AsyncClient,
        _webhook_secret: None,
        _redis: MagicMock,
        _queue: WebhookQueue,
    ) -> None:
        """A tracked todo waiting on the same event must not be dropped by the no-match return."""
        enqueue = AsyncMock()
        body = _gmail_delivery()
        with (
            patch(
                f"{GMAIL_HANDLER_MODULE}.workflow_repository.find_active_integration_workflows",
                AsyncMock(return_value=[]),
            ),
            patch(
                f"{GMAIL_HANDLER_MODULE}.workflow_repository.find_active_by_composio_trigger",
                AsyncMock(return_value=[]),
            ),
            patch(
                "app.services.triggers.base.get_signal_matching_context",
                AsyncMock(return_value=""),
            ),
            patch("app.services.triggers.base.RedisPoolManager.get_pool", AsyncMock()),
            patch("app.services.triggers.base.enqueue_worker_job", enqueue),
        ):
            response = await unauthenticated_client.post(
                ENDPOINT,
                content=json.dumps(body).encode(),
                headers=_signed_headers(body, "wh-e2e-todo-1"),
            )
            await _queue.run()

        assert response.status_code == 200

        # No workflow matched, and the event still reached the todo side.
        enqueue.assert_awaited_once()
        _pool, task_name, trigger_names, trigger_id, user_id, payload = last_await(enqueue).args
        assert task_name == "dispatch_todo_subscriptions"
        # Inbound mail must never wake a watch on the user's sent mail.
        assert trigger_names == ["gmail_new_message"]
        assert user_id == USER_ID
        assert payload["payload"]["message_id"] == "msg-1"
        assert trigger_id is not None

    async def test_a_sent_mail_delivery_reaches_only_sent_mail_subscriptions(
        self,
        unauthenticated_client: AsyncClient,
        _webhook_secret: None,
        _redis: MagicMock,
        _queue: WebhookQueue,
    ) -> None:
        """The user's own reply is the event a thread todo waits on; it must reach the todo side."""
        enqueue = AsyncMock()
        find_by_user = AsyncMock(return_value=[])
        body = _gmail_sent_delivery()
        with (
            patch(
                f"{GMAIL_HANDLER_MODULE}.workflow_repository.find_active_integration_workflows",
                find_by_user,
            ),
            patch(
                f"{GMAIL_HANDLER_MODULE}.workflow_repository.find_active_by_composio_trigger",
                AsyncMock(return_value=[]),
            ),
            patch("app.services.triggers.base.RedisPoolManager.get_pool", AsyncMock()),
            patch("app.services.triggers.base.enqueue_worker_job", enqueue),
        ):
            response = await unauthenticated_client.post(
                ENDPOINT,
                content=json.dumps(body).encode(),
                headers=_signed_headers(body, "wh-e2e-sent-1"),
            )
            await _queue.run()

        assert response.json()["message"] == "Webhook accepted"
        find_by_user.assert_awaited_once_with(USER_ID, ["gmail_email_sent"])
        enqueue.assert_awaited_once()
        _pool, task_name, trigger_names, trigger_id, user_id, payload = last_await(enqueue).args
        assert task_name == "dispatch_todo_subscriptions"
        assert trigger_names == ["gmail_email_sent"]
        assert trigger_id == "ti_sent_nano"
        assert user_id == USER_ID
        assert payload["thread_id"] == "thread-1"

    async def test_a_sent_mail_delivery_buffers_its_workflow_on_the_daily_window(
        self,
        unauthenticated_client: AsyncClient,
        _webhook_secret: None,
        _redis: MagicMock,
        _queue: WebhookQueue,
    ) -> None:
        """Sent mail fires once per message too; a burst must join one batch, not queue a run each."""
        queue = AsyncMock()
        buffer = AsyncMock(return_value=True)
        body = _gmail_sent_delivery()
        with (
            patch(
                f"{GMAIL_HANDLER_MODULE}.workflow_repository.find_active_integration_workflows",
                AsyncMock(return_value=[_workflow("gmail_email_sent")]),
            ),
            patch(
                f"{GMAIL_HANDLER_MODULE}.workflow_repository.find_active_by_composio_trigger",
                AsyncMock(return_value=[]),
            ),
            patch(
                "app.services.triggers.base.get_signal_matching_context",
                AsyncMock(return_value=""),
            ),
            patch("app.services.triggers.base.RedisPoolManager.get_pool", AsyncMock()),
            patch("app.services.triggers.base.enqueue_worker_job", AsyncMock()),
            patch("app.services.triggers.base.buffer_trigger_event", buffer),
            patch.object(WorkflowQueueService, "queue_workflow_execution", queue),
        ):
            response = await unauthenticated_client.post(
                ENDPOINT,
                content=json.dumps(body).encode(),
                headers=_signed_headers(body, "wh-e2e-sent-batch-1"),
            )
            await _queue.run()

        assert response.status_code == 200
        buffer.assert_awaited_once()
        workflow_id, _user_id, data, window_seconds, _context = last_await(buffer).args
        assert workflow_id == WORKFLOW_ID
        assert data["thread_id"] == "thread-1"
        assert window_seconds == PER_EMAIL_FALLBACK_WINDOW_SECONDS
        queue.assert_not_awaited()

    async def test_a_bad_signature_is_refused_and_never_reaches_the_handler(
        self,
        unauthenticated_client: AsyncClient,
        _webhook_secret: None,
        _redis: MagicMock,
        _queue: WebhookQueue,
    ) -> None:
        queue = AsyncMock()
        body = _gmail_delivery()
        with (
            patch(
                f"{GMAIL_HANDLER_MODULE}.workflow_repository.find_active_integration_workflows",
                AsyncMock(),
            ),
            patch.object(WorkflowQueueService, "queue_workflow_execution", queue),
        ):
            response = await unauthenticated_client.post(
                ENDPOINT,
                content=json.dumps(body).encode(),
                headers=_signed_headers(body, "wh-e2e-bad", secret="attacker-secret"),
            )

        assert response.status_code == 401
        # A refused delivery is never marked accepted — otherwise the real sender's
        # retry would arrive to find itself already "processed".
        _redis.client.set.assert_not_awaited()
        queue.assert_not_awaited()

    @pytest.mark.regression
    @pytest.mark.parametrize(
        ("webhook_id", "age"),
        [("wh-captured", timedelta(hours=2)), ("", timedelta(0))],
        ids=["replayed after the dedupe key expired", "no id to dedupe on"],
    )
    async def test_a_signed_delivery_that_could_be_replayed_is_refused(
        self,
        unauthenticated_client: AsyncClient,
        _webhook_secret: None,
        _redis: MagicMock,
        _queue: WebhookQueue,
        webhook_id: str,
        age: timedelta,
    ) -> None:
        body = _gmail_delivery()

        response = await unauthenticated_client.post(
            ENDPOINT,
            content=json.dumps(body).encode(),
            headers=_signed_headers(body, webhook_id, sent_at=datetime.now(UTC) - age),
        )

        assert response.status_code == 401
        assert _queue.jobs == {}
        _redis.client.set.assert_not_awaited()

    async def test_a_redelivered_webhook_id_is_processed_exactly_once(
        self,
        unauthenticated_client: AsyncClient,
        _webhook_secret: None,
        _redis: MagicMock,
        _queue: WebhookQueue,
    ) -> None:
        # The first delivery is accepted; Composio's retry finds it was.
        _redis.client.exists = AsyncMock(side_effect=[0, 1])
        queue = AsyncMock()
        buffer = AsyncMock(return_value=True)
        body = _gmail_delivery()
        headers = _signed_headers(body, "wh-e2e-dupe")
        with (
            patch(
                f"{GMAIL_HANDLER_MODULE}.workflow_repository.find_active_integration_workflows",
                AsyncMock(return_value=[_workflow()]),
            ),
            # The poll-inbox strategy shares this event type but matches by
            # trigger id; no poll workflow exists in this scenario.
            patch(
                f"{GMAIL_HANDLER_MODULE}.workflow_repository.find_active_by_composio_trigger",
                AsyncMock(return_value=[]),
            ),
            patch(
                "app.services.triggers.base.get_signal_matching_context",
                AsyncMock(return_value=""),
            ),
            patch("app.services.triggers.base.buffer_trigger_event", buffer),
            patch.object(WorkflowQueueService, "queue_workflow_execution", queue),
        ):
            first = await unauthenticated_client.post(
                ENDPOINT, content=json.dumps(body).encode(), headers=headers
            )
            await _queue.run()
            second = await unauthenticated_client.post(
                ENDPOINT, content=json.dumps(body).encode(), headers=headers
            )

        assert first.json()["message"] == "Webhook accepted"
        assert second.json()["message"] == "Duplicate webhook ignored"
        buffer.assert_awaited_once()
        queue.assert_not_awaited()


class TestConnectionExpiryDelivery:
    """A signed connected_account.expired delivery must resolve via real oauth_config and expire."""

    async def test_an_expired_calendar_account_runs_the_expiry_transition(
        self,
        unauthenticated_client: AsyncClient,
        _webhook_secret: None,
        _redis: MagicMock,
        _queue: WebhookQueue,
        fake_redis: object,
    ) -> None:
        """The real expiry runs against the repository seam: the dead primary halts workflows."""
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
            patch(f"{TASKS}.pause_workflows_for_expired_integration", pause),
            patch(f"{TASKS}.pause_watches_for_expired_account", AsyncMock()) as pause_watches,
            patch(f"{TASKS}.announce_account_expiry", announce),
        ):
            response = await unauthenticated_client.post(
                ENDPOINT,
                content=json.dumps(body).encode(),
                headers=_signed_headers(body, "wh-e2e-exp"),
            )
            await _queue.run()

        assert response.status_code == 200
        assert response.json()["message"] == "Connection event accepted"

        saved = last_await(repository.save_accounts).kwargs
        assert saved["status"] == "expired"
        assert [a.status for a in saved["accounts"]] == ["expired"]
        pause.assert_awaited_once_with(USER_ID, "googlecalendar")
        # The integration's only account died, so its watches on every account stop too.
        pause_watches.assert_awaited_once_with(
            USER_ID, "googlecalendar", record.accounts[0].id, integration_expired=True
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
        _queue: WebhookQueue,
    ) -> None:
        pause = AsyncMock()
        expire = AsyncMock()
        body = _expired_connection_delivery()
        body["data"]["toolkit"]["slug"] = "SOME_TOOLKIT_WE_DO_NOT_HAVE"
        body["data"]["auth_config"]["id"] = "ac_unknown_config"
        with (
            patch(f"{TASKS}.pause_workflows_for_expired_integration", pause),
            patch(f"{TASKS}.expire_account", expire),
        ):
            response = await unauthenticated_client.post(
                ENDPOINT,
                content=json.dumps(body).encode(),
                headers=_signed_headers(body, "wh-e2e-unk"),
            )
            await _queue.run()

        assert response.json()["message"] == "Unknown integration ignored"
        pause.assert_not_awaited()
        expire.assert_not_awaited()
