"""Workflow-related ARQ background tasks and execution logic."""

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import NamedTuple
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from app.agents.core.background.executor_queue import (
    build_lock_value,
    decode_raw_item,
    finish_while_alive,
    keep_alive,
)
from app.agents.prompts.playbook_prompts import (
    PLAYBOOK_FALLBACK_TEMPLATE,
    PLAYBOOK_SUSPECT_FALLBACK_TEMPLATE,
)
from app.agents.prompts.quiet_hours_prompts import QUIET_HOURS_BYPASS_OPENING
from app.agents.prompts.workflow_prompts import (
    TODO_WORKFLOW_DESCRIPTION_TEMPLATE,
    TODO_WORKFLOW_PROMPT_TEMPLATE,
)
from app.agents.tools.run_record import read_run_record, seed_run_record
from app.api.v1.middleware.tiered_rate_limiter import (
    CostBudgetExceededException,
    RateLimitExceededException,
)
from app.config.rate_limits import RateLimitPeriod
from app.constants.agents import (
    PLAYBOOK_FALLBACK_CONTEXT_KEY,
    PLAYBOOK_REPLAY_STREAM_ID_PREFIX,
    AgentTag,
    wrap_agent_payload,
)
from app.constants.briefing import BriefItemSource
from app.constants.cache import (
    BACKGROUND_EXECUTOR_WAIT_TIMEOUT,
    WORKFLOW_FIRE_ADMISSION_PREFIX,
    WORKFLOW_FIRE_ADMISSION_TTL,
)
from app.constants.log_tags import LogTag
from app.constants.notifications import (
    SUBSCRIPTION_SETTINGS_PATH,
    LinkPurpose,
    NotificationKind,
)
from app.constants.timeline import Why
from app.constants.user_activity import ActivityStatus
from app.constants.waits import WAIT_MET_CONTEXT_KEY, WaiterKind
from app.constants.workflows import CONTINUE_WORKFLOW_FIRE_TASK, WorkflowDelivery
from app.core.shutdown_signal import shutdown_requested
from app.core.websocket_manager import get_websocket_manager
from app.db.redis import redis_cache
from app.db.repositories.conversations import conversation_repository
from app.db.repositories.playbooks import playbook_repository
from app.db.repositories.todos import todo_repository
from app.db.repositories.users import user_repository
from app.db.repositories.workflow_executions import workflow_executions_repository
from app.db.repositories.workflows import workflow_repository
from app.db.timeline_context import continue_as
from app.db.unit_of_work import unit_of_work
from app.decorators import enforce_cost_budget
from app.decorators.entitlements import capture_paywall_block, is_paid
from app.decorators.rate_limiting import enforce_tiered_limit
from app.models.conversation_log_models import (
    LoggedEntry,
    WorkflowFired,
    WorkflowRun,
    WorkOutcome,
)
from app.models.notification.details_models import (
    WorkflowFailedNotification,
    WorkflowPausedNotification,
)
from app.models.notification.notification_models import (
    NotificationSourceEnum,
    NotificationType,
    notification_id,
)
from app.models.payment_models import PlanType
from app.models.playbook_models import PlaybookDocument, PlaybookRunOutcome, PlaybookRunStatus
from app.models.scheduler_models import DeactivationReason
from app.models.short_link_models import RecordTarget, ShortLinkTargetType
from app.models.tell_models import (
    RunAfter,
    RunBlock,
    RunNotDone,
    RunSubject,
    Tell,
    TellLink,
    WorkflowPaused,
)
from app.models.timeline_models import Outcome, done, failed, nothing
from app.models.trigger_gate_models import QuietHoursBypass, QuietHoursHold, QuietHoursStamp
from app.models.user_models import AuthenticatedUser
from app.models.workflow_execution_models import (
    FireAttempt,
    RecordedCall,
    RunEndReason,
    RunMode,
    RunPathReason,
    WorkflowExecution,
)
from app.models.workflow_models import (
    CreateWorkflowRequest,
    IntegrationRef,
    PlaybookDiscard,
    TriggerConfig,
    TriggerType,
    Workflow,
    WorkflowOrigin,
    WorkflowUpdate,
)
from app.models.workflow_trigger_models import WorkflowTriggerContext
from app.services.account_deletion.lock import is_being_deleted
from app.services.analytics_service import capture
from app.services.briefing.held import HeldSource, brief_will_carry, hold_for_brief
from app.services.conversation.outcome import EntryOutcome, await_outcome
from app.services.conversation.ports import EntryRejected
from app.services.conversation.runtime import runtime_ports
from app.services.conversation.tell_queue import tell_user
from app.services.conversation.work_log import (
    WorkReport,
    record_work_carried,
    record_work_finished,
)
from app.services.conversation_service import OpenedConversation
from app.services.cost_budget import format_reset_date
from app.services.links.placeholders import resolve_link_placeholders
from app.services.links.service import attach_link
from app.services.links.urls import build_url
from app.services.question_service import open_question_of, take_question_of
from app.services.quiet_hours import message_class
from app.services.scheduler_metrics import (
    ScheduledTaskKind,
    ScheduledTaskOutcome,
    observe_claim_lateness,
    observe_scheduled_fire,
)
from app.services.system_workflows.registry import behaviour_of
from app.services.system_workflows.runs import SYSTEM_RUNS, SystemRun
from app.services.timeline.chat import run_key
from app.services.triggers.batching import (
    coalesce_window_seconds,
    drain_trigger_batch,
    hold_trigger_batch,
    reschedule_if_refilled,
)
from app.services.triggers.trigger_gate import quiet_hours_hold
from app.services.user_activity.status import activity_status_of
from app.services.user_service import get_user_by_id
from app.services.workflow.conversation_service import (
    build_playbook_tool_data,
    build_selected_workflow_data,
    log_in_workflow_conversation,
    log_playbook_run,
)
from app.services.workflow.execution_service import (
    PlaybookFallbackFailed,
    PlaybookReplayRefused,
    WorkflowFireInterrupted,
    WorkflowFireOverlapped,
    WorkflowFireTimedOut,
    WorkflowRunContinues,
    WorkflowRunFailed,
    WorkflowTurnFailed,
    complete_execution,
    create_execution,
    end_reason_of,
    execution_id_for_try,
    record_skipped_execution,
    stopped_by_user,
)
from app.services.workflow.integration_pause import pause_workflow_before_fire
from app.services.workflow.notifications import WorkflowRunResult, notify_workflow_result
from app.services.workflow.playbook.check import distrust_fresh_playbook
from app.services.workflow.playbook.evaluator import PlaybookUser
from app.services.workflow.playbook.lifecycle import (
    DiscardReason,
    PlaybookLifecycle,
    discard_reason,
    needs_heal,
)
from app.services.workflow.playbook.metrics import record_replay
from app.services.workflow.playbook.runner import (
    PlaybookRunResult,
    ReplayFire,
    completed_block,
    run_playbook,
)
from app.services.workflow.playbook.workflow_hash import workflow_hash
from app.services.workflow.scheduler import WorkflowScheduler, workflow_scheduler
from app.services.workflow.service import WorkflowService
from app.services.workflow.unhandled_events import (
    TakenBatch,
    give_back_unhandled_events,
    note_events_handled,
)
from app.utils.auth_utils import require_owner
from app.utils.errors import OwnerNotFoundError, create_error
from app.utils.integration_links import integration_connect_path
from app.utils.occurrence import parse_occurrence_stamp
from app.utils.redis_utils import RedisPoolManager
from app.utils.timezone import Timezone, format_local_time
from app.workers.config.worker_settings import WORKER_JOB_TIMEOUT_SECONDS
from app.workers.queue import enqueue_worker_job
from shared.py.analytics import UserId
from shared.py.analytics.catalog.attribution import Actor, Trigger
from shared.py.analytics.catalog.workflows import WorkflowCreated, WorkflowExecuted
from shared.py.analytics.context import (
    AnalyticsContext,
    analytics_context,
    current_analytics_context,
    worker_context,
)
from shared.py.wide_events import WorkflowContext, log

# How far a fire may drift from its scheduled time before it is worth a warning.
_DRIFT_WARN_SECONDS = 300
#: How much of an exception's text a warning carries into the wide event.
_ERROR_EXCERPT_CHARS = 500
#: The rate-limit and cost-budget feature a workflow run is charged to (config/rate_limits.py).
_RUN_FEATURE = "trigger_workflow_executions"
#: The surface name a paywalled workflow run is attributed to in the funnel.
#: Snake_case, matching the bot and reminder gates; the HTTP middleware passes
#: the request path instead, which is its surface.
PAYWALL_FEATURE_WORKFLOW = "workflow"


class _FireStamp(BaseModel):
    """The keys a fire's ARQ ``context`` is read by, parsed once where the task receives it.

    Only a read view: the bag itself is forwarded verbatim to the agent, the playbook
    replay and the batch refill.
    """

    model_config = ConfigDict(extra="ignore")

    trigger_type: str | None = None
    # Raw: ``parse_occurrence_stamp`` owns deciding what counts as a real stamp.
    scheduled_for: object = None
    trigger_batch_key: str | None = None
    # Read for presence only (``model_fields_set``); the payload is forwarded as-is.
    trigger_data: object = None
    # Set by the trigger gate on a fire it held for, or let through, the user's quiet hours.
    quiet_hours: QuietHoursStamp | None = None
    # Minted by the request that started the fire (a manual run), so the id it answered with is the one stored.
    execution_id: str | None = None
    # GAIA's note on what the user just did for this workflow; only the agent can read it.
    wait_met: str | None = Field(default=None, validation_alias=WAIT_MET_CONTEXT_KEY)


class _RateLimitDetail(BaseModel):
    """The plan a blocked run's facts read off a RateLimitExceededException.detail."""

    model_config = ConfigDict(extra="ignore")

    current_plan: str | None = None


