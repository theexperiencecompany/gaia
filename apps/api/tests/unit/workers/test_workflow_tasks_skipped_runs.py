"""Every fire refused before it runs leaves one skipped run saying why; a duplicate claim leaves none."""

from collections.abc import Iterator
from contextlib import ExitStack
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api.v1.middleware.tiered_rate_limiter import (
    CostBudgetExceededException,
    RateLimitExceededException,
)
from app.constants.user_activity import ActivityStatus
from app.constants.waits import WaitCondition, WaiterKind
from app.models.user_models import UserDocument
from app.models.wait_models import WaitDocument
from app.models.workflow_execution_models import (
    SKIP_END_REASONS,
    RunEndReason,
    WorkflowExecutionDocument,
)
from app.models.workflow_models import IntegrationRef
from app.workers.tasks.workflow_tasks import execute_workflow_by_id
from tests.helpers import last_await
from tests.workflow_run_ledger import RunLedger

MODULE = "app.workers.tasks.workflow_tasks"
PAUSE_MODULE = "app.services.workflow.integration_pause"
USER_ID = "6812f0b3c9a14e2b7d5a91cc"
ARMED_FOR = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)
SCHEDULED: dict[str, object] = {"trigger_type": "schedule", "scheduled_for": ARMED_FOR.timestamp()}
QUESTION = WaitDocument(
    id="3187f6f0c9a8a087131fdcd8",
    user_id=USER_ID,
    condition=WaitCondition.QUESTION_ANSWERED,
    subject_id="wf-conv",
    subject_name="Which Notion database should the sync use?",
    waiter=WaiterKind.WORKFLOW,
    waiter_id="wf-1",
    created_at=datetime(2026, 12, 4, 9, 0, tzinfo=UTC),
)


def _user(*, onboarded: bool = True) -> UserDocument:
    return UserDocument.model_validate(
        {"email": "user@example.com", "onboarding": {"completed": onboarded}}
    )


class _Seams:
    """The fire's collaborators, each defaulted to "let it run"; a test turns one into a refusal."""

    def __init__(self) -> None:
        workflow = MagicMock()
        workflow.id = "wf-1"
        workflow.user_id = USER_ID
        workflow.owner_id = USER_ID
        workflow.title = "Morning roadmap digest"
        workflow.steps = []
        workflow.recurrence = "0 9 * * *"
        workflow.due_at = None
        workflow.activated = True
        workflow.occurrence_count = 4
        workflow.system_workflow_key = None
        self.scheduler = MagicMock(
            get_task=AsyncMock(return_value=workflow),
            claim_task_for_execution=AsyncMock(return_value=True),
            handle_recurring_task=AsyncMock(),
            pause_for_reason=AsyncMock(),
        )
        self.paid = AsyncMock(return_value=True)
        self.activity = AsyncMock(return_value=ActivityStatus.ACTIVE)
        self.owner = AsyncMock(return_value=_user())
        self.question = AsyncMock(return_value=None)
        self.missing = AsyncMock(return_value=[])
        self.budget = AsyncMock()
        self.quota = AsyncMock()
        self.create_execution = AsyncMock(return_value=MagicMock(execution_id="exec-1"))
        self.run = AsyncMock(return_value=("conv-1", []))

    def enter(self, stack: ExitStack) -> None:
        for target, seam in (
            (f"{MODULE}.workflow_scheduler", self.scheduler),
            (f"{MODULE}.is_paid", self.paid),
            (f"{MODULE}.activity_status_of", self.activity),
            (f"{MODULE}.user_repository.get", self.owner),
            (f"{MODULE}.open_question_of", self.question),
            (f"{PAUSE_MODULE}.compute_missing_integrations", self.missing),
            (f"{PAUSE_MODULE}.WorkflowService.deactivate_workflow", AsyncMock()),
            (f"{MODULE}.tell_user", AsyncMock()),
            (f"{MODULE}.tell_user", AsyncMock()),
            (f"{MODULE}.enforce_cost_budget", self.budget),
            (f"{MODULE}.enforce_tiered_limit", self.quota),
            (f"{MODULE}._record_run_failure", AsyncMock(return_value="failed")),
            (f"{MODULE}.create_execution", self.create_execution),
            (f"{MODULE}.execute_workflow_as_chat", self.run),
            (f"{MODULE}.complete_execution", AsyncMock()),
            (f"{MODULE}.capture", MagicMock()),
            (f"{MODULE}.capture_paywall_block", MagicMock()),
        ):
            stack.enter_context(patch(target, seam))


