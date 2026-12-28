"""Unit tests for workflow_tasks ARQ worker."""

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, call, patch
from uuid import uuid4

import fakeredis
from prometheus_client import REGISTRY
import pytest

from app.agents.tools.run_record import append_call
from app.api.v1.middleware.tiered_rate_limiter import (
    CostBudgetExceededException,
    RateLimitExceededException,
)
from app.config.rate_limits import RateLimitPeriod
from app.constants.briefing import BriefItemSource
from app.constants.cache import BACKGROUND_EXECUTOR_WAIT_TIMEOUT
from app.constants.log_tags import LogTag
from app.constants.notifications import (
    LinkPurpose,
    NotificationChannel,
    NotificationKind,
    ProactiveMessageClass,
)
from app.constants.timeline import Result, Why
from app.constants.workflows import WorkflowDelivery
from app.db.redis import AsyncRedisCommands
from app.db.repositories.short_links import short_link_repository
from app.db.repositories.workflow_executions import workflow_executions_repository
from app.db.repositories.workflows import workflow_repository
from app.db.timeline_context import caused_by, current_cause
from app.db.timeline_rules import NotRecorded
from app.models.chat_models import ConversationSource
from app.models.conversation_log_models import (
    LoggedEntry,
    Reply,
    ReplySettled,
    StopRequested,
    WorkFinished,
    WorkflowFired,
    WorkOutcome,
)
from app.models.notification.details_models import (
    WorkflowCompletedNotification,
    WorkflowFailedNotification,
)
from app.models.notification.notification_models import (
    ChannelDeliveryStatus,
    NotificationSourceEnum,
    NotificationStatus,
    NotificationType,
    notification_id,
)
from app.models.playbook_models import PlaybookRunOutcome, PlaybookRunStatus
from app.models.scheduler_models import DeactivationReason
from app.models.short_link_models import RecordTarget, ShortLink, ShortLinkTargetType
from app.models.tell_models import RunAfter, RunBlock, RunNotDone, RunSubject, TellLink
from app.models.timeline_models import done, failed, nothing
from app.models.trigger_gate_models import QuietHoursBypass
from app.models.user_models import AuthenticatedUser, UserDocument
from app.models.workflow_execution_models import RecordedCall, RunEndReason, RunMode
from app.models.workflow_models import (
    IntegrationRef,
    TriggerConfig,
    TriggerType,
    Workflow,
    WorkflowExecutionRequest,
    WorkflowStep,
)
from app.services.briefing.held import HeldSource
from app.services.conversation.outcome import EntryOutcome, ProcessStopping
from app.services.conversation_service import OpenedConversation
from app.services.delivery.chat_channel import ChatChannel, InApp
from app.services.links.placeholders import link_placeholder
from app.services.links.urls import build_url
from app.services.notification.orchestrator import Notified
from app.services.scheduler_metrics import ScheduledTaskKind, ScheduledTaskOutcome
from app.services.workflow.conversation_service import build_selected_workflow_data
from app.services.workflow.execution_service import (
    PlaybookFallbackFailed,
    WorkflowFireInterrupted,
    WorkflowFireTimedOut,
    WorkflowRunContinues,
    WorkflowTurnFailed,
)
from app.services.workflow.notifications import WorkflowRunResult, notify_workflow_result
from app.services.workflow.queue_service import WorkflowQueueService
from app.services.workflow.service import WorkflowService
from app.services.workflow.validators import WorkflowValidator
from app.utils import auth_utils
from app.utils.errors import AppError
from app.workers.config.worker_settings import WORKER_JOB_TIMEOUT_SECONDS
from app.workers.task_envelope import arq_task
from app.workers.tasks import workflow_tasks
from app.workers.tasks.workflow_tasks import (
    AGENT_RUN_SUMMARY,
    FireWait,
    _blocked_run,
    _notify_run_finished,
    _notify_workflow_failed,
    _open_execution,
    continue_workflow_fire,
    execute_workflow_as_chat,
    execute_workflow_by_id,
    generate_workflow_steps,
    process_workflow_generation_task,
    regenerate_workflow_steps,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.attribution import Actor, Attribution, EntrySurface, Trigger
from shared.py.analytics.catalog.workflows import (
    WorkflowCreated,
    WorkflowExecuted,
    WorkflowResultDelivered,
)
from shared.py.analytics.context import (
    AnalyticsContext,
    analytics_context,
    current_analytics_context,
)
from shared.py.conversation_wire import ReplyOutcome
from shared.py.ids import new_object_id
from shared.py.wide_events import WorkflowContext
from tests.helpers import UNKNOWN_USER_ID, captured_wide_event, last_await, users_get
from tests.workflow_run_ledger import RunLedger

#: An owner id that names no GAIA user.
NOT_A_USER_ID = "system"

USER_ID = "6812f0b3c9a14e2b7d5a91cc"


@pytest.fixture(autouse=True)
def _no_real_analytics():
    """Keep every test hermetic: WORKFLOW_CREATED events are asserted through this mock and never reach a real PostHog client."""
    with patch("app.workers.tasks.workflow_tasks.capture") as mock_capture:
        yield mock_capture


@pytest.fixture(autouse=True)
def _onboarded_user():
    """Default every test's user to a finished-onboarding one, so the system-initiated-run gate stays out of the way.

    The gate's own tests (test_workflow_tasks_onboarding_gate.py) override this.
    """
    user = UserDocument.model_validate(
        {"email": "user@example.com", "onboarding": {"completed": True}}
    )
    with patch(
        "app.workers.tasks.workflow_tasks.user_repository.get",
        AsyncMock(return_value=user),
    ):
        yield


def _make_workflow(
    workflow_id: str | None = None,
    user_id: str = USER_ID,
    title: str = "Daily Standup",
    steps: list | None = None,
    is_todo_workflow: bool = False,
    source_todo_id: str | None = None,
):
    wf = MagicMock()
    wf.id = workflow_id or str(uuid4())
    wf.user_id = user_id
    wf.owner_id = user_id
    wf.title = title
    wf.description = "A test workflow"
    wf.prompt = "Run the standup"
    wf.steps = steps or [WorkflowStep(id="s1", title="Step 1", description="Do it")]
    wf.is_todo_workflow = is_todo_workflow
    wf.source_todo_id = source_todo_id
    wf.due_at = None
    wf.gate = None
    wf.error_message = None
    wf.model_dump = MagicMock(return_value={"id": wf.id, "title": wf.title})
    return wf


def _patch_scheduler(workflow=None):
    """Stand in for the process-wide workflow_scheduler singleton.

    Returns the mock plus its unstarted patcher, so callers can enter it in a
    with (...): block alongside their other patches.
    """
    scheduler = AsyncMock()
    scheduler.get_task = AsyncMock(return_value=workflow)
    return scheduler, patch(
        "app.workers.tasks.workflow_tasks.workflow_scheduler",
        scheduler,
    )


@pytest.fixture(autouse=True)
def _no_analytics():
    """Neutralize the chat:conversation_created capture a workflow's first fire makes; PostHog is not registered here."""
    with patch("app.services.conversation_service.capture"):
        yield


# ---------------------------------------------------------------------------
# execute_workflow_by_id
# ---------------------------------------------------------------------------


class TestExecuteWorkflowById:
    """Tests for execute_workflow_by_id."""

    @pytest.fixture
    def ctx(self) -> dict:
        return {}

    @pytest.fixture
    def workflow_id(self) -> str:
        return str(uuid4())

    async def test_workflow_not_found_returns_message(self, ctx, workflow_id):
        _, p_scheduler = _patch_scheduler()

        mock_create_execution = AsyncMock()
        mock_complete_execution = AsyncMock()

        with (
            p_scheduler,
            patch(
                "app.workers.tasks.workflow_tasks.create_execution",
                mock_create_execution,
            ),
            patch(
                "app.workers.tasks.workflow_tasks.complete_execution",
                mock_complete_execution,
            ),
        ):
            result = await execute_workflow_by_id(ctx, workflow_id)

        assert f"Workflow {workflow_id} not found" in result

    async def test_successful_execution_returns_success_message(self, ctx):
        workflow = _make_workflow()

        mock_execution = MagicMock()
        mock_execution.execution_id = str(uuid4())

        _, p_scheduler = _patch_scheduler(workflow)

        mock_create_exec = AsyncMock(return_value=mock_execution)
        mock_complete_exec = AsyncMock()
        mock_execute_chat = AsyncMock(return_value=("conv_123", []))

        with (
            p_scheduler,
            patch(
                "app.workers.tasks.workflow_tasks.execute_workflow_as_chat",
                mock_execute_chat,
            ),
            patch(
                "app.workers.tasks.workflow_tasks.create_execution",
                mock_create_exec,
            ),
            patch(
                "app.workers.tasks.workflow_tasks.complete_execution",
                mock_complete_exec,
            ),
        ):
            result = await execute_workflow_by_id(ctx, workflow.id)

        assert "executed successfully" in result
        assert workflow.id in result
        mock_complete_exec.assert_awaited_once()
        complete_kwargs = mock_complete_exec.call_args.kwargs
        assert complete_kwargs["conversation_id"] == "conv_123"
        assert complete_kwargs["status"] == "success"

    async def test_a_failed_run_is_counted_as_a_failed_task(self, ctx):
        """A failed run once returned a string, so the ARQ envelope counted it a success and no alert saw it."""
        workflow = _make_workflow()
        mock_execution = MagicMock()
        mock_execution.execution_id = str(uuid4())
        _, p_scheduler = _patch_scheduler(workflow)
        failed = {"task_name": execute_workflow_by_id.__name__, "status": "error"}
        before = REGISTRY.get_sample_value("arq_task_total", failed) or 0.0

        with (
            p_scheduler,
            patch(
                "app.workers.tasks.workflow_tasks.execute_workflow_as_chat",
                AsyncMock(side_effect=RuntimeError("LLM timeout")),
            ),
            patch("app.workers.tasks.workflow_tasks.tell_user"),
            patch(
                "app.workers.tasks.workflow_tasks.create_execution",
                AsyncMock(return_value=mock_execution),
            ),
            patch("app.workers.tasks.workflow_tasks.complete_execution", AsyncMock()),
        ):
            with pytest.raises(RuntimeError, match="^LLM timeout$"):
                await arq_task(execute_workflow_by_id, timeline=NotRecorded("a test job"))(
                    ctx, workflow.id
                )

        assert REGISTRY.get_sample_value("arq_task_total", failed) == before + 1

    @pytest.mark.parametrize(
        "context,expected_trigger_type",
        [({"trigger_type": "scheduled"}, "scheduled"), (None, "manual")],
    )
    async def test_trigger_type_from_context(self, ctx, context, expected_trigger_type):
        workflow = _make_workflow()

        mock_execution = MagicMock()
        mock_execution.execution_id = str(uuid4())

        _, p_scheduler = _patch_scheduler(workflow)

        mock_create_exec = AsyncMock(return_value=mock_execution)
        mock_complete_exec = AsyncMock()

        with (
            p_scheduler,
            patch(
                "app.workers.tasks.workflow_tasks.execute_workflow_as_chat",
                AsyncMock(return_value=("conv_123", [])),
            ),
            patch(
                "app.workers.tasks.workflow_tasks.create_execution",
                mock_create_exec,
            ),
            patch(
                "app.workers.tasks.workflow_tasks.complete_execution",
                mock_complete_exec,
            ),
        ):
            await execute_workflow_by_id(ctx, workflow.id, context=context)

        mock_create_exec.assert_awaited_once_with(
            workflow_id=workflow.id,
            user_id=workflow.user_id,
            trigger_type=expected_trigger_type,
            execution_id=None,
            run_mode=RunMode.AGENT,
            scheduled_for=None,
        )

    async def test_shared_scheduler_survives_failed_execution(self, ctx):
        # The scheduler is a process-wide singleton owning an ARQ Redis pool.
        # Closing it per job churned thousands of pools an hour and OOM-killed
        # the worker, so a failing job must leave it open for the next one.
        workflow = _make_workflow()

        mock_scheduler, p_scheduler = _patch_scheduler(workflow)

        mock_execution = MagicMock()
        mock_execution.execution_id = str(uuid4())

        with (
            p_scheduler,
            patch(
                "app.workers.tasks.workflow_tasks.execute_workflow_as_chat",
                AsyncMock(side_effect=ValueError("boom")),
            ),
            patch("app.workers.tasks.workflow_tasks.tell_user"),
            patch(
                "app.workers.tasks.workflow_tasks.create_execution",
                AsyncMock(return_value=mock_execution),
            ),
            patch(
                "app.workers.tasks.workflow_tasks.complete_execution",
                AsyncMock(),
            ),
        ):
            with pytest.raises(ValueError, match="^boom$"):
                await execute_workflow_by_id(ctx, workflow.id)

        mock_scheduler.close.assert_not_awaited()

    async def test_the_execution_id_a_manual_run_answers_with_is_the_one_stored(self, ctx):
        """Regression (live test): POST /execute returned exec_wf_<id>_<hex>, the run was stored as another id."""
        workflow = _make_workflow()
        queued = AsyncMock(return_value=True)
        with (
            patch.object(WorkflowService, "get_workflow", AsyncMock(return_value=workflow)),
            patch.object(WorkflowValidator, "validate_for_execution"),
            patch.object(workflow_repository, "touch", AsyncMock(return_value=True)),
            patch.object(WorkflowQueueService, "queue_workflow_execution", queued),
        ):
            answered = await WorkflowService.execute_workflow(
                workflow.id, WorkflowExecutionRequest(), workflow.user_id
            )
        _, _, job_context = last_await(queued).args
        stored = AsyncMock(side_effect=lambda document: document)

        _, p_scheduler = _patch_scheduler(workflow)
        with (
            p_scheduler,
            patch(
                "app.workers.tasks.workflow_tasks.execute_workflow_as_chat",
                AsyncMock(return_value=("conv_123", [])),
            ),
            patch.object(workflow_executions_repository, "create", stored),
            patch("app.workers.tasks.workflow_tasks.complete_execution", AsyncMock()),
            patch("app.workers.tasks.workflow_tasks._rearm_quietly", AsyncMock()),
        ):
            await execute_workflow_by_id(ctx, workflow.id, context=job_context)

        assert [c.args[0].execution_id for c in stored.await_args_list] == [answered.execution_id]

    async def test_success_path_threads_the_exact_arguments_through(self, ctx):
        """The chat turn, the completion record and the re-arm each act on THIS run's workflow, execution id and context — a dropped, renamed or None'd value lands on the wrong conversation, the wrong execution row, or arms the wrong occurrence."""
        workflow = _make_workflow()
        execution_id = str(uuid4())
        mock_execution = MagicMock()
        mock_execution.execution_id = execution_id
        context: dict[str, object] = {"trigger_type": "manual"}

        scheduler, p_scheduler = _patch_scheduler(workflow)
        rearm = AsyncMock()
        execute_chat = AsyncMock(return_value=("conv_123", []))
        complete_exec = AsyncMock()

        with (
            p_scheduler,
            patch(
                "app.workers.tasks.workflow_tasks.execute_workflow_as_chat",
                execute_chat,
            ),
            patch(
                "app.workers.tasks.workflow_tasks.create_execution",
                AsyncMock(return_value=mock_execution),
            ),
            patch(
                "app.workers.tasks.workflow_tasks.complete_execution",
                complete_exec,
            ),
            patch("app.workers.tasks.workflow_tasks._rearm_quietly", rearm),
        ):
            result = await execute_workflow_by_id(ctx, workflow.id, context=context)

        assert "executed successfully" in result
        assert last_await(execute_chat).args == (
            workflow,
            AuthenticatedUser(user_id=workflow.user_id),
            context,
        )
        complete_exec.assert_awaited_once_with(
            execution_id=execution_id,
            status="success",
            summary=AGENT_RUN_SUMMARY,
            conversation_id="conv_123",
            trace=[],
        )
        rearm.assert_awaited_once_with(scheduler, workflow, "manual", workflow.id)

    async def test_failure_path_records_and_rearms_with_the_exact_arguments(self, ctx):
        """A failed run must still close THIS execution row and arm the SAME occurrence the success path would have — a None'd id strands an open execution record or silently kills the recurrence."""
        workflow = _make_workflow()
        execution_id = str(uuid4())
        mock_execution = MagicMock()
        mock_execution.execution_id = execution_id
        context: dict[str, object] = {"trigger_type": "manual"}
        error = ValueError("boom")

        scheduler, p_scheduler = _patch_scheduler(workflow)
        rearm = AsyncMock()
        record_failure = AsyncMock()

        with (
            p_scheduler,
            patch(
                "app.workers.tasks.workflow_tasks.execute_workflow_as_chat",
                AsyncMock(side_effect=error),
            ),
            patch(
                "app.workers.tasks.workflow_tasks.create_execution",
                AsyncMock(return_value=mock_execution),
            ),
            patch(
                "app.workers.tasks.workflow_tasks._record_execution_failure",
                record_failure,
            ),
            patch("app.workers.tasks.workflow_tasks._rearm_quietly", rearm),
        ):
            with pytest.raises(ValueError, match="^boom$"):
                await execute_workflow_by_id(ctx, workflow.id, context=context)

        record_failure.assert_awaited_once_with(
            error, workflow, workflow.id, execution_id, record=None
        )
        rearm.assert_awaited_once_with(scheduler, workflow, "manual", workflow.id)

    async def test_scheduled_execution_captures_workflow_executed(self, ctx, _no_real_analytics):
        workflow = _make_workflow()
        mock_execution = MagicMock()
        mock_execution.execution_id = str(uuid4())

        _, p_scheduler = _patch_scheduler(workflow)

        with (
            p_scheduler,
            patch(
                "app.workers.tasks.workflow_tasks.execute_workflow_as_chat",
                AsyncMock(return_value=("conv_123", [])),
            ),
            patch(
                "app.workers.tasks.workflow_tasks.create_execution",
                AsyncMock(return_value=mock_execution),
            ),
            patch(
                "app.workers.tasks.workflow_tasks.complete_execution",
                AsyncMock(),
            ),
        ):
            result = await execute_workflow_by_id(
                ctx, workflow.id, context={"trigger_type": "schedule"}
            )

        assert "executed successfully" in result
        _no_real_analytics.assert_called_once_with(
            UserId(workflow.user_id),
            WorkflowExecuted(workflow_id=workflow.id, trigger_type="schedule"),
        )

    async def test_integration_execution_captures_workflow_executed(self, ctx, _no_real_analytics):
        # Integration triggers pass only ``trigger_data`` — no trigger_type —
        # so the event must derive its source instead of reading "manual".
        workflow = _make_workflow()
        mock_execution = MagicMock()
        mock_execution.execution_id = str(uuid4())

        _, p_scheduler = _patch_scheduler(workflow)

        with (
            p_scheduler,
            patch(
                "app.workers.tasks.workflow_tasks.execute_workflow_as_chat",
                AsyncMock(return_value=("conv_123", [])),
            ),
            patch(
                "app.workers.tasks.workflow_tasks.create_execution",
                AsyncMock(return_value=mock_execution),
            ),
            patch(
                "app.workers.tasks.workflow_tasks.complete_execution",
                AsyncMock(),
            ),
        ):
            result = await execute_workflow_by_id(
                ctx, workflow.id, context={"trigger_data": {"message_id": "m1"}}
            )

        assert "executed successfully" in result
        _no_real_analytics.assert_called_once_with(
            UserId(workflow.user_id),
            WorkflowExecuted(workflow_id=workflow.id, trigger_type="integration"),
        )

    async def test_explicit_trigger_type_wins_over_trigger_data(self, ctx, _no_real_analytics):
        # Integration detection requires trigger_type to be ABSENT — a context
        # carrying both must stay on its explicit trigger, not flip to
        # "integration".
        workflow = _make_workflow()
        mock_execution = MagicMock()
        mock_execution.execution_id = str(uuid4())

        _, p_scheduler = _patch_scheduler(workflow)

        with (
            p_scheduler,
            patch(
                "app.workers.tasks.workflow_tasks.execute_workflow_as_chat",
                AsyncMock(return_value=("conv_123", [])),
            ),
            patch(
                "app.workers.tasks.workflow_tasks.create_execution",
                AsyncMock(return_value=mock_execution),
            ),
            patch(
                "app.workers.tasks.workflow_tasks.complete_execution",
                AsyncMock(),
            ),
        ):
            result = await execute_workflow_by_id(
                ctx,
                workflow.id,
                context={
                    "trigger_type": "schedule",
                    "trigger_data": {"message_id": "m1"},
                },
            )

        assert "executed successfully" in result
        _no_real_analytics.assert_called_once_with(
            UserId(workflow.user_id),
            WorkflowExecuted(workflow_id=workflow.id, trigger_type="schedule"),
        )

    async def test_manual_execution_does_not_capture_workflow_executed(
        self, ctx, _no_real_analytics
    ):
        # WorkflowService.execute_workflow captures manual runs at queue time, so
        # the worker must not emit a duplicate event for them.
        workflow = _make_workflow()
        mock_execution = MagicMock()
        mock_execution.execution_id = str(uuid4())

        _, p_scheduler = _patch_scheduler(workflow)

        with (
            p_scheduler,
            patch(
                "app.workers.tasks.workflow_tasks.execute_workflow_as_chat",
                AsyncMock(return_value=("conv_123", [])),
            ),
            patch(
                "app.workers.tasks.workflow_tasks.create_execution",
                AsyncMock(return_value=mock_execution),
            ),
            patch(
                "app.workers.tasks.workflow_tasks.complete_execution",
                AsyncMock(),
            ),
        ):
            result = await execute_workflow_by_id(ctx, workflow.id)

        assert "executed successfully" in result
        _no_real_analytics.assert_not_called()


class TestAWorkflowWhoseOwnerIsNotAUser:
    """Regression: a workflow owned by "system" fired as a user fabricated from the bare id."""

    @pytest.mark.regression
    @pytest.mark.parametrize("owner", [NOT_A_USER_ID, UNKNOWN_USER_ID])
    async def test_it_is_deactivated_and_never_run(
        self, owner: str, _no_real_analytics: MagicMock
    ) -> None:
        workflow = _make_workflow(user_id=owner)
        _, p_scheduler = _patch_scheduler(workflow)
        execute_chat = AsyncMock(return_value=("conv_1", []))
        create_exec = AsyncMock()
        paid = AsyncMock(return_value=True)

        with (
            p_scheduler,
            patch("app.workers.tasks.workflow_tasks.require_owner", auth_utils.require_owner),
            patch("app.workers.tasks.workflow_tasks.user_repository.get", users_get),
            patch("app.workers.tasks.workflow_tasks.is_paid", paid),
            patch("app.workers.tasks.workflow_tasks.execute_workflow_as_chat", execute_chat),
            patch("app.workers.tasks.workflow_tasks.create_execution", create_exec),
            patch("app.workers.tasks.workflow_tasks.WorkflowService") as service,
        ):
            service.deactivate_workflow = AsyncMock()
            with patch("app.workers.tasks.workflow_tasks.log") as log_mock:
                result = await execute_workflow_by_id({}, workflow.id)

        assert result == f"Workflow {workflow.id} retired: its owner is not a user"
        log_mock.error.assert_called_once_with(
            f"{LogTag.WORKER} Workflow owner is not a user; deactivating it",
            workflow_id=workflow.id,
            user_id=owner,
            error="The owner is not a GAIA user",
        )
        execute_chat.assert_not_awaited()
        create_exec.assert_not_awaited()
        paid.assert_not_awaited()
        _no_real_analytics.assert_not_called()
        service.deactivate_workflow.assert_awaited_once_with(
            workflow.id, owner, reason=DeactivationReason.OWNER_NOT_FOUND
        )

    async def test_a_real_owner_still_runs(self) -> None:
        workflow = _make_workflow(user_id="64abc123def4567890abcdef")
        _, p_scheduler = _patch_scheduler(workflow)
        execute_chat = AsyncMock(return_value=("conv_1", []))

        with (
            p_scheduler,
            patch("app.workers.tasks.workflow_tasks.require_owner", auth_utils.require_owner),
            patch("app.workers.tasks.workflow_tasks.user_repository.get", users_get),
            patch("app.workers.tasks.workflow_tasks.execute_workflow_as_chat", execute_chat),
            patch(
                "app.workers.tasks.workflow_tasks.create_execution",
                AsyncMock(return_value=MagicMock(execution_id="exec_1")),
            ),
            patch("app.workers.tasks.workflow_tasks.complete_execution", AsyncMock()),
        ):
            result = await execute_workflow_by_id({}, workflow.id)

        assert "executed successfully" in result
        execute_chat.assert_awaited_once()
        assert last_await(execute_chat).args[1].user_id == workflow.user_id


# ---------------------------------------------------------------------------
# process_workflow_generation_task
# ---------------------------------------------------------------------------


class TestProcessWorkflowGenerationTask:
    """Tests for process_workflow_generation_task."""

    @pytest.fixture
    def ctx(self) -> dict:
        return {}

    async def test_successful_generation_returns_success_message(self, ctx, _no_real_analytics):
        # A well-formed id: the todos repository refuses a malformed one before any write.
        todo_id = "507f1f77bcf86cd799439011"
        user_id = USER_ID
        workflow = _make_workflow(user_id=user_id)

        mock_todo_result = MagicMock()
        mock_todo_result.modified_count = 1

        with (
            patch("app.workers.tasks.workflow_tasks.WorkflowService") as mock_wf_svc,
            patch("app.workers.tasks.workflow_tasks.todo_repository") as mock_repo,
            patch("app.workers.tasks.workflow_tasks.get_websocket_manager") as mock_ws_mgr,
            patch(
                "app.services.workflow.queue_service.WorkflowQueueService.clear_workflow_generating_flag",
                AsyncMock(),
            ),
        ):
            mock_wf_svc.create_workflow = AsyncMock(return_value=workflow)
            mock_repo.link_workflow = AsyncMock(return_value=mock_todo_result)

            mock_ws = AsyncMock()
            mock_ws.broadcast_to_user = AsyncMock()
            mock_ws_mgr.return_value = mock_ws

            result = await process_workflow_generation_task(
                ctx, todo_id, user_id, "Buy groceries", "Get milk and eggs"
            )

        assert result == done(steps=len(workflow.steps))
        mock_repo.link_workflow.assert_awaited_once_with(
            todo_id, user_id=user_id, workflow_id=workflow.id
        )

        _no_real_analytics.assert_called_once()
        assert _no_real_analytics.call_args.args == (
            UserId(user_id),
            WorkflowCreated(
                origin="todo_requested",
                workflow_id=workflow.id,
                steps_count=len(workflow.steps),
                is_todo_workflow=True,
                delivery="now",
            ),
        )

    async def test_workflow_creation_returns_none_raises(self, ctx):
        todo_id = str(uuid4())
        user_id = USER_ID

        with (
            patch("app.workers.tasks.workflow_tasks.WorkflowService") as mock_wf_svc,
            patch("app.workers.tasks.workflow_tasks.get_websocket_manager") as mock_ws_mgr,
            patch(
                "app.services.workflow.queue_service.WorkflowQueueService.clear_workflow_generating_flag",
                AsyncMock(),
            ),
        ):
            mock_wf_svc.create_workflow = AsyncMock(return_value=None)
            mock_ws = AsyncMock()
            mock_ws.broadcast_to_user = AsyncMock()
            mock_ws_mgr.return_value = mock_ws

            with pytest.raises(AppError, match="Workflow generation failed"):
                await process_workflow_generation_task(ctx, todo_id, user_id, "Todo title")

    async def test_todo_not_updated_raises(self, ctx):
        # A well-formed id: the todos repository refuses a malformed one before any write.
        todo_id = "507f1f77bcf86cd799439012"
        user_id = USER_ID
        workflow = _make_workflow(user_id=user_id)

        with (
            patch("app.workers.tasks.workflow_tasks.WorkflowService") as mock_wf_svc,
            patch("app.workers.tasks.workflow_tasks.todo_repository") as mock_repo,
            patch("app.workers.tasks.workflow_tasks.get_websocket_manager") as mock_ws_mgr,
            patch(
                "app.services.workflow.queue_service.WorkflowQueueService.clear_workflow_generating_flag",
                AsyncMock(),
            ),
        ):
            mock_wf_svc.create_workflow = AsyncMock(return_value=workflow)
            mock_wf_svc.delete_workflow = AsyncMock(return_value=True)
            mock_repo.link_workflow = AsyncMock(return_value=None)
            mock_ws = AsyncMock()
            mock_ws.broadcast_to_user = AsyncMock()
            mock_ws_mgr.return_value = mock_ws

            with pytest.raises(AppError, match="not found or not updated") as refused:
                await process_workflow_generation_task(ctx, todo_id, user_id, "Todo title")

        assert refused.value.why == "the todo was deleted, or is tracked and never links a workflow"
        # A refused link (deleted or tracked todo) must not leave an orphan "Todo:" workflow.
        mock_wf_svc.delete_workflow.assert_awaited_once_with(workflow.id, user_id)

    async def test_websocket_failure_event_sent_on_exception(self, ctx):
        todo_id = new_object_id()
        user_id = USER_ID

        mock_ws = AsyncMock()
        mock_ws.broadcast_to_user = AsyncMock()

        with (
            patch("app.workers.tasks.workflow_tasks.WorkflowService") as mock_wf_svc,
            patch(
                "app.workers.tasks.workflow_tasks.get_websocket_manager",
                return_value=mock_ws,
            ),
            patch(
                "app.services.workflow.queue_service.WorkflowQueueService.clear_workflow_generating_flag",
                AsyncMock(),
            ),
        ):
            mock_wf_svc.create_workflow = AsyncMock(side_effect=RuntimeError("DB error"))

            with pytest.raises(RuntimeError):
                await process_workflow_generation_task(ctx, todo_id, user_id, "Todo title")

        mock_ws.broadcast_to_user.assert_awaited()
        call_args = mock_ws.broadcast_to_user.call_args
        payload = call_args[0][1]
        assert payload["type"] == "workflow.generation_failed"
        assert payload["todo_id"] == todo_id

    async def test_empty_description_uses_no_details_section(self, ctx):
        """When description is empty the prompt template omits the details section."""
        # A well-formed id: the todos repository refuses a malformed one before any write.
        todo_id = "507f1f77bcf86cd799439013"
        user_id = USER_ID
        workflow = _make_workflow(user_id=user_id)
        mock_todo_result = MagicMock()
        mock_todo_result.modified_count = 1

        captured_requests = []

        async def capture_create(request, uid, **kwargs):
            captured_requests.append(request)
            return workflow

        with (
            patch("app.workers.tasks.workflow_tasks.WorkflowService") as mock_wf_svc,
            patch("app.workers.tasks.workflow_tasks.todo_repository") as mock_repo,
            patch("app.workers.tasks.workflow_tasks.get_websocket_manager") as mock_ws_mgr,
            patch(
                "app.services.workflow.queue_service.WorkflowQueueService.clear_workflow_generating_flag",
                AsyncMock(),
            ),
        ):
            mock_wf_svc.create_workflow = AsyncMock(side_effect=capture_create)
            mock_repo.link_workflow = AsyncMock(return_value=mock_todo_result)
            mock_ws = AsyncMock()
            mock_ws.broadcast_to_user = AsyncMock()
            mock_ws_mgr.return_value = mock_ws

            await process_workflow_generation_task(ctx, todo_id, user_id, "Buy groceries")

        assert len(captured_requests) == 1
        # The **Details:** section should be absent when the (default) description is empty
        assert "**Details:**" not in captured_requests[0].prompt


# ---------------------------------------------------------------------------
# regenerate_workflow_steps
# ---------------------------------------------------------------------------


class TestRegenerateWorkflowSteps:
    @pytest.fixture
    def ctx(self) -> dict:
        return {}

    async def test_successful_regeneration_returns_success(self, ctx):
        workflow_id = str(uuid4())
        user_id = USER_ID

        with patch("app.services.workflow.service.WorkflowService") as mock_wf_svc:
            mock_wf_svc.regenerate_workflow_steps = AsyncMock()
            result = await regenerate_workflow_steps(ctx, workflow_id, user_id, "Steps were wrong")

        assert result == done()

    async def test_exception_propagates(self, ctx):
        workflow_id = str(uuid4())
        user_id = USER_ID

        with patch("app.services.workflow.service.WorkflowService") as mock_wf_svc:
            mock_wf_svc.regenerate_workflow_steps = AsyncMock(
                side_effect=RuntimeError("Service down")
            )
            with pytest.raises(RuntimeError, match="Service down"):
                await regenerate_workflow_steps(ctx, workflow_id, user_id, "reason")

    async def test_force_different_tools_default_is_true(self, ctx):
        workflow_id = str(uuid4())
        user_id = USER_ID

        with patch("app.services.workflow.service.WorkflowService") as mock_wf_svc:
            mock_wf_svc.regenerate_workflow_steps = AsyncMock()
            await regenerate_workflow_steps(ctx, workflow_id, user_id, "reason")

        mock_wf_svc.regenerate_workflow_steps.assert_awaited_once_with(
            workflow_id, user_id, "reason", True
        )


# ---------------------------------------------------------------------------
# generate_workflow_steps
# ---------------------------------------------------------------------------


class TestGenerateWorkflowSteps:
    @pytest.fixture
    def ctx(self) -> dict:
        return {}

    async def test_successful_generation_returns_success(self, ctx):
        workflow_id = str(uuid4())
        user_id = USER_ID
        workflow = _make_workflow(workflow_id=workflow_id, is_todo_workflow=False)

        with patch("app.services.workflow.service.WorkflowService") as mock_wf_svc:
            mock_wf_svc._generate_workflow_steps = AsyncMock()
            mock_wf_svc.get_workflow = AsyncMock(return_value=workflow)

            result = await generate_workflow_steps(ctx, workflow_id, user_id)

        assert result == done(steps=len(workflow.steps))

    async def test_steps_that_could_not_be_written_are_a_failure_with_the_models_words(self, ctx):
        workflow = _make_workflow(is_todo_workflow=False)
        workflow.error_message = "no plan fits"
        with patch("app.services.workflow.service.WorkflowService") as mock_wf_svc:
            mock_wf_svc._generate_workflow_steps = AsyncMock()
            mock_wf_svc.get_workflow = AsyncMock(return_value=workflow)
            result = await generate_workflow_steps(ctx, workflow.id, USER_ID)
        assert result == failed(Why.MODEL_FAILED, "no plan fits")

    async def test_todo_workflow_sends_websocket_event(self, ctx):
        workflow_id = str(uuid4())
        user_id = USER_ID
        todo_id = str(uuid4())
        workflow = _make_workflow(
            workflow_id=workflow_id,
            is_todo_workflow=True,
            source_todo_id=todo_id,
        )

        mock_ws = AsyncMock()
        mock_ws.broadcast_to_user = AsyncMock()

        with (
            patch("app.services.workflow.service.WorkflowService") as mock_wf_svc,
            patch(
                "app.workers.tasks.workflow_tasks.get_websocket_manager",
                return_value=mock_ws,
            ),
        ):
            mock_wf_svc._generate_workflow_steps = AsyncMock()
            mock_wf_svc.get_workflow = AsyncMock(return_value=workflow)

            await generate_workflow_steps(ctx, workflow_id, user_id)

        mock_ws.broadcast_to_user.assert_awaited_once()
        payload = mock_ws.broadcast_to_user.call_args[0][1]
        assert payload["type"] == "workflow.generated"
        assert payload["todo_id"] == todo_id

    async def test_non_todo_workflow_does_not_send_websocket(self, ctx):
        workflow_id = str(uuid4())
        user_id = USER_ID
        workflow = _make_workflow(
            workflow_id=workflow_id,
            is_todo_workflow=False,
            source_todo_id=None,
        )

        mock_ws = AsyncMock()
        mock_ws.broadcast_to_user = AsyncMock()

        with (
            patch("app.services.workflow.service.WorkflowService") as mock_wf_svc,
            patch(
                "app.workers.tasks.workflow_tasks.get_websocket_manager",
                return_value=mock_ws,
            ),
        ):
            mock_wf_svc._generate_workflow_steps = AsyncMock()
            mock_wf_svc.get_workflow = AsyncMock(return_value=workflow)

            await generate_workflow_steps(ctx, workflow_id, user_id)

        mock_ws.broadcast_to_user.assert_not_awaited()

    async def test_exception_propagates(self, ctx):
        workflow_id = str(uuid4())
        user_id = USER_ID

        with patch("app.services.workflow.service.WorkflowService") as mock_wf_svc:
            mock_wf_svc._generate_workflow_steps = AsyncMock(side_effect=RuntimeError("LLM error"))

            with pytest.raises(RuntimeError, match="LLM error"):
                await generate_workflow_steps(ctx, workflow_id, user_id)


# ---------------------------------------------------------------------------
# execute_workflow_as_chat
# ---------------------------------------------------------------------------


class TestExecuteWorkflowAsChat:
    """execute_workflow_as_chat appends the fire, waits for its outcome off the log, and delivers it.

    Boundaries replaced: the conversation lookup, the thread reset (proven in
    test_thread_reset.py), the log append and the outcome wait (the real ones run in
    test_conversation_runtime_real.py), the run record and the chat-app delivery.
    """

    @pytest.fixture(autouse=True)
    def boundaries(self):
        with ExitStack() as stack:
            mocks = {
                name: stack.enter_context(
                    patch(f"app.workers.tasks.workflow_tasks.{name}", new_callable=AsyncMock)
                )
                for name in (
                    "log_in_workflow_conversation",
                    "await_outcome_here",
                    "seed_run_record",
                    "read_run_record",
                    "_notify_run_finished",
                )
            }
            mocks["runtime_ports"] = stack.enter_context(
                patch("app.workers.tasks.workflow_tasks.runtime_ports")
            )
            accepted = MagicMock()
            accepted.appended.logged.seq = 7
            mocks["log_in_workflow_conversation"].return_value = OpenedConversation(
                "conv_wf", accepted
            )
            mocks["read_run_record"].return_value = [RecordedCall(tool_name="GMAIL_FETCH")]
            mocks["await_outcome_here"].return_value = EntryOutcome(
                settled=_answered("workflow:exec_1"), reply=_shown("Your brief"), work=()
            )
            yield mocks

    def _make_workflow(self) -> MagicMock:
        wf = MagicMock()
        wf.id = "wf_morning"
        wf.due_at = None
        wf.user_id = USER_ID
        wf.owner_id = USER_ID
        wf.title = "Morning Briefing"
        wf.description = "Daily morning workflow"
        wf.prompt = "Run the morning briefing"
        wf.delivery = WorkflowDelivery.NOW
        wf.steps = [WorkflowStep(id="s1", title="Step 1", description="Check mail")]
        wf.trigger_config.timezone = None
        return wf

    async def _run(self, context: dict[str, object] | None = None) -> tuple[str, list]:
        return await execute_workflow_as_chat(
            self._make_workflow(),
            AuthenticatedUser(user_id=USER_ID, timezone="Europe/Paris"),
            context or {},
            execution_id="exec_1",
        )

    async def test_the_fire_is_logged_with_everything_its_turn_needs(self, boundaries) -> None:
        await self._run({"type": "gmail", "workflow_delivery": WorkflowDelivery.SILENT})
        workflow, user_id, fired = boundaries["log_in_workflow_conversation"].await_args.args
        assert (workflow.id, user_id) == ("wf_morning", USER_ID)
        assert isinstance(fired, WorkflowFired)
        assert fired.id == "workflow:exec_1"
        assert fired.run.workflow == build_selected_workflow_data(self._make_workflow())
        assert (fired.run.execution_id, fired.run.timezone) == ("exec_1", "Europe/Paris")
        assert (fired.run.trigger.type, fired.run.trigger.workflow_id) == ("gmail", "wf_morning")
        # A caller that fires quietly lowers the workflow's own default.
        assert fired.run.trigger.workflow_delivery is WorkflowDelivery.SILENT

    async def test_a_quiet_caller_keeps_the_workflows_own_delivery(self, boundaries) -> None:
        workflow = self._make_workflow()
        workflow.delivery = WorkflowDelivery.BRIEF
        await execute_workflow_as_chat(
            workflow, AuthenticatedUser(user_id=USER_ID), {}, execution_id="exec_1"
        )
        fired: WorkflowFired = boundaries["log_in_workflow_conversation"].await_args.args[2]
        assert fired.run.trigger.workflow_delivery is WorkflowDelivery.BRIEF

    async def test_the_wait_reads_the_same_log_the_fire_was_appended_to(self, boundaries) -> None:
        await self._run()
        ports = boundaries["runtime_ports"].return_value
        assert boundaries["await_outcome_here"].await_args.args == (
            ports.log,
            "conv_wf",
            USER_ID,
            boundaries["log_in_workflow_conversation"].return_value.accepted.appended.logged,
            BACKGROUND_EXECUTOR_WAIT_TIMEOUT,
        )

    async def test_a_run_that_outlasts_the_wait_is_never_stopped_and_its_wait_handed_on(
        self, boundaries
    ) -> None:
        """Regression: the wait's timeout logged a GAIA Stop, so the run died and read "You stopped this"."""
        boundaries["await_outcome_here"].side_effect = TimeoutError
        close = workflow_tasks.FireClose(
            summary=workflow_tasks.HEAL_RUN_SUMMARY,
            checks_fresh_playbook=False,
            heal=workflow_tasks.PendingHeal(playbook_id="pb-1", revision=2),
        )
        with (
            patch("app.workers.tasks.workflow_tasks.FireWait") as wait,
            patch(
                "app.workers.tasks.workflow_tasks._hand_fire_wait_to_job", new_callable=AsyncMock
            ) as handed,
            pytest.raises(WorkflowRunContinues, match="execution exec_1 continues in a later job"),
        ):
            await execute_workflow_as_chat(
                self._make_workflow(),
                AuthenticatedUser(user_id=USER_ID, timezone="Europe/Paris"),
                {"trigger_type": "integration", "trigger_batch_key": "trigger_batch:wf_morning"},
                execution_id="exec_1",
                close=close,
            )

        logged = [
            call.args[2] for call in boundaries["log_in_workflow_conversation"].await_args_list
        ]
        assert not any(isinstance(entry, StopRequested) for entry in logged)
        handed.assert_awaited_once_with(wait.return_value)
        fired: WorkflowFired = boundaries["log_in_workflow_conversation"].await_args_list[0].args[2]
        assert wait.call_args.kwargs == {
            "workflow_id": "wf_morning",
            "user_id": USER_ID,
            "execution_id": "exec_1",
            "conversation_id": "conv_wf",
            "fired": boundaries[
                "log_in_workflow_conversation"
            ].return_value.accepted.appended.logged,
            "run": fired.run,
            "trigger_type": "integration",
            "close": close,
            "trigger_batch_key": "trigger_batch:wf_morning",
        }
        boundaries["_notify_run_finished"].assert_not_awaited()

    async def test_a_deploy_hands_the_wait_to_the_next_server(self, boundaries) -> None:
        """Regression: a deploy mid-run closed the fire as failed after a false "30 minutes"."""
        boundaries["await_outcome_here"].side_effect = ProcessStopping
        with (
            patch("app.workers.tasks.workflow_tasks.FireWait") as wait,
            patch(
                "app.workers.tasks.workflow_tasks._hand_fire_wait_to_job", new_callable=AsyncMock
            ) as handed,
            pytest.raises(WorkflowRunContinues),
        ):
            await self._run()

        handed.assert_awaited_once_with(wait.return_value)

    async def test_the_record_is_seeded_before_the_fire(self, boundaries) -> None:
        order = MagicMock()
        for name in ("seed_run_record", "log_in_workflow_conversation"):
            order.attach_mock(boundaries[name], name)
        await execute_workflow_as_chat(
            self._make_workflow(),
            AuthenticatedUser(user_id=USER_ID),
            {},
            execution_id="exec_1",
            replayed=[RecordedCall(tool_name="REPLAYED")],
        )
        assert [c[0] for c in order.mock_calls] == [
            "seed_run_record",
            "log_in_workflow_conversation",
        ]
        boundaries["seed_run_record"].assert_awaited_once_with(
            "exec_1", [RecordedCall(tool_name="REPLAYED")]
        )

    async def test_a_finished_run_returns_its_record_and_delivers_its_answer(
        self, boundaries
    ) -> None:
        conversation_id, trace = await self._run()
        assert (conversation_id, trace) == ("conv_wf", [RecordedCall(tool_name="GMAIL_FETCH")])
        boundaries["read_run_record"].assert_awaited_once_with("exec_1")
        delivered = boundaries["_notify_run_finished"].await_args
        assert delivered.args[0].id == "wf_morning"
        assert delivered.args[1:] == ("exec_1", "conv_wf", "Your brief")
        assert delivered.kwargs == {"delivery": WorkflowDelivery.NOW, "broke_through": False}

    async def test_a_silent_run_delivers_nothing(self, boundaries) -> None:
        boundaries["await_outcome_here"].return_value = EntryOutcome(
            settled=_answered("workflow:exec_1", ReplyOutcome.SILENT), reply=_shown(""), work=()
        )
        await self._run()
        boundaries["_notify_run_finished"].assert_not_awaited()

    async def test_a_run_whose_work_failed_raises_with_its_record_and_delivers_nothing(
        self, boundaries
    ) -> None:
        failed = WorkFinished(id="f", task_id="t1", outcome=WorkOutcome.FAILED, report="down")
        boundaries["await_outcome_here"].return_value = EntryOutcome(
            settled=_answered("workflow:exec_1"), reply=_shown("It failed"), work=(failed,)
        )
        with pytest.raises(WorkflowTurnFailed, match="work failed") as raised:
            await self._run()
        assert (raised.value.conversation_id, raised.value.trace) == (
            "conv_wf",
            [RecordedCall(tool_name="GMAIL_FETCH")],
        )
        boundaries["_notify_run_finished"].assert_not_awaited()

    async def test_a_record_that_cannot_be_read_leaves_the_finished_run_finished(
        self, boundaries
    ) -> None:
        boundaries["read_run_record"].side_effect = ConnectionError("redis down")
        with patch("app.workers.tasks.workflow_tasks.log") as log:
            conversation_id, trace = await self._run()
        assert (conversation_id, trace) == ("conv_wf", [])
        assert log.error.call_args.args == ("[WORKER] workflow run record could not be read",)
        assert log.error.call_args.kwargs["workflow_id"] == "wf_morning"


def _answered(entry_id: str, outcome: ReplyOutcome = ReplyOutcome.ANSWERED) -> ReplySettled:
    return ReplySettled(
        id="settled",
        reply_id="r1",
        outcome=outcome,
        answers=(entry_id,),
        through=1,
        quote_target=None,
    )


def _shown(text: str) -> Reply:
    return Reply(id="reply", reply_id="r1", attempt_id="a1", text=text)


# ---------------------------------------------------------------------------
# workflow notification senders (app.services.workflow.notifications)
# ---------------------------------------------------------------------------


class TestWorkflowNotificationSenders:
    """Tests for the workflow completion/failure notification senders."""

    async def test_a_run_result_goes_to_the_workflows_own_channel_and_the_inbox(self) -> None:
        with (
            patch(
                "app.services.workflow.notifications.notification_service",
            ) as mock_notif,
            patch("app.services.workflow.notifications.capture"),
        ):
            mock_notif.notify = AsyncMock(
                return_value=Notified(record=MagicMock(channels=[]), target=None)
            )
            await notify_workflow_result(
                workflow_id="wf_1",
                workflow_title="Daily PostHog Metrics Report",
                user_id=USER_ID,
                run=WorkflowRunResult(
                    execution_id="exec_9",
                    conversation_id="conv_xyz",
                    text="DAU 120",
                    message_class=ProactiveMessageClass.ROUTINE,
                    channel=NotificationChannel.WHATSAPP,
                ),
            )

        (notif_req,) = mock_notif.notify.call_args.args
        assert [c.channel_type for c in notif_req.channels] == ["inapp", "whatsapp"]

    async def test_a_run_result_is_one_notification_keyed_by_its_execution(self) -> None:
        """The run's own reply is the whole message; its chat and its page are buttons, never words."""
        with (
            patch(
                "app.services.workflow.notifications.notification_service",
            ) as mock_notif,
            patch("app.services.workflow.notifications.capture"),
        ):
            mock_notif.notify = AsyncMock(
                return_value=Notified(record=MagicMock(channels=[]), target=None)
            )
            await notify_workflow_result(
                workflow_id="wf_1",
                workflow_title="Morning Briefing",
                user_id=USER_ID,
                run=WorkflowRunResult(
                    execution_id="exec_9",
                    conversation_id="conv_xyz",
                    text="Three meetings today.",
                    message_class=ProactiveMessageClass.URGENT,
                    run_url="https://gaia.test/l/run123",
                ),
            )

        (notif_req,) = mock_notif.notify.call_args.args
        assert notif_req.id == notification_id(USER_ID, "workflow_result", "exec_9")
        # No canned copy: the inbox titles it by the workflow and reads GAIA's own reply.
        assert (notif_req.content.title, notif_req.content.body) == (
            "Morning Briefing",
            "Three meetings today.",
        )
        assert notif_req.message == "Three meetings today."
        assert notif_req.message_class is ProactiveMessageClass.URGENT
        # Routed by the pipeline, not pinned to the inbox.
        assert notif_req.channels == []
        assert notif_req.type is NotificationType.SUCCESS
        assert [
            (action.label, action.config.redirect.url)
            for action in notif_req.content.actions or []
            if action.config.redirect
        ] == [("Open in GAIA", "/c/conv_xyz"), ("Open this run", "https://gaia.test/l/run123")]
        assert notif_req.details == WorkflowCompletedNotification(
            kind=NotificationKind.WORKFLOW_COMPLETED, workflow_id="wf_1", conversation_id="conv_xyz"
        )

    @pytest.mark.parametrize(
        ("status", "channels", "target", "expected"),
        [
            (
                NotificationStatus.DELIVERED,
                [
                    ChannelDeliveryStatus(
                        channel_type=NotificationChannel.TELEGRAM,
                        status=NotificationStatus.DELIVERED,
                    )
                ],
                ChatChannel(
                    source=ConversationSource.TELEGRAM,
                    platform_user_id="tg-1",
                ),
                WorkflowResultDelivered(
                    workflow_id="wf_1",
                    outcome="delivered",
                    platform="telegram",
                    destination="chat_app",
                    destination_basis="priority",
                ),
            ),
            (
                NotificationStatus.PENDING,
                [],
                InApp(),
                WorkflowResultDelivered(
                    workflow_id="wf_1",
                    outcome="undelivered",
                    platform=None,
                    destination="in_app",
                    destination_basis="no_chat_app",
                ),
            ),
        ],
        ids=["chat-app", "inbox"],
    )
    async def test_the_delivery_is_counted_once_with_where_it_landed(
        self,
        status: NotificationStatus,
        channels: list[ChannelDeliveryStatus],
        target: ChatChannel | InApp,
        expected: WorkflowResultDelivered,
    ) -> None:
        record = MagicMock(status=status, channels=channels)
        with (
            patch("app.services.workflow.notifications.notification_service") as mock_notif,
            patch("app.services.workflow.notifications.capture") as capture,
        ):
            mock_notif.notify = AsyncMock(return_value=Notified(record=record, target=target))
            await notify_workflow_result(
                workflow_id="wf_1",
                workflow_title="Morning Briefing",
                user_id=USER_ID,
                run=WorkflowRunResult(
                    execution_id="exec_9",
                    conversation_id="conv_xyz",
                    text="Three meetings today.",
                    message_class=ProactiveMessageClass.URGENT,
                ),
            )

        capture.assert_called_once_with(UserId(USER_ID), expected)


class TestRunResultRoutesByDelivery:
    """A finished run's result goes out now, waits for the brief, or stays in its conversation."""

    @staticmethod
    def _workflow() -> MagicMock:
        wf = MagicMock()
        wf.id = "wf_1"
        wf.user_id = USER_ID
        wf.owner_id = USER_ID
        wf.title = "Morning Briefing"
        wf.delivery_channel = None
        return wf

    async def _route(
        self,
        delivery: WorkflowDelivery,
        *,
        broke_through: bool = False,
        carried: bool = True,
        log: MagicMock | None = None,
    ) -> tuple[AsyncMock, AsyncMock]:
        notify, hold = AsyncMock(), AsyncMock()
        with (
            patch("app.workers.tasks.workflow_tasks.attach_link", AsyncMock(return_value=None)),
            patch("app.workers.tasks.workflow_tasks.log", log or MagicMock()),
            patch("app.workers.tasks.workflow_tasks.notify_workflow_result", notify),
            patch("app.workers.tasks.workflow_tasks.hold_for_brief", hold),
            patch(
                "app.workers.tasks.workflow_tasks.brief_will_carry",
                AsyncMock(return_value=carried),
            ),
        ):
            await _notify_run_finished(
                self._workflow(),
                "exec_1",
                "conv_1",
                "Three meetings today.",
                delivery=delivery,
                broke_through=broke_through,
            )
        return notify, hold

    async def test_now_notifies_as_routine(self) -> None:
        notify, hold = await self._route(WorkflowDelivery.NOW)
        notify.assert_awaited_once_with(
            workflow_id="wf_1",
            workflow_title="Morning Briefing",
            user_id=USER_ID,
            run=WorkflowRunResult(
                execution_id="exec_1",
                conversation_id="conv_1",
                text="Three meetings today.",
                message_class=ProactiveMessageClass.ROUTINE,
            ),
        )
        hold.assert_not_awaited()

    async def test_a_run_let_through_quiet_hours_notifies_as_urgent(self) -> None:
        notify, _ = await self._route(WorkflowDelivery.NOW, broke_through=True)
        assert last_await(notify).kwargs["run"].message_class is ProactiveMessageClass.URGENT

    async def test_brief_holds_the_result_for_the_next_brief(self) -> None:
        notify, hold = await self._route(WorkflowDelivery.BRIEF)
        hold.assert_awaited_once_with(
            USER_ID,
            HeldSource(BriefItemSource.WORKFLOW, "wf_1", "Morning Briefing", "conv_1"),
            ["Three meetings today."],
        )
        notify.assert_not_awaited()

    async def test_brief_with_no_brief_to_carry_it_notifies_now(self) -> None:
        log = MagicMock()
        notify, hold = await self._route(WorkflowDelivery.BRIEF, carried=False, log=log)
        notify.assert_awaited_once()
        hold.assert_not_awaited()
        log.set.assert_called_once_with(workflow_delivery="now")

    async def test_the_wide_event_names_the_delivery_the_result_took(self) -> None:
        log = MagicMock()
        await self._route(WorkflowDelivery.BRIEF, log=log)
        log.set.assert_called_once_with(workflow_delivery="brief")

    async def test_the_result_carries_the_runs_link_as_a_button_with_every_placeholder_resolved(
        self,
    ) -> None:
        """Regression: the runtime merge dropped the run's link from the delivered result."""
        target = RecordTarget(type=ShortLinkTargetType.WORKFLOW_RUN, id="exec_1")
        link = ShortLink(slug="run123", user_id=USER_ID, target=target)
        attach, live, notify = (
            AsyncMock(return_value=link),
            AsyncMock(return_value=[link]),
            AsyncMock(),
        )
        with (
            patch("app.workers.tasks.workflow_tasks.attach_link", attach),
            patch.object(short_link_repository, "live_by_short_ids", live),
            patch("app.workers.tasks.workflow_tasks.notify_workflow_result", notify),
        ):
            await _notify_run_finished(
                self._workflow(),
                "exec_1",
                "conv_1",
                f"Done: {link_placeholder(target)}",
                delivery=WorkflowDelivery.NOW,
                broke_through=False,
            )
        url = build_url("run123")
        run = last_await(notify).kwargs["run"]
        assert (run.text, run.run_url) == (f"Done: {url}", url)
        attach.assert_awaited_once_with(USER_ID, target)
        assert {call.args[0] for call in live.await_args_list} == {USER_ID}

    async def test_silent_sends_and_holds_nothing(self) -> None:
        notify, hold = await self._route(WorkflowDelivery.SILENT)
        notify.assert_not_awaited()
        hold.assert_not_awaited()

    @pytest.mark.parametrize(
        ("asked", "carried", "recorded", "notification"),
        [
            (WorkflowDelivery.NOW, True, WorkflowDelivery.NOW, "notif_1"),
            (WorkflowDelivery.BRIEF, True, WorkflowDelivery.BRIEF, None),
            (WorkflowDelivery.BRIEF, False, WorkflowDelivery.NOW, "notif_1"),
            (WorkflowDelivery.SILENT, True, WorkflowDelivery.SILENT, None),
        ],
        ids=["now", "held-for-brief", "brief-with-no-brief-coming", "silent"],
    )
    async def test_the_run_records_how_its_result_left_and_the_notification_that_carried_it(
        self,
        run_ledger: RunLedger,
        asked: WorkflowDelivery,
        carried: bool,
        recorded: WorkflowDelivery,
        notification: str | None,
    ) -> None:
        with (
            patch("app.workers.tasks.workflow_tasks.attach_link", AsyncMock(return_value=None)),
            patch(
                "app.workers.tasks.workflow_tasks.notify_workflow_result",
                AsyncMock(return_value="notif_1"),
            ),
            patch("app.workers.tasks.workflow_tasks.hold_for_brief", AsyncMock()),
            patch(
                "app.workers.tasks.workflow_tasks.brief_will_carry",
                AsyncMock(return_value=carried),
            ),
        ):
            await _notify_run_finished(
                self._workflow(),
                "exec_1",
                "conv_1",
                "Three meetings today.",
                delivery=asked,
                broke_through=False,
            )

        run_ledger.delivery.assert_awaited_once_with(
            "exec_1", delivery=recorded, notification_id=notification
        )


# ---------------------------------------------------------------------------
# execute_workflow_by_id — additional coverage for error notification branches
# ---------------------------------------------------------------------------


class TestExecuteWorkflowByIdNotifications:
    """Additional tests covering the error notification branches in execute_workflow_by_id."""

    @pytest.fixture
    def ctx(self) -> dict:
        return {}

    def _make_error_patches(self, workflow, error):
        """Build the common with-block patches for an error scenario.

        Returns individual patch objects so they can be used in a with (...):
        block without needing iterable unpacking.
        """
        _, p_scheduler = _patch_scheduler(workflow)

        mock_execution = MagicMock()
        mock_execution.execution_id = str(uuid4())

        p_chat = patch(
            "app.workers.tasks.workflow_tasks.execute_workflow_as_chat",
            AsyncMock(side_effect=error),
        )
        p_create = patch(
            "app.workers.tasks.workflow_tasks.create_execution",
            AsyncMock(return_value=mock_execution),
        )
        p_complete = patch(
            "app.workers.tasks.workflow_tasks.complete_execution",
            AsyncMock(),
        )
        return p_scheduler, p_chat, p_create, p_complete

    async def test_rate_limit_with_reset_time_sends_upgrade_notification(self, ctx):
        """RateLimitExceededException with reset_time sends a notification mentioning when the limit resets and prompting upgrade."""
        workflow = _make_workflow()
        reset_time = datetime(2026, 3, 21, 12, 0, 0, tzinfo=UTC)
        error = RateLimitExceededException(
            feature="trigger_workflow_executions",
            plan_required="pro",
            reset_time=reset_time,
        )

        p_sched, p_chat, p_create, p_complete = self._make_error_patches(workflow, error)

        with (
            p_sched,
            p_chat,
            p_create,
            p_complete,
            patch("app.workers.tasks.workflow_tasks.tell_user", new_callable=AsyncMock) as told,
        ):
            result = await execute_workflow_by_id(ctx, workflow.id)

        assert f"Workflow {workflow.id} skipped: " in result
        told.assert_awaited_once()
        [fact] = told.call_args[0][0].facts
        assert (fact.block, fact.after, fact.pro_lifts_it) == (
            RunBlock.OUT_OF_RUNS_TODAY,
            RunAfter.AFTER_RESET,
            True,
        )
        assert fact.resets is not None
        assert told.call_args[0][0].links == (
            TellLink(purpose=LinkPurpose.UPGRADE, url="/settings?section=subscription"),
        )

    async def test_rate_limit_without_reset_time_sends_plan_gated_notification(self, ctx):
        """RateLimitExceededException without reset_time sends a plan-gated message."""
        workflow = _make_workflow()
        error = RateLimitExceededException(
            feature="trigger_workflow_executions",
            plan_required="pro",
        )

        p_sched, p_chat, p_create, p_complete = self._make_error_patches(workflow, error)

        with (
            p_sched,
            p_chat,
            p_create,
            p_complete,
            patch("app.workers.tasks.workflow_tasks.tell_user", new_callable=AsyncMock) as told,
        ):
            result = await execute_workflow_by_id(ctx, workflow.id)

        assert f"Workflow {workflow.id} skipped: " in result
        [fact] = told.call_args[0][0].facts
        assert (fact.block, fact.pro_lifts_it) == (RunBlock.NOT_ON_PLAN, True)

    async def test_generic_error_sends_plain_failure_notification(self, ctx):
        """Non-rate-limit errors produce a plain failure notification."""
        workflow = _make_workflow()
        error = ValueError("Something broke")

        p_sched, p_chat, p_create, p_complete = self._make_error_patches(workflow, error)

        with (
            p_sched,
            p_chat,
            p_create,
            p_complete,
            patch("app.workers.tasks.workflow_tasks.tell_user", new_callable=AsyncMock) as told,
        ):
            with pytest.raises(ValueError, match="^Something broke$"):
                await execute_workflow_by_id(ctx, workflow.id)

        notif_req = told.call_args[0][0]
        assert notif_req.facts == (
            RunNotDone(
                subject=RunSubject.WORKFLOW,
                title=workflow.title,
                block=RunBlock.FAILED,
            ),
        )
        assert notif_req.links == ()
        assert notif_req.details == WorkflowFailedNotification(
            kind=NotificationKind.WORKFLOW_FAILED, workflow_id=workflow.id, error_type="ValueError"
        )

    async def test_a_run_that_did_not_complete_is_recorded_failed_and_notified_once(self, ctx):
        workflow = _make_workflow()
        error = WorkflowTurnFailed("work failed", conversation_id="conv_wf", trace=[])
        p_sched, p_chat, p_create, p_complete = self._make_error_patches(workflow, error)
        with (
            p_sched,
            p_chat,
            p_create,
            p_complete as complete,
            patch("app.workers.tasks.workflow_tasks.tell_user", new_callable=AsyncMock) as told,
        ):
            with pytest.raises(WorkflowTurnFailed, match="^work failed$"):
                await execute_workflow_by_id(ctx, workflow.id)
        told.assert_awaited_once()
        assert told.call_args[0][0].source == (NotificationSourceEnum.WORKFLOW_FAILED)
        assert complete.await_args.kwargs["status"] == "failed"
        assert complete.await_args.kwargs["conversation_id"] == "conv_wf"

    @pytest.mark.regression
    @pytest.mark.parametrize("after_a_replay", [False, True])
    async def test_a_run_the_user_stopped_is_recorded_stopped_and_tells_them_nothing(
        self, ctx, after_a_replay: bool
    ) -> None:
        """GAIA confirmed the stop where they asked for it, so a "failed" notice contradicted it."""
        workflow = _make_workflow()
        error: Exception = WorkflowTurnFailed(
            "stopped", conversation_id="conv_wf", trace=[], stopped=True
        )
        if after_a_replay:
            error = PlaybookFallbackFailed(error, conversation_id="conv_wf", trace=[])
        p_sched, p_chat, p_create, p_complete = self._make_error_patches(workflow, error)
        with (
            p_sched,
            p_chat,
            p_create,
            p_complete as complete,
            patch("app.workers.tasks.workflow_tasks.tell_user", new_callable=AsyncMock) as told,
        ):
            result = await execute_workflow_by_id(ctx, workflow.id)

        assert result == f"Workflow {workflow.id} stopped by the user"
        told.assert_not_awaited()
        closed = complete.await_args.kwargs
        assert (closed["status"], closed["end_reason"]) == ("stopped", RunEndReason.STOPPED_BY_USER)
        assert (closed["summary"], closed["error_message"]) == (
            workflow_tasks.RUN_STOPPED_SUMMARY,
            None,
        )
        assert closed["conversation_id"] == "conv_wf"

    async def test_a_scheduled_run_the_user_stopped_counts_as_no_failure(self, ctx) -> None:
        workflow = _make_workflow()
        error = WorkflowTurnFailed("stopped", conversation_id="conv_wf", trace=[], stopped=True)
        p_sched, p_chat, p_create, p_complete = self._make_error_patches(workflow, error)
        with (
            p_sched,
            p_chat,
            p_create,
            p_complete,
            patch("app.workers.tasks.workflow_tasks.tell_user", new_callable=AsyncMock),
            patch("app.workers.tasks.workflow_tasks.observe_scheduled_fire") as counted,
            patch("app.workers.tasks.workflow_tasks._rearm_quietly", new_callable=AsyncMock) as arm,
        ):
            await execute_workflow_by_id(ctx, workflow.id, {"trigger_type": "schedule"})

        counted.assert_called_once_with(ScheduledTaskKind.WORKFLOW, ScheduledTaskOutcome.STOPPED)
        # Its schedule goes on: only this run was stopped.
        arm.assert_awaited_once()

    async def test_notification_failure_during_error_is_swallowed(self, ctx):
        """If notification_service.notify fails during error handling, the exception is swallowed and the error result is still returned."""
        workflow = _make_workflow()
        error = ValueError("Original error")

        p_sched, p_chat, p_create, p_complete = self._make_error_patches(workflow, error)

        with (
            p_sched,
            p_chat,
            p_create,
            p_complete,
            patch(
                "app.workers.tasks.workflow_tasks.tell_user",
                AsyncMock(side_effect=RuntimeError("Notification service down")),
            ),
        ):
            with pytest.raises(ValueError, match="^Original error$"):
                await execute_workflow_by_id(ctx, workflow.id)

    async def test_complete_execution_failure_during_error_is_swallowed(self, ctx):
        """If complete_execution fails during error handling, it doesn't crash."""
        workflow = _make_workflow()

        _, p_scheduler = _patch_scheduler(workflow)

        mock_execution = MagicMock()
        mock_execution.execution_id = str(uuid4())

        with (
            p_scheduler,
            patch(
                "app.workers.tasks.workflow_tasks.execute_workflow_as_chat",
                AsyncMock(side_effect=RuntimeError("LLM crash")),
            ),
            patch(
                "app.workers.tasks.workflow_tasks.create_execution",
                AsyncMock(return_value=mock_execution),
            ),
            patch(
                "app.workers.tasks.workflow_tasks.complete_execution",
                AsyncMock(side_effect=RuntimeError("DB write failure")),
            ),
            patch("app.workers.tasks.workflow_tasks.tell_user", new_callable=AsyncMock),
        ):
            with pytest.raises(RuntimeError, match="^LLM crash$"):
                await execute_workflow_by_id(ctx, workflow.id)

    async def test_no_execution_id_skips_complete_execution_on_error(self, ctx):
        """When create_execution itself fails, execution_id is None and complete_execution is not called."""
        workflow = _make_workflow()

        _, p_scheduler = _patch_scheduler(workflow)

        mock_complete_exec = AsyncMock()

        with (
            p_scheduler,
            patch(
                "app.workers.tasks.workflow_tasks.create_execution",
                AsyncMock(side_effect=RuntimeError("DB unavailable")),
            ),
            patch(
                "app.workers.tasks.workflow_tasks.complete_execution",
                mock_complete_exec,
            ),
            patch("app.workers.tasks.workflow_tasks.tell_user", new_callable=AsyncMock),
        ):
            with pytest.raises(RuntimeError, match="^DB unavailable$"):
                await execute_workflow_by_id(ctx, workflow.id)

        # complete_execution should NOT have been called since execution_id is None
        mock_complete_exec.assert_not_awaited()

    async def test_conversation_id_and_trace_passed_to_complete_execution(self, ctx):
        """The conversation id and recorded trace from execute_workflow_as_chat are forwarded to complete_execution — the trace is what the next run reads."""
        workflow = _make_workflow()

        _, p_scheduler = _patch_scheduler(workflow)

        mock_execution = MagicMock()
        mock_execution.execution_id = str(uuid4())
        recorded_call = RecordedCall(tool_name="GMAIL_FETCH", args={"query": "is:unread"})

        mock_complete_exec = AsyncMock()

        with (
            p_scheduler,
            patch(
                "app.workers.tasks.workflow_tasks.execute_workflow_as_chat",
                AsyncMock(return_value=("conv_123", [recorded_call])),
            ),
            patch(
                "app.workers.tasks.workflow_tasks.create_execution",
                AsyncMock(return_value=mock_execution),
            ),
            patch(
                "app.workers.tasks.workflow_tasks.complete_execution",
                mock_complete_exec,
            ),
        ):
            result = await execute_workflow_by_id(ctx, workflow.id)

        assert "executed successfully" in result
        mock_complete_exec.assert_awaited_once()
        call_kwargs = mock_complete_exec.call_args.kwargs
        assert call_kwargs["conversation_id"] == "conv_123"
        assert call_kwargs["trace"] == [recorded_call]


# ---------------------------------------------------------------------------
# process_workflow_generation_task — additional coverage
# ---------------------------------------------------------------------------


class TestProcessWorkflowGenerationTaskAdditional:
    """Additional edge-case tests for process_workflow_generation_task."""

    @pytest.fixture
    def ctx(self) -> dict:
        return {}

    async def test_workflow_created_with_no_steps_raises_app_error(self, ctx):
        """If workflow is created but has zero steps, an AppError is raised."""
        todo_id = new_object_id()
        user_id = USER_ID
        workflow = _make_workflow(user_id=user_id)
        # Override steps to empty list directly (the helper uses `or` which
        # would replace [] with a default step)
        workflow.steps = []
        workflow.error_message = "LLM returned empty plan"

        with (
            patch("app.workers.tasks.workflow_tasks.WorkflowService") as mock_wf_svc,
            patch("app.workers.tasks.workflow_tasks.get_websocket_manager") as mock_ws_mgr,
            patch(
                "app.services.workflow.queue_service.WorkflowQueueService.clear_workflow_generating_flag",
                AsyncMock(),
            ),
        ):
            mock_wf_svc.create_workflow = AsyncMock(return_value=workflow)
            mock_wf_svc.delete_workflow = AsyncMock()
            mock_ws = AsyncMock()
            mock_ws.broadcast_to_user = AsyncMock()
            mock_ws_mgr.return_value = mock_ws

            with pytest.raises(AppError, match="has no steps"):
                await process_workflow_generation_task(ctx, todo_id, user_id, "Empty Workflow")
            mock_wf_svc.delete_workflow.assert_awaited_once_with(workflow.id, user_id)

    async def test_workflow_created_no_steps_error_message_none(self, ctx):
        """If workflow has no steps and error_message is None, 'unknown error' is used."""
        todo_id = new_object_id()
        user_id = USER_ID
        workflow = _make_workflow(user_id=user_id)
        workflow.steps = []
        workflow.error_message = None

        with (
            patch("app.workers.tasks.workflow_tasks.WorkflowService") as mock_wf_svc,
            patch("app.workers.tasks.workflow_tasks.get_websocket_manager") as mock_ws_mgr,
            patch(
                "app.services.workflow.queue_service.WorkflowQueueService.clear_workflow_generating_flag",
                AsyncMock(),
            ),
        ):
            mock_wf_svc.create_workflow = AsyncMock(return_value=workflow)
            mock_wf_svc.delete_workflow = AsyncMock()
            mock_ws = AsyncMock()
            mock_ws.broadcast_to_user = AsyncMock()
            mock_ws_mgr.return_value = mock_ws

            with pytest.raises(AppError, match="unknown error"):
                await process_workflow_generation_task(ctx, todo_id, user_id, "No Steps")
            mock_wf_svc.delete_workflow.assert_awaited_once_with(workflow.id, user_id)

    async def test_websocket_broadcast_failure_on_success_does_not_raise(self, ctx):
        """When the websocket broadcast fails during the success path, the function still returns success."""
        todo_id = "507f1f77bcf86cd799439014"
        user_id = USER_ID
        workflow = _make_workflow(user_id=user_id)

        mock_todo_result = MagicMock()
        mock_todo_result.modified_count = 1

        mock_ws = MagicMock()
        mock_ws.broadcast_to_user = AsyncMock(side_effect=RuntimeError("WebSocket error"))

        with (
            patch("app.workers.tasks.workflow_tasks.WorkflowService") as mock_wf_svc,
            patch("app.workers.tasks.workflow_tasks.todo_repository") as mock_repo,
            patch(
                "app.workers.tasks.workflow_tasks.get_websocket_manager",
                return_value=mock_ws,
            ),
            patch(
                "app.services.workflow.queue_service.WorkflowQueueService.clear_workflow_generating_flag",
                AsyncMock(),
            ),
        ):
            mock_wf_svc.create_workflow = AsyncMock(return_value=workflow)
            mock_repo.link_workflow = AsyncMock(return_value=mock_todo_result)

            result = await process_workflow_generation_task(ctx, todo_id, user_id, "Test Todo")

        assert result.result is Result.DONE

    async def test_clear_flag_failure_on_exception_does_not_mask_error(self, ctx):
        """When clear_workflow_generating_flag fails during exception handling, the original exception is still raised."""
        todo_id = new_object_id()
        user_id = USER_ID

        with (
            patch("app.workers.tasks.workflow_tasks.WorkflowService") as mock_wf_svc,
            patch("app.workers.tasks.workflow_tasks.get_websocket_manager") as mock_ws_mgr,
            patch(
                "app.services.workflow.queue_service.WorkflowQueueService.clear_workflow_generating_flag",
                AsyncMock(side_effect=RuntimeError("Redis down")),
            ),
        ):
            mock_wf_svc.create_workflow = AsyncMock(side_effect=ValueError("Original error"))
            mock_ws = AsyncMock()
            mock_ws.broadcast_to_user = AsyncMock()
            mock_ws_mgr.return_value = mock_ws

            with pytest.raises(ValueError, match="Original error"):
                await process_workflow_generation_task(ctx, todo_id, user_id, "Failing Todo")

    async def test_websocket_failure_event_broadcast_fails_gracefully(self, ctx):
        """When the failure websocket broadcast itself fails, the original exception is still raised."""
        todo_id = new_object_id()
        user_id = USER_ID

        mock_ws = MagicMock()
        mock_ws.broadcast_to_user = AsyncMock(side_effect=RuntimeError("WS broadcast error"))

        with (
            patch("app.workers.tasks.workflow_tasks.WorkflowService") as mock_wf_svc,
            patch(
                "app.workers.tasks.workflow_tasks.get_websocket_manager",
                return_value=mock_ws,
            ),
            patch(
                "app.services.workflow.queue_service.WorkflowQueueService.clear_workflow_generating_flag",
                AsyncMock(),
            ),
        ):
            mock_wf_svc.create_workflow = AsyncMock(side_effect=RuntimeError("DB error"))

            with pytest.raises(RuntimeError, match="DB error"):
                await process_workflow_generation_task(ctx, todo_id, user_id, "Todo title")

    async def test_description_with_content_includes_details_section(self, ctx):
        """When description is provided, the prompt contains a **Details:** section."""
        todo_id = "507f1f77bcf86cd799439015"
        user_id = USER_ID
        workflow = _make_workflow(user_id=user_id)

        mock_todo_result = MagicMock()
        mock_todo_result.modified_count = 1

        captured_requests = []

        async def capture_create(request, uid, **kwargs):
            captured_requests.append(request)
            return workflow

        with (
            patch("app.workers.tasks.workflow_tasks.WorkflowService") as mock_wf_svc,
            patch("app.workers.tasks.workflow_tasks.todo_repository") as mock_repo,
            patch("app.workers.tasks.workflow_tasks.get_websocket_manager") as mock_ws_mgr,
            patch(
                "app.services.workflow.queue_service.WorkflowQueueService.clear_workflow_generating_flag",
                AsyncMock(),
            ),
        ):
            mock_wf_svc.create_workflow = AsyncMock(side_effect=capture_create)
            mock_repo.link_workflow = AsyncMock(return_value=mock_todo_result)
            mock_ws = AsyncMock()
            mock_ws.broadcast_to_user = AsyncMock()
            mock_ws_mgr.return_value = mock_ws

            await process_workflow_generation_task(
                ctx,
                todo_id,
                user_id,
                "Buy groceries",
                description="Milk, eggs, bread",
            )

        assert len(captured_requests) == 1
        assert "**Details:** Milk, eggs, bread" in captured_requests[0].prompt

    async def test_workflow_with_no_id_raises(self, ctx):
        """If workflow.id is falsy after creation, it raises AppError."""
        todo_id = new_object_id()
        user_id = USER_ID
        workflow = MagicMock()
        workflow.id = None

        with (
            patch("app.workers.tasks.workflow_tasks.WorkflowService") as mock_wf_svc,
            patch("app.workers.tasks.workflow_tasks.get_websocket_manager") as mock_ws_mgr,
            patch(
                "app.services.workflow.queue_service.WorkflowQueueService.clear_workflow_generating_flag",
                AsyncMock(),
            ),
        ):
            mock_wf_svc.create_workflow = AsyncMock(return_value=workflow)
            mock_ws = AsyncMock()
            mock_ws.broadcast_to_user = AsyncMock()
            mock_ws_mgr.return_value = mock_ws

            with pytest.raises(AppError, match="Workflow generation failed"):
                await process_workflow_generation_task(ctx, todo_id, user_id, "Todo title")


# ---------------------------------------------------------------------------
# generate_workflow_steps — additional coverage
# ---------------------------------------------------------------------------


class TestGenerateWorkflowStepsAdditional:
    """Additional tests for generate_workflow_steps."""

    @pytest.fixture
    def ctx(self) -> dict:
        return {}

    async def test_get_workflow_returns_none_no_websocket_sent(self, ctx):
        """When get_workflow returns None, no websocket event is sent."""
        workflow_id = str(uuid4())
        user_id = USER_ID

        mock_ws = AsyncMock()
        mock_ws.broadcast_to_user = AsyncMock()

        with (
            patch("app.services.workflow.service.WorkflowService") as mock_wf_svc,
            patch(
                "app.workers.tasks.workflow_tasks.get_websocket_manager",
                return_value=mock_ws,
            ),
        ):
            mock_wf_svc._generate_workflow_steps = AsyncMock()
            mock_wf_svc.get_workflow = AsyncMock(return_value=None)

            result = await generate_workflow_steps(ctx, workflow_id, user_id)

        assert result == nothing(Why.NOT_FOR_GAIA)
        mock_ws.broadcast_to_user.assert_not_awaited()

    async def test_todo_workflow_without_source_todo_id_no_websocket(self, ctx):
        """A todo workflow with source_todo_id=None does not trigger websocket."""
        workflow_id = str(uuid4())
        user_id = USER_ID
        workflow = _make_workflow(
            workflow_id=workflow_id,
            is_todo_workflow=True,
            source_todo_id=None,
        )

        mock_ws = AsyncMock()
        mock_ws.broadcast_to_user = AsyncMock()

        with (
            patch("app.services.workflow.service.WorkflowService") as mock_wf_svc,
            patch(
                "app.workers.tasks.workflow_tasks.get_websocket_manager",
                return_value=mock_ws,
            ),
        ):
            mock_wf_svc._generate_workflow_steps = AsyncMock()
            mock_wf_svc.get_workflow = AsyncMock(return_value=workflow)

            result = await generate_workflow_steps(ctx, workflow_id, user_id)

        assert result.result is Result.DONE
        mock_ws.broadcast_to_user.assert_not_awaited()

    async def test_websocket_failure_on_todo_workflow_does_not_raise(self, ctx):
        """When the WebSocket broadcast fails for a todo workflow, the function still returns success."""
        workflow_id = str(uuid4())
        user_id = USER_ID
        todo_id = str(uuid4())
        workflow = _make_workflow(
            workflow_id=workflow_id,
            is_todo_workflow=True,
            source_todo_id=todo_id,
        )

        mock_ws = AsyncMock()
        mock_ws.broadcast_to_user = AsyncMock(side_effect=RuntimeError("WS error"))

        with (
            patch("app.services.workflow.service.WorkflowService") as mock_wf_svc,
            patch(
                "app.workers.tasks.workflow_tasks.get_websocket_manager",
                return_value=mock_ws,
            ),
        ):
            mock_wf_svc._generate_workflow_steps = AsyncMock()
            mock_wf_svc.get_workflow = AsyncMock(return_value=workflow)

            result = await generate_workflow_steps(ctx, workflow_id, user_id)

        assert result.result is Result.DONE


# ---------------------------------------------------------------------------
# regenerate_workflow_steps — additional coverage
# ---------------------------------------------------------------------------


class TestRegenerateWorkflowStepsAdditional:
    """Additional tests for regenerate_workflow_steps."""

    @pytest.fixture
    def ctx(self) -> dict:
        return {}

    async def test_force_different_tools_false_passed_through(self, ctx):
        """When force_different_tools=False, the service gets False."""
        workflow_id = str(uuid4())
        user_id = USER_ID

        with patch("app.services.workflow.service.WorkflowService") as mock_wf_svc:
            mock_wf_svc.regenerate_workflow_steps = AsyncMock()
            await regenerate_workflow_steps(
                ctx, workflow_id, user_id, "reason", force_different_tools=False
            )

        mock_wf_svc.regenerate_workflow_steps.assert_awaited_once_with(
            workflow_id, user_id, "reason", False
        )


MODULE = "app.workers.tasks.workflow_tasks"
EXECUTION_SERVICE = "app.services.workflow.execution_service"

#: A fixed occurrence stamp, so the claim a scheduled fire makes is assertable.
SCHEDULED_FOR = datetime(2026, 5, 1, 9, 0, tzinfo=UTC)

#: The trigger context of a fire the scheduler armed.
SCHEDULED_FIRE: dict[str, object] = {
    "trigger_type": TriggerType.SCHEDULE.value,
    "scheduled_for": SCHEDULED_FOR.timestamp(),
}


class _FirePatches:
    """Every I/O edge one execute_workflow_by_id fire touches, mocked.

    The by-id task is the only place several ids are threaded together (the
    batch key, the claim, the cost wall, the counters), so these tests assert
    the exact arguments each edge received rather than that it was called.
    """

    def __init__(self, workflow) -> None:
        self.workflow = workflow
        self.scheduler = AsyncMock()
        self.scheduler.get_task = AsyncMock(return_value=workflow)
        self.execution = MagicMock()
        self.execution.execution_id = "exec_1"
        self.complete_execution = AsyncMock()
        self.create_execution = AsyncMock(return_value=self.execution)
        self.skipped_row = AsyncMock(side_effect=lambda document: document)
        self.chat = AsyncMock(return_value=("conv_1", []))
        self.cost_budget = AsyncMock()
        self.drain = AsyncMock(return_value=[{"event": "one"}])
        self.reschedule = AsyncMock()
        self.coalesce = MagicMock(return_value=30)
        self.distrust = AsyncMock()
        self.record_run_outcome = AsyncMock(return_value=None)
        self.notify = AsyncMock()
        self.log = MagicMock()

    def enter(self, stack) -> None:
        for patcher in (
            patch(f"{MODULE}.workflow_scheduler", self.scheduler),
            patch(f"{MODULE}.create_execution", self.create_execution),
            patch(f"{MODULE}.complete_execution", self.complete_execution),
            # A fire that never ran is recorded through execution_service's own helper.
            patch(
                f"{EXECUTION_SERVICE}.workflow_executions_repository.record_skipped",
                self.skipped_row,
            ),
            patch(f"{MODULE}.execute_workflow_as_chat", self.chat),
            patch(f"{MODULE}.enforce_cost_budget", self.cost_budget),
            patch(f"{MODULE}.drain_trigger_batch", self.drain),
            patch(f"{MODULE}.reschedule_if_refilled", self.reschedule),
            patch(f"{MODULE}.coalesce_window_seconds", self.coalesce),
            patch(f"{MODULE}.distrust_fresh_playbook", self.distrust),
            patch(f"{MODULE}.playbook_repository.record_run_outcome", self.record_run_outcome),
            patch(f"{MODULE}.tell_user", self.notify),
            patch(f"{MODULE}.log", self.log),
        ):
            stack.enter_context(patcher)


class TestTheByIdTaskThreadsItsIdsThrough:
    """One fire touches five collaborators, each keyed on an id it was handed.

    A blanked or swapped id books this run against the wrong thing, which is worse than not booking
    it: nothing goes looking for wrong data.
    """

    async def test_the_workflow_is_fetched_by_the_id_the_task_was_given(self):
        workflow = _make_workflow()
        seams = _FirePatches(workflow)

        with ExitStack() as stack:
            seams.enter(stack)
            result = await execute_workflow_by_id({}, workflow.id)

        seams.scheduler.get_task.assert_awaited_once_with(workflow.id)
        seams.log.info.assert_any_call(
            "[WORKER] Processing workflow execution", workflow_id=workflow.id
        )
        assert "executed successfully" in result

    async def test_a_workflow_that_is_gone_stops_the_fire_before_any_work(self):
        seams = _FirePatches(None)
        missing_id = str(uuid4())

        with ExitStack() as stack:
            seams.enter(stack)
            result = await execute_workflow_by_id({}, missing_id)

        assert result == f"Workflow {missing_id} not found"
        seams.complete_execution.assert_not_awaited()
        seams.chat.assert_not_awaited()

    async def test_the_daily_cost_wall_is_checked_for_this_user_and_feature(self):
        workflow = _make_workflow()
        seams = _FirePatches(workflow)

        with ExitStack() as stack:
            seams.enter(stack)
            await execute_workflow_by_id({}, workflow.id)

        assert seams.cost_budget.await_args_list == [
            call(workflow.user_id, feature_key="trigger_workflow_executions")
        ]

    async def test_the_fresh_playbook_is_distrust_checked_under_this_workflow_and_user(self):
        """The distrust check is what stops a playbook frozen on an empty result from being replayed forever."""
        workflow = _make_workflow()
        seams = _FirePatches(workflow)
        trace = [RecordedCall(tool_name="GMAIL_FETCH", args={"query": "is:unread"})]
        seams.chat = AsyncMock(return_value=("conv_1", trace))

        with ExitStack() as stack:
            seams.enter(stack)
            await execute_workflow_by_id({}, workflow.id)

        assert seams.distrust.await_args_list == [
            call(workflow.id, workflow.user_id, trace, healing=False)
        ]

    async def test_an_unstamped_context_reads_as_a_manual_fire_and_is_not_captured(
        self, _no_real_analytics
    ):
        """WorkflowService.execute_workflow captures a manual run at queue time, so capturing it again here would double-count every hand-run workflow."""
        workflow = _make_workflow()
        seams = _FirePatches(workflow)

        with ExitStack() as stack:
            seams.enter(stack)
            await execute_workflow_by_id({}, workflow.id)

        captured = [type(entry.args[1]) for entry in _no_real_analytics.call_args_list]
        assert WorkflowExecuted not in captured

    async def test_a_scheduled_fire_claims_the_occurrence_it_was_armed_for(self):
        """ARQ cannot cancel a deferred job, so the claim is pinned to the occurrence — an unpinned claim runs a workflow at a time it was rescheduled away from."""
        workflow = _make_workflow()
        seams = _FirePatches(workflow)

        with ExitStack() as stack:
            seams.enter(stack)
            await execute_workflow_by_id({}, workflow.id, SCHEDULED_FIRE)

        assert seams.scheduler.claim_task_for_execution.await_args_list == [
            call(workflow.id, expected_occurrence=SCHEDULED_FOR)
        ]

    async def test_a_fire_far_off_its_scheduled_time_is_warned_about_with_its_drift(self):
        workflow = _make_workflow()
        workflow.due_at = datetime.now(UTC) - timedelta(hours=1)
        seams = _FirePatches(workflow)

        with ExitStack() as stack:
            seams.enter(stack)
            await execute_workflow_by_id({}, workflow.id)

        drift = [
            entry
            for entry in seams.log.warning.call_args_list
            if entry.args and "fired off schedule" in str(entry.args[0])
        ]
        assert len(drift) == 1
        assert drift[0].kwargs["workflow_id"] == workflow.id
        assert drift[0].kwargs["drift"] >= 3600

    async def test_a_webhook_payload_without_a_stamp_reads_as_an_integration_fire(
        self, _no_real_analytics
    ):
        workflow = _make_workflow()
        seams = _FirePatches(workflow)

        with ExitStack() as stack:
            seams.enter(stack)
            await execute_workflow_by_id({}, workflow.id, {"trigger_data": {"events": []}})

        _no_real_analytics.assert_any_call(
            UserId(workflow.user_id),
            WorkflowExecuted(workflow_id=workflow.id, trigger_type=TriggerType.INTEGRATION.value),
        )


#: What ARQ hands every try of one queued fire: the job's id and when it was enqueued.
FIRE_JOB = {
    "job_id": "execute_workflow_by_id:9f2c41",
    "enqueue_time": datetime(2026, 12, 2, 17, 0, tzinfo=UTC),
}
MANUAL_FIRE: dict[str, object] = {
    "trigger_type": TriggerType.MANUAL.value,
    "execution_id": "exec_manual",
}


async def _fire_try(
    workflow, job: dict[str, object], context: dict[str, object] | None = None, *, claimed=True
) -> tuple[_FirePatches, AsyncMock]:
    """Run one try of a queued fire; return its seams and the close of runs earlier tries left open."""
    seams = _FirePatches(workflow)
    seams.scheduler.claim_task_for_execution = AsyncMock(return_value=claimed)
    closed = AsyncMock(return_value=[])
    with ExitStack() as stack:
        seams.enter(stack)
        stack.enter_context(
            patch.object(workflow_executions_repository, "close_interrupted", closed)
        )
        await execute_workflow_by_id(job, workflow.id, context)
    return seams, closed


def _opened_id(seams: _FirePatches) -> str | None:
    return last_await(seams.create_execution).kwargs["execution_id"]


class TestARetriedFireClosesTheRunItsDeadTryLeftOpen:
    """A worker that dies mid-run cannot close its run; the next try of the same job can."""

    async def test_a_retry_closes_the_run_its_first_try_left_running(self):
        """Dec 2: a deploy killed try 1, try 2 ran under a new id, and try 1 read "running" for good."""
        workflow = _make_workflow()
        first, _ = await _fire_try(workflow, {**FIRE_JOB, "job_try": 1})
        second, closed = await _fire_try(workflow, {**FIRE_JOB, "job_try": 2})

        assert _opened_id(first) is not None
        assert _opened_id(second) not in (None, _opened_id(first))
        assert last_await(closed).args[0] == [_opened_id(first)]

    async def test_a_scheduled_retry_its_claim_refuses_still_closes_the_dead_try(self):
        """Try 1 claimed the occurrence before it died, so try 2 stops at the claim, before any run."""
        workflow = _make_workflow()
        first, _ = await _fire_try(workflow, {**FIRE_JOB, "job_try": 1}, SCHEDULED_FIRE)
        second, closed = await _fire_try(
            workflow, {**FIRE_JOB, "job_try": 2}, SCHEDULED_FIRE, claimed=False
        )

        assert last_await(closed).args[0] == [_opened_id(first)]
        second.create_execution.assert_not_awaited()

    async def test_a_retried_manual_run_closes_the_id_it_was_started_with(self):
        workflow = _make_workflow()
        first, _ = await _fire_try(workflow, {**FIRE_JOB, "job_try": 1}, MANUAL_FIRE)
        _, closed = await _fire_try(workflow, {**FIRE_JOB, "job_try": 3}, MANUAL_FIRE)

        earlier = last_await(closed).args[0]
        assert _opened_id(first) == "exec_manual"
        assert earlier[0] == "exec_manual"
        assert len(earlier) == 2
        assert earlier[1] != "exec_manual"

    async def test_a_first_try_and_a_fire_outside_any_job_close_nothing(self):
        workflow = _make_workflow()
        _, closed_first = await _fire_try(workflow, {**FIRE_JOB, "job_try": 1})
        _, closed_bare = await _fire_try(workflow, {})

        closed_first.assert_not_awaited()
        closed_bare.assert_not_awaited()

    async def test_the_same_job_enqueued_again_is_a_new_run(self):
        """The recovery scan re-enqueues an occurrence under its old job id; that is a new fire."""
        workflow = _make_workflow()
        enqueued = FIRE_JOB["enqueue_time"]
        assert isinstance(enqueued, datetime)
        later = enqueued + timedelta(hours=1)
        first, _ = await _fire_try(workflow, {**FIRE_JOB, "job_try": 1})
        again, _ = await _fire_try(workflow, {**FIRE_JOB, "enqueue_time": later, "job_try": 1})

        assert _opened_id(first) is not None
        assert _opened_id(again) not in (None, _opened_id(first))


class TestTheCoalescedBatchIsTakenUnderItsOwnKey:
    """Trigger events live in Redis under trigger_batch_key, not in the job payload.

    Reading the wrong key drains nothing and the events are stranded until something else happens
    to fire the workflow.
    """

    async def test_the_batch_is_drained_and_refill_checked_under_the_context_key(self):
        workflow = _make_workflow()
        seams = _FirePatches(workflow)
        context: dict[str, object] = {
            "trigger_batch_key": "batch_77",
            "trigger_type": TriggerType.INTEGRATION.value,
        }

        with ExitStack() as stack:
            seams.enter(stack)
            await execute_workflow_by_id({}, workflow.id, context)

        seams.drain.assert_awaited_once_with("batch_77")
        seams.reschedule.assert_awaited_once()
        assert last_await(seams.reschedule).args[1] == "batch_77"

    async def test_a_fire_with_no_batch_key_drains_nothing(self):
        workflow = _make_workflow()
        seams = _FirePatches(workflow)

        with ExitStack() as stack:
            seams.enter(stack)
            await execute_workflow_by_id({}, workflow.id, {"trigger_type": "manual"})

        seams.drain.assert_not_awaited()
        seams.reschedule.assert_not_awaited()

    async def test_the_drained_events_reach_the_run_as_its_trigger_data(self):
        workflow = _make_workflow()
        seams = _FirePatches(workflow)
        seams.drain = AsyncMock(return_value=[{"event": "a"}, {"event": "b"}])
        context: dict[str, object] = {
            "trigger_batch_key": "batch_77",
            "trigger_type": TriggerType.INTEGRATION.value,
        }

        with ExitStack() as stack:
            seams.enter(stack)
            await execute_workflow_by_id({}, workflow.id, context)

        ran_with = last_await(seams.chat).args[2]
        assert ran_with["trigger_data"] == {
            "events": [{"event": "a"}, {"event": "b"}],
            "count": 2,
        }


class TestTheByIdExceptPathsNameTheirCause:
    """The except blocks are where a fire explains itself; a blanked message or a dropped id there is a silent fire nobody can find in the logs."""

    async def test_a_crashed_fire_is_logged_with_its_unwrapped_cause(self):
        workflow = _make_workflow()
        seams = _FirePatches(workflow)
        seams.chat.side_effect = RuntimeError("gmail exploded")
        failure = AsyncMock(return_value="failed")

        with ExitStack() as stack:
            seams.enter(stack)
            stack.enter_context(patch(f"{MODULE}._record_run_failure", failure))
            result = await execute_workflow_by_id({}, workflow.id)

        assert result == "failed"
        seams.log.exception.assert_called_once_with(
            "[WORKER] Error executing workflow",
            workflow_id=workflow.id,
            error="gmail exploded",
            error_type="RuntimeError",
        )

    async def test_a_quota_capped_fire_is_warned_with_the_quota_it_hit(self):
        """The quota refusal is WARNING, not exception, so this line is the only record of it — a blanked message or type leaves an unexplained skipped run and no way to tell a quota stop from a crash."""
        workflow = _make_workflow()
        seams = _FirePatches(workflow)
        capped = RateLimitExceededException(
            feature="trigger_workflow_executions", plan_required="pro"
        )
        seams.chat.side_effect = capped
        failure = AsyncMock(return_value="skipped")

        with ExitStack() as stack:
            seams.enter(stack)
            stack.enter_context(patch(f"{MODULE}._record_run_failure", failure))
            result = await execute_workflow_by_id({}, workflow.id)

        assert result == "skipped"
        seams.log.exception.assert_not_called()
        seams.log.warning.assert_called_once_with(
            "[WORKER] Workflow skipped — rate limit exceeded",
            workflow_id=workflow.id,
            error=str(capped),
            error_type="RateLimitExceededException",
        )


class TestAFireCutOffByTheJobTimeoutIsBookedAgainstTheRightIds:
    """ARQ cancels the job rather than raising into it, so this is the only place the fire can be closed — and it has to close the right record.

    Fired on a schedule throughout: only a scheduler-originated fire advances the schedule, so that
    is the fire whose re-arm is worth asserting.
    """

    async def test_the_timeout_is_named_recorded_and_rearmed(self):
        workflow = _make_workflow()
        seams = _FirePatches(workflow)
        seams.chat.side_effect = asyncio.CancelledError()

        with ExitStack() as stack:
            seams.enter(stack)
            with pytest.raises(asyncio.CancelledError):
                await execute_workflow_by_id({}, workflow.id, SCHEDULED_FIRE)

        reason = str(WorkflowFireTimedOut(WORKER_JOB_TIMEOUT_SECONDS))
        seams.log.error.assert_any_call(
            "[WORKER] Workflow fire cut off before it ended",
            workflow_id=workflow.id,
            error=reason,
            error_type="WorkflowFireTimedOut",
        )
        assert seams.complete_execution.await_args_list == [
            call(
                execution_id="exec_1",
                status="failed",
                end_reason=RunEndReason.TIMED_OUT,
                summary=None,
                error_message=reason,
                conversation_id=None,
                trace=None,
            )
        ]
        seams.scheduler.handle_recurring_task.assert_awaited_once()

    async def test_a_fire_a_deploy_cut_off_says_the_server_restarted(self):
        workflow = _make_workflow()
        seams = _FirePatches(workflow)
        seams.chat.side_effect = asyncio.CancelledError()
        stopping = asyncio.Event()
        stopping.set()

        with (
            ExitStack() as stack,
            patch("app.workers.tasks.workflow_tasks.shutdown_requested", return_value=stopping),
        ):
            seams.enter(stack)
            with pytest.raises(asyncio.CancelledError):
                await execute_workflow_by_id({}, workflow.id, SCHEDULED_FIRE)

        closed = last_await(seams.complete_execution).kwargs
        assert closed["end_reason"] is RunEndReason.INTERRUPTED
        assert closed["error_message"] == str(WorkflowFireInterrupted())

    async def test_the_shortcut_is_marked_failed_for_this_workflow_and_user(self):
        """Whatever the replay was doing may have run its side effects before the cut, so the next fire must heal rather than replay them again."""
        workflow = _make_workflow()
        seams = _FirePatches(workflow)
        seams.chat.side_effect = asyncio.CancelledError()

        with ExitStack() as stack:
            seams.enter(stack)
            with pytest.raises(asyncio.CancelledError):
                await execute_workflow_by_id({}, workflow.id, SCHEDULED_FIRE)

        seams.record_run_outcome.assert_awaited_once()
        recorded = last_await(seams.record_run_outcome)
        assert recorded.args[0] == workflow.id
        assert recorded.args[1] == workflow.user_id
        assert recorded.args[2].status is PlaybookRunStatus.FAILED
        assert recorded.args[2].reason == str(WorkflowFireTimedOut(WORKER_JOB_TIMEOUT_SECONDS))

    async def test_the_owner_is_told_even_when_the_record_cannot_be_closed(self):
        workflow = _make_workflow()
        seams = _FirePatches(workflow)
        seams.chat.side_effect = asyncio.CancelledError()
        seams.complete_execution.side_effect = RuntimeError("database away")

        with (
            ExitStack() as stack,
            patch(
                "app.workers.tasks.workflow_tasks._notify_workflow_failed", new_callable=AsyncMock
            ) as told,
        ):
            seams.enter(stack)
            with pytest.raises(asyncio.CancelledError):
                await execute_workflow_by_id({}, workflow.id, SCHEDULED_FIRE)

        assert last_await(told).args[1:] == (workflow, "exec_1")
        unclosed = seams.log.warning.call_args_list[-1].kwargs
        assert (unclosed["workflow_id"], unclosed["execution_id"]) == (workflow.id, "exec_1")

    async def test_a_rearm_failure_after_a_timeout_names_the_workflow(self):
        workflow = _make_workflow()
        seams = _FirePatches(workflow)
        seams.chat.side_effect = asyncio.CancelledError()
        seams.scheduler.handle_recurring_task = AsyncMock(side_effect=RuntimeError("redis away"))

        with ExitStack() as stack:
            seams.enter(stack)
            with pytest.raises(asyncio.CancelledError):
                await execute_workflow_by_id({}, workflow.id, SCHEDULED_FIRE)

        logged = [str(entry.args[0]) for entry in seams.log.error.call_args_list if entry.args]
        assert any(workflow.id in line for line in logged), logged


class TestTheWorkflowCardBothRunPathsAttach:
    """build_selected_workflow_data is the one builder behind the agent turn and the playbook replay.

    The card is read by the UI by key, so the whole payload is pinned: a renamed step key renders
    an empty row, and a dropped prompt loses what the run was asked to do.
    """

    def _workflow(self):
        wf = MagicMock()
        wf.id = "wf_card_1"
        wf.title = "Morning Briefing"
        wf.description = "Daily morning workflow"
        wf.prompt = "Run the morning briefing"
        wf.steps = [
            WorkflowStep(id="s1", title="Step 1", description="Check mail", category="comms"),
            WorkflowStep(
                id="s2", title="Step 2", description="Draft the digest", category="general"
            ),
        ]
        return wf

    def test_the_card_carries_the_prompt_and_every_step_key_verbatim(self) -> None:
        card = build_selected_workflow_data(self._workflow())

        assert card.model_dump() == {
            "id": "wf_card_1",
            "title": "Morning Briefing",
            "description": "Daily morning workflow",
            "prompt": "Run the morning briefing",
            "steps": [
                {
                    "id": "s1",
                    "title": "Step 1",
                    "description": "Check mail",
                    "category": "comms",
                },
                {
                    "id": "s2",
                    "title": "Step 2",
                    "description": "Draft the digest",
                    "category": "general",
                },
            ],
        }

    def test_a_workflow_with_no_prompt_still_builds_a_card(self) -> None:
        workflow = self._workflow()
        workflow.prompt = None
        workflow.steps = []

        assert build_selected_workflow_data(workflow).model_dump() == {
            "id": "wf_card_1",
            "title": "Morning Briefing",
            "description": "Daily morning workflow",
            "prompt": None,
            "steps": [],
        }


class TestFireAttribution:
    """A workflow fire is the agent's work, attributed to what fired it."""

    @pytest.mark.parametrize(
        ("context", "expected"),
        [
            ({"trigger_type": TriggerType.SCHEDULE.value}, ("agent", "schedule", "worker")),
            (
                {"trigger_type": TriggerType.INTEGRATION.value},
                ("agent", "integration_trigger", "worker"),
            ),
            # A manual run keeps the user's carried request, acted on by the agent.
            ({"trigger_type": TriggerType.MANUAL.value}, ("agent", "interactive", "desktop")),
        ],
    )
    async def test_the_fire_runs_as_the_agent_in_its_triggers_context(
        self, context: dict[str, object], expected: tuple[str, str, str]
    ) -> None:
        seen: list[AnalyticsContext] = []

        async def _record(workflow_id: str, fire_context: object, execution_id: object) -> str:
            seen.append(current_analytics_context())
            return "done"

        users_click = AnalyticsContext(
            attribution=Attribution(
                actor=Actor.USER, trigger=Trigger.INTERACTIVE, surface=EntrySurface.DESKTOP
            )
        )
        with (
            analytics_context(users_click),
            patch("app.workers.tasks.workflow_tasks._execute_workflow_fire", _record),
        ):
            await execute_workflow_by_id({}, "wf-1", context)

        [attribution] = [ctx.attribution for ctx in seen]
        assert (attribution.actor, attribution.trigger, attribution.surface) == expected


class TestABlockedRunsFacts:
    """A run the monthly allowance stopped names the day it resumes, not 'today'."""

    async def test_a_monthly_wall_names_the_reset_day_and_offers_no_upgrade_to_pro(self) -> None:
        error = CostBudgetExceededException(
            feature="workflow_executions",
            reset_time=datetime(2026, 12, 1, tzinfo=UTC),
            current_plan="pro",
            period=RateLimitPeriod.MONTH,
        )

        assert await _blocked_run(error, _make_workflow()) == RunNotDone(
            subject=RunSubject.WORKFLOW,
            title=_make_workflow().title,
            block=RunBlock.OUT_OF_MONTHLY_ALLOWANCE,
            after=RunAfter.AFTER_RESET,
            resets="December 1",
        )

    async def test_a_daily_wall_on_free_says_pro_lifts_it(self) -> None:
        error = CostBudgetExceededException(
            feature="workflow_executions",
            reset_time=datetime(2026, 11, 4, tzinfo=UTC),
            current_plan="free",
        )

        assert await _blocked_run(error, _make_workflow()) == RunNotDone(
            subject=RunSubject.WORKFLOW,
            title=_make_workflow().title,
            block=RunBlock.OUT_OF_DAILY_USAGE,
            after=RunAfter.AFTER_RESET,
            pro_lifts_it=True,
        )

    async def test_a_used_up_run_quota_names_its_reset_in_the_users_zone(self) -> None:
        error = RateLimitExceededException(
            feature="workflow_executions",
            reset_time=datetime(2026, 11, 4, 18, 30, tzinfo=UTC),
            current_plan="free",
        )
        user = MagicMock(timezone="Asia/Kolkata")

        with patch(f"{MODULE}.get_user_by_id", AsyncMock(return_value=user)) as looked_up:
            blocked = await _blocked_run(error, _make_workflow())

        looked_up.assert_awaited_once_with(_make_workflow().user_id)
        assert (blocked.block, blocked.resets, blocked.pro_lifts_it) == (
            RunBlock.OUT_OF_RUNS_TODAY,
            "Nov 05 at 12:00 AM IST",
            True,
        )

    @pytest.mark.parametrize(
        ("error", "kind"),
        [
            (
                CostBudgetExceededException(feature="workflow_executions", current_plan="pro"),
                NotificationType.WARNING,
            ),
            (RuntimeError("boom"), NotificationType.ERROR),
        ],
        ids=["a-budget-pause-warns", "a-failure-is-an-error"],
    )
    async def test_a_budget_pause_is_a_warning_and_a_failure_an_error(
        self, error: Exception, kind: NotificationType
    ) -> None:
        with (
            patch(f"{MODULE}.workflow_repository.claim_limit_notice", AsyncMock(return_value=True)),
            patch(f"{MODULE}.tell_user", new_callable=AsyncMock) as told,
        ):
            await _notify_workflow_failed(error, _make_workflow(), "exec_1")

        assert last_await(told).args[0].type is kind

    async def test_a_feature_off_the_plan_is_not_on_plan(self) -> None:
        error = RateLimitExceededException(feature="workflow_executions", current_plan="free")

        blocked = await _blocked_run(error, _make_workflow())

        assert (blocked.block, blocked.after) == (RunBlock.NOT_ON_PLAN, None)


class TestAFireWhoseRunOutlivedItsJob:
    """The fire's wait continues in later jobs, then closes the execution as the first job would."""

    @staticmethod
    def _wait() -> FireWait:
        workflow = MagicMock()
        workflow.id = "wf_morning"
        workflow.title = "Morning Briefing"
        workflow.description = "Daily"
        workflow.prompt = "Run it"
        workflow.delivery = WorkflowDelivery.NOW
        workflow.steps = [WorkflowStep(id="s1", title="Step 1", description="Check mail")]
        run = workflow_tasks._workflow_run(
            workflow, AuthenticatedUser(user_id=USER_ID), {}, "exec_1"
        )
        fired = LoggedEntry(
            seq=7,
            at=datetime(2026, 12, 4, tzinfo=UTC),
            entry=WorkflowFired(id="workflow:exec_1", run=run),
        )
        return FireWait(
            workflow_id="wf_morning",
            user_id=USER_ID,
            execution_id="exec_1",
            conversation_id="conv_wf",
            fired=fired,
            run=run,
            trigger_type="schedule",
        )

    @pytest.fixture
    def seams(self) -> Iterator[dict[str, Any]]:
        with ExitStack() as stack:
            mocks: dict[str, Any] = {
                name: stack.enter_context(patch(f"{MODULE}.{name}", new_callable=AsyncMock))
                for name in (
                    "await_outcome_here",
                    "_finish_chat_fire",
                    "_record_success",
                    "_record_execution_failure",
                    "_hand_fire_wait_to_job",
                )
            }
            mocks["scheduler"] = stack.enter_context(patch(f"{MODULE}.workflow_scheduler"))
            mocks["scheduler"].get_task = AsyncMock(return_value=MagicMock(id="wf_morning"))
            mocks["runtime_ports"] = stack.enter_context(patch(f"{MODULE}.runtime_ports"))
            yield mocks

    async def test_a_settled_fire_is_delivered_and_recorded_a_success(
        self, seams: dict[str, Any]
    ) -> None:
        wait = self._wait()
        seams["_finish_chat_fire"].return_value = [RecordedCall(tool_name="GMAIL_FETCH")]

        with patch(f"{MODULE}.log") as log:
            result = await continue_workflow_fire({}, wait)

        assert result == "Workflow wf_morning executed successfully after continuing"
        log.set.assert_any_call(workflow=WorkflowContext(id="wf_morning", execution_id="exec_1"))
        seams["scheduler"].get_task.assert_awaited_once_with("wf_morning")
        seams["await_outcome_here"].assert_awaited_once_with(
            seams["runtime_ports"].return_value.log,
            "conv_wf",
            USER_ID,
            wait.fired,
            BACKGROUND_EXECUTOR_WAIT_TIMEOUT,
        )
        workflow = seams["scheduler"].get_task.return_value
        seams["_finish_chat_fire"].assert_awaited_once_with(
            workflow, "exec_1", "conv_wf", wait.run, seams["await_outcome_here"].return_value
        )
        seams["_record_success"].assert_awaited_once_with(
            workflow,
            "wf_morning",
            "schedule",
            "exec_1",
            workflow_tasks._RunClosed(
                "conv_wf",
                [RecordedCall(tool_name="GMAIL_FETCH")],
                workflow_tasks.AGENT_RUN_SUMMARY,
                workflow_tasks.AGENT_CLOSE,
            ),
        )

    async def test_a_fire_let_through_quiet_hours_says_so_in_its_summary(
        self, seams: dict[str, Any]
    ) -> None:
        wait = self._wait()
        bypass = QuietHoursBypass(reason="the boss replied")
        wait = wait.model_copy(
            update={
                "run": wait.run.model_copy(
                    update={"trigger": wait.run.trigger.model_copy(update={"quiet_hours": bypass})}
                )
            }
        )
        seams["_finish_chat_fire"].return_value = []

        await continue_workflow_fire({}, wait)

        closed = seams["_record_success"].await_args.args[4]
        assert closed.summary == f"{bypass.summary}. {workflow_tasks.AGENT_RUN_SUMMARY}"

    async def test_a_fire_still_running_hands_its_wait_on(self, seams: dict[str, Any]) -> None:
        wait = self._wait()
        seams["await_outcome_here"].side_effect = TimeoutError

        result = await continue_workflow_fire({}, wait)

        assert result == "Workflow wf_morning still running; wait handed on"
        seams["_hand_fire_wait_to_job"].assert_awaited_once_with(wait)
        seams["_record_success"].assert_not_awaited()

    async def test_a_fire_whose_run_failed_is_recorded_a_failure(
        self, seams: dict[str, Any]
    ) -> None:
        failed = WorkflowTurnFailed("the run failed", conversation_id="conv_wf", trace=[])
        seams["_finish_chat_fire"].side_effect = failed

        result = await continue_workflow_fire({}, self._wait())

        assert result == "Workflow wf_morning failed after continuing"
        seams["_record_execution_failure"].assert_awaited_once_with(
            failed,
            seams["scheduler"].get_task.return_value,
            "wf_morning",
            "exec_1",
            record=failed,
        )
        seams["_record_success"].assert_not_awaited()

    async def test_a_fire_the_user_stopped_while_it_continued_is_no_failure(
        self, seams: dict[str, Any]
    ) -> None:
        stopped = WorkflowTurnFailed("stopped", conversation_id="conv_wf", trace=[], stopped=True)
        seams["_finish_chat_fire"].side_effect = stopped

        async with captured_wide_event() as event:
            result = await continue_workflow_fire({}, self._wait())

        assert result == "Workflow wf_morning stopped by the user after continuing"
        assert last_await(seams["_record_execution_failure"]).kwargs == {"record": stopped}
        assert not event.get("warnings") and not event.get("errors")

    def _batched_wait(self) -> FireWait:
        wait = self._wait()
        trigger = wait.run.trigger.model_copy(
            update={"trigger_data": {"events": [{"id": "email-1"}], "count": 1}}
        )
        return wait.model_copy(
            update={
                "run": wait.run.model_copy(update={"trigger": trigger}),
                "trigger_type": "integration",
                "trigger_batch_key": "trigger_batch:wf_morning",
            }
        )

    @pytest.mark.regression
    async def test_a_failed_batched_fire_gives_its_events_back_and_schedules_their_run(
        self, seams: dict[str, Any], fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        seams["_finish_chat_fire"].side_effect = WorkflowTurnFailed(
            "the run failed", conversation_id="conv_wf", trace=[]
        )
        with (
            patch(
                "app.services.workflow.unhandled_events.coalesce_window_seconds", return_value=900
            ),
            patch(f"{MODULE}.coalesce_window_seconds", return_value=900),
            patch(f"{MODULE}.reschedule_if_refilled", new_callable=AsyncMock) as reschedule,
        ):
            await continue_workflow_fire({}, self._batched_wait())

        key = "trigger_batch:wf_morning"
        assert await cast(AsyncRedisCommands, fake_redis).lrange(key, 0, -1) == [
            '{"id": "email-1"}'
        ]
        reschedule.assert_awaited_once_with(
            "wf_morning", key, 900, {"trigger_type": "integration", "trigger_batch_key": key}
        )

    @pytest.mark.parametrize(
        "acted", [True, False], ids=["it had sent mail", "the user stopped it"]
    )
    async def test_a_failed_batched_fire_that_must_not_repeat_keeps_its_events(
        self, seams: dict[str, Any], fake_redis: fakeredis.aioredis.FakeRedis, acted: bool
    ) -> None:
        seams["_finish_chat_fire"].side_effect = WorkflowTurnFailed(
            "the run failed", conversation_id="conv_wf", trace=[], stopped=not acted
        )
        if acted:
            await append_call("exec_1", RecordedCall(tool_name="GMAIL_SEND_EMAIL"))
        rule = "app.services.workflow.unhandled_events"
        with (
            patch(f"{rule}.coalesce_window_seconds", return_value=900),
            patch(f"{rule}.resolve_tool", new_callable=AsyncMock),
            patch(f"{rule}.reads_only", new_callable=AsyncMock, return_value=False),
            patch(f"{MODULE}.coalesce_window_seconds", return_value=900),
        ):
            await continue_workflow_fire({}, self._batched_wait())

        assert await fake_redis.exists("trigger_batch:wf_morning") == 0

    @pytest.mark.regression
    async def test_a_batched_fire_that_succeeds_restarts_its_failure_count(
        self, seams: dict[str, Any], fake_redis: fakeredis.aioredis.FakeRedis
    ) -> None:
        seams["_finish_chat_fire"].return_value = []
        await fake_redis.set("trigger_batch:wf_morning:returns", 2)

        await continue_workflow_fire({}, self._batched_wait())

        assert await fake_redis.keys("*") == []

    async def test_a_workflow_deleted_since_drops_the_fire(self, seams: dict[str, Any]) -> None:
        seams["scheduler"].get_task = AsyncMock(return_value=None)

        result = await continue_workflow_fire({}, self._wait())

        assert result == "Workflow wf_morning gone; its continued fire is dropped"
        seams["await_outcome_here"].assert_not_awaited()


async def test_a_fire_whose_run_continues_arms_its_next_occurrence_and_records_nothing() -> None:
    workflow = MagicMock(id="wf_morning", user_id=USER_ID, owner_id=USER_ID)
    fire = workflow_tasks._Fire(
        workflow=workflow,
        workflow_id="wf_morning",
        context={},
        user=AuthenticatedUser(user_id=USER_ID),
        execution_id="exec_1",
    )
    with (
        patch(f"{MODULE}._system_run_of", return_value=None),
        patch(
            f"{MODULE}._run_workflow",
            AsyncMock(side_effect=WorkflowRunContinues("execution exec_1 continues")),
        ),
        patch(f"{MODULE}._rearm_quietly", new_callable=AsyncMock) as rearm,
        patch(f"{MODULE}._record_success", new_callable=AsyncMock) as recorded,
        patch(f"{MODULE}.workflow_scheduler") as scheduler,
    ):
        result = await workflow_tasks._run_and_record_success(fire, "schedule", "exec_1")

    assert result == "Workflow wf_morning continues in a later job"
    rearm.assert_awaited_once_with(scheduler, workflow, "schedule", "wf_morning")
    recorded.assert_not_awaited()


async def test_a_fire_that_outlived_its_job_closes_as_its_run_kind_said() -> None:
    """The replay fallback's summary and its heal ride the wait, never recomputed from defaults."""
    close = workflow_tasks.FireClose(
        summary=workflow_tasks.REPLAY_STOPPED_SUMMARY,
        checks_fresh_playbook=False,
        heal=workflow_tasks.PendingHeal(playbook_id="pb-1", revision=3),
    )
    wait = TestAFireWhoseRunOutlivedItsJob._wait().model_copy(update={"close": close})
    workflow = MagicMock(id="wf_morning", user_id=USER_ID, owner_id=USER_ID)
    with (
        patch(f"{MODULE}.workflow_scheduler") as scheduler,
        patch(f"{MODULE}.runtime_ports"),
        patch(f"{MODULE}.await_outcome_here", new_callable=AsyncMock),
        patch(f"{MODULE}._finish_chat_fire", AsyncMock(return_value=[])),
        patch(f"{MODULE}._record_success", new_callable=AsyncMock) as recorded,
    ):
        scheduler.get_task = AsyncMock(return_value=workflow)
        await continue_workflow_fire({}, wait)

    closed = last_await(recorded).args[4]
    assert (closed.summary, closed.close) == (workflow_tasks.REPLAY_STOPPED_SUMMARY, close)


async def test_a_heal_spends_its_attempt_in_the_unit_that_closes_its_execution() -> None:
    """A heal counts exactly when its run closes: a failed closeout rolls the attempt back with it."""
    workflow = MagicMock(id="wf_morning", user_id=USER_ID, owner_id=USER_ID)
    close = workflow_tasks.FireClose(
        summary=workflow_tasks.HEAL_RUN_SUMMARY,
        checks_fresh_playbook=False,
        heal=workflow_tasks.PendingHeal(playbook_id="pb-1", revision=3),
    )
    units: list[str] = []

    def unit(body: Callable[[], Awaitable[object]]) -> Callable[[], Awaitable[object]]:
        async def opened_then_committed() -> object:
            units.append("open")
            done = await body()
            units.append("commit")
            return done

        return opened_then_committed

    async def spend(*_args: object, **_kwargs: object) -> None:
        units.append("spend")

    async def complete(**_kwargs: object) -> None:
        units.append("complete")

    with (
        patch(f"{MODULE}.unit_of_work", unit),
        patch(f"{MODULE}.playbook_repository.increment_heal_attempts", spend),
        patch(f"{MODULE}.complete_execution", complete),
        patch(f"{MODULE}.distrust_fresh_playbook", AsyncMock()),
        patch(f"{MODULE}.capture"),
    ):
        await workflow_tasks._record_success(
            workflow,
            "wf_morning",
            "schedule",
            "exec_1",
            workflow_tasks._RunClosed("conv_wf", [], close.summary, close),
        )

    assert units == ["open", "spend", "complete", "commit"]


async def test_quiet_hours_never_make_an_ordinary_run_read_as_a_heal() -> None:
    """Regression: the heal check read the display summary, which quiet hours prefix."""
    workflow = MagicMock(id="wf_morning", user_id=USER_ID, owner_id=USER_ID)
    fire = workflow_tasks._Fire(
        workflow=workflow,
        workflow_id="wf_morning",
        context={},
        user=AuthenticatedUser(user_id=USER_ID),
        execution_id="exec_1",
        quiet_hours=QuietHoursBypass(reason="the boss replied"),
    )
    with (
        patch(f"{MODULE}._system_run_of", return_value=None),
        patch(
            f"{MODULE}._run_workflow",
            AsyncMock(return_value=("conv_wf", [], workflow_tasks.AGENT_CLOSE)),
        ),
        patch(f"{MODULE}._rearm_quietly", new_callable=AsyncMock),
        patch(f"{MODULE}._record_success", new_callable=AsyncMock) as recorded,
        patch(f"{MODULE}.workflow_scheduler"),
    ):
        await workflow_tasks._run_and_record_success(fire, "schedule", "exec_1")

    closed = last_await(recorded).args[4]
    assert closed.close.checks_fresh_playbook is True
    assert closed.summary.endswith(workflow_tasks.AGENT_RUN_SUMMARY)


async def test_a_system_run_never_checks_a_fresh_playbook() -> None:
    """A system pipeline authors no playbook, so there is nothing fresh to distrust."""
    workflow = MagicMock(id="wf_morning", user_id=USER_ID, owner_id=USER_ID)
    fire = workflow_tasks._Fire(
        workflow=workflow,
        workflow_id="wf_morning",
        context={},
        user=AuthenticatedUser(user_id=USER_ID),
        execution_id="exec_1",
    )
    with (
        patch(f"{MODULE}._system_run_of", return_value=AsyncMock(return_value="Brief sent")),
        patch(f"{MODULE}._rearm_quietly", new_callable=AsyncMock),
        patch(f"{MODULE}._record_success", new_callable=AsyncMock) as recorded,
        patch(f"{MODULE}.workflow_scheduler"),
    ):
        await workflow_tasks._run_and_record_success(fire, "schedule", "exec_1")

    closed = last_await(recorded).args[4]
    assert closed.close == workflow_tasks.FireClose(
        summary="Brief sent", checks_fresh_playbook=False
    )


class TestARecurringWorkflowIsRearmedOnlyWhileItIsLive:
    """Only a scheduler-originated fire of an activated recurring workflow arms the next occurrence."""

    @staticmethod
    def _live(
        *, cron: str | None = "0 9 * * *", activated: bool = True, occurrence_count: int = 2
    ) -> Workflow:
        trigger_type = TriggerType.SCHEDULE if cron else TriggerType.MANUAL
        return Workflow(
            user_id=USER_ID,
            title="Standup",
            steps=[WorkflowStep(id="s1", title="Step 1", description="Do it")],
            trigger_config=TriggerConfig(type=trigger_type, cron_expression=cron),
            delivery=WorkflowDelivery.NOW,
            activated=activated,
            occurrence_count=occurrence_count,
        )

    async def test_a_live_recurring_schedule_fire_arms_the_next_occurrence(self) -> None:
        scheduler, workflow = AsyncMock(), self._live()

        await workflow_tasks._rearm_if_scheduled(scheduler, workflow, TriggerType.SCHEDULE.value)

        scheduler.handle_recurring_task.assert_awaited_once_with(workflow, 3)

    @pytest.mark.parametrize(
        "workflow",
        [
            None,
            _live(cron=None, occurrence_count=0),
            _live(activated=False, occurrence_count=0),
        ],
        ids=["no_workflow", "not_recurring", "deactivated_mid_fire"],
    )
    async def test_a_workflow_that_is_gone_one_shot_or_off_is_not_rearmed(
        self, workflow: Workflow | None
    ) -> None:
        scheduler = AsyncMock()

        await workflow_tasks._rearm_if_scheduled(scheduler, workflow, TriggerType.SCHEDULE.value)

        scheduler.handle_recurring_task.assert_not_awaited()

    async def test_a_manual_fire_never_moves_the_schedule(self) -> None:
        scheduler = AsyncMock()

        await workflow_tasks._rearm_if_scheduled(scheduler, self._live(), TriggerType.MANUAL.value)

        scheduler.handle_recurring_task.assert_not_awaited()


class TestAFireTheGateRefusesSaysWhy:
    async def test_a_duplicate_scheduled_fire_reports_the_claim_it_lost(self) -> None:
        workflow = _make_workflow()
        seams = _FirePatches(workflow)
        seams.scheduler.claim_task_for_execution = AsyncMock(return_value=False)

        with ExitStack() as stack:
            seams.enter(stack)
            result = await execute_workflow_by_id({}, workflow.id, SCHEDULED_FIRE)

        assert result == f"Workflow {workflow.id} already claimed; skipped duplicate scheduled fire"

    async def test_a_disconnected_fire_records_a_skip_naming_every_integration_by_name(
        self,
    ) -> None:
        workflow = _make_workflow()
        seams = _FirePatches(workflow)
        missing = [
            IntegrationRef(id="gmail", name="Gmail"),
            IntegrationRef(id="notion", name="Notion"),
        ]

        with ExitStack() as stack:
            seams.enter(stack)
            stack.enter_context(
                patch(f"{MODULE}.pause_workflow_before_fire", AsyncMock(return_value=missing))
            )
            stack.enter_context(
                patch(f"{MODULE}._notify_workflow_paused_for_integrations", AsyncMock())
            )
            seams.scheduler.claim_task_for_execution = AsyncMock(return_value=True)
            await execute_workflow_by_id({}, workflow.id, SCHEDULED_FIRE)

        skipped = last_await(seams.skipped_row).args[0]
        assert skipped.summary == "Skipped: Gmail, Notion is not connected"


class TestARunnerThatQuotaStopsAFireMidRunRecordsNoSkip:
    async def test_a_quota_refusal_after_the_run_opened_leaves_the_run_as_the_record(self):
        workflow = _make_workflow()
        seams = _FirePatches(workflow)
        seams.chat.side_effect = RateLimitExceededException(
            feature="trigger_workflow_executions", plan_required="pro"
        )

        with ExitStack() as stack:
            seams.enter(stack)
            stack.enter_context(patch(f"{MODULE}._record_run_failure", AsyncMock()))
            await execute_workflow_by_id({}, workflow.id)

        seams.skipped_row.assert_not_awaited()

    async def test_a_quota_refusal_before_any_run_is_recorded_as_a_skipped_run(self):
        workflow = _make_workflow()
        seams = _FirePatches(workflow)
        seams.cost_budget.side_effect = RateLimitExceededException(
            feature="trigger_workflow_executions", plan_required="pro"
        )

        with ExitStack() as stack:
            seams.enter(stack)
            await execute_workflow_by_id({}, workflow.id)

        seams.create_execution.assert_not_awaited()
        assert last_await(seams.skipped_row).args[0].end_reason is RunEndReason.QUOTA_EXHAUSTED


class TestADeadTriesOpenRunsAreClosedAndFailTheirShortcut:
    async def test_a_run_a_dead_try_left_open_is_closed_as_interrupted_and_fails_its_playbook(
        self,
    ) -> None:
        workflow = _make_workflow()
        seams = _FirePatches(workflow)
        stranded = SimpleNamespace(
            workflow_id="wf_dead", user_id="u_dead", execution_id="exec_dead"
        )
        closed = AsyncMock(return_value=[stranded])

        with ExitStack() as stack:
            seams.enter(stack)
            stack.enter_context(
                patch.object(workflow_executions_repository, "close_interrupted", closed)
            )
            await execute_workflow_by_id({**FIRE_JOB, "job_try": 2}, workflow.id)

        interrupted = str(WorkflowFireInterrupted())
        assert last_await(closed).args[1] == interrupted
        seams.record_run_outcome.assert_any_await(
            "wf_dead",
            "u_dead",
            PlaybookRunOutcome(PlaybookRunStatus.FAILED, reason=interrupted),
        )

    async def test_two_jobs_enqueued_at_the_same_instant_never_share_a_run_id(self) -> None:
        workflow = _make_workflow()
        first, _ = await _fire_try(
            workflow, {**FIRE_JOB, "job_id": "execute_workflow_by_id:a", "job_try": 1}
        )
        second, _ = await _fire_try(
            workflow, {**FIRE_JOB, "job_id": "execute_workflow_by_id:b", "job_try": 1}
        )

        assert _opened_id(first) != _opened_id(second)


async def test_a_runs_own_entry_causes_all_it_does() -> None:
    workflow = _make_workflow()
    made = AsyncMock(return_value=SimpleNamespace(execution_id="ex-1"))
    module = "app.workers.tasks.workflow_tasks"
    with (
        patch(f"{module}.take_question_of", AsyncMock()),
        patch(f"{module}.create_execution", made),
        caused_by("event.received:1"),
    ):
        await _open_execution(
            workflow,
            workflow.id,
            "schedule",
            execution_id=None,
            scheduled_for=None,
            answered_by_event=False,
        )
        assert current_cause() == "workflow.ran:ex-1"
