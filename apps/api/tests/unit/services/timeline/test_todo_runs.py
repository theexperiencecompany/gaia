"""Every way a tracked todo's run ends or never starts, as the timeline is told it."""

from unittest.mock import patch

import pytest

from app.constants.timeline import Kind, Who, Why
from app.constants.todos import RunSkipReason, TodoActivityEvent, TodoRunDeliveryOutcome
from app.db.timeline_context import caused_by
from app.models.timeline_models import Attempt, Outcome, done, failed, nothing, refused
from app.services.timeline import todo_runs
from tests.unit.services.timeline.doors import calls_to_writer

USER, TODO = "507f1f77bcf86cd799439011", "todo-1"
STARTED_AND_STOPPED = [
    (
        TodoActivityEvent.RUN_FAILED,
        {"error": "the model gave up"},
        failed(Why.MODEL_FAILED, "the model gave up"),
    ),
    (TodoActivityEvent.RUN_FAILED, {}, failed(Why.MODEL_FAILED, "")),
    (TodoActivityEvent.RUN_CANCELLED, {}, nothing(Why.STOPPED_BY_USER)),
]


@pytest.mark.parametrize(("event", "facts", "ended"), STARTED_AND_STOPPED)
async def test_a_run_that_stopped_ends_the_one_that_is_open(
    event: TodoActivityEvent, facts: dict[str, str | int], ended: Outcome
) -> None:
    with calls_to_writer(todo_runs) as calls:
        await todo_runs.record_run_event(TODO, USER, event, facts)
    assert calls == [("end_open", (USER, Kind.TODO_RAN, TODO, ended))]


@pytest.mark.parametrize(
    ("reason", "ended"),
    [
        (RunSkipReason.RUN_IN_PROGRESS, nothing(Why.ALREADY_HANDLED)),
        (RunSkipReason.APP_NOT_CONNECTED, refused(Why.NOT_CONNECTED)),
        (RunSkipReason.WAITING_ON_ANSWER, refused(Why.AWAITING_ANSWER)),
        (RunSkipReason.USAGE_LIMIT, refused(Why.LIMIT_REACHED)),
        (RunSkipReason.EXPIRED, nothing(Why.ALREADY_HANDLED)),
        (RunSkipReason.STALE_OCCURRENCE, nothing(Why.ALREADY_HANDLED)),
        (RunSkipReason.CHAT_BUSY, nothing(Why.USER_BUSY)),
        (RunSkipReason.SUBSCRIPTION_LAPSED, refused(Why.NO_PLAN)),
        (RunSkipReason.USER_DORMANT, refused(Why.USER_AWAY)),
        (RunSkipReason.RESUME_DROPPED, failed(Why.LOST)),
    ],
)
async def test_a_run_that_never_started_is_told_whole_with_its_reason(
    reason: RunSkipReason, ended: Outcome
) -> None:
    with (
        calls_to_writer(todo_runs) as calls,
        caused_by("event:1"),
        patch.object(todo_runs, "who_started", return_value=Who.SCHEDULE),
        patch.object(todo_runs, "new_object_id", return_value="id1"),
    ):
        await todo_runs.record_run_event(
            TODO, USER, TodoActivityEvent.RUN_SKIPPED, {"reason": reason.value, "until": 3}
        )
    skipped = Attempt(
        what=Kind.TODO_RAN, key="todo.ran:id1", who=Who.SCHEDULE, on_id=TODO, cause="event:1"
    )
    assert calls == [("tell", (USER, skipped, ended))]


def test_every_reason_to_skip_a_run_has_its_own_words() -> None:
    assert set(todo_runs._SKIPS) == set(RunSkipReason)
    assert set(todo_runs._DELIVERIES) == set(TodoRunDeliveryOutcome)


async def test_the_rest_of_a_todos_life_is_told_by_its_own_table() -> None:
    with calls_to_writer(todo_runs) as calls:
        await todo_runs.record_run_event(TODO, USER, TodoActivityEvent.CREATED, {})
    assert calls == []


@pytest.mark.parametrize(
    ("outcome", "ended"),
    [
        (TodoRunDeliveryOutcome.DELIVERED, done()),
        (
            TodoRunDeliveryOutcome.UNDELIVERED,
            failed(Why.SERVICE_REJECTED, "no channel took the result"),
        ),
        (TodoRunDeliveryOutcome.SILENCED, nothing(Why.STOPPED_BY_USER)),
        (TodoRunDeliveryOutcome.NOTHING_TO_REPORT, nothing(Why.NOTHING_NEW)),
        (TodoRunDeliveryOutcome.NOTIFY_OFF, nothing(Why.SILENCED_BY_USER)),
        (
            TodoRunDeliveryOutcome.NARRATION_FAILED,
            failed(Why.MODEL_FAILED, "it could not be written up"),
        ),
        (TodoRunDeliveryOutcome.HELD_FOR_BRIEF, nothing(Why.FOR_BRIEF)),
        (TodoRunDeliveryOutcome.ASKED, refused(Why.AWAITING_ANSWER)),
    ],
)
async def test_what_became_of_a_finished_runs_result(
    outcome: TodoRunDeliveryOutcome, ended: Outcome
) -> None:
    with calls_to_writer(todo_runs) as calls:
        await todo_runs.record_run_result(TODO, USER, outcome)
    assert calls == [("end_open", (USER, Kind.TODO_RAN, TODO, ended))]
