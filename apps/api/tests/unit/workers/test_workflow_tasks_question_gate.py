"""A workflow whose last run asked the user waits for the answer instead of firing again on schedule."""

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from app.constants.waits import WaitCondition, WaiterKind
from app.models.user_models import UserDocument
from app.models.wait_models import WaitDocument
from app.workers.tasks.workflow_tasks import execute_workflow_by_id

MODULE = "app.workers.tasks.workflow_tasks"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
QUESTION = WaitDocument(
    id="question-1",
    user_id=USER_ID,
    condition=WaitCondition.QUESTION_ANSWERED,
    subject_id="wf-conv",
    subject_name="Which Notion database should the sync use?",
    waiter=WaiterKind.WORKFLOW,
    waiter_id="wf-1",
    created_at=datetime(2026, 12, 4, 9, 0, tzinfo=UTC),
)


def _workflow() -> MagicMock:
    wf = MagicMock()
    wf.user_id = USER_ID
    wf.steps = []
    wf.repeat = "0 9 * * *"
    wf.activated = True
    wf.occurrence_count = 4
    return wf


async def _fire(
    context: dict[str, Any],
    *,
    rearm_error: Exception | None = None,
    budget_error: Exception | None = None,
) -> tuple[str, MagicMock, AsyncMock, AsyncMock, AsyncMock]:
    onboarded = UserDocument.model_validate(
        {"email": "user@example.com", "onboarding": {"completed": True}}
    )
    with (
        patch(f"{MODULE}.workflow_scheduler") as scheduler,
        patch(f"{MODULE}.user_repository.get", AsyncMock(return_value=onboarded)),
        patch(f"{MODULE}.pause_workflow_before_fire", AsyncMock(return_value=[])),
        patch(f"{MODULE}.enforce_cost_budget", AsyncMock(side_effect=budget_error)),
        patch(f"{MODULE}._record_run_failure", AsyncMock(return_value="failed")),
        patch(f"{MODULE}.create_execution", AsyncMock()) as create,
        patch(f"{MODULE}.execute_workflow_as_chat", AsyncMock(return_value=("conv-1", []))) as run,
        patch(f"{MODULE}.complete_execution", AsyncMock()),
        patch(f"{MODULE}.WorkflowService.increment_execution_count", AsyncMock()),
        patch(f"{MODULE}.capture"),
        patch(f"{MODULE}.open_question_of", AsyncMock(return_value=QUESTION)) as opened,
        patch(f"{MODULE}.take_question_of", AsyncMock(return_value=QUESTION)) as take,
    ):
        scheduler.get_task = AsyncMock(return_value=_workflow())
        scheduler.claim_task_for_execution = AsyncMock(return_value=True)
        scheduler.handle_recurring_task = AsyncMock(side_effect=rearm_error)
        create.return_value = MagicMock(execution_id="exec-1")
        result = await execute_workflow_by_id({}, "wf-1", context)
        return result, scheduler, run, take, opened


class TestAWorkflowWaitingOnItsQuestion:
    async def test_its_scheduled_fire_runs_nothing_and_arms_the_next_occurrence(self) -> None:
        result, scheduler, run, take, opened = await _fire({"trigger_type": "schedule"})

        assert result == "Workflow wf-1 skipped — waiting on the user's answer"
        opened.assert_awaited_once_with(USER_ID, WaiterKind.WORKFLOW, "wf-1")
        run.assert_not_awaited()
        take.assert_not_awaited()
        scheduler.handle_recurring_task.assert_awaited_once()
        assert scheduler.handle_recurring_task.await_args.args[1] == 5

    async def test_the_event_it_waited_on_closes_the_question_and_runs(self) -> None:
        result, _scheduler, run, take, _opened = await _fire(
            {"wait_met": "The user just connected Notion."}
        )

        assert "waiting on the user's answer" not in result
        take.assert_awaited_once_with(USER_ID, WaiterKind.WORKFLOW, "wf-1", "event")
        run.assert_awaited_once()

    async def test_a_run_the_user_starts_replaces_the_question(self) -> None:
        _result, _scheduler, run, take, _opened = await _fire({"trigger_type": "manual"})

        take.assert_awaited_once_with(USER_ID, WaiterKind.WORKFLOW, "wf-1", "new_run")
        run.assert_awaited_once()

    async def test_a_run_the_user_starts_that_cannot_run_leaves_the_question_open(self) -> None:
        """A refused fire closed the question with no run to answer it, so nothing ever did."""
        result, _scheduler, run, take, _opened = await _fire(
            {"trigger_type": "manual"}, budget_error=RuntimeError("daily budget spent")
        )

        assert result == "failed"
        run.assert_not_awaited()
        take.assert_not_awaited()

    async def test_a_held_fire_whose_rearm_fails_still_skips_and_names_its_workflow(self) -> None:
        with patch(f"{MODULE}.log") as log:
            result, *_ = await _fire(
                {"trigger_type": "schedule"}, rearm_error=RuntimeError("redis down")
            )

        assert result == "Workflow wf-1 skipped — waiting on the user's answer"
        (message,) = [c.args[0] for c in log.error.call_args_list]
        assert "wf-1" in message and "redis down" in message
