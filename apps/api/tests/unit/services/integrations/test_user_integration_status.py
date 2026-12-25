"""Tests for the OAuth callbacks' reconnect lookup and what a new connection sets off."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from unittest.mock import AsyncMock, MagicMock, patch, sentinel

import pytest
from tests.helpers import last_await

from app.constants.integrations import INTEGRATION_STATUS_UPDATE_EVENT, IntegrationStatus
from app.constants.log_tags import LogTag
from app.constants.scouts import LEARN_SCOUT_TASK
from app.constants.todos import PROVISION_APP_LEARNER_TASK
from app.constants.triggers import DISPATCH_TODO_SUBSCRIPTIONS_TASK, INTEGRATION_CONNECTED_TRIGGER
from app.constants.waits import WaitCondition
from app.constants.workflows import RESUME_PAUSED_WORK_TASK
from app.db.repositories.errors import RepositoryError
from app.db.repositories.user_integrations import ConnectTransition
from app.models.integration_models import IntegrationAccount
from app.services.integrations.hook_registry import INTEGRATION_HOOKS
from app.services.integrations.hooks import IntegrationConnection
from app.services.integrations.user_integration_status import (
    publish_connected,
    reconnect_or_unknown,
    update_user_integration_status,
)
from app.utils.redis_utils import RedisPoolManager

MODULE = "app.services.integrations.user_integration_status"
LIFECYCLE = "app.services.briefing.scouts.lifecycle"
HOOKS = "app.services.integrations.hook_registry"
LEARNER_HOOKS = "app.services.todos.app_learner_hooks"
EVENTS = "app.services.integrations.integration_events"
PAUSED_WORK = "app.services.workflow.paused_work_hooks"


async def _answer(value: bool) -> bool:
    return value


async def _raise(error: Exception) -> bool:
    raise error


class TestReconnectOrUnknown:
    @pytest.mark.parametrize("connected_before", [True, False])
    async def test_an_answer_is_passed_through(self, connected_before: bool) -> None:
        assert await reconnect_or_unknown(_answer(connected_before), "gmail") is connected_before

    async def test_a_db_failure_is_unknown_and_names_the_integration(self) -> None:
        with patch(f"{MODULE}.log") as log:
            result = await reconnect_or_unknown(_raise(RepositoryError("down")), "gmail")

        assert result is None
        log.warning.assert_called_once()
        assert log.warning.call_args.args == (
            f"{LogTag.INTEGRATION} Could not tell whether the connect is a reconnect",
        )
        assert log.warning.call_args.kwargs == {
            "integration_id": "gmail",
            "error_type": "RepositoryError",
        }

    async def test_any_other_failure_still_raises(self) -> None:
        with pytest.raises(RuntimeError, match="bug"):
            await reconnect_or_unknown(_raise(RuntimeError("bug")), "gmail")


def _connection(
    integration_id: str, *, newly_connected: bool = True, primary_live: bool = True
) -> IntegrationConnection:
    return IntegrationConnection(
        user_id="user-1",
        integration_id=integration_id,
        account=IntegrationAccount(id="acct-1", connected_account_id="ca_1", label="ada@x.com"),
        newly_connected=newly_connected,
        reconnected=False,
        primary_live=primary_live,
    )


@contextmanager
def _connect_seams(
    get_pool: AsyncMock, enqueue: AsyncMock, *, report: AsyncMock | None = None
) -> Generator[AsyncMock]:
    """Stub Redis, every hook's ARQ enqueue and the page push; the integration hooks run for real."""
    broadcast = AsyncMock()
    with (
        patch(f"{MODULE}.schedule_user_integrations_sync", MagicMock()),
        patch.object(RedisPoolManager, "get_pool", get_pool),
        patch(f"{LIFECYCLE}.enqueue_worker_job", enqueue),
        patch(f"{LEARNER_HOOKS}.enqueue_worker_job", enqueue),
        patch(f"{EVENTS}.enqueue_worker_job", enqueue),
        patch(f"{PAUSED_WORK}.enqueue_worker_job", enqueue),
        patch(f"{MODULE}.websocket_manager.broadcast_to_user", broadcast),
        patch(f"{MODULE}.report_wait_met", report or AsyncMock()),
    ):
        yield broadcast


def _queued_tasks(enqueue: AsyncMock) -> list[str]:
    return [queued.args[1] for queued in enqueue.await_args_list]


