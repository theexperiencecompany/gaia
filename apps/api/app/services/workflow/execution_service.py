"""
Workflow Execution Service.

Service functions for tracking workflow execution history.
"""

from datetime import UTC, datetime
from hashlib import sha256
from typing import Unpack
from uuid import uuid4

from app.constants.log_tags import LogTag
from app.db.repositories.workflow_executions import workflow_executions_repository
from app.models.workflow_execution_models import (
    FireAttempt,
    RecordedCall,
    RunCompletion,
    RunEndReason,
    RunMode,
    WorkflowExecution,
    WorkflowExecutionDocument,
    WorkflowExecutionsResponse,
    WorkflowExecutionStatus,
)
from app.models.workflow_models import TriggerType
from app.services.workflow.run_trace import render_last_run
from shared.py.wide_events import log


class WorkflowFireTimedOut(Exception):
    """A fire the worker cut off at its job timeout; whatever it had started may still finish."""

    def __init__(self, limit_seconds: int) -> None:
        super().__init__(
            f"This run was stopped after {limit_seconds // 60} minutes, the most one run may "
            "take. Anything it had started may still finish on its own; the next scheduled "
            "run is unaffected."
        )
        self.limit_seconds = limit_seconds


class WorkflowFireInterrupted(Exception):
    """A try of a fire whose worker stopped mid-run, closed by a later try of the same job."""

    def __init__(self) -> None:
        super().__init__(
            "This run stopped partway because the server running it restarted. Anything it "
            "had started before then may already have happened."
        )


class WorkflowRunContinues(Exception):
    """The fire's agent run outlived this job's wait: a continuation job waits on and closes the fire."""


class WorkflowFireOverlapped(Exception):
    """A fire that found this workflow's conversation already busy when it asked for admission.

    A workflow owns one conversation across all runs. The overlapped fire is dropped
    before it spends anything, not handed over: the run in flight delivers the
    workflow's one result, and this fire is neither a success to record nor a
    failure to notify. holder names what is in flight, for the record and the log;
    awaiting_approval says the log has that work waiting on the user's decision.
    """

    def __init__(
        self, *, user_id: str, conversation_id: str | None, holder: str, awaiting_approval: bool
    ) -> None:
        super().__init__(
            f"Workflow fire overlapped an in-flight run of the same workflow (holder: {holder})"
        )
        self.user_id = user_id
        self.conversation_id = conversation_id
        self.holder = holder
        self.awaiting_approval = awaiting_approval


class PlaybookReplayRefused(Exception):
    """The conversation log refused to start a replay: other work or a fire got there after admission."""

    def __init__(self, workflow_id: str) -> None:
        super().__init__(
            f"workflow {workflow_id}'s conversation refused the replay: other work runs there"
        )


class WorkflowRunFailed(Exception):
    """A fire that failed after it had already done something on record.

    The calls in trace are side effects that happened; if the record of
    this fire does not carry them, the next fire reads an empty history and
    repeats them.
    """

    def __init__(self, message: str, *, conversation_id: str, trace: list[RecordedCall]) -> None:
        super().__init__(message)
        self.conversation_id = conversation_id
        self.trace = trace


class PlaybookFallbackFailed(WorkflowRunFailed):
    """A fire that failed AFTER its playbook replay had already run some steps.

    Wraps the real failure rather than replacing it, so the caller's
    bookkeeping (rate-limit and budget classification, the user notification)
    still sees the error that actually occurred.
    """

    def __init__(
        self, cause: Exception, *, conversation_id: str, trace: list[RecordedCall]
    ) -> None:
        super().__init__(str(cause), conversation_id=conversation_id, trace=trace)
        self.cause = cause


class WorkflowTurnFailed(WorkflowRunFailed):
    """The workflow's turn, or the work it handed off, ended without carrying the run out.

    Failed, stopped, or lost: recording it as a successful run would say the workflow ran
    when it did not. The user is told, except of their own Stop, which GAIA already confirmed.
    """

    def __init__(
        self,
        message: str,
        *,
        conversation_id: str,
        trace: list[RecordedCall],
        stopped: bool = False,
    ) -> None:
        super().__init__(message, conversation_id=conversation_id, trace=trace)
        #: The user's Stop ended it, so nothing may run it again.
        self.stopped = stopped


_EXECUTION_ID_PREFIX = "exec_"
_EXECUTION_ID_HEX = 12


def new_execution_id() -> str:
    """Mint a workflow execution id: once per fire, by whoever starts it."""
    return f"{_EXECUTION_ID_PREFIX}{uuid4().hex[:_EXECUTION_ID_HEX]}"


def execution_id_for_try(job_id: str, enqueued_at: datetime, job_try: int) -> str:
    """Derive the execution id one try of a queued fire runs under, so a later try can find its run."""
    digest = sha256(f"{job_id}:{enqueued_at.isoformat()}:{job_try}".encode()).hexdigest()
    return f"{_EXECUTION_ID_PREFIX}{digest[:_EXECUTION_ID_HEX]}"


def stopped_by_user(ended: BaseException) -> bool:
    """Whether the user's own Stop ended the run, in the agent run that took over a replay too."""
    cause = ended.cause if isinstance(ended, PlaybookFallbackFailed) else ended
    return isinstance(cause, WorkflowTurnFailed) and cause.stopped