async def process_workflow_generation_task(
    ctx: Mapping[str, object],  # noqa: ARG001 -- ARQ injects ctx positionally into every registered task
    todo_id: str,
    user_id: str,
    title: str,
    description: str = "",
) -> Outcome:
    """Generate a workflow for a todo, then broadcast a WebSocket event on completion."""
    log.set(todo_id=todo_id, user_id=user_id, user={"id": user_id})
    try:
        # Build short card description plus detailed execution prompt
        workflow_description = TODO_WORKFLOW_DESCRIPTION_TEMPLATE.format(title=title)
        workflow_prompt = TODO_WORKFLOW_PROMPT_TEMPLATE.format(
            title=title,
            details_section=f"**Details:** {description}" if description else "",
        )
        # Create standalone workflow with todo workflow flag
        workflow_request = CreateWorkflowRequest(
            title=f"Todo: {title}",
            description=workflow_description,
            prompt=workflow_prompt,
            trigger_config=TriggerConfig(type=TriggerType.MANUAL),
            generate_immediately=True,
            delivery=WorkflowDelivery.NOW,
        )

        workflow = await WorkflowService.create_workflow(
            workflow_request,
            user_id,
            source_todo_id=todo_id,
            created_via=WorkflowOrigin.TODO_REQUESTED,
        )

        if workflow and workflow.id:
            # Verify workflow actually has steps before linking
            if not workflow.steps or len(workflow.steps) == 0:
                reason = workflow.error_message or "unknown error"
                # Nothing may be left holding a workflow no todo points at.
                await WorkflowService.delete_workflow(workflow.id, user_id)
                raise create_error(
                    message=f"Workflow {workflow.id} created but has no steps — {reason}",
                    why="workflow generation completed without producing any steps",
                    fix="retry workflow generation for this todo",
                    workflow_id=workflow.id,
                    todo_id=todo_id,
                )

            linked = await todo_repository.link_workflow(
                todo_id, user_id=user_id, workflow_id=workflow.id
            )

            if linked is not None:
                log.info(
                    f"{LogTag.WORKER} Successfully generated and linked standalone workflow",
                    workflow_id=workflow.id,
                    todo_id=todo_id,
                    steps_count=len(workflow.steps),
                )
                log.set(
                    workflow=WorkflowContext(
                        id=workflow.id,
                        steps_count=len(workflow.steps),
                        trigger_type=TriggerType.MANUAL.value,
                    )
                )

                capture(
                    UserId(user_id),
                    WorkflowCreated(
                        origin="todo_requested",
                        workflow_id=workflow.id,
                        steps_count=len(workflow.steps),
                        is_todo_workflow=True,
                        delivery=workflow_request.delivery.value,
                    ),
                )

                try:
                    websocket_manager = get_websocket_manager()
                    await websocket_manager.broadcast_to_user(
                        user_id,
                        {
                            "type": "workflow.generated",
                            "todo_id": todo_id,
                            "workflow": workflow.model_dump(mode="json"),
                        },
                    )
                    log.set(websocket_broadcast_success=True)
                except Exception as ws_error:
                    log.set(websocket_broadcast_success=False)
                    log.warning(
                        f"{LogTag.WORKER} Failed to send WebSocket event",
                        error_type=type(ws_error).__name__,
                        error=str(ws_error),
                        workflow_id=workflow.id,
                        todo_id=todo_id,
                    )

                # Clear the generating flag
                # Deferred import: function-local re-bind in this success path; the workflow stack is already loaded by module-top service imports
                from app.services.workflow.queue_service import (  # noqa: PLC0415 -- deferred
                    WorkflowQueueService,
                )

                try:
                    await WorkflowQueueService.clear_workflow_generating_flag(todo_id)
                except Exception as cleanup_error:
                    # Cleanup must not mask the original failure re-raised below.
                    log.warning(
                        f"{LogTag.WORKER} Failed to clear workflow generating flag",
                        todo_id=todo_id,
                        error=str(cleanup_error),
                        error_type=type(cleanup_error).__name__,
                    )

                return done(steps=len(workflow.steps))
            # Refused: nothing may be left holding a workflow no todo points at.
            await WorkflowService.delete_workflow(workflow.id, user_id)
            raise create_error(
                message=f"Todo {todo_id} not found or not updated",
                why="the todo was deleted, or is tracked and never links a workflow",
                fix="verify the todo still exists before regenerating its workflow",
                todo_id=todo_id,
            )

        # Mark workflow generation as failed
        log.error(
            f"{LogTag.WORKER} Failed to generate workflow for todo: no workflow created",
            todo_id=todo_id,
            user_id=user_id,
        )
        raise create_error(
            message="Workflow generation failed: No workflow created",
            why="WorkflowService.create_workflow returned no workflow",
            fix="check workflow generation logs for the underlying failure",
            todo_id=todo_id,
        )

    except Exception as e:
        # Clear the generating flag on failure too
        try:
            from app.services.workflow.queue_service import (  # noqa: PLC0415 -- heavy workflow queue loads only when this task runs
                WorkflowQueueService,
            )

            await WorkflowQueueService.clear_workflow_generating_flag(todo_id)
        except Exception as cleanup_error:
            # Cleanup must not mask the original failure re-raised below.
            log.warning(
                f"{LogTag.WORKER} Failed to clear workflow generating flag",
                todo_id=todo_id,
                error_type=type(cleanup_error).__name__,
            )

        # Broadcast failure WebSocket event so frontend can handle it
        try:
            websocket_manager = get_websocket_manager()
            await websocket_manager.broadcast_to_user(
                user_id,
                {
                    "type": "workflow.generation_failed",
                    "todo_id": todo_id,
                    "error": str(e),
                },
            )
            log.set(websocket_broadcast_success=True)
        except Exception as ws_error:
            log.set(websocket_broadcast_success=False)
            log.warning(
                f"{LogTag.WORKER} Failed to send failure WebSocket event",
                error_type=type(ws_error).__name__,
                error=str(ws_error),
                todo_id=todo_id,
                user_id=user_id,
            )

        raise


async def _completed_onboarding(user_id: str) -> bool:
    """Whether the user submitted the onboarding wizard (onboarding.completed)."""
    user = await user_repository.get(user_id)
    return bool(user and user.onboarding and user.onboarding.completed)


async def _rearm_if_scheduled(
    scheduler: WorkflowScheduler, workflow: Workflow | None, trigger_type: str | None
) -> None:
    """Arm the next occurrence for cron-scheduled recurring workflows.

    Only scheduler-originated fires (trigger_type=schedule) advance the schedule;
    manual and integration-triggered runs must not shift it. A workflow deactivated
    while a fire was in flight must not be re-armed back into the scheduled loop —
    liveness is governed by activated.
    """
    if workflow is None or not workflow.recurrence or not workflow.activated:
        return
    if trigger_type != TriggerType.SCHEDULE.value:
        return
    await scheduler.handle_recurring_task(workflow, (workflow.occurrence_count or 0) + 1)


async def _rearm_quietly(
    scheduler: WorkflowScheduler,
    workflow: Workflow | None,
    trigger_type: str | None,
    workflow_id: str,
) -> None:
    """Arm the next occurrence; a re-arm failure must not change the run's outcome."""
    try:
        await _rearm_if_scheduled(scheduler, workflow, trigger_type)
    except Exception as rearm_err:
        log.error(f"{LogTag.WORKER} Failed to re-arm workflow %s: %s" % (workflow_id, rearm_err))


def _log_schedule_drift(
    workflow: Workflow, workflow_id: str, actual_fire_utc: datetime, trigger_type: str
) -> None:
    scheduled_at = workflow.due_at
    if scheduled_at is None:
        return
    if trigger_type == TriggerType.SCHEDULE.value:
        observe_claim_lateness(ScheduledTaskKind.WORKFLOW, scheduled_at)

    if scheduled_at.tzinfo is None:
        scheduled_at = scheduled_at.replace(tzinfo=UTC)
    drift = int((actual_fire_utc - scheduled_at).total_seconds())
    log.set(
        scheduled_at_utc=scheduled_at.isoformat(),
        drift_from_scheduled_seconds=drift,
    )
    if abs(drift) > _DRIFT_WARN_SECONDS:
        log.warning(
            f"{LogTag.WORKER} Workflow fired off schedule (positive = late, negative = early)",
            workflow_id=workflow_id,
            drift=drift,
        )


async def _local_reset(workflow: Workflow, reset: datetime) -> str:
    """Say when the run quota resets, in the user's own timezone."""
    user = await get_user_by_id(workflow.owner_id)
    return format_local_time(reset, user.timezone if user else None, fmt="%b %d at %I:%M %p %Z")


async def _blocked_run(error: RateLimitExceededException, workflow: Workflow) -> RunNotDone:
    """Return what kept a budget-, quota- or plan-blocked workflow from running, as facts."""
    # HTTPException.detail is typed str | None upstream, but RateLimitExceededException
    # always assigns a dict at runtime — read it via getattr, not the inherited annotation.
    raw_detail = getattr(error, "detail", None)
    detail = _RateLimitDetail.model_validate(raw_detail if isinstance(raw_detail, dict) else {})

    def blocked(
        block: RunBlock, after: RunAfter | None = None, resets: str | None = None
    ) -> RunNotDone:
        return RunNotDone(
            subject=RunSubject.WORKFLOW,
            title=workflow.title,
            pro_lifts_it=detail.current_plan != PlanType.PRO.value,
            block=block,
            after=after,
            resets=resets,
        )

    if isinstance(error, CostBudgetExceededException):
        if error.period is RateLimitPeriod.MONTH and error.reset_time is not None:
            return blocked(
                block=RunBlock.OUT_OF_MONTHLY_ALLOWANCE,
                after=RunAfter.AFTER_RESET,
                resets=format_reset_date(error.reset_time),
            )
        return blocked(block=RunBlock.OUT_OF_DAILY_USAGE, after=RunAfter.AFTER_RESET)
    if error.reset_time is not None:
        return blocked(
            block=RunBlock.OUT_OF_RUNS_TODAY,
            after=RunAfter.AFTER_RESET,
            resets=await _local_reset(workflow, error.reset_time),
        )
    return blocked(block=RunBlock.NOT_ON_PLAN)


async def _limit_notice_already_sent(workflow: Workflow) -> bool:
    """Whether this workflow already reported its limit wall in the current window.

    One production thread ended on six identical limit notices: the wall is one
    fact per day, so it is worth one message per day. The gate lives with the
    workflow entity (claim_limit_notice); the run itself is still skipped
    and re-armed either way.
    """
    return not await workflow_repository.claim_limit_notice(workflow.owner_id, workflow.id)


async def _notify_workflow_paused_for_integrations(
    workflow: Workflow, missing: list[IntegrationRef], fired_at: datetime
) -> None:
    """Send the one notice a workflow gets when it pauses for a dead integration.

    Best-effort: failing to notify must not turn a clean skip into a worker
    error. The workflow is already paused, so a lost notice costs one
    message, not one per occurrence.
    """
    try:
        await tell_user(
            Tell(
                id=notification_id(
                    workflow.owner_id, "workflow_paused", workflow.id, fired_at.isoformat()
                ),
                user_id=workflow.owner_id,
                facts=(
                    WorkflowPaused(
                        workflow=workflow.title, missing_apps=tuple(ref.name for ref in missing)
                    ),
                ),
                # One button per app: each reconnects one, and the workflow resumes once all are.
                links=tuple(
                    TellLink(
                        purpose=LinkPurpose.RECONNECT,
                        url=integration_connect_path(ref.id),
                        name=ref.name,
                    )
                    for ref in missing
                ),
                source=NotificationSourceEnum.INTEGRATION_EXPIRED,
                type=NotificationType.WARNING,
                details=WorkflowPausedNotification(
                    kind=NotificationKind.WORKFLOW_PAUSED,
                    workflow_id=workflow.id,
                    missing_integrations=[ref.id for ref in missing],
                ),
            )
        )
    except Exception as notify_err:
        log.warning(
            f"{LogTag.WORKER} Could not send the integration-paused notice",
            workflow_id=workflow.id,
            error=str(notify_err),
            error_type=type(notify_err).__name__,
        )


async def _notify_workflow_failed(
    error: Exception, workflow: Workflow, execution_id: str | None
) -> None:
    """Tell the user the workflow failed.

    Best-effort: a notification failure must not mask the error that caused it.
    """
    if isinstance(error, RateLimitExceededException) and await _limit_notice_already_sent(workflow):
        return
    try:
        fact = (
            await _blocked_run(error, workflow)
            if isinstance(error, RateLimitExceededException)
            else RunNotDone(
                subject=RunSubject.WORKFLOW,
                title=workflow.title,
                block=RunBlock.FAILED,
            )
        )
        # A fire that failed before its execution record existed: one notice a day.
        occurrence = execution_id or datetime.now(UTC).date().isoformat()
        await tell_user(
            Tell(
                id=notification_id(workflow.owner_id, "workflow_failed", workflow.id, occurrence),
                user_id=workflow.owner_id,
                facts=(fact,),
                links=(
                    (TellLink(purpose=LinkPurpose.UPGRADE, url=SUBSCRIPTION_SETTINGS_PATH),)
                    if fact.pro_lifts_it
                    else ()
                ),
                source=NotificationSourceEnum.WORKFLOW_FAILED,
                # A budget skip is a pause, not a failure: the run resumes after the reset.
                type=(
                    NotificationType.WARNING
                    if isinstance(error, CostBudgetExceededException)
                    else NotificationType.ERROR
                ),
                details=WorkflowFailedNotification(
                    kind=NotificationKind.WORKFLOW_FAILED,
                    workflow_id=workflow.id,
                    error_type=type(error).__name__,
                ),
            )
        )
    except Exception as notify_err:
        log.debug(f"{LogTag.WORKER} Failed to send failure notification: %s" % notify_err)


