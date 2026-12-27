"""Where a task stands and what it needs, worked out from its row, its triggers, its run and its question."""

from datetime import UTC, date, datetime, time, timedelta

import pytest

from app.constants.tasks import WATCH_BLIND_GRACE, TaskDelivery, TaskNeed, TaskState
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import LatestRun, TaskApp, TaskAsk, TaskDocument, TaskTriggerDocument
from app.services.tasks.state import (
    delivery_of,
    has_nothing_left,
    is_repeating,
    need_of,
    starts_again,
    state_of,
)

NOW = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)
SECOND, DAY = timedelta(seconds=1), timedelta(days=1)
USER = "6812f0b3c9a14e2b7d5a9b01"
ASK = TaskAsk(task_id="t", kind=TaskNeed.APPROVAL, id="a", prompt="Send it?", asked_at=NOW)
TO_READ = ASK.model_copy(update={"kind": TaskNeed.READ, "result": "It is $19."})


def _task(**fields: object) -> TaskDocument:
    given = {"id": "t", "user_id": USER, "title": "Task", "assignee": "gaia", **fields}
    return TaskDocument.model_validate(given)


def _run(status: str) -> LatestRun:
    return LatestRun(task_id="t", id="r", status=status, started_at=NOW, run_count=1)


def _trigger(kind: str, **fields: object) -> TaskTriggerDocument:
    own: dict[str, dict[str, object]] = {
        "at": {"run_at": NOW},
        "schedule": {"cron": "0 9 * * *"},
        "event": {"trigger_name": "gmail_new_message"},
        "webhook": {},
        "watch": {},
        "task": {"after_task_id": "other"},
    }
    return TaskTriggerDocument.model_validate(
        {
            "id": kind,
            "user_id": USER,
            "task_id": "t",
            "kind": kind,
            "set_by": "user",
            **own[kind],
            **fields,
        }
    )


def _blind(since: datetime) -> TaskTriggerDocument:
    watch = {
        "sentence": "x",
        "template": "state",
        "source": {"rung": "page", "label": "x"},
        "condition": {},
        "every_minutes": 15,
        "blind_reason": "blocked",
        "blind_since": since,
    }
    return _trigger("watch", watch=watch)


@pytest.mark.parametrize(
    ("trigger", "again"),
    [
        (_trigger("schedule"), True),
        (_trigger("event"), True),
        (_trigger("webhook"), True),
        (_trigger("at"), False),
        (_trigger("watch"), False),
        (_trigger("task"), False),
        (_trigger("schedule", set_by="gaia"), False),
    ],
    ids=["schedule", "event", "webhook", "once", "watch", "after a task", "gaia's own"],
)
def test_what_the_user_asked_for_again_and_again(trigger: TaskTriggerDocument, again: bool) -> None:
    assert is_repeating([trigger]) is again
    assert is_repeating([_trigger("at"), trigger]) is again


@pytest.mark.parametrize(
    ("trigger", "sure"),
    [
        (_trigger("schedule"), True),
        (_trigger("watch"), True),
        (_trigger("event"), True),
        (_trigger("task"), True),
        (_trigger("at"), False),
        (_trigger("schedule", status="ended"), False),
        (_trigger("event", status="paused"), False),
        (_trigger("event", max_fires=1), False),
        (_trigger("event", expires_at=NOW), True),
        (_trigger("event", expires_at=NOW, set_by="gaia"), False),
        (_trigger("event", set_by="gaia"), True),
    ],
    ids=[
        "schedule",
        "watch",
        "event",
        "after a task",
        "once",
        "ended",
        "paused",
        "only so often",
        "the user's last day",
        "gaia's last day",
        "gaia's listener",
    ],
)
def test_what_is_sure_to_start_it_again(trigger: TaskTriggerDocument, sure: bool) -> None:
    assert starts_again([trigger]) is sure
    assert starts_again([_trigger("at"), trigger]) is sure


def test_a_task_is_used_up_only_when_all_that_started_it_is() -> None:
    ended = _trigger("at", status="ended")
    assert has_nothing_left([ended, ended])
    assert not has_nothing_left([ended, _trigger("at")])
    assert not has_nothing_left([])


@pytest.mark.parametrize(
    ("fields", "triggers", "run", "ask", "state"),
    [
        ({"completed_at": NOW, "paused_at": NOW}, [], _run("running"), ASK, TaskState.DONE),
        (
            {"assignee": "user", "last_done_at": NOW, "done_until": NOW + SECOND},
            [_trigger("schedule")],
            None,
            None,
            TaskState.DONE,
        ),
        (
            {"assignee": "user", "last_done_at": NOW - SECOND, "done_until": NOW},
            [_trigger("schedule")],
            None,
            None,
            TaskState.OPEN,
        ),
        ({"paused_at": NOW}, [], _run("running"), ASK, TaskState.PAUSED),
        ({"assignee": "user"}, [_trigger("schedule")], None, None, TaskState.OPEN),
        ({}, [_trigger("schedule")], _run("running"), ASK, TaskState.RUNNING),
        ({}, [_trigger("schedule")], _run("success"), ASK, TaskState.WAITING),
        ({"waiting_on": "time"}, [_trigger("schedule")], None, None, TaskState.WAITING),
        ({}, [_trigger("schedule"), _trigger("watch")], None, None, TaskState.STANDING),
        ({}, [_trigger("watch"), _trigger("at")], None, None, TaskState.WAITING),
        ({}, [_trigger("task")], None, None, TaskState.WAITING),
        ({}, [_trigger("event", set_by="gaia")], None, None, TaskState.WAITING),
        ({}, [_trigger("watch", status="ended"), _trigger("at")], None, None, TaskState.SCHEDULED),
        ({}, [_trigger("at", status="ended")], None, None, TaskState.ON_DEMAND),
        ({}, [], _run("success"), None, TaskState.ON_DEMAND),
    ],
    ids=[
        "done above all",
        "ticked for the day",
        "the day is over",
        "off",
        "the user's own",
        "running",
        "asking",
        "waiting on something",
        "repeating",
        "watching",
        "after a task",
        "gaia listens",
        "once",
        "its time went by",
        "nothing planned",
    ],
)
def test_the_first_line_that_fits_is_where_it_stands(
    fields: dict[str, object],
    triggers: list[TaskTriggerDocument],
    run: LatestRun | None,
    ask: TaskAsk | None,
    state: TaskState,
) -> None:
    assert state_of(_task(**fields), triggers, run, NOW, is_asking=ask is not None) is state


