"""Tests for app/api/v1/endpoints/webhook_composio.py.

The endpoint module is resolved at test time, never imported at module scope: on
the base revision, importing it standalone trips a circular import
(triggers -> workflow -> trigger_service -> triggers) that this branch removes by
emptying the dead app/services/workflow/__init__.py barrel. The regression lane
replays the marked test below against that revision, where a module-scope import
would fail at collection and prove nothing.
"""

import asyncio
import importlib
import json
from unittest.mock import AsyncMock, MagicMock, patch, sentinel

from httpx import AsyncClient
from prometheus_client import REGISTRY
from pydantic import AliasChoices, AliasPath, ValidationError
import pytest

from app.models.integration_models import IntegrationAccount
from app.models.webhook_models import ComposioWebhookEvent
from app.services.composio.webhook_metrics import (
    INTEGRATION_TOKEN_REFRESH_TOTAL,
    TRIGGER_WEBHOOK_TOTAL,
    create_composio_webhook_series,
)
from app.services.integrations.integration_expiry import AccountExpired
from tests.helpers import captured_wide_event, last_await, series_labels
from tests.integration_account_factories import EXPIRED_AT

ENDPOINT = "/api/v1/webhook/composio"
MODULE = "app.api.v1.endpoints.webhook_composio"
TASKS = "app.workers.tasks.composio_webhook_tasks"


def _tasks():
    """Resolve the queued work's module on use — see the module docstring."""
    return importlib.import_module(TASKS)


# A real Composio auth config whose toolkit slug is GOOGLECALENDAR (oauth_config.py).
CALENDAR_AUTH_CONFIG_ID = "ac_exqcpnLvCzGJ"


def _expired_connection_event(
    toolkit: str = "NOTION",
    *,
    status: str = "EXPIRED",
    auth_config_id: str = "ac_test_config",
) -> dict:
    """Build a composio.connected_account.expired delivery, shaped like the SDK's ConnectionExpiredEvent, carrying none of the trigger identifiers ComposioWebhookEvent requires."""
    return {
        "id": "msg_847cdfcd",
        "type": "composio.connected_account.expired",
        "timestamp": "2026-08-10T05:44:33Z",
        "metadata": {"project_id": "proj_x", "org_id": "org_x"},
        "data": {
            "id": "ca_xxxxxxxxxxxx",
            "user_id": "507f1f77bcf86cd799439011",
            "status": status,
            "status_reason": "refresh_token_revoked",
            "is_disabled": False,
            "toolkit": {"slug": toolkit},
            "auth_config": {
                "id": auth_config_id,
                "auth_scheme": "OAUTH2",
                "is_composio_managed": True,
                "is_disabled": False,
            },
            "state": {"authScheme": "OAUTH2", "val": {"status": status}},
            "data": {},
            "params": {},
            "created_at": "2026-05-02T09:12:44Z",
            "updated_at": "2026-08-10T05:44:33Z",
        },
    }


def _new_delivery(*, seen: bool = False) -> MagicMock:
    """Redis as it is for a delivery Composio sent for the first time, or one already accepted."""
    redis = MagicMock()
    redis.client.exists = AsyncMock(return_value=int(seen))
    redis.client.set = AsyncMock(return_value=True)
    return redis


@pytest.fixture
def _accepted_delivery():
    """Signature verified and the delivery new, so the body reaches the router."""
    with (
        patch(f"{MODULE}.verify_composio_webhook_signature", AsyncMock()),
        patch(f"{MODULE}.redis_cache", _new_delivery()),
        patch(f"{MODULE}.RedisPoolManager.get_pool", AsyncMock(return_value=sentinel.pool)),
    ):
        yield


@pytest.mark.usefixtures("_accepted_delivery")
class TestMalformedBody:
    """A 500 on a body nobody can fix becomes an endless redelivery loop."""

    @pytest.mark.regression
    @pytest.mark.parametrize(
        ("raw_body", "label"),
        [(b"[]", "array"), (b'"nope"', "string"), (b"7", "number"), (b"null", "null")],
    )
    async def test_a_json_body_that_is_not_an_object_is_acked_not_raised(
        self, unauthed_client: AsyncClient, raw_body: bytes, label: str
    ) -> None:
        response = await unauthed_client.post(
            ENDPOINT,
            content=raw_body,
            headers={"content-type": "application/json", "webhook-id": f"conn-nonobject-{label}"},
        )

        assert response.status_code < 500, "A malformed body must be acked or refused, never 500'd"
        assert response.json()["message"] == "Webhook body not understood"

    async def test_the_drop_is_logged_with_the_type_that_arrived(
        self, unauthed_client: AsyncClient
    ) -> None:
        """Composio publishes no schema for this, so the logged type is the only evidence of what it actually sent."""
        with patch(f"{MODULE}.log") as mock_log:
            await unauthed_client.post(
                ENDPOINT,
                content=b"[]",
                headers={"content-type": "application/json", "webhook-id": "conn-nonobject-log"},
            )

        mock_log.error.assert_called_once()
        assert "not a JSON object" in mock_log.error.call_args.args[0]
        assert mock_log.error.call_args.kwargs == {"body_type": "list"}