async def _record_execution_failure(
    error: Exception,
    workflow: Workflow | None,
    workflow_id: str,
    execution_id: str | None,
    *,
    record: WorkflowRunFailed | None = None,
) -> None:
    """Close out a run that did not finish: record how it ended, and tell the user unless they stopped it.

    Every step is best-effort — none of this bookkeeping may mask the error,
    which the caller's except block already recorded on the wide event.
    record carries what the fire had already done, so the next fire reads it
    as history instead of repeating it.
    """
    stopped = stopped_by_user(error)
    if execution_id:
        try:
            await complete_execution(
                execution_id=execution_id,
                status="stopped" if stopped else "failed",
                end_reason=end_reason_of(record or error),
                summary=RUN_STOPPED_SUMMARY if stopped else None,
                error_message=None if stopped else str(error),
                conversation_id=record.conversation_id if record else None,
                trace=record.trace if record else None,
            )
        except Exception as e2:
            # Visible, not debug: a record left "running" makes every later
            # fire read as overlapping. Seen live after a job timeout, with
            # nothing in the log to say why the write never landed.
            log.warning(
                f"{LogTag.WORKER} Failed to complete execution record; it stays 'running'",
                workflow_id=workflow_id,
                execution_id=execution_id,
                error=str(e2)[:_ERROR_EXCERPT_CHARS],
                error_type=type(e2).__name__,
            )

    # GAIA already confirmed the stop where the user asked for it.
    if workflow is None or stopped:
        return

    if behaviour_of(workflow.system_workflow_key).notify_on_failure:
        await _notify_workflow_failed(error, workflow, execution_id)


def _fallback_note(result: PlaybookRunResult) -> str:
    """Tell the agent to finish a replay that didn't hold, stopped, or was untrusted."""
    completed = completed_block(result.completed)
    if result.ok:
        body = PLAYBOOK_SUSPECT_FALLBACK_TEMPLATE.format(
            reason=result.suspect or "no reason was recorded", completed=completed
        )
    else:
        body = PLAYBOOK_FALLBACK_TEMPLATE.format(
            failure=result.failure or "The replay stopped without saying why.",
            completed=completed,
        )
    return wrap_agent_payload(AgentTag.PLAYBOOK_FALLBACK, body)


#: The execution-record summary of a fire the agent reasoned out.
#: Execution summaries, as the workflows page shows them. Plain words: the
#: reader is the workflow's owner, not the engineer who wrote the replay.
AGENT_RUN_SUMMARY = "Ran the full workflow"
HEAL_RUN_SUMMARY = "Ran the full workflow and repaired its saved shortcut"
REPLAY_SUMMARY = "Ran from the saved shortcut"
#: Same run, minus the sentence describing it: the steps all ran, so the record
#: must not read like a failure, and it must not read like a normal replay either.
REPLAY_NARRATION_FAILED_SUMMARY = "Ran from the saved shortcut; the summary could not be written"
REPLAY_STOPPED_SUMMARY = "The saved shortcut stopped partway, so GAIA ran the rest itself"
RUN_STOPPED_SUMMARY = "Stopped before it finished"
REPLAY_FLAGGED_SUMMARY = (
    "The saved shortcut's result looked wrong ({reason}), so GAIA ran the workflow itself"
)
UNPAID_SUMMARY = "Skipped: workflow runs need an active subscription"
OWNER_DORMANT_SUMMARY = "Skipped: paused while you are away from GAIA"
ONBOARDING_SUMMARY = "Skipped: waiting for you to finish setting up GAIA"
AWAITING_ANSWER_SUMMARY = "Skipped: the previous run is waiting for your answer"
NOT_CONNECTED_SUMMARY = "Skipped: {names} is not connected"
QUOTA_EXHAUSTED_SUMMARY = "Skipped: you have used all your workflow runs for now"
COST_BUDGET_SUMMARY = "Skipped: you are out of AI usage for now"
OVERLAPPED_SUMMARY = (
    "Skipped: a previous run of this workflow was still going, and that run delivered the result"
)
# The same skip when the collided run is parked on an approval — otherwise the
# record blames "a run still going" for something the user can restart, and an
# hourly workflow sits out the whole approval window saying nothing.
OVERLAPPED_AWAITING_APPROVAL_SUMMARY = (
    "Skipped: the previous run of this workflow is waiting for you to answer its approval"
)
SHORTCUT_DISCARDED_SUMMARY = (
    "Ran the full workflow; the saved shortcut was discarded because the workflow changed"
)


async def _discard_playbook(
    workflow_id: str,
    user_id: str,
    playbook: PlaybookDocument,
    *,
    reason: DiscardReason,
    **details: object,
) -> None:
    """Drop a playbook the worker has given up on, saying why.

    Never raises: the fire still runs on the agent, and a failed delete only
    costs the next check. Scoped to the revision the verdict was about — a
    body rewritten in the meantime is a different decision and stays.
    """
    # The workflow records why its shortcut is gone, for whoever asks in six months;
    # the delete and that record land together or not at all.

    @unit_of_work
    async def discard() -> bool:
        removed = await playbook_repository.delete_revision(
            workflow_id, user_id, playbook_id=playbook.playbook_id, revision=playbook.revision
        )
        if removed:
            await workflow_repository.update_for_user(
                workflow_id,
                user_id,
                WorkflowUpdate(
                    last_playbook_discard=PlaybookDiscard(
                        playbook_id=playbook.playbook_id,
                        revision=playbook.revision,
                        reason=reason.value,
                        at=datetime.now(UTC),
                        details={key: str(value) for key, value in details.items()},
                    )
                ),
            )
        return removed

    try:
        removed = await discard()
    except Exception as e:
        log.warning(
            f"{LogTag.WORKER} Playbook discard failed; it stays on file for now",
            workflow_id=workflow_id,
            playbook_id=playbook.playbook_id,
            reason=reason,
            error_type=type(e).__name__,
        )
        return
    if not removed:
        log.info(
            f"{LogTag.WORKER} Playbook already replaced; the discard stands down",
            workflow_id=workflow_id,
            playbook_id=playbook.playbook_id,
            revision=playbook.revision,
            reason=reason.value,
        )
        return
    log.warning(
        f"{LogTag.WORKER} Playbook discarded",
        workflow_id=workflow_id,
        playbook_id=playbook.playbook_id,
        reason=reason.value,
        **details,
    )


class PendingHeal(BaseModel):
    """A heal run's playbook body: what one finished heal spends an attempt against."""

    playbook_id: str
    revision: int


class FireClose(BaseModel):
    """How a fire closes its execution once its run finishes, decided where its run kind is known.

    checks_fresh_playbook is False for a run that heals or replays a playbook: what it froze
    is checked by the heal itself. heal is the attempt a finished heal spends.
    """

    model_config = ConfigDict(frozen=True)

    summary: str
    checks_fresh_playbook: bool
    heal: PendingHeal | None = None


#: An ordinary agent run: its summary, and any playbook it froze checked against its results.
AGENT_CLOSE = FireClose(summary=AGENT_RUN_SUMMARY, checks_fresh_playbook=True)


@dataclass(frozen=True)
class _Refusal:
    """A fire refused before it ran: what the job returns, and the skipped run its history shows."""

    message: str
    #: None for a duplicate claim of one occurrence, which is no fire of its own and leaves no run.
    end_reason: RunEndReason | None = None
    summary: str = ""


@dataclass(frozen=True)
class _Fire:
    """One fire of one workflow, as the run paths see it."""

    workflow: Workflow
    workflow_id: str
    context: dict[str, object]
    user: AuthenticatedUser
    #: The execution record this fire closes; its run's tool calls are recorded under it.
    execution_id: str
    #: What the user's quiet hours did to this fire, for its history and its message.
    quiet_hours: QuietHoursBypass | QuietHoursHold | None = None


async def _note_run_path(
    fire: _Fire,
    run_mode: RunMode,
    reason: RunPathReason,
    *,
    playbook: PlaybookDocument | None = None,
    **details: object,
) -> None:
    """Record which path carries the fire and why, on its execution and on the wide event."""
    playbook_id = playbook.playbook_id if playbook else None
    if playbook_id is not None:
        details["playbook_id"] = playbook_id
    log.set_ns(
        "playbook",
        mode="replay" if run_mode is RunMode.REPLAY else "agent",
        reason=reason,
        **details,
    )
    await workflow_executions_repository.record_run_path(
        fire.execution_id, run_mode=run_mode, playbook_id=playbook_id, playbook_reason=reason
    )


async def _run_as_agent(
    fire: _Fire,
    close: FireClose,
    *,
    context: dict[str, object] | None = None,
    replayed: Sequence[RecordedCall] = (),
) -> tuple[str, list[RecordedCall], FireClose]:
    """Hand the fire to the agent; its execution closes as close says, now or once a continuation finishes."""
    conversation_id, trace = await execute_workflow_as_chat(
        fire.workflow,
        fire.user,
        fire.context if context is None else context,
        execution_id=fire.execution_id,
        replayed=replayed,
        close=close,
    )
    return conversation_id, trace, close


async def _run_workflow(fire: _Fire) -> tuple[str, list[RecordedCall], FireClose]:
    """Run the fire on whichever path can carry it, returning conversation, trace, and how it closes.

    A playbook replays only while its workflow_hash still matches the
    workflow; a user edit invalidates it. A replay that stops partway hands
    the rest to the agent WITH its own record, to avoid a half-run followed
    by a duplicate of every side effect it already caused.
    """
    workflow, workflow_id, context, user = fire.workflow, fire.workflow_id, fire.context, fire.user
    if _FireStamp.model_validate(context).wait_met:
        await _note_run_path(fire, RunMode.AGENT, RunPathReason.WAIT_MET, llm_calls=0)
        return await _run_as_agent(fire, AGENT_CLOSE)

    # A playbook is an optimisation, never a precondition: if this read fails
    # the workflow must still run, so the failure costs only the replay —
    # without this guard, a playbooks collection outage takes down every run.
    try:
        playbook = await playbook_repository.get_for_workflow(workflow_id, workflow.owner_id)
    except Exception as e:
        log.warning(
            f"{LogTag.WORKFLOW} playbook lookup failed; running the workflow agentically",
            workflow_id=workflow_id,
            error_type=type(e).__name__,
            error=str(e)[:_ERROR_EXCERPT_CHARS],
        )
        await _note_run_path(fire, RunMode.AGENT, RunPathReason.LOOKUP_FAILED, llm_calls=0)
        return await _run_as_agent(fire, AGENT_CLOSE)

    if playbook is None:
        await _note_run_path(fire, RunMode.AGENT, RunPathReason.NO_PLAYBOOK, llm_calls=0)
        return await _run_as_agent(fire, AGENT_CLOSE)

    if playbook.workflow_hash != workflow_hash(workflow.prompt, workflow.steps):
        # Deleted, not merely skipped: the check brief only asks for a playbook
        # when there is none, so a stale one left on file would never be
        # re-authored and the workflow would run at full agent cost forever.
        await _discard_playbook(
            workflow_id, workflow.owner_id, playbook, reason=DiscardReason.STALE_WORKFLOW_HASH
        )
        await _note_run_path(
            fire,
            RunMode.AGENT,
            RunPathReason.STALE_WORKFLOW_HASH,
            playbook=playbook,
            llm_calls=0,
        )
        # An ordinary agent run in its place: a playbook it freezes is checked like any other.
        return await _run_as_agent(
            fire, FireClose(summary=SHORTCUT_DISCARDED_SUMMARY, checks_fresh_playbook=True)
        )

    # A distrusted playbook isn't replayed — the agent heals it instead, then
    # rewrites or disables it. An attempt only counts if the heal run actually
    # completed; a crash or DNS outage before the agent runs costs nothing.
    lifecycle = PlaybookLifecycle.of(playbook)
    if needs_heal(lifecycle):
        if discard_reason(lifecycle) is DiscardReason.HEAL_ATTEMPTS_EXHAUSTED:
            await _discard_playbook(
                workflow_id,
                workflow.owner_id,
                playbook,
                reason=DiscardReason.HEAL_ATTEMPTS_EXHAUSTED,
                heal_attempts=playbook.heal_attempts,
            )
            await _note_run_path(
                fire,
                RunMode.AGENT,
                RunPathReason.HEAL_ATTEMPTS_EXHAUSTED,
                playbook=playbook,
                heal_attempts=playbook.heal_attempts,
                llm_calls=0,
            )
            return await _run_as_agent(fire, AGENT_CLOSE)
        await _note_run_path(
            fire,
            RunMode.HEAL,
            RunPathReason.HEAL,
            playbook=playbook,
            last_run_status=playbook.last_run_status.value,
            heal_attempts=playbook.heal_attempts,
            llm_calls=0,
        )
        return await _run_as_agent(
            fire,
            FireClose(
                summary=HEAL_RUN_SUMMARY,
                checks_fresh_playbook=False,
                heal=PendingHeal(playbook_id=playbook.playbook_id, revision=playbook.revision),
            ),
        )

    conversation_id, result = await execute_workflow_as_playbook(
        workflow, user, context, playbook, execution_id=fire.execution_id
    )
    if result.stopped:
        # The user's Stop, not the playbook's failure: nothing is recorded against it or handed over.
        await _note_run_path(
            fire,
            RunMode.REPLAY,
            RunPathReason.STOPPED_BY_USER,
            playbook=playbook,
            llm_calls=result.llm_calls,
        )
        raise WorkflowTurnFailed(
            "the user stopped the replay",
            conversation_id=conversation_id,
            trace=result.trace,
            stopped=True,
        )
    # From here on the replay's calls are history that happened. Whatever ends
    # this fire — a result, a queued hand-off, or a failure — carries them, or
    # the next fire reads an empty record and repeats every side effect.
    try:
        return await _finish_after_replay(
            fire,
            playbook,
            conversation_id,
            result,
        )
    except WorkflowRunContinues:
        # Not a failed fallback: its continuation closes the fire.
        raise
    except Exception as exc:
        raise PlaybookFallbackFailed(
            exc, conversation_id=conversation_id, trace=result.trace
        ) from exc