@pytest.fixture
def seams() -> Iterator[_Seams]:
    fire = _Seams()
    with ExitStack() as stack:
        fire.enter(stack)
        yield fire


def _unpaid(seams: _Seams) -> None:
    seams.paid.return_value = False


def _dormant(seams: _Seams) -> None:
    seams.activity.return_value = ActivityStatus.DORMANT


def _not_onboarded(seams: _Seams) -> None:
    seams.owner.return_value = _user(onboarded=False)


def _asking(seams: _Seams) -> None:
    seams.question.return_value = QUESTION


def _disconnected(seams: _Seams) -> None:
    seams.missing.return_value = [IntegrationRef(id="gmail", name="Gmail")]


def _out_of_runs(seams: _Seams) -> None:
    seams.quota.side_effect = RateLimitExceededException(feature="trigger_workflow_executions")


def _over_budget(seams: _Seams) -> None:
    seams.budget.side_effect = CostBudgetExceededException("trigger_workflow_executions")


REFUSALS = [
    (_unpaid, RunEndReason.UNPAID),
    (_dormant, RunEndReason.OWNER_DORMANT),
    (_not_onboarded, RunEndReason.ONBOARDING_INCOMPLETE),
    (_asking, RunEndReason.AWAITING_ANSWER),
    (_disconnected, RunEndReason.NOT_CONNECTED),
    (_out_of_runs, RunEndReason.QUOTA_EXHAUSTED),
    (_over_budget, RunEndReason.COST_BUDGET),
]


@pytest.mark.parametrize(("refuse", "reason"), REFUSALS, ids=[r.value for _, r in REFUSALS])
async def test_a_refused_fire_leaves_one_skipped_run_naming_why(
    seams: _Seams, run_ledger: RunLedger, refuse, reason: RunEndReason
) -> None:
    refuse(seams)

    await execute_workflow_by_id({}, "wf-1", {**SCHEDULED, "execution_id": "exec-fire"})

    seams.run.assert_not_awaited()
    seams.create_execution.assert_not_awaited()
    (recorded,) = run_ledger.skipped.await_args_list
    row: WorkflowExecutionDocument = recorded.args[0]
    assert (row.workflow_id, row.user_id, row.execution_id) == ("wf-1", USER_ID, "exec-fire")
    assert (row.status, row.end_reason) == ("skipped", reason)
    assert row.completed_at == row.started_at
    assert row.scheduled_for == ARMED_FOR
    assert row.summary


def test_every_skip_reason_but_the_overlap_has_a_refusal_here() -> None:
    assert {reason for _, reason in REFUSALS} == SKIP_END_REASONS - {RunEndReason.OVERLAPPED}


async def test_a_fire_another_worker_already_claimed_leaves_no_run(
    seams: _Seams, run_ledger: RunLedger
) -> None:
    seams.scheduler.claim_task_for_execution.return_value = False

    await execute_workflow_by_id({}, "wf-1", SCHEDULED)

    seams.run.assert_not_awaited()
    run_ledger.skipped.assert_not_awaited()


async def test_a_fire_nothing_refuses_runs_and_leaves_no_skipped_run(
    seams: _Seams, run_ledger: RunLedger
) -> None:
    await execute_workflow_by_id({}, "wf-1", SCHEDULED)

    seams.run.assert_awaited_once()
    run_ledger.skipped.assert_not_awaited()
    assert last_await(seams.create_execution).kwargs["scheduled_for"] == ARMED_FOR