@pytest.mark.usefixtures("_accepted_delivery")
class TestConnectionEventRouting:
    """A connection-lifecycle event carries none of the trigger identifiers the trigger model requires, so routing runs on the raw body before any model is built."""

    async def test_an_expired_connection_event_is_routed_to_the_connection_handler(
        self, unauthed_client: AsyncClient
    ) -> None:
        body = _expired_connection_event()

        with patch(f"{MODULE}.enqueue_worker_job") as queue:
            response = await unauthed_client.post(
                ENDPOINT,
                content=json.dumps(body).encode(),
                headers={"content-type": "application/json", "webhook-id": "conn-expired-1"},
            )

        assert response.status_code == 200
        assert response.json()["message"] == "Connection event accepted"
        queue.assert_called_once()

    async def test_the_handler_receives_the_delivered_body_not_a_placeholder(
        self, unauthed_client: AsyncClient
    ) -> None:
        """The toolkit in THIS delivery is what decides which integration expires."""
        body = _expired_connection_event(toolkit="NOT_A_REAL_TOOLKIT")

        response = await unauthed_client.post(
            ENDPOINT,
            content=json.dumps(body).encode(),
            headers={"content-type": "application/json", "webhook-id": "conn-expired-2"},
        )

        assert response.status_code == 200
        assert response.json()["message"] == "Unknown integration ignored"


async def _post_event(client: AsyncClient, body: dict, webhook_id: str):
    return await client.post(
        ENDPOINT,
        content=json.dumps(body).encode(),
        headers={"content-type": "application/json", "webhook-id": webhook_id},
    )


def _ns_fields(log_mock) -> dict:
    """Every field folded onto the composio_connection wide-event namespace."""
    fields: dict = {}
    for c in log_mock.set_ns.call_args_list:
        assert c.args[0] == "composio_connection", f"wrong namespace: {c.args[0]}"
        fields.update(c.kwargs)
    return fields


def _set_fields(log_mock) -> dict:
    fields: dict = {}
    for c in log_mock.set.call_args_list:
        fields.update(c.kwargs)
    return fields


@pytest.mark.usefixtures("_accepted_delivery")
class TestConnectionEventOutcomes:
    """Every branch acknowledges, since a non-2xx makes Composio redeliver an unfixable event, so the ack message is the only signal of which branch ran."""

    async def test_a_status_that_is_not_terminal_is_acked_without_expiring(
        self, unauthed_client: AsyncClient
    ) -> None:
        """INITIALIZING/ACTIVE arrive on the same event; expiring on them would kill a connection that is merely mid-handshake."""
        body = _expired_connection_event(status="INITIALIZING")

        with patch(f"{MODULE}.enqueue_worker_job") as queue:
            response = await _post_event(unauthed_client, body, "conn-live-status")

        assert response.json()["message"] == "Connection status not terminal"
        queue.assert_not_called()

    async def test_an_envelope_that_does_not_parse_is_acked_and_logged(
        self, unauthed_client: AsyncClient
    ) -> None:
        body = _expired_connection_event()
        del body["data"]["toolkit"]

        with patch(f"{MODULE}.log") as mock_log:
            response = await _post_event(unauthed_client, body, "conn-unparseable")

        assert response.json()["message"] == "Connection event not understood"
        mock_log.error.assert_called_once()
        assert "Unparseable connection event" in mock_log.error.call_args.args[0]
        kwargs = mock_log.error.call_args.kwargs
        assert kwargs["event_type"] == "composio.connected_account.expired"
        assert kwargs["error_type"] == "ValidationError"
        # The text, not just its presence: this string is the only thing that says
        # WHICH field Composio omitted, and it is what a reader debugs from.
        assert "toolkit" in kwargs["error"]

    async def test_an_unrecognised_toolkit_is_logged_with_what_arrived(
        self, unauthed_client: AsyncClient
    ) -> None:
        """Composio can add a toolkit before GAIA maps it; the warning is the only signal that a real user's connection died unhandled."""
        body = _expired_connection_event(toolkit="NOT_A_REAL_TOOLKIT")

        with patch(f"{MODULE}.log") as mock_log:
            response = await _post_event(unauthed_client, body, "conn-unknown-toolkit")

        assert response.json()["message"] == "Unknown integration ignored"
        mock_log.warning.assert_called_once()
        assert "unrecognised integration" in mock_log.warning.call_args.args[0]
        assert mock_log.warning.call_args.kwargs == {
            "toolkit": "NOT_A_REAL_TOOLKIT",
            "auth_config_id": "ac_test_config",
        }

    async def test_the_auth_config_identifies_the_integration_when_the_toolkit_does_not(
        self, unauthed_client: AsyncClient
    ) -> None:
        """The toolkit slug is a fallback; dropping the auth-config lookup strands every event whose slug GAIA does not map."""
        body = _expired_connection_event(
            toolkit="NOT_A_REAL_TOOLKIT", auth_config_id=CALENDAR_AUTH_CONFIG_ID
        )

        with patch(f"{MODULE}.enqueue_worker_job") as queue:
            response = await _post_event(unauthed_client, body, "conn-by-auth-config")

        assert response.json()["message"] == "Connection event accepted"
        queue.assert_called_once()