async def _run_url(user_id: str, execution_id: str) -> str | None:
    """Return the run's page as a link, a button under its result; None when no link is live."""
    link = await attach_link(
        user_id, RecordTarget(type=ShortLinkTargetType.WORKFLOW_RUN, id=execution_id)
    )
    return None if link is None else build_url(link.slug)


@unit_of_work
async def _record_delivery(
    workflow: Workflow,
    execution_id: str,
    conversation_id: str,
    text: str,
    *,
    delivery: WorkflowDelivery,
    carried_by: str | None,
) -> None:
    """Record how the run's result went out, holding it for the next brief when that carries it."""
    if delivery is WorkflowDelivery.BRIEF:
        await hold_for_brief(
            workflow.owner_id,
            HeldSource(BriefItemSource.WORKFLOW, workflow.id, workflow.title, conversation_id),
            [text],
        )
        log.info(
            f"{LogTag.WORKFLOW} Workflow result held for the next brief",
            workflow_id=workflow.id,
        )
    await workflow_executions_repository.record_delivery(
        execution_id, delivery=delivery, notification_id=carried_by
    )


async def _notify_run_finished(
    workflow: Workflow,
    execution_id: str,
    conversation_id: str,
    text: str,
    *,
    delivery: WorkflowDelivery,
    broke_through: bool,
) -> None:
    """Route a finished run, replayed or answered by the agent, by its delivery mode.

    now goes out through the one notify pipeline (URGENT when the trigger gate let it
    through quiet hours); brief holds it for the next daily brief, or goes now when no
    brief will carry it; silent leaves it in its conversation. Best-effort: the result
    is already there. What leaves the conversation has every placeholder resolved, the run's page as a button.
    """
    try:
        text = await resolve_link_placeholders(workflow.owner_id, text)
        if delivery is WorkflowDelivery.BRIEF and not await brief_will_carry(workflow.owner_id):
            log.info(
                f"{LogTag.WORKFLOW} Workflow result sent now: no daily brief will carry it",
                workflow_id=workflow.id,
            )
            delivery = WorkflowDelivery.NOW
        log.set(workflow_delivery=delivery.value)
        carried_by: str | None = None
        if delivery is WorkflowDelivery.SILENT:
            log.info(
                f"{LogTag.WORKER} Run result kept in its conversation (silent)",
                workflow_id=workflow.id,
            )
        elif delivery is not WorkflowDelivery.BRIEF:
            carried_by = await notify_workflow_result(
                workflow_id=workflow.id,
                workflow_title=workflow.title,
                user_id=workflow.owner_id,
                run=WorkflowRunResult(
                    execution_id=execution_id,
                    conversation_id=conversation_id,
                    text=text,
                    message_class=message_class(broke_through),
                    channel=workflow.delivery_channel,
                    run_url=await _run_url(workflow.owner_id, execution_id),
                ),
            )
        await _record_delivery(
            workflow, execution_id, conversation_id, text, delivery=delivery, carried_by=carried_by
        )
    except Exception as e:
        log.warning(
            f"{LogTag.WORKER} Run completion delivery failed",
            workflow_id=workflow.id,
            error=str(e),
            error_type=type(e).__name__,
        )


async def _deliver_replay(
    fire: _Fire,
    playbook: PlaybookDocument,
    conversation_id: str,
    result: PlaybookRunResult,
) -> tuple[str, list[RecordedCall], FireClose]:
    """Write a trusted replay's turn and tell the user.

    The other outcomes leave the conversation to the agent run that takes
    over, so one fire shows one result instead of a half-run followed by a
    real one.
    """
    workflow, workflow_id = fire.workflow, fire.workflow_id
    await _note_run_path(
        fire,
        RunMode.REPLAY,
        RunPathReason.WORKFLOW_HASH_MATCH,
        playbook=playbook,
        llm_calls=result.llm_calls,
        outcome=PlaybookRunStatus.SUCCESS.value,
    )
    if result.narration_failed is not None:
        log.warning(
            f"{LogTag.WORKER} Playbook replayed but the narration failed; "
            "delivered the steps' record instead",
            workflow_id=workflow_id,
            playbook_id=playbook.playbook_id,
            reason=result.narration_failed,
        )
    text = result.text
    broke_through = isinstance(fire.quiet_hours, QuietHoursBypass)
    if isinstance(fire.quiet_hours, QuietHoursBypass):
        opening = QUIET_HOURS_BYPASS_OPENING.format(reason=fire.quiet_hours.reason)
        text = f"{opening}\n\n{text}"
    await log_playbook_run(conversation_id, workflow.owner_id, workflow, text)
    await _notify_run_finished(
        workflow,
        fire.execution_id,
        conversation_id,
        text,
        delivery=workflow.delivery,
        broke_through=broke_through,
    )
    summary = REPLAY_SUMMARY if result.narration_failed is None else REPLAY_NARRATION_FAILED_SUMMARY
    return conversation_id, result.trace, FireClose(summary=summary, checks_fresh_playbook=False)


async def _finish_after_replay(
    fire: _Fire,
    playbook: PlaybookDocument,
    conversation_id: str,
    result: PlaybookRunResult,
) -> tuple[str, list[RecordedCall], FireClose]:
    """Record the replay's outcome, then deliver its result or let the agent finish the run.

    Only a trusted result is delivered; FAILED or SUSPECT hands the fire to
    the agent WITH its record, so the user gets one result per fire, never a
    confident wrong brief. Suspect outcomes accumulate on the playbook; at
    PLAYBOOK_SUSPECT_STREAK_LIMIT it is dropped so the agent authors afresh.
    """
    workflow, workflow_id, context = fire.workflow, fire.workflow_id, fire.context
    if not result.ok:
        status = PlaybookRunStatus.FAILED
        reason = result.failure
    elif result.suspect:
        status = PlaybookRunStatus.SUSPECT
        reason = result.suspect
    else:
        status = PlaybookRunStatus.SUCCESS
        reason = None
    record_replay(status)

    @unit_of_work
    async def record() -> tuple[PlaybookDocument, DiscardReason] | None:
        """Record the outcome; return the body and why it must go, when it must."""
        updated = await playbook_repository.record_run_outcome(
            workflow_id,
            workflow.owner_id,
            PlaybookRunOutcome(
                status,
                reason=reason,
                # The narration's verdict is an opinion: it hands the fire to the
                # agent but does not move the playbook toward deletion. Only the
                # record's check does.
                counts_toward_streak=result.suspect_source != "narration",
            ),
            playbook_id=playbook.playbook_id,
            revision=playbook.revision,
        )
        if updated is None:
            # Rewritten or removed while this replay ran: the verdict describes a
            # body that is no longer there, so it is neither recorded nor counted.
            log.warning(
                f"{LogTag.WORKER} Playbook replay outcome not recorded; the playbook changed mid-run",
                workflow_id=workflow_id,
                playbook_id=playbook.playbook_id,
                revision=playbook.revision,
                outcome=status.value,
            )
        # The verdict here may spend the body's last chance (streak at its limit,
        # or repeatedly rewritten without curing). Checked on the outcome because a
        # rewritten body is NOT_RUN next fire, so the pre-heal check never sees it.
        discard = discard_reason(PlaybookLifecycle.of(updated)) if updated is not None else None
        if status is not PlaybookRunStatus.SUCCESS:
            stopped = status is PlaybookRunStatus.FAILED
            await _note_run_path(
                fire,
                RunMode.REPLAY_FALLBACK,
                RunPathReason.REPLAY_STOPPED if stopped else RunPathReason.REPLAY_SUSPECT,
                playbook=playbook,
                llm_calls=result.llm_calls,
                outcome=status.value,
                **({} if stopped else {"suspect_reason": reason, "disabled": discard is not None}),
            )
        if updated is None or discard is None:
            return None
        return updated, discard

    spent = await record()
    disabled = spent is not None

    if status is PlaybookRunStatus.SUCCESS:
        return await _deliver_replay(fire, playbook, conversation_id, result)

    if spent is not None:
        updated, discard = spent
        if discard is DiscardReason.SUSPECT_STREAK_EXHAUSTED:
            await _discard_playbook(
                workflow_id,
                workflow.owner_id,
                playbook,
                reason=discard,
                suspect_streak=updated.suspect_streak,
                suspect_reason=reason,
            )
        elif discard is DiscardReason.HEAL_ATTEMPTS_EXHAUSTED:
            await _discard_playbook(
                workflow_id,
                workflow.owner_id,
                playbook,
                reason=discard,
                heal_attempts=updated.heal_attempts,
                failure=reason,
            )
    if status is PlaybookRunStatus.FAILED:
        log.warning(
            f"{LogTag.WORKER} Playbook replay stopped; the agent is finishing this run",
            workflow_id=workflow_id,
            playbook_id=playbook.playbook_id,
            failure=result.failure,
        )
        summary = REPLAY_STOPPED_SUMMARY
    else:
        log.warning(
            f"{LogTag.WORKER} Playbook replay not trusted; the agent is finishing this run",
            workflow_id=workflow_id,
            playbook_id=playbook.playbook_id,
            reason=reason,
        )
        # reason is result.suspect on this branch, and SUSPECT status is reached
        # only when that is set, so there is no empty case left to name here.
        summary = REPLAY_FLAGGED_SUMMARY.format(reason=str(reason).rstrip("."))
    # This was a heal run too: it carried the heal brief and ended with a
    # decision, so it spends an attempt on the body it healed (a rewrite moved
    # the revision on, and the count then lands nowhere).
    close = FireClose(
        summary=summary,
        checks_fresh_playbook=False,
        heal=None
        if disabled
        else PendingHeal(playbook_id=playbook.playbook_id, revision=playbook.revision),
    )
    # The trace opens with the replay's own calls (execute_workflow_as_chat seeds
    # them): what the agent was told not to repeat, and the next run's history.
    return await _run_as_agent(
        fire,
        close,
        context={**context, PLAYBOOK_FALLBACK_CONTEXT_KEY: _fallback_note(result)},
        replayed=result.trace,
    )


def _derive_trigger_type(stamp: _FireStamp) -> str:
    # An explicit trigger_type always wins; only an ABSENT one falls back — to
    # "integration" when the context carries a webhook payload (trigger fires
    # queued before the trigger service stamped trigger_type), else to "manual".
    if stamp.trigger_type is not None:
        return stamp.trigger_type
    has_payload = "trigger_data" in stamp.model_fields_set
    return TriggerType.INTEGRATION.value if has_payload else TriggerType.MANUAL.value


