"""The fire-time integration gate, and the limit-notice ceiling.

186 of 649 bot messages in a 63-conversation production sample named a missing
integration, and 14 threads carried three or more identical ones (one carried
22, then six rate-limit messages). Both loops come from the same place: a
scheduled workflow whose required integration is gone keeps firing, and every
fire mints another message. Pausing on the first such fire, and letting the
limit wall speak once per window, is what turns a message per occurrence into
one message.
"""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
import time_machine

from app.api.v1.middleware.tiered_rate_limiter import RateLimitExceededException
from app.config.settings import settings
from app.constants.notifications import NotificationKind
from app.models.notification.details_models import WorkflowPausedNotification
from app.models.notification.notice_facts import NoticeLink, WorkflowPaused
from app.models.notification.notification_models import (
    ActionStyle,
    ActionType,
    NotificationSourceEnum,
    NotificationType,
)
from app.models.scheduler_models import DeactivationReason
from app.models.user_models import UserDocument
from app.models.workflow_models import IntegrationRef
from app.workers.tasks.workflow_tasks import (
    _notify_workflow_failed,
    _notify_workflow_paused_for_integrations,
    _record_execution_failure,
    execute_workflow_by_id,
)

MODULE = "app.workers.tasks.workflow_tasks"
PAUSE_MODULE = "app.services.workflow.integration_pause"
WRITTEN = "Morning roadmap digest is paused until Gmail is back: [reconnect Gmail](url)."


@pytest.fixture(autouse=True)
def write_notice() -> Iterator[AsyncMock]:
    """Stand in for the model that writes the pause notice."""
    with patch(f"{MODULE}.write_notice", AsyncMock(return_value=WRITTEN)) as written:
        yield written


def _workflow(user_id: str = "6812f0b3c9a14e2b7d5a91cc") -> MagicMock:
    wf = MagicMock()
    wf.id = "wf-1"
    wf.user_id = user_id
    wf.title = "Morning roadmap digest"
    wf.steps = []
    wf.repeat = None
    wf.activated = True
    return wf


async def _run_task(
    workflow: MagicMock, missing: list[IntegrationRef], context: dict[str, Any] | None
) -> tuple[str, AsyncMock, AsyncMock, AsyncMock]:
    onboarded = UserDocument.model_validate({"onboarding": {"completed": True}})

    with (
        patch(f"{MODULE}.workflow_scheduler") as scheduler,
        patch(f"{MODULE}.user_repository.get", new_callable=AsyncMock, return_value=onboarded),
        patch(
            f"{PAUSE_MODULE}.compute_missing_integrations",
            new_callable=AsyncMock,
            return_value=missing,
        ),
        patch(
            f"{PAUSE_MODULE}.WorkflowService.deactivate_workflow", new_callable=AsyncMock
        ) as deactivate,
        patch(f"{MODULE}.notification_service.notify", new_callable=AsyncMock) as notify,
        patch(f"{MODULE}.enforce_cost_budget", new_callable=AsyncMock) as budget,
        patch(f"{MODULE}.create_execution", new_callable=AsyncMock) as create,
        patch(
            f"{MODULE}.execute_workflow_as_chat",
            new_callable=AsyncMock,
            return_value=("conv-1", []),
        ),
        patch(f"{MODULE}.complete_execution", new_callable=AsyncMock),
        patch(f"{MODULE}.WorkflowService.increment_execution_count", new_callable=AsyncMock),
        patch(f"{MODULE}.capture"),
    ):
        scheduler.get_task = AsyncMock(return_value=workflow)
        scheduler.claim_task_for_execution = AsyncMock(return_value=True)
        scheduler.handle_recurring_task = AsyncMock()
        create.return_value = MagicMock(execution_id="exec-1")
        result = await execute_workflow_by_id({}, "wf-1", context)
        return result, deactivate, notify, budget


GMAIL = [IntegrationRef(id="gmail", name="Gmail")]
FIRED_AT = datetime(2026, 11, 14, 9, 0, tzinfo=UTC)
GMAIL_AND_NOTION = [*GMAIL, IntegrationRef(id="notion", name="Notion")]