@pytest.mark.usefixtures("_accepted_delivery")
class TestTheExpiryIsHandedOffCorrectly:
    async def test_the_queued_job_carries_this_account_user_and_reason(
        self, unauthed_client: AsyncClient
    ) -> None:
        """The wrong user here expires a stranger's integration; the wrong account id fails to invalidate the dead one."""
        body = _expired_connection_event()

        with patch(f"{MODULE}.enqueue_worker_job") as queue:
            response = await _post_event(unauthed_client, body, "conn-handoff")

        assert response.json()["message"] == "Connection event accepted"
        queue.assert_awaited_once_with(
            sentinel.pool,
            "expire_composio_connection",
            "507f1f77bcf86cd799439011",
            "notion",
            "refresh_token_revoked",
            "ca_xxxxxxxxxxxx",
            _job_id="composio:conn-handoff",
            _queue_name="arq:queue:composio-webhooks",
        )

    async def test_the_wide_event_names_the_keys_a_delivery_carried_beyond_the_schema(
        self, unauthed_client: AsyncClient
    ) -> None:
        """Report the delivered shape, so an undeclared field Composio added is visible."""
        body = {
            **_expired_connection_event(),
            "sdk_version": "3.9.1",
            "data": {**_expired_connection_event()["data"], "sdk_hint": "new-field"},
        }

        with patch(f"{MODULE}.enqueue_worker_job"), patch(f"{MODULE}.log") as mock_log:
            await _post_event(unauthed_client, body, "conn-extra-keys")

        fields = _ns_fields(mock_log)
        assert "sdk_version" in fields["envelope_keys"]
        assert "sdk_hint" in fields["data_keys"]

    async def test_the_wide_event_records_the_connection_it_acted_on(
        self, unauthed_client: AsyncClient
    ) -> None:
        """The webhook runs with no user watching, so this event is the only record, and must never carry state, which holds the account's tokens."""
        body = _expired_connection_event()

        with patch(f"{MODULE}.enqueue_worker_job"), patch(f"{MODULE}.log") as mock_log:
            await _post_event(unauthed_client, body, "conn-wide-event")

        assert _ns_fields(mock_log) == {
            "envelope_keys": ["data", "id", "metadata", "timestamp", "type"],
            "data_keys": sorted(body["data"]),
            "connected_account_id": "ca_xxxxxxxxxxxx",
            "status": "EXPIRED",
            "status_reason": "refresh_token_revoked",
            "toolkit": "NOTION",
            "auth_config_id": "ac_test_config",
            "integration_id": "notion",
        }
        assert _set_fields(mock_log) == {
            "user": {"id": "507f1f77bcf86cd799439011"},
            "operation": "webhook_accepted",
            "outcome": "success",
        }