async def _claim_scheduled_fire(
    scheduler: WorkflowScheduler, workflow_id: str, occurrence: datetime | None
) -> bool:
    # Pins the occurrence the fire was stamped with: ARQ can't cancel a rescheduled
    # job, so this rejects it via the trigger_config.next_run mismatch.
    # Pre-stamp jobs are ungated, so a deploy never strands a schedule.
    claimed = await scheduler.claim_task_for_execution(workflow_id, expected_occurrence=occurrence)
    if not claimed:
        log.warning(
            f"{LogTag.WORKER} Workflow not in scheduled state "
            "(already claimed, running, deactivated, or rescheduled away); "
            "skipping stale scheduled fire",
            workflow_id=workflow_id,
            # Epoch seconds, as the enqueue stamped it: reads better in Loki than a datetime.
            scheduled_for=None if occurrence is None else int(occurrence.timestamp()),
        )
    return claimed


async def _admit_fire(
    workflow: Workflow,
    workflow_id: str,
    trigger_type: str,
    occurrence: datetime | None,
    actual_fire_utc: datetime,
) -> _Refusal | None:
    """Gate a fire before any work; return why it was refused, or None."""
    # Scheduler-originated fires atomically claim the occurrence (scheduled ->
    # executing) so a concurrent recovery scan can't double-execute; manual and
    # integration "run now" fires skip the scan and must not be status-gated.
    if trigger_type == TriggerType.SCHEDULE.value and not await _claim_scheduled_fire(
        workflow_scheduler, workflow_id, occurrence
    ):
        return _Refusal(f"Workflow {workflow_id} already claimed; skipped duplicate scheduled fire")

    _log_schedule_drift(workflow, workflow_id, actual_fire_utc, trigger_type)

    # System-initiated runs skip a user who hasn't finished onboarding: their
    # auto-created workflows would drain the daily budget and trigger "you hit
    # your limit" messaging. Re-arm quietly so it resumes once they finish.
    if trigger_type != TriggerType.MANUAL.value and not await _completed_onboarding(
        workflow.owner_id
    ):
        log.info(
            f"{LogTag.WORKER} Workflow skipped — user has not completed onboarding",
            workflow_id=workflow_id,
            user_id=workflow.user_id,
        )
        await _rearm_quietly(workflow_scheduler, workflow, trigger_type, workflow_id)
        return _Refusal(
            f"Workflow {workflow_id} skipped — user has not completed onboarding",
            RunEndReason.ONBOARDING_INCOMPLETE,
            ONBOARDING_SUMMARY,
        )

    # A system-initiated fire with a dead integration only produces "X isn't
    # connected" again, so it pauses instead: one notice, then nothing until
    # reconnect. A MANUAL fire gets the in-chat connect card and stays as-is.
    if trigger_type != TriggerType.MANUAL.value:
        missing = await pause_workflow_before_fire(workflow)
        if missing:
            await _notify_workflow_paused_for_integrations(workflow, missing, actual_fire_utc)
            names = ", ".join(ref.id for ref in missing)
            return _Refusal(
                f"Workflow {workflow_id} paused — not connected: {names}",
                RunEndReason.NOT_CONNECTED,
                NOT_CONNECTED_SUMMARY.format(names=", ".join(ref.name for ref in missing)),
            )
    return None


@dataclass(frozen=True)
class _Admission:
    """A fire's admission to its workflow's conversation: the key it took, and the token it took it with."""

    workflow_id: str
    token: str

    @property
    def key(self) -> str:
        return f"{WORKFLOW_FIRE_ADMISSION_PREFIX}{self.workflow_id}"


def _system_run_of(workflow: Workflow) -> SystemRun | None:
    """Return the pipeline a system workflow runs in place of the agent turn; it delivers itself."""
    key = workflow.system_workflow_key
    return SYSTEM_RUNS.get(key) if key else None


async def _admit_fire_to_conversation(workflow: Workflow, workflow_id: str) -> _Admission | None:
    """Admit the fire to its workflow's one conversation before it spends anything, or drop it.

    A fire or replay is refused beside live work; that refusal comes after the cost wall, quota
    charge and batch drain, so this runs before them, its key making concurrent fires take turns.
    Raises WorkflowFireOverlapped when busy; None for a workflow running its own pipeline (no chat).
    """
    if _system_run_of(workflow):
        return None
    # Never created here: the conversation opens with the fire's own entry, so no fire that
    # stops before logging leaves an empty chat behind.
    conversation_id = await conversation_repository.find_workflow_conversation_id(
        workflow.owner_id, workflow.id
    )
    admission = _Admission(workflow_id=workflow.id, token=str(uuid4()))
    holder = "another fire being admitted"
    awaiting_approval = False
    if await redis_cache.client.set(
        admission.key, admission.token, ex=WORKFLOW_FIRE_ADMISSION_TTL, nx=True
    ):
        if conversation_id is None:
            return admission
        state = await runtime_ports().log.state(conversation_id, workflow.owner_id)
        if not state.work and not state.unsettled_fires:
            return admission
        await _give_back_admission(admission)
        holder = ",".join(work.task_id for work in state.work) or "an unanswered fire"
        awaiting_approval = any(work.pending_approvals for work in state.work)
    log.warning(
        f"{LogTag.WORKER} Workflow fire skipped; another run of this workflow "
        "holds its conversation",
        workflow_id=workflow_id,
        conversation_id=conversation_id,
        lock_holder=holder,
    )
    raise WorkflowFireOverlapped(
        user_id=workflow.owner_id,
        conversation_id=conversation_id,
        holder=holder,
        awaiting_approval=awaiting_approval,
    )


async def _give_back_admission(admission: _Admission | None) -> None:
    """Delete the admission key while this fire's token still holds it."""
    if admission is None:
        return
    held = await redis_cache.client.get(admission.key)
    if held is not None and decode_raw_item(held) == admission.token:
        await redis_cache.client.delete(admission.key)


async def _drain_trigger_events(
    batch_key: str | None, context: dict[str, object] | None, workflow_id: str
) -> tuple[dict[str, object] | None, str | None, TakenBatch]:
    """Take the coalesced batch; returns (context, skip_reason, the events taken).

    An empty take means another run already drained the events. A Redis
    outage leaves the buffer intact and returns a skip reason so the caller
    doesn't claim the events drained; a refill retries once Redis returns.
    """
    if not batch_key:
        return context, None, TakenBatch()
    events = await drain_trigger_batch(str(batch_key))
    if events is None:
        log.set_ns("workflow", outcome="trigger_batch_unavailable")
        return context, f"Workflow {workflow_id} skipped — trigger batch unavailable", TakenBatch()
    log.set_ns("workflow", trigger_batch_size=len(events))
    if not events:
        log.set_ns("workflow", outcome="trigger_batch_empty")
        return context, f"Workflow {workflow_id} skipped — trigger batch empty", TakenBatch()
    merged: dict[str, object] = {
        **(context or {}),
        "trigger_data": {"events": events, "count": len(events)},
    }
    return merged, None, TakenBatch(key=str(batch_key), events=events)


async def _run_and_record_success(fire: _Fire, trigger_type: str, execution_id: str) -> str:
    # Stamps the execution id onto the wide event before any model call: the
    # llm_calls ledger reads it to attribute cost (it exists only here, never
    # in config.configurable). Applies to replay-fallback runs too.
    workflow, workflow_id = fire.workflow, fire.workflow_id
    log.set(workflow=WorkflowContext(id=workflow_id, execution_id=execution_id))

    # Replay the playbook when it still describes this workflow, else run the
    # agent (a partial replay hands the rest over, carrying what it did). Agent
    # path delivers from the background path; a replay via _finish_after_replay.
    conversation_id: str | None
    trace: list[RecordedCall]
    if run := _system_run_of(workflow):
        # A system pipeline authors no playbook: there is nothing fresh to check.
        conversation_id = None
        trace = []
        close = FireClose(summary=await run(workflow), checks_fresh_playbook=False)
    else:
        try:
            conversation_id, trace, close = await _run_workflow(fire)
        except WorkflowRunContinues:
            # Its continuation closes the execution; the next occurrence is armed now.
            await _rearm_quietly(workflow_scheduler, workflow, trigger_type, workflow_id)
            return f"Workflow {workflow_id} continues in a later job"

    await _record_success(
        workflow,
        workflow_id,
        trigger_type,
        execution_id,
        _RunClosed(
            conversation_id, trace, _with_quiet_hours(close.summary, fire.quiet_hours), close
        ),
    )

    await note_events_handled(_FireStamp.model_validate(fire.context).trigger_batch_key)

    # Arm the next occurrence (scheduled recurring workflows only). A re-arm
    # failure must not turn a successful execution into a reported failure.
    await _rearm_quietly(workflow_scheduler, workflow, trigger_type, workflow_id)

    return f"Workflow {workflow_id} executed successfully"


def _with_quiet_hours(summary: str, quiet_hours: QuietHoursBypass | QuietHoursHold | None) -> str:
    return summary if quiet_hours is None else f"{quiet_hours.summary}. {summary}"


class _RunClosed(NamedTuple):
    """What a finished fire closes its execution with: its conversation, record and summary."""

    conversation_id: str | None
    trace: list[RecordedCall]
    #: The summary the history shows, quiet hours named.
    summary: str
    close: FireClose


async def _record_success(
    workflow: Workflow, workflow_id: str, trigger_type: str, execution_id: str, closed: _RunClosed
) -> None:
    """Close the execution as a success: its heal attempt, record and fresh playbook check land together, then its event."""
    conversation_id, trace, summary, close = closed

    @unit_of_work
    async def record() -> None:
        if close.heal is not None:
            await playbook_repository.increment_heal_attempts(
                workflow_id,
                workflow.owner_id,
                playbook_id=close.heal.playbook_id,
                revision=close.heal.revision,
            )
        # Complete execution record with success. The run did complete either
        # way; the summary says how, so a flagged replay never reads as a clean
        # one in the history.
        await complete_execution(
            execution_id=execution_id,
            status="success",
            summary=summary,
            conversation_id=conversation_id,
            trace=trace,
        )
        # A playbook this run wrote is checked against this run's own results:
        # frozen on an empty result, it is distrusted before it is ever replayed.
        await distrust_fresh_playbook(
            workflow_id, workflow.owner_id, trace, healing=not close.checks_fresh_playbook
        )

    await record()

    # Manual runs are counted when queued, so only background-origin runs are counted here.
    if trigger_type != TriggerType.MANUAL.value:
        capture(
            UserId(workflow.owner_id),
            WorkflowExecuted(workflow_id=workflow_id, trigger_type=trigger_type),
        )


def _unwrapped(raised: Exception) -> Exception:
    """Return the real error behind a failure that arrived wrapped with a replay's trace."""
    return raised.cause if isinstance(raised, PlaybookFallbackFailed) else raised


async def _record_run_failure(
    raised: Exception,
    workflow: Workflow | None,
    workflow_id: str,
    execution_id: str | None,
    trigger_type: str | None,
) -> str:
    """Close out a failed fire, then re-raise it; a plan-quota refusal is a skip, and the user's Stop no failure: both return."""
    # A failure after a partial replay arrives wrapped with the replay's
    # trace; the bookkeeping below classifies the real error, and the
    # record keeps the calls that already happened.
    record = raised if isinstance(raised, WorkflowRunFailed) else None
    e = _unwrapped(raised)
    await _record_execution_failure(e, workflow, workflow_id, execution_id, record=record)

    # Still arm the next occurrence — a transient failure (rate limit, LLM
    # error) must not permanently kill a recurring workflow.
    await _rearm_quietly(workflow_scheduler, workflow, trigger_type, workflow_id)

    if isinstance(e, RateLimitExceededException):
        return f"Workflow {workflow_id} skipped: {e}"
    if stopped_by_user(raised):
        return f"Workflow {workflow_id} stopped by the user"
    raise raised


async def _reschedule_refill_safe(
    workflow: Workflow | None,
    workflow_id: str,
    batch_key: str | None,
    context: dict[str, object] | None,
) -> None:
    # Events landed while this run held the batch couldn't schedule their own
    # run (job id occupied); every exit owes them a follow-up so a failed or
    # gate-skipped run doesn't strand them. Best-effort: a scheduling error only warns.
    if batch_key is None or workflow is None:
        return
    try:
        await reschedule_if_refilled(
            workflow_id,
            str(batch_key),
            coalesce_window_seconds(workflow.trigger_config),
            context or {},
        )
    except Exception as refill_error:
        log.warning(
            f"{LogTag.WORKER} Trigger batch refill check failed",
            workflow_id=workflow_id,
            error=str(refill_error),
            error_type=type(refill_error).__name__,
        )


