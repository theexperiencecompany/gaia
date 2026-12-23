"""Deactivating a user's workflows once their Dodo subscription lapses.

Mirrors test_integration_pause.py: goes through WorkflowService so a
deactivation also unregisters the workflow's Composio trigger upstream, not
just flips a local flag.
"""

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.scheduler_models import DeactivationReason
from app.services.workflow.subscription_pause import (
    SubscriptionWorkflowSyncIncomplete,
    deactivate_workflows_for_lapsed_subscription,
    reactivate_workflows_for_restored_subscription,
    resume_paywall_paused_automation,
)

MODULE = "app.services.workflow.subscription_pause"

USER_ID = "507f1f77bcf86cd799439011"


def _workflow(workflow_id: str, *, activated: bool = True, is_public: bool = False) -> MagicMock:
    w = MagicMock()
    w.id = workflow_id
    w.activated = activated
    w.is_public = is_public
    return w


@pytest.fixture(autouse=True)
def subscriptions() -> Iterator[MagicMock]:
    """Stand in for the user's subscriptions: none is active, as after the last one lapsed."""
    with patch(f"{MODULE}.subscription_repository") as repo:
        repo.get_active_for_user = AsyncMock(return_value=None)
        yield repo


class TestDeactivateWorkflowsForLapsedSubscription:
    async def test_someone_still_paying_through_another_subscription_keeps_running(
        self, subscriptions: MagicMock
    ) -> None:
        subscriptions.get_active_for_user.return_value = MagicMock()
        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
        ):
            repo.find_activated_for_user = AsyncMock(return_value=[_workflow("wf-1")])
            service.deactivate_workflow = AsyncMock()

            deactivated = await deactivate_workflows_for_lapsed_subscription(USER_ID)

        assert deactivated == 0
        service.deactivate_workflow.assert_not_awaited()
        subscriptions.get_active_for_user.assert_awaited_once_with(USER_ID)

    async def test_a_public_template_stays_live_when_its_owner_lapses(self) -> None:
        """Pausing a public template on its owner's billing event would break every copier's marketplace listing; dry run and execute must list the same set."""
        template = _workflow("tmpl", is_public=True)
        own = _workflow("wf-1")
        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(
                f"{MODULE}.WorkflowService.deactivate_workflow", new_callable=AsyncMock
            ) as deactivate,
        ):
            repo.find_activated_for_user = AsyncMock(return_value=[template, own])
            count = await deactivate_workflows_for_lapsed_subscription("user-1")

        assert count == 1
        deactivate.assert_awaited_once_with(
            "wf-1", "user-1", reason=DeactivationReason.SUBSCRIPTION_LAPSED
        )

    async def test_deactivates_every_activated_workflow_the_user_owns(self) -> None:
        first = _workflow("wf-1")
        second = _workflow("wf-2")

        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
        ):
            repo.find_activated_for_user = AsyncMock(return_value=[first, second])
            service.deactivate_workflow = AsyncMock()

            deactivated = await deactivate_workflows_for_lapsed_subscription(USER_ID)

        assert deactivated == 2
        assert service.deactivate_workflow.await_args_list == [
            ((first.id, USER_ID), {"reason": DeactivationReason.SUBSCRIPTION_LAPSED}),
            ((second.id, USER_ID), {"reason": DeactivationReason.SUBSCRIPTION_LAPSED}),
        ]

    async def test_scopes_to_the_given_user_only(self) -> None:
        """Deactivating another user's workflows would be a real data-safety bug."""

        async def _activated(user_id: str, *, excluding_keys: object) -> list[MagicMock]:
            return [_workflow("wf-mine")] if user_id == USER_ID else [_workflow("wf-other")]

        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
        ):
            repo.find_activated_for_user = AsyncMock(side_effect=_activated)
            service.deactivate_workflow = AsyncMock()

            await deactivate_workflows_for_lapsed_subscription(USER_ID)

        service.deactivate_workflow.assert_awaited_once_with(
            "wf-mine", USER_ID, reason=DeactivationReason.SUBSCRIPTION_LAPSED
        )

    async def test_one_failure_does_not_abort_the_rest(self) -> None:
        first = _workflow("wf-1")
        second = _workflow("wf-2")

        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
        ):
            repo.find_activated_for_user = AsyncMock(return_value=[first, second])
            service.deactivate_workflow = AsyncMock(
                side_effect=[RuntimeError("composio down"), None]
            )

            with pytest.raises(SubscriptionWorkflowSyncIncomplete):
                await deactivate_workflows_for_lapsed_subscription(USER_ID)

        # A half-applied deactivation beats none: the second workflow still stopped.
        assert service.deactivate_workflow.await_count == 2

    async def test_a_failure_leaves_the_call_so_the_batch_can_be_retried(self) -> None:
        """A workflow left armed upstream is owed work, so the failure must not be swallowed."""
        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
        ):
            repo.find_activated_for_user = AsyncMock(
                return_value=[_workflow("wf-1"), _workflow("wf-2")]
            )
            service.deactivate_workflow = AsyncMock(
                side_effect=[RuntimeError("composio down"), None]
            )

            with pytest.raises(SubscriptionWorkflowSyncIncomplete) as caught:
                await deactivate_workflows_for_lapsed_subscription(USER_ID)

        assert caught.value.user_id == USER_ID
        assert caught.value.failed_workflow_ids == ["wf-1"]

    async def test_the_error_message_counts_the_workflows_left_behind(self) -> None:
        """The retry's log line quotes this message, so a countless message hides the remainder."""
        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
        ):
            repo.find_activated_for_user = AsyncMock(
                return_value=[_workflow("wf-1"), _workflow("wf-2")]
            )
            service.deactivate_workflow = AsyncMock(side_effect=RuntimeError("composio down"))

            with pytest.raises(SubscriptionWorkflowSyncIncomplete) as caught:
                await deactivate_workflows_for_lapsed_subscription(USER_ID)

        assert str(caught.value) == "2 workflow(s) did not follow the subscription change"

    async def test_no_activated_workflows_is_a_no_op(self) -> None:
        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
        ):
            repo.find_activated_for_user = AsyncMock(return_value=[])
            service.deactivate_workflow = AsyncMock()

            assert await deactivate_workflows_for_lapsed_subscription(USER_ID) == 0
            service.deactivate_workflow.assert_not_awaited()

    async def test_rerunning_after_success_deactivates_nothing_again(self) -> None:
        """Idempotency: once deactivated a workflow is no longer activated, so a second sweep finds nothing left."""
        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
        ):
            repo.find_activated_for_user = AsyncMock(return_value=[_workflow("wf-1")])
            service.deactivate_workflow = AsyncMock()
            first_run = await deactivate_workflows_for_lapsed_subscription(USER_ID)

            # The workflow is now deactivated, so the repository would no longer
            # return it as "activated" on a re-run.
            repo.find_activated_for_user = AsyncMock(return_value=[])
            second_run = await deactivate_workflows_for_lapsed_subscription(USER_ID)

        assert first_run == 1
        assert second_run == 0
        service.deactivate_workflow.assert_awaited_once()

    async def test_it_never_deactivates_behind_the_service_and_strands_a_composio_trigger(
        self,
    ) -> None:
        # Writing `activated=False` straight through the repository leaves the
        # workflow's Composio trigger enabled upstream; only
        # WorkflowService.deactivate_workflow unregisters it.
        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
        ):
            repo.find_activated_for_user = AsyncMock(return_value=[_workflow("wf-1")])
            service.deactivate_workflow = AsyncMock()

            await deactivate_workflows_for_lapsed_subscription(USER_ID)

        service.deactivate_workflow.assert_awaited_once_with(
            "wf-1", USER_ID, reason=DeactivationReason.SUBSCRIPTION_LAPSED
        )
        repo.deactivate.assert_not_called()

    async def test_the_skip_warning_carries_the_workflow_user_and_cause(self) -> None:
        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
            patch(f"{MODULE}.log") as mock_log,
        ):
            repo.find_activated_for_user = AsyncMock(return_value=[_workflow("wf-1")])
            service.deactivate_workflow = AsyncMock(side_effect=RuntimeError("composio down"))

            with pytest.raises(SubscriptionWorkflowSyncIncomplete):
                await deactivate_workflows_for_lapsed_subscription(USER_ID)

        mock_log.warning.assert_called_once()
        message, kwargs = mock_log.warning.call_args.args[0], mock_log.warning.call_args.kwargs
        assert "Could not deactivate workflow" in message
        assert kwargs == {
            "workflow_id": "wf-1",
            "user_id": USER_ID,
            "error": "composio down",
            "error_type": "RuntimeError",
        }

    async def test_the_summary_log_fires_only_when_something_was_deactivated(self) -> None:
        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
            patch(f"{MODULE}.log") as mock_log,
        ):
            repo.find_activated_for_user = AsyncMock(return_value=[_workflow("wf-1")])
            service.deactivate_workflow = AsyncMock()

            await deactivate_workflows_for_lapsed_subscription(USER_ID)

        mock_log.info.assert_called_once()
        message, kwargs = mock_log.info.call_args.args[0], mock_log.info.call_args.kwargs
        assert "Deactivated workflows" in message
        assert kwargs == {"user_id": USER_ID, "deactivated": 1}

    async def test_the_summary_log_is_silent_on_a_no_op_run(self) -> None:
        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
            patch(f"{MODULE}.log") as mock_log,
        ):
            repo.find_activated_for_user = AsyncMock(return_value=[])
            service.deactivate_workflow = AsyncMock()

            await deactivate_workflows_for_lapsed_subscription(USER_ID)

        mock_log.info.assert_not_called()