class TestTheBackgroundExpiry:
    """Runs detached from the request, so a stall that logs nothing would leave a user's integration reading as connected forever."""

    @staticmethod
    def _expired(*, stops_workflows: bool) -> AccountExpired:
        account = IntegrationAccount(
            id="acct_1",
            connected_account_id="ca_1",
            label="a@b.c",
            expired_at=EXPIRED_AT,
        )
        return AccountExpired(
            account=account,
            account_count=2,
            was_primary=stops_workflows,
            integration_expired=False,
        )

    async def test_a_dead_account_that_halts_workflows_pauses_them_and_names_them(self) -> None:
        """The paused titles become the notification copy, so the pause completes first and hands them over."""
        expired = self._expired(stops_workflows=True)
        with (
            patch(f"{TASKS}.expire_account", AsyncMock(return_value=expired)) as expire,
            patch(
                f"{TASKS}.pause_workflows_for_expired_integration",
                AsyncMock(return_value=["Morning digest"]),
            ) as pause,
            patch(f"{TASKS}.pause_watches_for_expired_account", AsyncMock()) as pause_watches,
            patch(f"{TASKS}.announce_account_expiry", AsyncMock()) as announce,
        ):
            await _tasks().expire_composio_connection(
                {}, "user-1", "gmail", "refresh_token_revoked", "ca_1"
            )

        expire.assert_awaited_once_with(
            "user-1", "gmail", "ca_1", trigger="webhook", reason="refresh_token_revoked"
        )
        pause.assert_awaited_once_with("user-1", "gmail")
        pause_watches.assert_awaited_once_with(
            "user-1", "gmail", "acct_1", integration_expired=False
        )
        announce.assert_awaited_once_with(
            "user-1", "gmail", expired, ["Morning digest"], "refresh_token_revoked"
        )

    async def test_a_secondary_account_dying_pauses_only_its_own_watches(self) -> None:
        """Workflows run as the primary, so they keep going; the dead account's watches stop."""
        expired = self._expired(stops_workflows=False)
        with (
            patch(f"{TASKS}.expire_account", AsyncMock(return_value=expired)),
            patch(f"{TASKS}.pause_workflows_for_expired_integration", AsyncMock()) as pause,
            patch(f"{TASKS}.pause_watches_for_expired_account", AsyncMock()) as pause_watches,
            patch(f"{TASKS}.announce_account_expiry", AsyncMock()) as announce,
        ):
            await _tasks().expire_composio_connection({}, "user-1", "gmail", "revoked", "ca_1")

        pause.assert_not_awaited()
        pause_watches.assert_awaited_once_with(
            "user-1", "gmail", "acct_1", integration_expired=False
        )
        announce.assert_awaited_once_with("user-1", "gmail", expired, [], "revoked")

    async def test_an_account_that_changed_nothing_is_not_announced(self) -> None:
        with (
            patch(f"{TASKS}.expire_account", AsyncMock(return_value=None)),
            patch(f"{TASKS}.pause_workflows_for_expired_integration", AsyncMock()) as pause,
            patch(f"{TASKS}.pause_watches_for_expired_account", AsyncMock()) as pause_watches,
            patch(f"{TASKS}.announce_account_expiry", AsyncMock()) as announce,
        ):
            await _tasks().expire_composio_connection({}, "user-1", "gmail", "revoked", "ca_gone")

        pause.assert_not_awaited()
        pause_watches.assert_not_awaited()
        announce.assert_not_awaited()

    async def test_the_job_says_whose_connection_it_expired(self) -> None:
        with patch(f"{TASKS}.expire_account", AsyncMock(return_value=None)):
            async with captured_wide_event() as event:
                await _tasks().expire_composio_connection({}, "user-1", "gmail", "revoked", "ca_1")

        assert event["user"] == {"id": "user-1"}
        assert event["webhook"] == {"integration_id": "gmail"}

    async def test_a_stall_is_logged_rather_than_disappearing_with_the_task(self) -> None:
        async def _never_finishes(*_a: object, **_k: object) -> None:
            await asyncio.sleep(10)

        with (
            patch(f"{TASKS}.WEBHOOK_TASK_TIMEOUT", 0.01),
            patch(f"{TASKS}.expire_account", _never_finishes),
            patch(f"{TASKS}.announce_account_expiry", AsyncMock()) as announce,
            patch(f"{TASKS}.log") as mock_log,
        ):
            await _tasks().expire_composio_connection({}, "user-1", "gmail", "revoked", "ca_1")

        announce.assert_not_awaited()
        mock_log.error.assert_called_once()
        assert "timed out" in mock_log.error.call_args.args[0].lower()
        assert mock_log.error.call_args.kwargs == {
            "timeout_s": 0.01,
            "user_id": "user-1",
            "integration_id": "gmail",
        }


def _trigger_event(event_type: str = "gmail_new_gmail_message") -> dict:
    """Build a Composio trigger delivery — the other branch of this endpoint."""
    return {
        "type": event_type,
        "timestamp": "2026-08-10T05:44:33Z",
        "data": {
            "connection_id": "conn-1",
            "connection_nano_id": "nano-1",
            "trigger_nano_id": "trig-nano-1",
            "trigger_id": "trig-1",
            "user_id": "507f1f77bcf86cd799439011",
            "payload": {"subject": "hi"},
        },
    }


