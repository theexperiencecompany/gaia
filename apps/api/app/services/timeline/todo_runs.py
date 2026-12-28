"""How a tracked todo's run ended, from the lifecycle events its activity log already records.

The run opens when the todo wakes its conversation (chat.py); a run that never woke it is told whole.
"""

from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict

from app.constants.timeline import Kind, Why
from app.constants.todos import RunSkipReason, TodoActivityEvent, TodoRunDeliveryOutcome
from app.db.timeline_context import current_cause, who_started
from app.models.timeline_models import Attempt, Outcome, done, failed, nothing, refused
from app.services.timeline.writer import end_open, tell
from shared.py.ids import new_object_id

_SKIPS: dict[RunSkipReason, Outcome] = {
    RunSkipReason.RUN_IN_PROGRESS: nothing(Why.ALREADY_HANDLED),
    RunSkipReason.APP_NOT_CONNECTED: refused(Why.NOT_CONNECTED),
    RunSkipReason.WAITING_ON_ANSWER: refused(Why.AWAITING_ANSWER),
    RunSkipReason.USAGE_LIMIT: refused(Why.LIMIT_REACHED),
    RunSkipReason.EXPIRED: nothing(Why.ALREADY_HANDLED),
    RunSkipReason.STALE_OCCURRENCE: nothing(Why.ALREADY_HANDLED),
    RunSkipReason.CHAT_BUSY: nothing(Why.USER_BUSY),
    RunSkipReason.SUBSCRIPTION_LAPSED: refused(Why.NO_PLAN),
    RunSkipReason.USER_DORMANT: refused(Why.USER_AWAY),
    RunSkipReason.RESUME_DROPPED: failed(Why.LOST),
}
_DELIVERIES: dict[TodoRunDeliveryOutcome, Outcome] = {
    TodoRunDeliveryOutcome.DELIVERED: done(),
    TodoRunDeliveryOutcome.UNDELIVERED: failed(Why.SERVICE_REJECTED, "no channel took the result"),
    TodoRunDeliveryOutcome.SILENCED: nothing(Why.STOPPED_BY_USER),
    TodoRunDeliveryOutcome.NOTHING_TO_REPORT: nothing(Why.NOTHING_NEW),
    TodoRunDeliveryOutcome.NOTIFY_OFF: nothing(Why.SILENCED_BY_USER),
    TodoRunDeliveryOutcome.NARRATION_FAILED: failed(Why.MODEL_FAILED, "it could not be written up"),
    TodoRunDeliveryOutcome.HELD_FOR_BRIEF: nothing(Why.FOR_BRIEF),
    TodoRunDeliveryOutcome.ASKED: refused(Why.AWAITING_ANSWER),
}


class _RunFacts(BaseModel):
    """What a failed run's activity entry says."""

    model_config = ConfigDict(extra="ignore")

    error: str = ""


class _SkipFacts(BaseModel):
    """What a skipped run's activity entry says."""

    model_config = ConfigDict(extra="ignore")

    reason: RunSkipReason


async def record_run_event(
    todo_id: str, user_id: str, event: TodoActivityEvent, facts: Mapping[str, str | int]
) -> None:
    """Tell the timeline about a run that ended without a result, or never started."""
    match event:
        case TodoActivityEvent.RUN_FAILED:
            await end_open(
                user_id,
                Kind.TODO_RAN,
                todo_id,
                failed(Why.MODEL_FAILED, _RunFacts.model_validate(dict(facts)).error),
            )
        case TodoActivityEvent.RUN_CANCELLED:
            await end_open(user_id, Kind.TODO_RAN, todo_id, nothing(Why.STOPPED_BY_USER))
        case TodoActivityEvent.RUN_SKIPPED:
            await tell(
                user_id,
                Attempt(
                    what=Kind.TODO_RAN,
                    key=f"{Kind.TODO_RAN}:{new_object_id()}",
                    who=who_started(),
                    on_id=todo_id,
                    cause=current_cause(),
                ),
                _SKIPS[_SkipFacts.model_validate(dict(facts)).reason],
            )
        case _:  # pragma: no mutate
            pass  # pragma: no mutate


async def record_run_result(todo_id: str, user_id: str, outcome: TodoRunDeliveryOutcome) -> None:
    """Tell the timeline what became of a finished run's result."""
    await end_open(user_id, Kind.TODO_RAN, todo_id, _DELIVERIES[outcome])