class TestReactivateWorkflowsForRestoredSubscription:
    async def test_it_only_reactivates_workflows_this_feature_paused(self) -> None:
        # A workflow the user switched off records no reason, so the reason
        # filter is what stops a resubscribe silently re-enabling it.
        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
        ):
            repo.find_paused_for_reason = AsyncMock(
                return_value=[_workflow("wf-1", activated=False)]
            )
            service.activate_workflow = AsyncMock()

            reactivated = await reactivate_workflows_for_restored_subscription(USER_ID)

        assert reactivated == 1
        repo.find_paused_for_reason.assert_awaited_once_with(
            USER_ID, DeactivationReason.SUBSCRIPTION_LAPSED
        )
        service.activate_workflow.assert_awaited_once_with("wf-1", USER_ID)

    async def test_no_lapsed_workflows_is_a_no_op(self) -> None:
        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
        ):
            repo.find_paused_for_reason = AsyncMock(return_value=[])
            service.activate_workflow = AsyncMock()

            assert await reactivate_workflows_for_restored_subscription(USER_ID) == 0
            service.activate_workflow.assert_not_awaited()

    async def test_the_count_accumulates_across_multiple_successes(self) -> None:
        """Two reactivations in one sweep must return 2, not 1 (mirrors the reactivated += 1 vs reactivated = 1 typo class of bug)."""
        first = _workflow("wf-1", activated=False)
        second = _workflow("wf-2", activated=False)

        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
        ):
            repo.find_paused_for_reason = AsyncMock(return_value=[first, second])
            service.activate_workflow = AsyncMock()

            reactivated = await reactivate_workflows_for_restored_subscription(USER_ID)

        assert reactivated == 2

    async def test_one_failure_does_not_abort_the_rest(self) -> None:
        first = _workflow("wf-1", activated=False)
        second = _workflow("wf-2", activated=False)

        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
        ):
            repo.find_paused_for_reason = AsyncMock(return_value=[first, second])
            service.activate_workflow = AsyncMock(
                side_effect=[RuntimeError("integration since expired"), None]
            )

            with pytest.raises(SubscriptionWorkflowSyncIncomplete) as caught:
                await reactivate_workflows_for_restored_subscription(USER_ID)

        # A half-applied reactivation beats none: the second workflow still resumed.
        assert service.activate_workflow.await_count == 2
        assert caught.value.failed_workflow_ids == ["wf-1"]
        # The retry re-runs the resume for whoever the batch was for, so the
        # owner has to survive the raise.
        assert caught.value.user_id == USER_ID

    async def test_it_never_reactivates_behind_the_service_and_strands_a_composio_trigger(
        self,
    ) -> None:
        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
        ):
            repo.find_paused_for_reason = AsyncMock(
                return_value=[_workflow("wf-1", activated=False)]
            )
            service.activate_workflow = AsyncMock()

            await reactivate_workflows_for_restored_subscription(USER_ID)

        service.activate_workflow.assert_awaited_once_with("wf-1", USER_ID)
        repo.activate.assert_not_called()

    async def test_the_skip_warning_carries_the_workflow_user_and_cause(self) -> None:
        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
            patch(f"{MODULE}.log") as mock_log,
        ):
            repo.find_paused_for_reason = AsyncMock(
                return_value=[_workflow("wf-1", activated=False)]
            )
            service.activate_workflow = AsyncMock(
                side_effect=RuntimeError("integration since expired")
            )

            with pytest.raises(SubscriptionWorkflowSyncIncomplete):
                await reactivate_workflows_for_restored_subscription(USER_ID)

        mock_log.warning.assert_called_once()
        message, kwargs = mock_log.warning.call_args.args[0], mock_log.warning.call_args.kwargs
        assert message == "[WORKFLOW] Could not reactivate workflow for restored subscription"
        assert kwargs == {
            "workflow_id": "wf-1",
            "user_id": USER_ID,
            "error": "integration since expired",
            "error_type": "RuntimeError",
        }

    async def test_the_summary_log_fires_only_when_something_was_reactivated(self) -> None:
        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
            patch(f"{MODULE}.log") as mock_log,
        ):
            repo.find_paused_for_reason = AsyncMock(
                return_value=[_workflow("wf-1", activated=False)]
            )
            service.activate_workflow = AsyncMock()

            await reactivate_workflows_for_restored_subscription(USER_ID)

        mock_log.info.assert_called_once()
        message, kwargs = mock_log.info.call_args.args[0], mock_log.info.call_args.kwargs
        assert message == "[WORKFLOW] Reactivated workflows for restored subscription"
        assert kwargs == {"user_id": USER_ID, "reactivated": 1}

    async def test_the_summary_log_is_silent_on_a_no_op_run(self) -> None:
        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
            patch(f"{MODULE}.log") as mock_log,
        ):
            repo.find_paused_for_reason = AsyncMock(return_value=[])
            service.activate_workflow = AsyncMock()

            await reactivate_workflows_for_restored_subscription(USER_ID)

        mock_log.info.assert_not_called()

    async def test_scopes_to_the_given_user_only(self) -> None:
        """Reactivating another user's workflows would be a real data-safety bug."""

        async def _paused(user_id: str, reason: DeactivationReason) -> list[MagicMock]:
            assert reason == DeactivationReason.SUBSCRIPTION_LAPSED
            return (
                [_workflow("wf-mine", activated=False)]
                if user_id == USER_ID
                else [_workflow("wf-other", activated=False)]
            )

        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
        ):
            repo.find_paused_for_reason = AsyncMock(side_effect=_paused)
            service.activate_workflow = AsyncMock()

            await reactivate_workflows_for_restored_subscription(USER_ID)

        service.activate_workflow.assert_awaited_once_with("wf-mine", USER_ID)

    async def test_rerunning_after_success_reactivates_nothing_again(self) -> None:
        """Idempotency: once resumed, a workflow no longer carries the lapsed reason, so a second sweep finds nothing left."""
        with (
            patch(f"{MODULE}.workflow_repository") as repo,
            patch(f"{MODULE}.WorkflowService") as service,
        ):
            repo.find_paused_for_reason = AsyncMock(
                return_value=[_workflow("wf-1", activated=False)]
            )
            service.activate_workflow = AsyncMock()
            first_run = await reactivate_workflows_for_restored_subscription(USER_ID)

            repo.find_paused_for_reason = AsyncMock(return_value=[])
            second_run = await reactivate_workflows_for_restored_subscription(USER_ID)

        assert first_run == 1
        assert second_run == 0
        service.activate_workflow.assert_awaited_once()


class TestResumePaywallPausedAutomation:
    async def test_the_count_is_the_sum_of_both_kinds_resumed(self) -> None:
        reminders = AsyncMock(return_value=2)
        todos = AsyncMock(return_value=3)
        with (
            patch(f"{MODULE}.reminder_scheduler.resume_paused_for", reminders),
            patch(f"{MODULE}.tracked_todo_service.resume_paused_for", todos),
        ):
            assert await resume_paywall_paused_automation(USER_ID) == 5

        reminders.assert_awaited_once_with(USER_ID, DeactivationReason.SUBSCRIPTION_LAPSED)
        todos.assert_awaited_once_with(USER_ID, DeactivationReason.SUBSCRIPTION_LAPSED)

    async def test_nothing_paused_resumes_nothing(self) -> None:
        with (
            patch(f"{MODULE}.reminder_scheduler.resume_paused_for", AsyncMock(return_value=0)),
            patch(f"{MODULE}.tracked_todo_service.resume_paused_for", AsyncMock(return_value=0)),
        ):
            assert await resume_paywall_paused_automation(USER_ID) == 0