class TestStampedDeliveryIds:
    """Composio stamps the trigger ids inside data, not beside it.

    The alias reads the wire path first and the plain name second, so a delivery
    carrying both keeps the one Composio actually stamped, and a missing id is
    reported at data.<name> — where Composio put it — rather than at the top level.
    """

    @pytest.mark.regression
    def test_the_wire_path_is_read_before_the_plain_name(self) -> None:
        # Function scope: the helper is absent on base, where a module import
        # would fail collection instead of failing this test.
        from app.models.webhook_models import _stamped_in_data

        assert _stamped_in_data("connection_id") == AliasChoices(
            AliasPath("data", "connection_id"), "connection_id"
        )

    @pytest.mark.regression
    def test_ids_stamped_inside_data_validate(self) -> None:
        event = ComposioWebhookEvent.model_validate(_trigger_event())

        assert event.connection_id == "conn-1"
        assert event.trigger_id == "trig-1"
        assert event.user_id == "507f1f77bcf86cd799439011"

    def test_ids_given_directly_validate_too(self) -> None:
        body = {
            "type": "gmail_new_gmail_message",
            "timestamp": "2026-08-10T05:44:33Z",
            "data": {"payload": {"subject": "hi"}},
            "connection_id": "conn-direct",
            "connection_nano_id": "nano-direct",
            "trigger_nano_id": "trig-nano-direct",
            "trigger_id": "trig-direct",
            "user_id": "507f1f77bcf86cd799439011",
        }

        event = ComposioWebhookEvent.model_validate(body)

        assert event.connection_id == "conn-direct"
        assert event.trigger_id == "trig-direct"

    @pytest.mark.regression
    def test_a_missing_id_is_reported_where_composio_put_it(self) -> None:
        body = _trigger_event()
        del body["data"]["trigger_id"]

        with pytest.raises(ValidationError) as caught:
            ComposioWebhookEvent.model_validate(body)

        assert caught.value.errors(include_url=False, include_input=False) == [
            {
                "type": "missing",
                "loc": ("data", "trigger_id"),
                "msg": "Field required",
            }
        ]


class TestDeliveryGuards:
    """Signature and replay checks run before anything reads the body, since Composio retries aggressively and a delivery processed twice fires a workflow twice."""

    async def test_every_delivery_is_signature_checked_against_its_own_request(
        self, unauthed_client: AsyncClient
    ) -> None:
        with (
            patch(f"{MODULE}.verify_composio_webhook_signature", AsyncMock()) as verify,
            patch(f"{MODULE}.redis_cache", _new_delivery(seen=True)),
        ):
            await _post_event(unauthed_client, _trigger_event(), "sig-check-1")

        verify.assert_awaited_once()
        # The real request, not a placeholder: the signature is computed over this
        # delivery's headers and body.
        assert last_await(verify).args[0].url.path == ENDPOINT

    async def test_a_delivery_already_accepted_does_no_work(
        self, unauthed_client: AsyncClient
    ) -> None:
        redis = _new_delivery(seen=True)
        with (
            patch(f"{MODULE}.verify_composio_webhook_signature", AsyncMock()),
            patch(f"{MODULE}.redis_cache", redis),
            patch(f"{MODULE}.enqueue_worker_job") as queue,
        ):
            response = await _post_event(unauthed_client, _trigger_event(), "dupe-1")

        assert response.json()["message"] == "Duplicate webhook ignored"
        redis.client.exists.assert_awaited_once_with("webhook:composio:dupe-1")
        queue.assert_not_awaited()

    @pytest.mark.usefixtures("_accepted_delivery")
    @pytest.mark.parametrize("body", [_trigger_event(), _expired_connection_event()])
    async def test_a_copy_that_arrives_while_the_first_is_queued_is_a_duplicate(
        self, unauthed_client: AsyncClient, body: dict
    ) -> None:
        with patch(f"{MODULE}.enqueue_worker_job", AsyncMock(return_value=None)):
            response = await _post_event(unauthed_client, body, "racing-1")

        assert response.json()["message"] == "Duplicate webhook ignored"

    @pytest.mark.usefixtures("_accepted_delivery")
    async def test_a_delivery_is_marked_accepted_for_an_hour_once_it_is_queued(
        self, unauthed_client: AsyncClient
    ) -> None:
        redis = _new_delivery()
        with (
            patch(f"{MODULE}.redis_cache", redis),
            patch(f"{MODULE}.enqueue_worker_job"),
        ):
            await _post_event(unauthed_client, _trigger_event(), "mark-1")

        redis.client.set.assert_awaited_once_with("webhook:composio:mark-1", "1", ex=3600)

    @pytest.mark.usefixtures("_accepted_delivery")
    @pytest.mark.regression
    async def test_a_delivery_that_could_not_be_queued_is_done_when_composio_sends_it_again(
        self, unauthed_client: AsyncClient
    ) -> None:
        """Regression: the id was claimed first, so the retry of a failed delivery was dropped as a duplicate."""
        redis = _new_delivery()
        with (
            patch(f"{MODULE}.redis_cache", redis),
            patch(f"{MODULE}.enqueue_worker_job", AsyncMock(side_effect=ConnectionError("down"))),
        ):
            response = await _post_event(unauthed_client, _trigger_event(), "retry-1")

        assert response.status_code == 500  # what makes Composio send it again
        redis.client.set.assert_not_awaited()


