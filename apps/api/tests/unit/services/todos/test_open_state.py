"""Unit tests for the open-state rule: what an open tracked todo must say about its next step."""

from datetime import UTC, datetime, timedelta
from http import HTTPStatus

import pytest

from app.constants.todos import MAX_NEXT_CHECK_AHEAD, WaitingOn, WakeReason
from app.constants.workflows import WorkflowDelivery
from app.models.scheduler_models import DeactivationReason
from app.models.todo_models import TodoDocument, TodoUpdate
from app.services.todos.errors import OpenStateError
from app.services.todos.open_state import (
    WAITING_ON_CHOICES,
    describe_open_state,
    open_state_problems,
    require_open_state,
    state_after,
    touches_open_state,
    wake_reason,
)
from tests.factories import closed_when_completed

NOW = datetime(2026, 11, 4, 12, 0, tzinfo=UTC)
WAITING_ON_MISSING = f"waiting_on is missing: say what this todo waits for: {WAITING_ON_CHOICES}."
SCHEDULED_AT_MISSING = (
    "scheduled_at is missing: set when GAIA next looks at this todo, as an ISO datetime or a "
    "duration from now. Pick it by urgency: hours ('4h') when urgent, days ('3d') for normal "
    "work, up to '2w' for a loose idea."
)


def _todo(**fields: object) -> TodoDocument:
    base: dict[str, object] = {"id": "628b49d96dcde97a430dd4f5", "user_id": "u1", "title": "t"}
    base.update(fields)
    return TodoDocument.model_validate(closed_when_completed(base))


def _waiting(on: WaitingOn, days: float = 3, **fields: object) -> TodoDocument:
    return _todo(waiting_on=on, scheduled_at=NOW + timedelta(days=days), **fields)


class TestWhatMakesAnOpenStateValid:
    @pytest.mark.parametrize("on", list(WaitingOn))
    def test_every_state_with_a_future_check_is_valid(self, on):
        assert open_state_problems(_waiting(on), NOW) == []

    def test_a_todo_with_no_next_step_names_both_missing_answers(self):
        problems = open_state_problems(_todo(), NOW)

        assert problems == [WAITING_ON_MISSING, SCHEDULED_AT_MISSING]

    def test_the_waiting_on_message_lists_every_option_so_the_model_can_pick(self):
        (message, _) = open_state_problems(_todo(), NOW)

        for option in ("'time'", "'event'", "'sub_todos'", "'unplanned'"):
            assert option in message
        # Waiting on the user is a question (ask_user), never a todo state.
        assert "'user'" not in message

    @pytest.mark.parametrize("before_now", [timedelta(0), timedelta(minutes=1)])
    def test_a_check_now_or_in_the_past_is_refused(self, before_now):
        todo = _todo(waiting_on=WaitingOn.TIME, scheduled_at=NOW - before_now)

        assert open_state_problems(todo, NOW) == [
            "scheduled_at is in the past: set a future next check."
        ]

    def test_a_check_up_to_the_limit_and_its_slack_is_valid_and_a_second_more_is_not(self):
        at_limit = NOW + MAX_NEXT_CHECK_AHEAD + timedelta(minutes=5)
        past_limit = at_limit + timedelta(seconds=1)

        assert (
            open_state_problems(_todo(waiting_on=WaitingOn.TIME, scheduled_at=at_limit), NOW) == []
        )
        assert open_state_problems(
            _todo(waiting_on=WaitingOn.TIME, scheduled_at=past_limit), NOW
        ) == [
            "scheduled_at is 14 days out; with waiting_on='time' the next check is at most 14 "
            "days away. A longer wait is fine: look again by then and set the next check from "
            "there."
        ]

    def test_a_long_wait_is_explained_as_fine_if_the_todo_looks_again(self):
        (problem,) = open_state_problems(_waiting(WaitingOn.EVENT, 60), NOW)

        assert problem == (
            "scheduled_at is 60 days out; with waiting_on='event' the next check is at most 14 "
            "days away. A longer wait is fine: look again by then and set the next check from "
            "there."
        )

    def test_a_too_far_check_with_no_waiting_on_names_the_state_generically(self):
        problems = open_state_problems(_todo(scheduled_at=NOW + timedelta(days=60)), NOW)

        assert problems == [
            WAITING_ON_MISSING,
            "scheduled_at is 60 days out; with waiting_on='this state' the next check is at most "
            "14 days away. A longer wait is fine: look again by then and set the next check from "
            "there.",
        ]

    def test_a_recurring_todo_needs_only_its_schedule(self):
        assert open_state_problems(_todo(recurrence="daily", scheduled_at=NOW), NOW) == []
        assert open_state_problems(_todo(recurrence="daily"), NOW) == [
            "recurrence needs scheduled_at: either clear recurrence or provide scheduled_at."
        ]

    def test_a_closed_or_paused_todo_has_nothing_to_wake_for(self):
        assert open_state_problems(_todo(completed=True), NOW) == []
        paused = _todo(pause_reason=DeactivationReason.SUBSCRIPTION_LAPSED)
        assert open_state_problems(paused, NOW) == []

    def test_require_open_state_raises_a_400_naming_every_problem(self):
        with pytest.raises(OpenStateError) as refused:
            require_open_state(_todo(), NOW)

        assert refused.value.problems == [WAITING_ON_MISSING, SCHEDULED_AT_MISSING]
        assert refused.value.message == f"{WAITING_ON_MISSING} {SCHEDULED_AT_MISSING}"
        assert refused.value.status_code == HTTPStatus.BAD_REQUEST
        assert refused.value.code == "open_state_invalid"