@pytest.mark.parametrize(
    ("fields", "ask", "state"),
    [
        ({}, None, TaskState.RUNNING),
        ({"waiting_on": "time"}, None, TaskState.RUNNING),
        ({}, ASK, TaskState.WAITING),
        ({"paused_at": NOW}, None, TaskState.PAUSED),
    ],
    ids=["nothing planned", "waiting on something", "asks again", "off"],
)
def test_one_the_user_just_answered_is_gaias_to_go_on_with(
    fields: dict[str, object], ask: TaskAsk | None, state: TaskState
) -> None:
    """Regression: a one-off read "Runs when you ask" from the answer until its next run began."""
    assert (
        state_of(_task(**fields), [], None, NOW, is_asking=ask is not None, is_answered=True)
        is state
    )


CONNECTED = TaskApp(integration_id="gmail", name="Gmail", is_connected=True, is_expired=False)
NEVER = CONNECTED.model_copy(update={"is_connected": False})
EXPIRED = NEVER.model_copy(update={"is_expired": True})
SIGNED_OUT = DeactivationReason.INTEGRATION_EXPIRED
NOT_THERE = DeactivationReason.INTEGRATION_NEVER_CONNECTED


@pytest.mark.parametrize(
    ("fields", "triggers", "apps", "ask", "need"),
    [
        ({"completed_at": NOW}, [], [EXPIRED], ASK, None),
        ({"completed_at": NOW}, [], [EXPIRED], None, None),
        ({"completed_at": NOW}, [], [EXPIRED], TO_READ, TaskNeed.READ),
        ({"paused_at": NOW}, [], [EXPIRED], ASK, None),
        ({}, [_blind(NOW - DAY)], [EXPIRED], ASK, TaskNeed.APPROVAL),
        ({}, [_blind(NOW - WATCH_BLIND_GRACE)], [EXPIRED], None, TaskNeed.BLIND),
        ({}, [_blind(NOW - WATCH_BLIND_GRACE + SECOND)], [], None, None),
        ({}, [_trigger("watch")], [], None, None),
        ({}, [_trigger("task", after_task_id=None)], [EXPIRED], None, TaskNeed.BROKEN_LINK),
        ({}, [_trigger("task")], [], None, None),
        ({}, [_trigger("event", status="paused")], [NEVER], None, TaskNeed.RECONNECT),
        ({}, [_trigger("event")], [], None, None),
        ({}, [_trigger("webhook", status="paused")], [], None, None),
        ({"paused_at": NOW, "pause_reason": SIGNED_OUT}, [], [], None, TaskNeed.RECONNECT),
        ({}, [], [CONNECTED, EXPIRED, NEVER], None, TaskNeed.RECONNECT),
        ({}, [], [CONNECTED, NEVER], None, TaskNeed.CONNECT),
        ({"paused_at": NOW, "pause_reason": NOT_THERE}, [], [], None, TaskNeed.CONNECT),
        ({}, [], [CONNECTED], None, None),
    ],
    ids=[
        "done",
        "done, and nothing was asked",
        "done, with something to read",
        "they switched it off",
        "a question first",
        "blind for an hour",
        "blind for less",
        "sees",
        "followed a deleted task",
        "follows a task",
        "an app stopped sending",
        "an app sends",
        "a link is off",
        "off since a sign-out",
        "one signed out",
        "one never connected",
        "off for want of an app",
        "all is well",
    ],
)
def test_what_it_needs_is_the_first_thing_in_its_way(
    fields: dict[str, object],
    triggers: list[TaskTriggerDocument],
    apps: list[TaskApp],
    ask: TaskAsk | None,
    need: TaskNeed | None,
) -> None:
    assert need_of(_task(**fields), triggers, apps, ask, NOW) is need


ON_A_DAY = {"due_on": date(2027, 1, 5), "due_timezone": "UTC"}


@pytest.mark.parametrize(
    ("fields", "triggers", "heard"),
    [
        ({"delivery": "brief"}, [], TaskDelivery.BRIEF),
        ({"assignee": "user"}, [], None),
        ({"assignee": "user"}, [_trigger("schedule")], TaskDelivery.NOW),
        ({"assignee": "user", **ON_A_DAY}, [], TaskDelivery.BRIEF),
        ({"assignee": "user", **ON_A_DAY, "due_time": time(9)}, [], TaskDelivery.NOW),
        ({"assignee": "user", **ON_A_DAY, "delivery": "silent"}, [], TaskDelivery.SILENT),
    ],
    ids=["gaia's", "no day", "repeats", "a day", "a day and a time", "kept quiet"],
)
def test_how_they_hear_of_it(
    fields: dict[str, object], triggers: list[TaskTriggerDocument], heard: TaskDelivery | None
) -> None:
    assert delivery_of(_task(**fields), triggers) is heard