@pytest.mark.usefixtures("_accepted_delivery")
class TestTriggerEventRouting:
    async def test_the_event_is_built_from_this_delivery_and_routed_by_its_type(
        self, unauthed_client: AsyncClient
    ) -> None:
        """Every identifier the handler acts on comes off this body; a dropped trigger_id or user_id routes someone else's automation."""
        with patch(f"{MODULE}.get_handler_by_event") as get_handler:
            get_handler.return_value = None  # unhandled: stops before dispatch
            response = await _post_event(unauthed_client, _trigger_event(), "trigger-1")

        assert response.json()["message"] == "Webhook received"
        get_handler.assert_called_once_with("GMAIL_NEW_GMAIL_MESSAGE")

    async def test_the_wide_event_identifies_the_user_and_trigger(
        self, unauthed_client: AsyncClient
    ) -> None:
        with (
            patch(f"{MODULE}.get_handler_by_event", return_value=None),
            patch(f"{MODULE}.log") as mock_log,
        ):
            await _post_event(unauthed_client, _trigger_event(), "trigger-2")

        fields = _set_fields(mock_log)
        assert fields["user"] == {"id": "507f1f77bcf86cd799439011"}
        assert fields["webhook"] == {
            "event_type": "GMAIL_NEW_GMAIL_MESSAGE",
            "trigger_id": "trig-1",
        }

    async def test_a_recognised_trigger_is_dispatched_with_the_parsed_event(
        self, unauthed_client: AsyncClient
    ) -> None:
        with patch(f"{MODULE}.enqueue_worker_job") as queue:
            response = await _post_event(unauthed_client, _trigger_event(), "trigger-3")

        assert response.json()["message"] == "Webhook accepted"
        queue.assert_awaited_once()
        assert last_await(queue).args[:2] == (sentinel.pool, "dispatch_trigger_event")
        assert last_await(queue).kwargs == {
            "_job_id": "composio:trigger-3",
            "_queue_name": "arq:queue:composio-webhooks",
        }
        event = last_await(queue).args[2]
        assert event.trigger_id == "trig-1"
        assert event.connection_id == "conn-1"
        assert event.connection_nano_id == "nano-1"
        assert event.trigger_nano_id == "trig-nano-1"
        assert event.user_id == "507f1f77bcf86cd799439011"
        assert event.timestamp == "2026-08-10T05:44:33Z"
        assert event.data["payload"] == {"subject": "hi"}


def _without(body: dict, *path: str) -> dict:
    """Drop the key at path from a copy of body."""
    copied = json.loads(json.dumps(body))
    *parents, last = path
    target = copied
    for key in parents:
        target = target[key]
    del target[last]
    return copied


@pytest.mark.usefixtures("_accepted_delivery")
class TestAMalformedTriggerDeliveryIsRefused:
    """Regression: a delivery missing timestamp or connection_id was a 500; it is a 422 naming the field."""

    @pytest.mark.regression
    @pytest.mark.parametrize(
        ("path", "loc"),
        [(("timestamp",), ["timestamp"]), (("data", "connection_id"), ["data", "connection_id"])],
        ids=["timestamp", "connection_id"],
    )
    async def test_a_missing_field_is_a_422_that_names_it(
        self, unauthed_client: AsyncClient, path: tuple[str, ...], loc: list[str]
    ) -> None:
        with patch(f"{MODULE}.get_handler_by_event") as get_handler:
            response = await _post_event(
                unauthed_client, _without(_trigger_event(), *path), f"bad-{path[-1]}"
            )

        assert response.status_code == 422
        body = response.json()
        assert body["code"] == "validation_error"
        assert [issue["loc"] for issue in body["errors"]] == [loc]
        assert body["errors"][0]["type"] == "missing"
        get_handler.assert_not_called()

    @pytest.mark.regression
    async def test_data_that_is_not_an_object_is_a_422(self, unauthed_client: AsyncClient) -> None:
        body = {**_trigger_event(), "data": "not-an-object"}

        response = await _post_event(unauthed_client, body, "bad-data")

        assert response.status_code == 422
        assert response.json()["code"] == "validation_error"

    @pytest.mark.regression
    async def test_the_422_reports_the_field_that_was_wrong_and_echoes_no_input(
        self, unauthed_client: AsyncClient
    ) -> None:
        """The refusal names the field, says what was wrong with it, and quotes nothing back."""
        secret = "sk-live-should-not-be-echoed"
        body = {**_trigger_event(), "data": "not-an-object", "token": secret}

        response = await _post_event(unauthed_client, body, "bad-quoting")

        assert response.status_code == 422
        issue = response.json()["errors"][0]
        assert issue["loc"] == ["data"]
        assert issue["type"]
        assert "input" not in issue
        assert secret not in response.text

    @pytest.mark.regression
    async def test_the_422_carries_no_url_into_the_schema(
        self, unauthed_client: AsyncClient
    ) -> None:
        """include_url is off: a link into GAIA's own schema tells the caller nothing."""
        body = {**_trigger_event(), "data": "not-an-object"}

        response = await _post_event(unauthed_client, body, "bad-url")

        issue = response.json()["errors"][0]
        assert issue["loc"] == ["data"]
        assert "url" not in issue