class TestPublishConnected:
    async def test_every_hook_that_cannot_queue_is_logged_and_the_connect_stands(self) -> None:
        down = AsyncMock(side_effect=ConnectionError("down"))
        with (
            _connect_seams(down, AsyncMock()) as broadcast,
            patch(f"{HOOKS}.log") as log,
        ):
            await publish_connected(_connection("linear"))

        failed = [warned.kwargs["hook"] for warned in log.warning.call_args_list]
        assert failed == [hooks.name for hooks in INTEGRATION_HOOKS]
        assert log.warning.call_args.kwargs["error_type"] == "ConnectionError"
        broadcast.assert_awaited_once()

    async def test_a_new_connection_queues_that_users_scout_for_that_integration(self) -> None:
        enqueue = AsyncMock()
        with _connect_seams(AsyncMock(return_value=sentinel.pool), enqueue):
            await publish_connected(_connection("linear"))

        enqueue.assert_any_await(
            sentinel.pool,
            LEARN_SCOUT_TASK,
            "user-1",
            "linear",
            _job_id=f"{LEARN_SCOUT_TASK}:user-1:linear",
        )

    async def test_a_newly_connected_app_account_provisions_the_learner_and_fires_its_event(
        self,
    ) -> None:
        enqueue = AsyncMock()
        with _connect_seams(AsyncMock(return_value=sentinel.pool), enqueue):
            await publish_connected(_connection("linear"))

        connected = {
            "integration_id": "linear",
            "integration_name": "Linear",
            "gaia_account_id": "acct-1",
            "gaia_account": "ada@x.com",
            "account_label": "ada@x.com",
            "reconnected": False,
        }
        enqueue.assert_any_await(sentinel.pool, PROVISION_APP_LEARNER_TASK, "user-1", connected)
        (fired,) = [
            q for q in enqueue.await_args_list if q.args[1] == DISPATCH_TODO_SUBSCRIPTIONS_TASK
        ]
        assert fired.args[2:] == ([INTEGRATION_CONNECTED_TRIGGER], None, "user-1", connected)

    async def test_a_reauth_of_a_live_connection_queues_only_the_resume(
        self,
    ) -> None:
        enqueue = AsyncMock()
        with _connect_seams(AsyncMock(return_value=sentinel.pool), enqueue):
            await publish_connected(_connection("linear", newly_connected=False))

        assert _queued_tasks(enqueue) == [RESUME_PAUSED_WORK_TASK]

    async def test_gmail_is_learned_like_any_other_app(self) -> None:
        enqueue = AsyncMock()
        with _connect_seams(AsyncMock(return_value=sentinel.pool), enqueue):
            await publish_connected(_connection("gmail"))

        assert PROVISION_APP_LEARNER_TASK in _queued_tasks(enqueue)
        assert DISPATCH_TODO_SUBSCRIPTIONS_TASK in _queued_tasks(enqueue)

    async def test_a_connect_meets_everything_waiting_on_that_integration(self) -> None:
        report = AsyncMock()
        with _connect_seams(AsyncMock(), AsyncMock(), report=report):
            await publish_connected(_connection("gmail"))

        report.assert_awaited_once_with("user-1", WaitCondition.INTEGRATION_CONNECTED, "gmail")

    async def test_a_connect_tells_open_clients_to_reread_the_integration(self) -> None:
        with (
            _connect_seams(AsyncMock(), AsyncMock()),
            patch(f"{MODULE}.websocket_manager.announce", AsyncMock()) as announce,
        ):
            await publish_connected(_connection("gmail"))

        announce.assert_awaited_once_with(
            "user-1",
            {"type": INTEGRATION_STATUS_UPDATE_EVENT, "data": {"integration_id": "gmail"}},
        )


