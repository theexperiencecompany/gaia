"""What becomes of a batch's events when the run that took them fails."""

from collections.abc import Sequence

from pydantic import BaseModel

from app.agents.tools.execute.effect import reads_only
from app.agents.tools.execute.resolver import resolve_tool
from app.agents.tools.run_record import read_run_record
from app.constants.log_tags import LogTag
from app.models.workflow_execution_models import RecordedCall
from app.models.workflow_models import Workflow
from app.services.triggers.batching import (
    coalesce_window_seconds,
    forget_trigger_batch_returns,
    give_back_trigger_batch,
)
from app.services.workflow.execution_service import (
    PlaybookFallbackFailed,
    WorkflowRunFailed,
    WorkflowTurnFailed,
)
from shared.py.wide_events import log


class TakenBatch(BaseModel):
    """The events a run took from its workflow's batch, and the batch they go back to; empty for none."""

    key: str = ""
    events: list[dict[str, object]] = []


async def give_back_unhandled_events(
    workflow: Workflow,
    batch: TakenBatch,
    execution_id: str | None,
    failure: Exception,
) -> None:
    """Put a failed run's events back for the next run, unless the user stopped it or it had acted.

    A run that sent or changed something keeps its events: carrying them again could send
    it twice. Best-effort: the run's own failure is what gets raised.
    """
    events = batch.events
    if not events or _stopped(failure):
        return
    try:
        calls = [
            *(await read_run_record(execution_id) if execution_id else []),
            *(failure.trace if isinstance(failure, WorkflowRunFailed) else []),
        ]
        if await _acted(workflow.owner_id, calls):
            outcome = "kept_run_had_acted"
        elif await give_back_trigger_batch(
            batch.key, events, coalesce_window_seconds(workflow.trigger_config)
        ):
            outcome = "given_back"
        else:
            outcome = "dropped_after_repeated_failures"
    except Exception as error:
        log.error(
            f"{LogTag.WORKER} A failed run's trigger events could not be given back",
            workflow_id=workflow.id,
            event_count=len(events),
            error=str(error),
            error_type=type(error).__name__,
        )
        return
    log.set_ns("workflow", failed_batch_events=outcome)
    log.warning(
        f"{LogTag.WORKER} Batched run failed",
        workflow_id=workflow.id,
        event_count=len(events),
        events=outcome,
    )


async def note_events_handled(batch_key: str | None) -> None:
    """Restart the batch's count of failed runs; a miss only gives the next failure fewer retries."""
    if batch_key is None:
        return
    try:
        await forget_trigger_batch_returns(batch_key)
    except Exception as error:
        log.warning(
            f"{LogTag.WORKER} Trigger batch failure count could not be reset",
            batch_key=batch_key,
            error=str(error),
            error_type=type(error).__name__,
        )


def _stopped(failure: Exception) -> bool:
    cause = failure.cause if isinstance(failure, PlaybookFallbackFailed) else failure
    return isinstance(cause, WorkflowTurnFailed) and cause.stopped


async def _acted(user_id: str, calls: Sequence[RecordedCall]) -> bool:
    """Whether any call may have sent or changed something; a tool that no longer resolves counts."""
    for name in {call.tool_name for call in calls}:
        if not await reads_only(await resolve_tool(user_id, name)):
            return True
    return False