class TestADisconnectedIntegrationPausesTheWorkflow:
    async def test_a_scheduled_fire_pauses_instead_of_running(self) -> None:
        result, deactivate, _, budget = await _run_task(
            _workflow(), GMAIL, {"trigger_type": "schedule"}
        )

        assert "not connected" in result
        assert (
            deactivate.await_args.kwargs["reason"] == DeactivationReason.INTEGRATION_NEVER_CONNECTED
        )
        # No run, so no spend and no agent turn to nag from.
        budget.assert_not_awaited()

    async def test_the_pause_sends_exactly_one_notice(self) -> None:
        _, _, notify, _ = await _run_task(_workflow(), GMAIL, {"trigger_type": "schedule"})

        assert notify.await_count == 1
        assert notify.await_args.args[0].message == WRITTEN

    async def test_the_skip_reason_names_every_integration_the_fire_lacked(self) -> None:
        """The skip reason is the run's only record; naming one of two missing integrations misdirects."""
        result, _, _, _ = await _run_task(
            _workflow(), GMAIL_AND_NOTION, {"trigger_type": "schedule"}
        )

        assert result == "Workflow wf-1 paused — not connected: gmail, notion"

    async def test_a_trigger_fire_is_gated_too(self) -> None:
        """An integration-triggered workflow whose integration died must be gated too, or it nags every event."""
        result, deactivate, _, _ = await _run_task(
            _workflow(), GMAIL, {"trigger_type": "integration"}
        )

        assert "not connected" in result
        deactivate.assert_awaited_once()

    async def test_a_manual_run_is_not_paused(self) -> None:
        """A manual run gets the connect card in chat instead of a surprise pause — one card is not a loop."""
        result, deactivate, _, budget = await _run_task(
            _workflow(), GMAIL, {"trigger_type": "manual"}
        )

        assert "not connected" not in result
        deactivate.assert_not_awaited()
        budget.assert_awaited_once()

    async def test_a_workflow_with_every_integration_connected_runs(self) -> None:
        result, deactivate, notify, budget = await _run_task(
            _workflow(), [], {"trigger_type": "schedule"}
        )

        assert "not connected" not in result
        deactivate.assert_not_awaited()
        notify.assert_not_awaited()
        budget.assert_awaited_once()


class TestTheLimitNoticeSpeaksOncePerWindow:
    async def _notify(self, already_sent: bool) -> AsyncMock:
        with (
            patch(
                f"{MODULE}.workflow_repository.claim_limit_notice",
                new_callable=AsyncMock,
                return_value=not already_sent,
            ),
            patch(f"{MODULE}.notification_service.notify", new_callable=AsyncMock) as notify,
        ):
            error = RateLimitExceededException(feature="trigger_workflow_executions")
            await _notify_workflow_failed(error, _workflow(), "exec_1")
        return notify

    async def test_the_first_wall_of_the_day_is_reported(self) -> None:
        notify = await self._notify(already_sent=False)

        notify.assert_awaited_once()

    async def test_every_later_fire_that_hits_the_same_wall_stays_quiet(self) -> None:
        notify = await self._notify(already_sent=True)

        notify.assert_not_awaited()


class TestTheNoticeTellsTheUserWhatToReconnect:
    """The pause notice must be actionable: which workflow, which integration, and one click to fix it.

    These pin the facts and the link, because a notice naming the wrong integration is the loop it
    was written to end.
    """

    @staticmethod
    async def _sent(missing: list[IntegrationRef]) -> Any:
        with patch(f"{MODULE}.notification_service.notify", new_callable=AsyncMock) as notify:
            await _notify_workflow_paused_for_integrations(_workflow(), missing, FIRED_AT)
        return notify.await_args.args[0]

    async def test_the_model_writes_it_from_the_workflow_and_every_integration_it_waits_on(
        self, write_notice: AsyncMock
    ) -> None:
        """Regression: code wrote "Workflow Paused: <title>" and an f-string body into the chat."""
        request = await self._sent(GMAIL_AND_NOTION)

        write_notice.assert_awaited_once_with(
            "6812f0b3c9a14e2b7d5a91cc",
            WorkflowPaused(
                workflow_title="Morning roadmap digest",
                missing_apps=("Gmail", "Notion"),
                reconnect=NoticeLink(
                    label="Gmail",
                    url=f"{settings.FRONTEND_URL.rstrip('/')}/integrations?connect=gmail",
                ),
            ),
        )
        assert (request.content.title, request.content.body, request.message) == (
            "Morning roadmap digest",
            WRITTEN,
            WRITTEN,
        )

    async def test_the_reconnect_link_has_one_slash_whatever_the_frontend_url_ends_with(
        self, write_notice: AsyncMock
    ) -> None:
        with patch.object(settings, "FRONTEND_URL", "https://heygaia.io/"):
            await self._sent(GMAIL)

        facts = write_notice.await_args.args[1]
        assert facts.reconnect.url == "https://heygaia.io/integrations?connect=gmail"

    async def test_a_notice_the_model_could_not_write_is_not_sent(
        self, write_notice: AsyncMock
    ) -> None:
        write_notice.side_effect = TimeoutError("model timed out")

        with patch(f"{MODULE}.notification_service.notify", new_callable=AsyncMock) as notify:
            await _notify_workflow_paused_for_integrations(_workflow(), GMAIL, FIRED_AT)

        notify.assert_not_awaited()

    @pytest.mark.regression
    async def test_the_button_connects_the_first_missing_integration_in_place(self) -> None:
        request = await self._sent(GMAIL_AND_NOTION)

        (action,) = request.content.actions
        assert action.label == "Connect Gmail"
        assert action.type == ActionType.REDIRECT
        assert action.style == ActionStyle.PRIMARY
        # ?connect= starts the connect flow; ?id= only opens the sidebar (useIntegrationDeepLink).
        assert action.config.redirect.url == "/integrations?connect=gmail"
        assert action.config.redirect.open_in_new_tab is False
        assert action.config.redirect.close_notification is True

    async def test_it_reaches_this_user_as_an_integration_warning(self) -> None:
        request = await self._sent(GMAIL_AND_NOTION)

        assert request.user_id == "6812f0b3c9a14e2b7d5a91cc"
        assert request.source == NotificationSourceEnum.INTEGRATION_EXPIRED
        assert request.type == NotificationType.WARNING
        assert request.details == WorkflowPausedNotification(
            kind=NotificationKind.WORKFLOW_PAUSED,
            workflow_id="wf-1",
            missing_integrations=["gmail", "notion"],
        )

    async def test_a_notice_that_cannot_be_delivered_is_recorded_not_raised(self) -> None:
        """A notice that can't be delivered must not become a worker error, or the whole fire retries for nothing."""
        with (
            patch(
                f"{MODULE}.notification_service.notify",
                new_callable=AsyncMock,
                side_effect=RuntimeError("mongo down"),
            ),
            patch(f"{MODULE}.log") as mock_log,
        ):
            await _notify_workflow_paused_for_integrations(_workflow(), GMAIL, FIRED_AT)

        mock_log.warning.assert_called_once()
        assert mock_log.warning.call_args.args == (
            "[WORKER] Could not send the integration-paused notice",
        )
        assert mock_log.warning.call_args.kwargs == {
            "workflow_id": "wf-1",
            "error": "mongo down",
            "error_type": "RuntimeError",
        }