class TestConnectTransition:
    async def test_the_transition_the_connect_write_decided_reaches_the_hooks(self) -> None:
        """The one write decides it (UserIntegrationsRepository.mark_connected); this passes it on."""
        decided = ConnectTransition(newly_connected=True, reconnected=True)
        with (
            patch(
                f"{MODULE}.user_integration_repository.mark_connected",
                AsyncMock(return_value=decided),
            ) as mark_connected,
            patch(f"{MODULE}.user_integration_repository.set_status", AsyncMock(return_value=True)),
            patch(f"{MODULE}.publish_connected", AsyncMock()) as publish,
        ):
            await update_user_integration_status("user-1", "linear", IntegrationStatus.CONNECTED)

        mark_connected.assert_awaited_once_with("user-1", "linear")
        (connection,) = last_await(publish).args
        assert (connection.newly_connected, connection.reconnected) == (True, True)

    async def test_a_status_other_than_connected_never_claims_a_connect(self) -> None:
        with (
            patch(f"{MODULE}.user_integration_repository.mark_connected", AsyncMock()) as connected,
            patch(
                f"{MODULE}.user_integration_repository.set_status", AsyncMock(return_value=True)
            ) as set_status,
            patch(f"{MODULE}.publish_connected", AsyncMock()) as publish,
            # The open-page announcement is another test's subject, and it reaches for a
            # Redis client this test has no business binding to its own loop.
            patch(f"{MODULE}.websocket_manager.announce", AsyncMock()),
        ):
            await update_user_integration_status("user-1", "linear", IntegrationStatus.EXPIRED)

        connected.assert_not_awaited()
        set_status.assert_awaited_once_with(
            "user-1", "linear", status=IntegrationStatus.EXPIRED, expired_reason=None
        )
        publish.assert_not_awaited()


class TestPausedWorkResumes:
    async def test_an_mcp_reconnect_of_a_row_still_marked_connected_queues_the_resume(
        self,
    ) -> None:
        """Regression: PostHog's MCP reconnect left its paused report paused for good."""
        enqueue = AsyncMock()
        still_connected = ConnectTransition(newly_connected=False, reconnected=True)
        with (
            _connect_seams(AsyncMock(return_value=sentinel.pool), enqueue),
            patch(
                f"{MODULE}.user_integration_repository.mark_connected",
                AsyncMock(return_value=still_connected),
            ),
            patch(f"{MODULE}.websocket_manager.announce", AsyncMock()),
        ):
            await update_user_integration_status("user-1", "posthog", IntegrationStatus.CONNECTED)

        enqueue.assert_any_await(
            sentinel.pool, RESUME_PAUSED_WORK_TASK, "user-1", "posthog", None, True
        )
        # Regression: a brief opening its MCP clients relearned every scout, daily.
        assert LEARN_SCOUT_TASK not in _queued_tasks(enqueue)

    async def test_an_account_connect_queues_the_resume_for_that_account(self) -> None:
        enqueue = AsyncMock()
        with _connect_seams(AsyncMock(return_value=sentinel.pool), enqueue):
            await publish_connected(_connection("gmail", primary_live=False))

        enqueue.assert_any_await(
            sentinel.pool, RESUME_PAUSED_WORK_TASK, "user-1", "gmail", "acct-1", False
        )


class TestUpdateUserIntegrationStatus:
    async def test_a_write_that_lands_nothing_returns_false_and_tells_no_one(self) -> None:
        with (
            patch(
                f"{MODULE}.user_integration_repository.set_status", AsyncMock(return_value=False)
            ) as set_status,
            patch(f"{MODULE}.websocket_manager.announce", AsyncMock()) as announce,
            patch(f"{MODULE}.publish_connected", AsyncMock()) as publish,
        ):
            updated = await update_user_integration_status(
                "user-1",
                "gmail",
                IntegrationStatus.EXPIRED,
                expired_reason="refresh_token_revoked",
            )

        assert updated is False
        set_status.assert_awaited_once_with(
            "user-1",
            "gmail",
            status=IntegrationStatus.EXPIRED,
            expired_reason="refresh_token_revoked",
        )
        announce.assert_not_awaited()
        publish.assert_not_awaited()

    async def test_a_status_other_than_connected_only_tells_open_clients(self) -> None:
        with (
            patch(
                f"{MODULE}.user_integration_repository.set_status", AsyncMock(return_value=True)
            ) as set_status,
            patch(f"{MODULE}.websocket_manager.announce", AsyncMock()) as announce,
            patch(f"{MODULE}.report_wait_met", AsyncMock()) as report,
        ):
            updated = await update_user_integration_status(
                "user-1", "gmail", IntegrationStatus.EXPIRED
            )

        assert updated is True
        set_status.assert_awaited_once_with(
            "user-1", "gmail", status=IntegrationStatus.EXPIRED, expired_reason=None
        )
        announce.assert_awaited_once_with(
            "user-1",
            {"type": INTEGRATION_STATUS_UPDATE_EVENT, "data": {"integration_id": "gmail"}},
        )
        report.assert_not_awaited()