async def _record_overlapped_fire(
    overlapped: WorkflowFireOverlapped,
    workflow: Workflow | None,
    workflow_id: str,
    trigger_type: str,
    attempt: FireAttempt,
) -> str:
    # This fire never ran: the conversation was already claimed by another run, so
    # it dropped out before charging quota. The user is told nothing — except when
    # the holding run is parked on an approval, the one overlap they can clear.
    awaiting_approval = overlapped.awaiting_approval
    log.set_ns(
        "workflow",
        overlapped=True,
        lock_holder=overlapped.holder,
        outcome="overlapped_in_flight_run",
        holder_awaiting_approval=awaiting_approval,
    )
    log.warning(
        f"{LogTag.WORKER} Workflow fire overlapped an in-flight run — nothing executed",
        workflow_id=workflow_id,
        conversation_id=overlapped.conversation_id,
        lock_holder=overlapped.holder,
        holder_awaiting_approval=awaiting_approval,
    )
    # The skip belongs in history: without a row the user sees a scheduled workflow
    # that simply stopped producing runs.
    await record_skipped_execution(
        attempt,
        overlapped.user_id,
        trigger_type,
        end_reason=RunEndReason.OVERLAPPED,
        summary=OVERLAPPED_AWAITING_APPROVAL_SUMMARY if awaiting_approval else OVERLAPPED_SUMMARY,
        conversation_id=overlapped.conversation_id,
    )
    await _rearm_quietly(workflow_scheduler, workflow, trigger_type, workflow_id)
    return f"Workflow {workflow_id} did not run — overlapped an in-flight run"


async def _record_cut_off_fire(
    workflow: Workflow | None,
    workflow_id: str,
    execution_id: str | None,
    trigger_type: str | None,
) -> None:
    # The job timeout and a stopping worker cancel rather than raise, so this is the
    # only place such a fire gets closed (seen live: a stalled heal run stuck
    # reading "running" forever). Recorded failed and re-armed; caller re-raises.
    cut_off = (
        WorkflowFireInterrupted()
        if shutdown_requested().is_set()
        else WorkflowFireTimedOut(WORKER_JOB_TIMEOUT_SECONDS)
    )
    log.error(
        f"{LogTag.WORKER} Workflow fire cut off before it ended",
        workflow_id=workflow_id,
        error=str(cut_off),
        error_type=type(cut_off).__name__,
    )
    await _record_execution_failure(cut_off, workflow, workflow_id, execution_id)
    if workflow is not None:
        # Whatever the fire was replaying may have run its side effects
        # before the cut. Recorded as a failed run so the next fire heals
        # with that on record instead of replaying them again.
        await playbook_repository.record_run_outcome(
            workflow_id,
            workflow.owner_id,
            PlaybookRunOutcome(PlaybookRunStatus.FAILED, reason=str(cut_off)),
        )
    await _rearm_quietly(workflow_scheduler, workflow, trigger_type, workflow_id)


async def _retire_ownerless_workflow(workflow: Workflow, workflow_id: str) -> str:
    """Deactivate a workflow whose owner is not a user, so its schedule and triggers stop firing."""
    # A template has no owner and is never active, so there is nothing to turn off.
    if workflow.user_id is not None:
        await WorkflowService.deactivate_workflow(
            workflow_id, workflow.user_id, reason=DeactivationReason.OWNER_NOT_FOUND
        )
    return f"Workflow {workflow_id} retired: its owner is not a user"


async def _skip_asking_fire(
    workflow: Workflow, workflow_id: str, trigger_type: str
) -> _Refusal | None:
    """Skip a scheduled fire while the workflow's last run waits on the user's answer, or None.

    Any other fire (the event the question waited on, a run the user started) runs and, once
    it can start, closes the question: it is the answer, or a new run that replaces the one
    that asked.
    """
    if trigger_type != TriggerType.SCHEDULE.value:
        return None
    question = await open_question_of(workflow.owner_id, WaiterKind.WORKFLOW, workflow_id)
    if question is None:
        return None
    log.info(
        f"{LogTag.WORKER} Workflow skipped — its last run waits on the user's answer",
        workflow_id=workflow_id,
    )
    await _rearm_quietly(workflow_scheduler, workflow, trigger_type, workflow_id)
    return _Refusal(
        f"Workflow {workflow_id} skipped — waiting on the user's answer",
        RunEndReason.AWAITING_ANSWER,
        AWAITING_ANSWER_SUMMARY,
    )


async def _skip_unpaid_fire(
    scheduler: WorkflowScheduler,
    workflow: Workflow,
    workflow_id: str,
) -> _Refusal | None:
    """Skip a fire whose owner is not paid and deactivate the workflow. Returns the refusal, or None."""
    # The single choke point for every trigger path (schedule, manual,
    # integration) since each enqueues this same task. Deactivated with the
    # reason the subscription-restore path resumes, so it blocks once, not every tick.
    if await is_paid(workflow.owner_id):
        return None
    log.warning(
        f"{LogTag.WORKER} Workflow skipped — subscription required",
        workflow_id=workflow_id,
        user_id=workflow.user_id,
    )
    # Same event every HTTP/bot paywall block fires; skips rather than
    # raising via require_active_subscription, so the funnel can see it.
    # Explicit id: a worker has no request context for an implicit one.
    capture_paywall_block(workflow.owner_id, PAYWALL_FEATURE_WORKFLOW)
    # A stale job of a workflow already switched off must not overwrite why it is off:
    # SUBSCRIPTION_LAPSED would let the next activation turn it back on.
    if workflow.activated:
        await scheduler.pause_for_reason(workflow, DeactivationReason.SUBSCRIPTION_LAPSED)
    return _Refusal(
        f"Workflow {workflow_id} skipped — subscription required",
        RunEndReason.UNPAID,
        UNPAID_SUMMARY,
    )


async def _skip_dormant_owner_fire(
    scheduler: WorkflowScheduler,
    workflow: Workflow,
    workflow_id: str,
) -> _Refusal | None:
    """Skip a fire whose owner is dormant and pause the workflow until they are back, or None.

    The same rule as a tracked todo's: paused when it would next act, with the reason
    reactivate_user resumes. A workflow declared unpausable (the briefs) winds itself down.
    """
    if not behaviour_of(workflow.system_workflow_key).pausable:
        return None
    if await activity_status_of(workflow.owner_id) is not ActivityStatus.DORMANT:
        return None
    log.info(
        f"{LogTag.WORKER} Workflow skipped — owner dormant",
        workflow_id=workflow_id,
        user_id=workflow.user_id,
    )
    if workflow.activated:
        await scheduler.pause_for_reason(workflow, DeactivationReason.USER_DORMANT)
    return _Refusal(
        f"Workflow {workflow_id} skipped — owner dormant",
        RunEndReason.OWNER_DORMANT,
        OWNER_DORMANT_SUMMARY,
    )


async def execute_workflow_by_id(
    ctx: Mapping[str, object],
    workflow_id: str,
    context: dict[str, object] | None = None,
) -> str:
    """Execute a workflow by ID, as the agent, attributed to what fired it."""
    stamp = _FireStamp.model_validate(context or {})
    trigger_type = _derive_trigger_type(stamp)
    execution_id, earlier_tries = _execution_ids(ctx, stamp.execution_id)
    with analytics_context(_fire_analytics_context(trigger_type).acting_as(Actor.AGENT)):
        if earlier_tries:
            await _close_dead_tries(earlier_tries)
        if stamp.trigger_batch_key and (held := await _hold_for_quiet_hours(workflow_id, context)):
            return held
        return await _execute_workflow_fire(workflow_id, context, execution_id)


async def _record_refusal(
    refusal: _Refusal, workflow: Workflow, trigger_type: str, attempt: FireAttempt
) -> str:
    """Record the skipped run a refused fire leaves in history, and return what the job says."""
    if refusal.end_reason is not None:
        await record_skipped_execution(
            attempt,
            workflow.owner_id,
            trigger_type,
            end_reason=refusal.end_reason,
            summary=refusal.summary,
        )
    return refusal.message


async def _record_charge_refusal(
    refused: RateLimitExceededException,
    workflow: Workflow,
    trigger_type: str,
    attempt: FireAttempt,
) -> None:
    """Record the skipped run of a fire its owner's run quota or cost budget refused.

    Best-effort like the failure close: the refusal itself is already on the wide event.
    """
    over_budget = isinstance(refused, CostBudgetExceededException)
    try:
        await record_skipped_execution(
            attempt,
            workflow.owner_id,
            trigger_type,
            end_reason=RunEndReason.COST_BUDGET if over_budget else RunEndReason.QUOTA_EXHAUSTED,
            summary=COST_BUDGET_SUMMARY if over_budget else QUOTA_EXHAUSTED_SUMMARY,
        )
    except Exception as e:
        log.warning(
            f"{LogTag.WORKER} Could not record the refused fire as a skipped run",
            workflow_id=attempt.workflow_id,
            error=str(e)[:_ERROR_EXCERPT_CHARS],
            error_type=type(e).__name__,
        )


class _JobTry(BaseModel):
    """The ARQ job a fire runs in: every try of one job shares its id and enqueue time."""

    job_id: str
    job_try: int
    enqueue_time: datetime


def _execution_ids(ctx: Mapping[str, object], given: str | None) -> tuple[str | None, list[str]]:
    """Return the execution id this try runs under, and those the job's earlier tries ran under.

    given is the id a manual run was started with; a fire outside any job has no earlier try.
    """
    if "job_id" not in ctx:
        return given, []
    job = _JobTry.model_validate(ctx)
    tries = [
        given
        if attempt == 1 and given
        else execution_id_for_try(job.job_id, job.enqueue_time, attempt)
        for attempt in range(1, job.job_try + 1)
    ]
    return tries[-1], tries[:-1]


@unit_of_work
async def _close_dead_tries(execution_ids: list[str]) -> None:
    """Close the runs earlier tries of this job left running: their worker stopped mid-run.

    Recorded like a run cut off at its timeout, so this try heals with their side effects on record.
    """
    interrupted = str(WorkflowFireInterrupted())
    for run in await workflow_executions_repository.close_interrupted(execution_ids, interrupted):
        log.warning(
            f"{LogTag.WORKER} Closed a run its worker left running",
            workflow_id=run.workflow_id,
            execution_id=run.execution_id,
            error_type=WorkflowFireInterrupted.__name__,
        )
        await playbook_repository.record_run_outcome(
            run.workflow_id,
            run.user_id,
            PlaybookRunOutcome(PlaybookRunStatus.FAILED, reason=interrupted),
        )


async def _hold_for_quiet_hours(workflow_id: str, context: dict[str, object] | None) -> str | None:
    """Move a batch drain due inside the user's quiet hours to their end; None when it runs now.

    No batch holds an urgent event, so a gated one never drains inside them. Held
    before the fire starts, it owes no refill: the drain at their end takes it all.
    """
    workflow = await workflow_scheduler.get_task(workflow_id)
    hold = await quiet_hours_hold(workflow.gate, workflow.owner_id) if workflow else None
    if hold is None or not await hold_trigger_batch(workflow_id, hold.until, context or {}):
        return None
    log.set(workflow_id=workflow_id)
    log.set_ns("workflow", outcome="held_for_quiet_hours", held_until=hold.until.isoformat())
    return f"Workflow {workflow_id} held until the user's quiet hours end"


def _fire_analytics_context(trigger_type: str) -> AnalyticsContext:
    """Return what started a fire: its schedule, its integration, or the request the job carried."""
    if trigger_type == TriggerType.SCHEDULE.value:
        return worker_context(Trigger.SCHEDULE)
    if trigger_type == TriggerType.INTEGRATION.value:
        return worker_context(Trigger.INTEGRATION_TRIGGER)
    return current_analytics_context()