class TestTheLimitNoticeIsClaimedPerWorkflow:
    async def test_the_claim_is_made_for_this_workflow_and_its_owner(self) -> None:
        """The claim is a SET NX per workflow: the wrong id silences a different workflow, the wrong user silences everyone."""
        with (
            patch(
                f"{MODULE}.workflow_repository.claim_limit_notice",
                new_callable=AsyncMock,
                return_value=True,
            ) as claim,
            patch(f"{MODULE}.notification_service.notify", new_callable=AsyncMock),
        ):
            await _notify_workflow_failed(
                RateLimitExceededException(feature="trigger_workflow_executions"),
                _workflow(user_id="6812f0b3c9a14e2b7d5a91c9"),
                "exec_1",
            )

        claim.assert_awaited_once_with("6812f0b3c9a14e2b7d5a91c9", "wf-1")


class TestEachNoticeHasTheOneIdItsFactHas:
    """The id is the dedupe key: a retried fire must reproduce it exactly, or the user is told twice."""

    async def test_a_pause_notice_is_keyed_by_the_workflow_and_the_fire(self) -> None:
        with patch(f"{MODULE}.notification_service.notify", new_callable=AsyncMock) as notify:
            await _notify_workflow_paused_for_integrations(_workflow(), GMAIL, FIRED_AT)

        assert notify.await_args.args[0].id == "0c283fdd-c262-5a7c-a6b2-ba1839d4f004"

    async def test_a_failure_notice_is_keyed_by_its_execution(self) -> None:
        with patch(f"{MODULE}.notification_service.notify", new_callable=AsyncMock) as notify:
            await _notify_workflow_failed(RuntimeError("boom"), _workflow(), "exec_1")

        assert notify.await_args.args[0].id == "bbca019f-e409-551c-b121-e67c1ebd72f0"

    # 02:00 in Kolkata is still 14 Nov in UTC: the day is UTC's, never the host's.
    @time_machine.travel(datetime(2026, 11, 15, 2, 0, tzinfo=ZoneInfo("Asia/Kolkata")), tick=False)
    async def test_a_failure_before_any_execution_record_is_one_notice_per_utc_day(self) -> None:
        with patch(f"{MODULE}.notification_service.notify", new_callable=AsyncMock) as notify:
            await _notify_workflow_failed(RuntimeError("boom"), _workflow(), None)

        assert notify.await_args.args[0].id == "d8b0529b-1aee-5758-9a1e-6d540d28c8c0"

    async def test_closing_out_a_failed_run_notifies_under_that_run(self) -> None:
        with (
            patch(f"{MODULE}.complete_execution", new_callable=AsyncMock),
            patch(f"{MODULE}.WorkflowService.increment_execution_count", new_callable=AsyncMock),
            patch(f"{MODULE}.notification_service.notify", new_callable=AsyncMock) as notify,
        ):
            await _record_execution_failure(RuntimeError("boom"), _workflow(), "wf-1", "exec_9")

        assert notify.await_args.args[0].id == "05240ce1-6da4-5618-9eb9-3abf4289f6f2"