@pytest.mark.usefixtures("_accepted_delivery")
class TestDeliveryWithoutAnId:
    async def test_a_delivery_with_no_id_header_is_processed_without_claiming_a_key(
        self, unauthed_client: AsyncClient
    ) -> None:
        """A missing webhook-id must not invent one: every later delivery that shared it would be dropped as a duplicate."""
        redis = _new_delivery()
        with (
            patch(f"{MODULE}.redis_cache", redis),
            patch(f"{MODULE}.enqueue_worker_job") as queue,
        ):
            response = await unauthed_client.post(
                ENDPOINT,
                content=json.dumps(_trigger_event()).encode(),
                headers={"content-type": "application/json"},
            )

        assert response.json()["message"] == "Webhook accepted"
        assert last_await(queue).kwargs["_job_id"] is None
        redis.client.exists.assert_not_awaited()
        redis.client.set.assert_not_awaited()


class TestBackgroundTriggerProcessing:
    @pytest.fixture(autouse=True)
    def account_name(self):
        with patch(f"{TASKS}.event_account", AsyncMock(return_value=None)) as name:
            yield name

    async def test_an_event_carries_the_account_that_received_it(
        self, account_name: AsyncMock
    ) -> None:
        """The run must act on, and a watch match, the inbox that received the email."""
        account_name.return_value = {"gaia_account_id": "acct_home", "gaia_account": "me@gmail.com"}
        handler = MagicMock()
        handler.process_event = AsyncMock()
        event = ComposioWebhookEvent(
            connection_id="conn-1",
            connection_nano_id="ca_personal",
            trigger_nano_id="ti_nano",
            trigger_id="uuid-1",
            user_id="user-1",
            data={"payload": 1},
            timestamp="2026-08-10T05:44:33Z",
            type="gmail_new_gmail_message",
        )

        with patch(f"{TASKS}.get_handler_by_event", return_value=handler):
            await _tasks().dispatch_trigger_event({}, event)

        account_name.assert_awaited_once_with("user-1", "GMAIL_NEW_GMAIL_MESSAGE", "ca_personal")
        assert last_await(handler.process_event).kwargs["data"] == {
            "payload": 1,
            "gaia_account_id": "acct_home",
            "gaia_account": "me@gmail.com",
        }

    async def test_the_handler_gets_the_nano_id_it_actually_matches_on(self) -> None:
        """Handlers match trigger_config.composio_trigger_ids, which stores the nano id from triggers.create(); the internal UUID never matches."""
        handler = MagicMock()
        handler.process_event = AsyncMock()
        event = ComposioWebhookEvent(
            connection_id="conn-1",
            connection_nano_id="nano-1",
            trigger_nano_id="ti_nano",
            trigger_id="uuid-1",
            user_id="user-1",
            data={"payload": 1},
            timestamp="2026-08-10T05:44:33Z",
            type="gmail_new_gmail_message",
        )

        with patch(f"{TASKS}.get_handler_by_event", return_value=handler):
            await _tasks().dispatch_trigger_event({}, event)

        handler.process_event.assert_awaited_once_with(
            event_type="GMAIL_NEW_GMAIL_MESSAGE",
            trigger_id="ti_nano",
            user_id="user-1",
            data={"payload": 1},
        )

    @pytest.mark.regression
    async def test_a_stopping_worker_leaves_the_event_to_be_run_again(self) -> None:
        """Regression: an event Composio got a 200 for was lost when a deploy cut its work off."""
        handler = MagicMock(process_event=AsyncMock(side_effect=asyncio.CancelledError))

        with (
            patch(f"{TASKS}.get_handler_by_event", return_value=handler),
            pytest.raises(asyncio.CancelledError),
        ):
            await _tasks().dispatch_trigger_event({}, _trigger_delivery())

    async def test_the_event_goes_to_its_own_types_handler_and_says_whose_it_is(self) -> None:
        handler = MagicMock(process_event=AsyncMock())
        with patch(f"{TASKS}.get_handler_by_event", return_value=handler) as get_handler:
            async with captured_wide_event() as event:
                await _tasks().dispatch_trigger_event({}, _trigger_delivery())

        get_handler.assert_called_once_with("GMAIL_NEW_GMAIL_MESSAGE")
        assert event["user"] == {"id": "user-1"}
        assert event["webhook"] == {
            "event_type": "GMAIL_NEW_GMAIL_MESSAGE",
            "trigger_id": "uuid-1",
        }

    async def test_a_handler_that_hangs_is_cut_off_and_counted_failed(self) -> None:
        async def hang(**_event: object) -> None:
            await asyncio.sleep(5)

        before = _webhook_count("gaia_trigger_webhook_total", "failed")
        with (
            patch(f"{TASKS}.WEBHOOK_TASK_TIMEOUT", 0.01),
            patch(f"{TASKS}.get_handler_by_event", return_value=MagicMock(process_event=hang)),
        ):
            await _tasks().dispatch_trigger_event({}, _trigger_delivery())

        assert _webhook_count("gaia_trigger_webhook_total", "failed") == before + 1

    async def test_an_event_no_handler_knows_fails_its_job(self) -> None:
        with (
            patch(f"{TASKS}.get_handler_by_event", return_value=None),
            pytest.raises(LookupError, match="GMAIL_NEW_GMAIL_MESSAGE"),
        ):
            await _tasks().dispatch_trigger_event({}, _trigger_delivery())

    async def test_it_falls_back_to_the_uuid_when_no_nano_id_arrived(self) -> None:
        handler = MagicMock()
        handler.process_event = AsyncMock()
        event = ComposioWebhookEvent(
            connection_id="conn-1",
            connection_nano_id="nano-1",
            trigger_nano_id="",
            trigger_id="uuid-1",
            user_id="user-1",
            data={},
            timestamp="2026-08-10T05:44:33Z",
            type="gmail_new_gmail_message",
        )

        with patch(f"{TASKS}.get_handler_by_event", return_value=handler):
            await _tasks().dispatch_trigger_event({}, event)

        assert last_await(handler.process_event).kwargs["trigger_id"] == "uuid-1"