def _count_scheduled_fire(trigger_type: str, outcome: ScheduledTaskOutcome) -> None:
    # A manual or integration fire is no scheduled task; the reminder scheduler counts its own.
    if trigger_type == TriggerType.SCHEDULE.value:
        observe_scheduled_fire(ScheduledTaskKind.WORKFLOW, outcome)


async def _charge_fire(workflow: Workflow) -> None:
    """Refuse a fire over its owner's cost budget or run quota, before it takes a record or an event.

    The except branch notifies and re-arms the next occurrence, so a recurring workflow resumes
    after the reset. A system pipeline is not a workflow run, so it spends no quota.
    """
    await enforce_cost_budget(workflow.owner_id, feature_key=_RUN_FEATURE)
    if _system_run_of(workflow) is None:
        await enforce_tiered_limit(workflow.owner_id, _RUN_FEATURE)


async def _note_failed_fire(
    error: Exception,
    workflow: Workflow | None,
    trigger_type: str,
    attempt: FireAttempt,
    *,
    ran: bool,
) -> None:
    """Log why a fire failed and count it; a quota refusal before the run is a skipped run instead.

    Called from the fire's except block, so log.exception carries the fire's own traceback.
    """
    cause = _unwrapped(error)
    if stopped_by_user(error):
        log.info(
            f"{LogTag.WORKER} Workflow stopped by the user",
            workflow_id=attempt.workflow_id,
            reason=str(cause),
        )
        _count_scheduled_fire(trigger_type, ScheduledTaskOutcome.STOPPED)
        return
    if not isinstance(cause, RateLimitExceededException):
        log.exception(
            f"{LogTag.WORKER} Error executing workflow",
            workflow_id=attempt.workflow_id,
            error=str(cause),
            error_type=type(cause).__name__,
        )
        _count_scheduled_fire(trigger_type, ScheduledTaskOutcome.FAILED)
        return
    # The plan's run quota or cost budget: an expected outcome, not a worker failure, so a
    # WARNING keeps it off the ARQ failed-task alert.
    log.warning(
        f"{LogTag.WORKER} Workflow skipped — rate limit exceeded",
        workflow_id=attempt.workflow_id,
        error=str(cause),
        error_type=type(cause).__name__,
    )
    # Refused by _charge_fire, before the fire had a record: it never ran.
    if not ran and workflow is not None:
        await _record_charge_refusal(cause, workflow, trigger_type, attempt)


@unit_of_work
async def _open_execution(
    workflow: Workflow,
    workflow_id: str,
    trigger_type: str,
    *,
    execution_id: str | None,
    scheduled_for: datetime | None,
    answered_by_event: bool,
) -> WorkflowExecution:
    """Close the question this fire answers and create its execution record, together."""
    await take_question_of(
        workflow.owner_id,
        WaiterKind.WORKFLOW,
        workflow_id,
        "event" if answered_by_event else "new_run",
    )
    # Created before running, so the fire's failure handler can reference it.
    execution = await create_execution(
        workflow_id=workflow_id,
        user_id=workflow.owner_id,
        trigger_type=trigger_type,
        execution_id=execution_id,
        run_mode=RunMode.SYSTEM if _system_run_of(workflow) else RunMode.AGENT,
        scheduled_for=scheduled_for,
    )
    continue_as(run_key(execution.execution_id))
    return execution


async def _execute_workflow_fire(
    workflow_id: str, context: dict[str, object] | None, fire_execution_id: str | None
) -> str:
    """Execute a workflow by ID with proper execution count tracking."""
    actual_fire_utc = datetime.now(UTC)
    log.set(workflow_id=workflow_id, actual_fire_utc=actual_fire_utc.isoformat())
    log.info(f"{LogTag.WORKER} Processing workflow execution", workflow_id=workflow_id)

    workflow = None
    execution_id = None
    # Resolved before the try so the finally's refill check can see it on
    # every exit path.
    stamp = _FireStamp.model_validate(context or {})
    batch_key = stamp.trigger_batch_key
    # Derived from the context alone, and hoisted out of the try so the overlap
    # handler — which mints its own execution record — can name the fire's kind.
    trigger_type = _derive_trigger_type(stamp)
    attempt = FireAttempt(
        workflow_id, fire_execution_id, parse_occurrence_stamp(stamp.scheduled_for, workflow_id)
    )
    # The events this fire took from its batch, owed back if it fails.
    taken = TakenBatch()
    # This fire's admission to its conversation, given back on every exit path; None until taken.
    admission: _Admission | None = None

    try:
        # Process-wide singleton, initialized once by init_workflow_service(). A
        # per-job instance opened its own ARQ Redis pool each execution and closed
        # it in `finally` — thousands of churns an hour drove the worker into OOM kills.
        workflow = await workflow_scheduler.get_task(workflow_id)

        if not workflow:
            return f"Workflow {workflow_id} not found"

        # Before every gate: a paywall or onboarding check on a non-user is
        # itself a run as that non-user (the paywall even emits for it).
        try:
            owner = await require_owner(workflow.user_id)
        except OwnerNotFoundError as missing:
            log.error(
                f"{LogTag.WORKER} Workflow owner is not a user; deactivating it",
                workflow_id=workflow_id,
                user_id=workflow.user_id,
                error=str(missing),
            )
            return await _retire_ownerless_workflow(workflow, workflow_id)

        # Coalesced trigger events live in Redis keyed by batch_key, not the job
        # payload, so concurrent enqueues dedup to one job. Drained only after the
        # gates below, so a rejected run leaves the buffer intact for a later one.

        log.set(
            workflow=WorkflowContext(
                id=workflow_id,
                trigger_type=trigger_type,
                steps_count=len(workflow.steps),
            )
        )

        if await is_being_deleted(workflow.owner_id):
            await _rearm_quietly(workflow_scheduler, workflow, trigger_type, workflow_id)
            return f"Workflow {workflow_id} skipped — its owner's account is being deleted"

        # The paid and dormant-owner gates run first and short-circuit admission, so a
        # withheld fire never claims its scheduled occurrence.
        refusal = (
            await _skip_unpaid_fire(workflow_scheduler, workflow, workflow_id)
            or await _skip_dormant_owner_fire(workflow_scheduler, workflow, workflow_id)
            or await _admit_fire(
                workflow, workflow_id, trigger_type, attempt.scheduled_for, actual_fire_utc
            )
            or await _skip_asking_fire(workflow, workflow_id, trigger_type)
        )
        if refusal:
            return await _record_refusal(refusal, workflow, trigger_type, attempt)

        # Admitted before the cost wall, quota charge and batch drain: a fire that
        # overlaps an in-flight run must not spend quota on a run that never
        # happens, nor consume read-and-deleted trigger events it would then lose.
        admission = await _admit_fire_to_conversation(workflow, workflow_id)

        await _charge_fire(workflow)

        # Every gate passed — take the batch.
        context, skip_reason, taken = await _drain_trigger_events(batch_key, context, workflow_id)
        if skip_reason:
            return skip_reason
        # Past every gate, so a refused fire leaves the question for a later one to answer. A
        # scheduled fire gets here only with none open (_skip_asking_fire), so it closes nothing.
        execution = await _open_execution(
            workflow,
            workflow_id,
            trigger_type,
            execution_id=fire_execution_id,
            scheduled_for=attempt.scheduled_for,
            answered_by_event=stamp.wait_met is not None,
        )
        execution_id = execution.execution_id

        fire = _Fire(
            workflow=workflow,
            workflow_id=workflow_id,
            context=context or {},
            user=owner,
            execution_id=execution_id,
            quiet_hours=stamp.quiet_hours,
        )
        result = await _run_and_record_success(fire, trigger_type, execution_id)
        _count_scheduled_fire(trigger_type, ScheduledTaskOutcome.OK)
        return result

    except WorkflowFireOverlapped as never_ran:
        # Recorded on the wide event from the block that caught it; the helper
        # below is bookkeeping only. Neither is a failure to alert on.
        log.warning(
            f"{LogTag.WORKER} Workflow fire did not run",
            workflow_id=workflow_id,
            reason=str(never_ran),
            error_type=type(never_ran).__name__,
        )
        return await _record_overlapped_fire(
            never_ran, workflow, workflow_id, trigger_type, attempt
        )
    except asyncio.CancelledError:
        _count_scheduled_fire(trigger_type, ScheduledTaskOutcome.FAILED)
        await _record_cut_off_fire(workflow, workflow_id, execution_id, stamp.trigger_type)
        raise
    except Exception as e:
        await _note_failed_fire(e, workflow, trigger_type, attempt, ran=execution_id is not None)
        if workflow is not None:
            await give_back_unhandled_events(workflow, taken, execution_id, e)
        return await _record_run_failure(e, workflow, workflow_id, execution_id, stamp.trigger_type)
    finally:
        await _give_back_admission(admission)
        await _reschedule_refill_safe(workflow, workflow_id, batch_key, context)


def _in_run_timezone(workflow: Workflow, owner: AuthenticatedUser) -> AuthenticatedUser:
    """Return the owner carrying the zone a workflow run executes in.

    No request header here (ARQ worker): prefer the real profile zone, then
    the workflow's own schedule zone, then UTC, so a missing or poisoned
    profile doesn't silently run hours off. Both run paths read the zone off
    user_data.timezone.
    """
    # Both are ValidTimezone, already canonical, so "UTC" is the one spelling of UTC.
    profile_tz = owner.timezone
    resolved_tz = Timezone.parse_strict(
        profile_tz if profile_tz and profile_tz != "UTC" else workflow.trigger_config.timezone
    )
    if resolved_tz.is_utc:
        log.warning(
            f"{LogTag.WORKER} Workflow agent time falling back to UTC; "
            "no real user/schedule timezone",
            workflow_id=workflow.id,
            user_id=owner.user_id,
        )
    log.set(workflow_agent_timezone=resolved_tz.value)
    return owner.with_timezone(resolved_tz.value)


def _workflow_run(
    workflow: Workflow,
    run_user: AuthenticatedUser,
    context: Mapping[str, object],
    execution_id: str,
) -> WorkflowRun:
    """Build what a fire runs, for either run path; run_user is already in the run's zone."""
    return WorkflowRun(
        workflow=build_selected_workflow_data(workflow),
        execution_id=execution_id,
        timezone=run_user.timezone or Timezone.utc().value,
        # A caller firing this for something quieter lowers the default through the context.
        trigger=WorkflowTriggerContext.model_validate(
            {
                "workflow_delivery": workflow.delivery,
                **context,
                "workflow_id": workflow.id,
            }
        ),
        attribution=current_analytics_context().attribution,
    )


async def _log_fire(
    workflow: Workflow, user_id: str, run: WorkflowRun, *, replayed: bool
) -> OpenedConversation:
    """Log the fire, the workflow card its conversation shows on either run path; the first fire opens it.

    A replayed fire is the replay's cause and wakes no step, under its own id so an agent
    run finishing the same fire logs its own. EntryRejected while another fire or work runs here.
    """
    entry_id = f"workflow:{run.execution_id}"
    fired = WorkflowFired(
        id=f"{entry_id}:replay" if replayed else entry_id, run=run, replayed=replayed
    )
    return await log_in_workflow_conversation(workflow, user_id, fired)