class TestChangingWhatATodoWaitsFor:
    def test_the_old_question_fields_are_gone_from_the_todo(self):
        """One way to ask the user: ask_user. A todo carries no question of its own."""
        for field in ("question", "if_no_reply", "default_action", "reasks_used", "hold_checks"):
            assert field not in TodoDocument.model_fields
            assert field not in TodoUpdate.model_fields
        assert "user" not in {state.value for state in WaitingOn}

    def test_state_after_applies_only_the_fields_the_update_set(self):
        existing = _waiting(WaitingOn.TIME)
        after = state_after(existing, TodoUpdate(scheduled_at=None))

        assert after.scheduled_at is None
        assert after.waiting_on is WaitingOn.TIME

    @pytest.mark.parametrize(
        ("update", "touches"),
        [
            (TodoUpdate(scheduled_at=NOW), True),
            (TodoUpdate(recurrence=None), True),
            (TodoUpdate(waiting_on=WaitingOn.TIME), True),
            (TodoUpdate(delivery=WorkflowDelivery.SILENT), False),
            (TodoUpdate(labels=["gaia-tracked"]), False),
            (TodoUpdate(expires_at=NOW), False),
        ],
    )
    def test_only_the_fields_that_decide_the_next_step_are_checked(self, update, touches):
        assert touches_open_state(update) is touches


class TestWhyAScheduledRunWoke:
    @pytest.mark.parametrize(
        ("todo", "reason"),
        [
            (_todo(), WakeReason.SCHEDULED_CHECK),
            (_waiting(WaitingOn.TIME), WakeReason.SCHEDULED_CHECK),
            (_waiting(WaitingOn.EVENT), WakeReason.BACKUP_CHECK),
            (_waiting(WaitingOn.SUB_TODOS), WakeReason.SUB_TODO_CHECK),
            (_waiting(WaitingOn.UNPLANNED), WakeReason.PLAN_IT),
        ],
    )
    def test_the_reason_follows_the_open_state(self, todo, reason):
        assert wake_reason(todo) is reason


class TestWhatTheModelReadsAboutATodo:
    def test_each_state_reads_as_a_sentence(self):
        assert describe_open_state(_waiting(WaitingOn.TIME, 3.1), NOW) == "next check in 3d"
        assert (
            describe_open_state(_waiting(WaitingOn.EVENT, 3.1), NOW)
            == "waiting on an event, backup check in 3d"
        )
        assert (
            describe_open_state(_waiting(WaitingOn.UNPLANNED, 3.1), NOW)
            == "not planned yet, plan it in 3d"
        )
        assert "waiting on its sub-todos" in describe_open_state(_waiting(WaitingOn.SUB_TODOS), NOW)

    def test_a_todo_with_no_next_step_says_so(self):
        assert describe_open_state(_todo(), NOW) == "no next step set (next run never)"

    def test_a_recurring_and_a_paused_todo_say_what_they_do(self):
        recurring = _todo(recurrence="daily", scheduled_at=NOW + timedelta(hours=5, minutes=1))
        paused = _todo(pause_reason=DeactivationReason.SUBSCRIPTION_LAPSED)

        assert describe_open_state(recurring, NOW) == "repeats daily, next run in 5h"
        assert describe_open_state(paused, NOW) == "paused by the system"

    @pytest.mark.parametrize(
        ("ahead", "when"),
        [
            (timedelta(minutes=-1), "due now"),
            (timedelta(0), "due now"),
            (timedelta(seconds=30), "in 1m"),
            (timedelta(minutes=5, seconds=30), "in 5m"),
            (timedelta(minutes=59), "in 59m"),
            (timedelta(hours=1), "in 1h"),
            (timedelta(minutes=90), "in 1h"),
            (timedelta(hours=5), "in 5h"),
            (timedelta(hours=5, minutes=30), "in 5h"),
            (timedelta(days=1), "in 1d"),
            (timedelta(hours=36), "in 1d"),
        ],
    )
    def test_the_next_check_reads_in_the_largest_whole_unit(self, ahead, when):
        todo = _todo(waiting_on=WaitingOn.TIME, scheduled_at=NOW + ahead)

        assert describe_open_state(todo, NOW) == f"next check {when}"