def _webhook_count(metric: str, outcome: str) -> float:
    return REGISTRY.get_sample_value(metric, {"outcome": outcome}) or 0.0


def _trigger_delivery() -> ComposioWebhookEvent:
    return ComposioWebhookEvent(
        connection_id="conn-1",
        connection_nano_id="nano-1",
        trigger_nano_id="ti_nano",
        trigger_id="uuid-1",
        user_id="user-1",
        data={},
        timestamp="2026-08-10T05:44:33Z",
        type="gmail_new_gmail_message",
    )


@pytest.mark.usefixtures("_accepted_delivery")
class TestTokenRefreshMetric:
    @pytest.mark.parametrize(("status", "outcome"), [("EXPIRED", "failed"), ("ACTIVE", "ok")])
    async def test_a_connection_event_counts_what_the_refresh_left_the_account_as(
        self, unauthed_client: AsyncClient, status: str, outcome: str
    ) -> None:
        metric = "gaia_integration_token_refresh_total"
        before = _webhook_count(metric, outcome)

        with patch(f"{MODULE}.enqueue_worker_job"):
            await _post_event(
                unauthed_client, _expired_connection_event(status=status), f"refresh-{status}"
            )

        assert _webhook_count(metric, outcome) == before + 1


class TestTriggerWebhookMetric:
    @pytest.fixture(autouse=True)
    def account_name(self):
        with patch(f"{TASKS}.event_account", AsyncMock(return_value=None)) as name:
            yield name

    async def test_processing_that_finishes_counts_ok(self) -> None:
        handler = MagicMock(process_event=AsyncMock())
        before = _webhook_count("gaia_trigger_webhook_total", "ok")

        with patch(f"{TASKS}.get_handler_by_event", return_value=handler):
            await _tasks().dispatch_trigger_event({}, _trigger_delivery())

        assert _webhook_count("gaia_trigger_webhook_total", "ok") == before + 1

    @pytest.mark.parametrize("error", [RuntimeError("boom"), TimeoutError()])
    async def test_processing_that_raises_or_stalls_counts_failed(self, error: Exception) -> None:
        handler = MagicMock(process_event=AsyncMock(side_effect=error))
        before = _webhook_count("gaia_trigger_webhook_total", "failed")

        with patch(f"{TASKS}.get_handler_by_event", return_value=handler):
            await _tasks().dispatch_trigger_event({}, _trigger_delivery())

        assert _webhook_count("gaia_trigger_webhook_total", "failed") == before + 1


@pytest.mark.parametrize(
    "metric", ["gaia_integration_token_refresh_total", "gaia_trigger_webhook_total"]
)
def test_every_webhook_series_exists_before_its_first_event(metric: str) -> None:
    INTEGRATION_TOKEN_REFRESH_TOTAL.clear()
    TRIGGER_WEBHOOK_TOTAL.clear()

    create_composio_webhook_series()

    assert series_labels(metric) == {("ok",), ("failed",)}