# Deliberately NOT decorated with tiered_rate_limit: a replay that falls back
# to the agent path (which carries it) would bill twice for one result. The
# caller charges the successful-replay case explicitly; actual use is metered separately.
async def execute_workflow_as_playbook(
    workflow: Workflow,
    user: AuthenticatedUser,
    context: dict[str, object],
    playbook: PlaybookDocument,
    *,
    execution_id: str,
) -> tuple[str, PlaybookRunResult]:
    """Replay the workflow's playbook in its conversation as exclusive logged work; return the conversation and report.

    Its fire leads it, the same workflow card an agent run shows. Nothing else runs beside it
    there, a Stop cancels it before its next call, and its WorkFinished carries the cards of
    the calls that ran. A stopped or failed replay comes back with ok=False. Raises
    PlaybookReplayRefused when the log will not start it.
    """
    user_id = user.user_id
    user_data = _in_run_timezone(workflow, user)
    try:
        conversation_id, fired = await _log_fire(
            workflow,
            user_id,
            _workflow_run(workflow, user_data, context, execution_id),
            replayed=True,
        )
    except EntryRejected as refused:
        raise PlaybookReplayRefused(workflow.id) from refused
    task_id = f"{PLAYBOOK_REPLAY_STREAM_ID_PREFIX}{uuid4().hex}"
    # Caused by its fire, so a Stop logged after the fire refuses the replay before any call.
    if not await record_work_carried(
        conversation_id, user_id, task_id, fired.appended.logged, detached=True, exclusive=True
    ):
        raise PlaybookReplayRefused(workflow.id)
    alive = await keep_alive(conversation_id, build_lock_value(None, task_id))
    result: PlaybookRunResult | None = None
    try:
        result = await run_playbook(
            playbook,
            user=PlaybookUser(
                email=user_data.email or "",
                name=user_data.name or "",
                timezone=user_data.timezone or Timezone.utc().value,
            ),
            conversation_id=conversation_id,
            stream_id=task_id,
            fire=ReplayFire(trigger=context, instructions=workflow.prompt),
        )
        return conversation_id, result
    finally:
        await finish_while_alive(
            alive, _finish_replay_work(conversation_id, user_id, task_id, playbook, result)
        )


async def _finish_replay_work(
    conversation_id: str,
    user_id: str,
    task_id: str,
    playbook: PlaybookDocument,
    result: PlaybookRunResult | None,
) -> None:
    """Log the replay's end with the cards of its calls; None is a replay that raised.

    Its report stays empty: a delivered result reaches the user as the fire's Notice, and an
    undelivered one is finished by the agent run, so the finish itself holds nothing for anyone.
    """
    if result is None:
        outcome, trace = WorkOutcome.FAILED, []
    else:
        outcome = WorkOutcome.CANCELLED if result.stopped else WorkOutcome.DONE
        if not result.ok and not result.stopped:
            outcome = WorkOutcome.FAILED
        trace = result.trace
    cards = await build_playbook_tool_data(trace, user_id, playbook)
    await record_work_finished(
        conversation_id,
        user_id,
        task_id,
        outcome,
        WorkReport(text="", tool_data=cards, nothing_for_user=True),
    )


async def _run_trace(record_id: str, workflow_id: str) -> list[RecordedCall]:
    """Return the finished run's record; one that cannot be read is logged, the run still done."""
    try:
        return await read_run_record(record_id)
    except Exception as exc:
        # The work already happened: failing the execution would misreport it.
        log.error(
            f"{LogTag.WORKER} workflow run record could not be read",
            workflow_id=workflow_id,
            error_type=type(exc).__name__,
            exc_info=True,
        )
        return []


async def execute_workflow_as_chat(
    workflow: Workflow,
    user: AuthenticatedUser,
    context: dict[str, object],
    *,
    execution_id: str,
    replayed: Sequence[RecordedCall] = (),
    close: FireClose = AGENT_CLOSE,
) -> tuple[str, list[RecordedCall]]:
    """Fire the workflow into its conversation, wait for the step to answer it, and deliver the answer.

    Returns the conversation id and the run's record (keyed by execution_id), which
    opens with replayed (a stopped replay's calls this fire) so the agent can freeze
    them. WorkflowTurnFailed when
    the turn or the work it handed off did not complete.
    """
    user_id = user.user_id
    # The step answering the fire starts it from clean threads (RuntimeEffects.reset_workflow_threads).
    await seed_run_record(execution_id, replayed)
    ports = runtime_ports()
    run = _workflow_run(workflow, _in_run_timezone(workflow, user), context, execution_id)
    conversation_id, fired = await _log_fire(workflow, user_id, run, replayed=False)
    try:
        outcome = await await_outcome(
            ports.log,
            conversation_id,
            user_id,
            fired.appended.logged,
            BACKGROUND_EXECUTOR_WAIT_TIMEOUT,
        )
    except (TimeoutError, asyncio.CancelledError) as ended:
        if isinstance(ended, asyncio.CancelledError) and not shutdown_requested().is_set():
            raise
        stamp = _FireStamp.model_validate(context)
        # Never a Stop: at its time slot's end or a deploy the run pauses and resumes in a fresh job,
        # so the wait does too.
        await _hand_fire_wait_to_job(
            FireWait(
                workflow_id=workflow.id,
                user_id=user_id,
                execution_id=execution_id,
                conversation_id=conversation_id,
                fired=fired.appended.logged,
                run=run,
                trigger_type=_derive_trigger_type(stamp),
                close=close,
                trigger_batch_key=stamp.trigger_batch_key,
            )
        )
        raise WorkflowRunContinues(f"execution {execution_id} continues in a later job") from None
    return conversation_id, await _finish_chat_fire(
        workflow, execution_id, conversation_id, run, outcome
    )


async def _finish_chat_fire(
    workflow: Workflow,
    execution_id: str,
    conversation_id: str,
    run: WorkflowRun,
    outcome: EntryOutcome,
) -> list[RecordedCall]:
    """Deliver what the fire's run settled to and return its record; WorkflowTurnFailed when it failed."""
    trace = await _run_trace(execution_id, workflow.id)
    if outcome.failure is not None:
        raise WorkflowTurnFailed(
            f"the workflow's run did not complete: {outcome.failure}",
            conversation_id=conversation_id,
            trace=trace,
            stopped=outcome.stopped,
        )
    if outcome.text:
        await _notify_run_finished(
            workflow,
            execution_id,
            conversation_id,
            outcome.text,
            delivery=run.trigger.workflow_delivery,
            broke_through=isinstance(run.trigger.quiet_hours, QuietHoursBypass),
        )
    return trace


class FireWait(BaseModel):
    """A chat fire whose run outlived its job's wait: what the job waiting on it next needs."""

    workflow_id: str
    user_id: str
    execution_id: str
    conversation_id: str
    fired: LoggedEntry
    run: WorkflowRun
    trigger_type: str
    #: How the fire closes its execution once its run finishes.
    close: FireClose = AGENT_CLOSE
    #: The batch the fire's events came from, owed them back if its run fails.
    trigger_batch_key: str | None = None


async def _hand_fire_wait_to_job(wait: FireWait) -> None:
    await enqueue_worker_job(await RedisPoolManager.get_pool(), CONTINUE_WORKFLOW_FIRE_TASK, wait)
    log.set_ns("workflow_fire", continues="in a later job")


async def continue_workflow_fire(
    ctx: Mapping[str, object],  # noqa: ARG001 -- ARQ injects ctx positionally into every registered task
    wait: FireWait,
) -> str:
    """Wait on a fire whose run outlived its first job, then close it out as that job would have.

    A run still going when this wait ends hands the wait to the next job; its cost wall stops it.
    """
    log.set(workflow=WorkflowContext(id=wait.workflow_id, execution_id=wait.execution_id))
    workflow = await workflow_scheduler.get_task(wait.workflow_id)
    if workflow is None:
        return f"Workflow {wait.workflow_id} gone; its continued fire is dropped"
    try:
        outcome = await await_outcome(
            runtime_ports().log,
            wait.conversation_id,
            wait.user_id,
            wait.fired,
            BACKGROUND_EXECUTOR_WAIT_TIMEOUT,
        )
    except TimeoutError as still_running:
        log.warning(
            f"{LogTag.WORKER} Continued workflow fire still running; wait handed on",
            workflow_id=wait.workflow_id,
            error_type=type(still_running).__name__,
        )
        await _hand_fire_wait_to_job(wait)
        return f"Workflow {wait.workflow_id} still running; wait handed on"
    try:
        trace = await _finish_chat_fire(
            workflow, wait.execution_id, wait.conversation_id, wait.run, outcome
        )
    except WorkflowTurnFailed as failed:
        if failed.stopped:
            log.info(
                f"{LogTag.WORKER} Continued workflow stopped by the user",
                workflow_id=wait.workflow_id,
            )
        else:
            log.warning(
                f"{LogTag.WORKER} Continued workflow fire failed",
                workflow_id=wait.workflow_id,
                error=str(failed),
                error_type=type(failed).__name__,
            )
        await _record_execution_failure(
            failed, workflow, wait.workflow_id, wait.execution_id, record=failed
        )
        if batch_key := wait.trigger_batch_key:
            taken = TakenBatch.model_validate({**wait.run.trigger.trigger_data, "key": batch_key})
            await give_back_unhandled_events(workflow, taken, wait.execution_id, failed)
            await _reschedule_refill_safe(
                workflow,
                wait.workflow_id,
                batch_key,
                {"trigger_type": wait.trigger_type, "trigger_batch_key": batch_key},
            )
        ended = "stopped by the user" if failed.stopped else "failed"
        return f"Workflow {wait.workflow_id} {ended} after continuing"
    await _record_success(
        workflow,
        wait.workflow_id,
        wait.trigger_type,
        wait.execution_id,
        _RunClosed(
            wait.conversation_id,
            trace,
            _with_quiet_hours(wait.close.summary, wait.run.trigger.quiet_hours),
            wait.close,
        ),
    )
    await note_events_handled(wait.trigger_batch_key)
    return f"Workflow {wait.workflow_id} executed successfully after continuing"


async def regenerate_workflow_steps(
    ctx: Mapping[str, object],  # noqa: ARG001 -- framework contract
    workflow_id: str,
    user_id: str,
    regeneration_reason: str,
    force_different_tools: bool = True,
) -> Outcome:
    """Regenerate workflow steps for an existing workflow."""
    log.set(workflow_id=workflow_id, user_id=user_id, user={"id": user_id})
    log.info(
        f"{LogTag.WORKER} Regenerating workflow steps",
        workflow_id=workflow_id,
        user_id=user_id,
        reason=regeneration_reason,
    )

    # Import here to avoid circular imports
    from app.services.workflow.service import WorkflowService  # noqa: PLC0415 -- cycle

    # Regenerate steps using the service method (without background queue)
    await WorkflowService.regenerate_workflow_steps(
        workflow_id,
        user_id,
        regeneration_reason,
        force_different_tools,
    )

    log.info(f"{LogTag.WORKER} Successfully regenerated workflow steps", workflow_id=workflow_id)
    return done()


async def generate_workflow_steps(
    ctx: Mapping[str, object],  # noqa: ARG001 -- ARQ injects ctx positionally into every registered task
    workflow_id: str,
    user_id: str,
) -> Outcome:
    """Generate workflow steps, broadcasting a WebSocket event on completion for todo workflows."""
    log.set(workflow_id=workflow_id, user_id=user_id)
    # Import here to avoid circular imports
    from app.services.workflow.service import WorkflowService  # noqa: PLC0415 -- cycle

    # Generate steps using the service method
    await WorkflowService._generate_workflow_steps(workflow_id, user_id)

    # Fetch the updated workflow to get the generated steps
    updated_workflow = await WorkflowService.get_workflow(workflow_id, user_id)

    if updated_workflow:
        log.set(
            workflow=WorkflowContext(
                id=workflow_id,
                steps_count=len(updated_workflow.steps),
            )
        )

    # If this is a todo workflow, send WebSocket event
    if updated_workflow and updated_workflow.is_todo_workflow and updated_workflow.source_todo_id:
        try:
            websocket_manager = get_websocket_manager()
            await websocket_manager.broadcast_to_user(
                user_id,
                {
                    "type": "workflow.generated",
                    "todo_id": updated_workflow.source_todo_id,
                    "workflow": updated_workflow.model_dump(mode="json"),
                },
            )
            log.set(websocket_broadcast_success=True)
        except Exception as ws_error:
            log.set(websocket_broadcast_success=False)
            log.warning(
                f"{LogTag.WORKER} Failed to send WebSocket event",
                error_type=type(ws_error).__name__,
                error=str(ws_error),
                workflow_id=workflow_id,
                user_id=user_id,
            )

    log.info(f"{LogTag.WORKER} Successfully generated workflow steps", workflow_id=workflow_id)
    if updated_workflow is None:
        return nothing(Why.NOT_FOR_GAIA)
    if updated_workflow.error_message:
        return failed(Why.MODEL_FAILED, updated_workflow.error_message)
    return done(steps=len(updated_workflow.steps))