def end_reason_of(error: BaseException) -> RunEndReason:
    """Classify why an unfinished run ended; a failure no rule names is the agent's."""
    if stopped_by_user(error):
        return RunEndReason.STOPPED_BY_USER
    if isinstance(error, WorkflowFireTimedOut):
        return RunEndReason.TIMED_OUT
    if isinstance(error, WorkflowFireInterrupted):
        return RunEndReason.INTERRUPTED
    if isinstance(error, PlaybookFallbackFailed):
        return RunEndReason.PLAYBOOK_FALLBACK_FAILED
    return RunEndReason.AGENT_ERROR


async def create_execution(
    workflow_id: str,
    user_id: str,
    trigger_type: str = "manual",
    execution_id: str | None = None,
    run_mode: RunMode = RunMode.AGENT,
    scheduled_for: datetime | None = None,
) -> WorkflowExecution:
    """Create a workflow execution record with status "running", under the id the fire was started with.

    Args:
        trigger_type: a TriggerType value.
        run_mode: system for a pipeline; an agent run until the playbook check picks a path.
        scheduled_for: the schedule occurrence the fire was armed for.
    """
    execution = await workflow_executions_repository.create(
        WorkflowExecutionDocument(
            execution_id=execution_id or new_execution_id(),
            workflow_id=workflow_id,
            user_id=user_id,
            status="running",
            started_at=datetime.now(UTC),
            trigger_type=TriggerType(trigger_type),
            run_mode=run_mode,
            scheduled_for=scheduled_for,
        )
    )
    # set_ns, not set(workflow=...): the caller already stamped the namespace with
    # trigger_type/steps_count, and a whole-dict set replaces it rather than merging.
    log.set_ns(
        "workflow",
        id=workflow_id,
        status="running",
        execution_id=execution.execution_id,
        trigger_type=trigger_type,
    )
    log.info(
        f"{LogTag.WORKFLOW} Created execution for workflow",
        execution_id=execution.execution_id,
        workflow_id=workflow_id,
    )

    return execution


async def record_skipped_execution(
    attempt: FireAttempt,
    user_id: str,
    trigger_type: str,
    *,
    end_reason: RunEndReason,
    summary: str,
    conversation_id: str | None = None,
) -> None:
    """Record a fire that never ran, so run history shows it and why instead of a silent gap.

    Written once, already closed, under the fire's execution id: a later write of the same
    try finds it on record and adds nothing.
    """
    now = datetime.now(UTC)
    await workflow_executions_repository.record_skipped(
        WorkflowExecutionDocument(
            execution_id=attempt.execution_id or new_execution_id(),
            workflow_id=attempt.workflow_id,
            user_id=user_id,
            status="skipped",
            end_reason=end_reason,
            started_at=now,
            completed_at=now,
            trigger_type=TriggerType(trigger_type),
            conversation_id=conversation_id,
            summary=summary,
            scheduled_for=attempt.scheduled_for,
        )
    )


async def complete_execution(
    execution_id: str, status: WorkflowExecutionStatus, **completion: Unpack[RunCompletion]
) -> bool:
    """Update an execution record on completion; the trace is what the next run reads as history."""
    updated = await workflow_executions_repository.complete(
        execution_id, status=status, **completion
    )
    if updated is None:
        log.warning(
            f"{LogTag.WORKFLOW} Execution not found for completion",
            execution_id=execution_id,
            conversation_id=completion.get("conversation_id"),
        )
        return False

    duration_seconds = updated.duration_seconds
    duration_ms = int(duration_seconds * 1000) if duration_seconds is not None else None
    # set_ns, not set(workflow=...): a whole-dict set here erased trigger_type from
    # 34,247 of 34,413 production workflow fires (last namespace write of the run).
    log.set_ns(
        "workflow",
        id=updated.workflow_id,
        status=status,
        execution_id=execution_id,
        duration_ms=duration_ms,
    )
    log.info(
        f"{LogTag.WORKFLOW} Completed execution",
        execution_id=execution_id,
        status=status,
        duration_seconds=duration_seconds,
    )

    return True


async def get_last_run_brief(workflow_id: str, user_id: str) -> str:
    """Return the previous run's recorded trace, rendered for the next run's executor brief.

    Empty on a first run or before the trace existed. Never raises: a lookup
    failure costs the run its history, not the run itself.
    """
    try:
        recent = await workflow_executions_repository.find_recent_with_trace(
            workflow_id, user_id, limit=1
        )
    except Exception as e:
        log.warning(
            f"{LogTag.WORKFLOW} get_last_run_brief: lookup failed; the run proceeds without it",
            workflow_id=workflow_id,
            error=str(e),
            error_type=type(e).__name__,
        )
        return ""
    return render_last_run(recent[0]) if recent else ""


async def get_workflow_executions(
    workflow_id: str,
    user_id: str,
    limit: int = 10,
    offset: int = 0,
) -> WorkflowExecutionsResponse:
    """Get paginated execution history for a workflow."""
    executions, total = await workflow_executions_repository.list_for_workflow(
        workflow_id, user_id, limit=limit, offset=offset
    )
    has_more = offset + len(executions) < total

    return WorkflowExecutionsResponse(
        executions=list(executions),
        total=total,
        has_more=has_more,
    )
