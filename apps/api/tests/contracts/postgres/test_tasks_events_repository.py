"""What each read of a task's waiting events finds, and how a run takes them and gives them back."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import Find, finds_only_these
from tests.helpers import present

from app.constants.tasks import RunCause, TaskAssignee, TriggerKind, TriggerSetter
from app.db.repositories.task_events import task_event_repository as events
from app.db.repositories.task_runs import task_run_repository as runs
from app.db.repositories.task_triggers import task_trigger_repository as triggers
from app.db.repositories.tasks import task_repository as tasks
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import (
    TaskAnswer,
    TaskDocument,
    TaskEventDocument,
    TaskRunDocument,
    TaskTriggerDocument,
)
from shared.py.ids import new_object_id

ME = "6812f0b3c9a14e2b7d5a9b01"
#: A task, one more, one that is running, and three nobody works on.
MINE, MINE_TOO, BUSY = "task-mine", "task-mine-too", "task-busy"
DONE, OFF, LAPSED = "task-done", "task-off", "task-lapsed"
NOW = datetime(2027, 1, 4, 12, 0, tzinfo=UTC)
MINUTE, DAY = timedelta(minutes=1), timedelta(days=1)
HANDLED = {"handled_at": NOW, "payload": None}
#: An app's event, which goes with its trigger's others and has no time of its own.
AN_EVENT = {"trigger_id": "mail-mine", "ready_at": None}


@pytest.fixture(autouse=True)
async def _tasks(pg_engine: AsyncEngine, make_user: MakeUser) -> None:
    await make_user(ME)
    for task_id, fields in {
        MINE: {},
        MINE_TOO: {},
        BUSY: {},
        DONE: {"completed_at": NOW},
        OFF: {"paused_at": NOW},
        LAPSED: {
            "paused_at": NOW,
            "pause_reason": DeactivationReason.SUBSCRIPTION_LAPSED,
        },
    }.items():
        given = {"title": task_id, "user_id": ME, "assignee": TaskAssignee.GAIA}
        await tasks.create(TaskDocument.model_validate({"id": task_id, **given, **fields}))
    for task_id in (MINE, MINE_TOO):
        await triggers.create(
            TaskTriggerDocument(
                id=task_id.replace("task", "mail"),
                user_id=ME,
                task_id=task_id,
                kind=TriggerKind.EVENT,
                set_by=TriggerSetter.USER,
                trigger_name="gmail_new_message",
                integration_id="gmail",
            )
        )
    await _run("run-mine", MINE)
    await _run("run-later", MINE)
    await _run("run-busy", BUSY, status="running", completed_at=None, lease_expires_at=NOW + DAY)


async def _run(run_id: str, task_id: str, **fields: object) -> None:
    given = {
        "id": run_id,
        "user_id": ME,
        "task_id": task_id,
        "cause": RunCause.EVENT,
        "status": "success",
        "started_at": NOW,
        "completed_at": NOW,
    }
    await runs.create(TaskRunDocument.model_validate({**given, **fields}))


async def _kept(**fields: object) -> str:
    """Store an answer to my task that is due, unless fields say otherwise; return its id."""
    id_ = new_object_id()
    given = {
        "id": id_,
        "user_id": ME,
        "task_id": MINE,
        "event_key": id_,
        "payload": {},
        "received_at": NOW,
        "ready_at": NOW,
    }
    return (await events.create(TaskEventDocument.model_validate({**given, **fields}))).id


async def _event(event_id: str) -> TaskEventDocument:
    return present(await events.get(event_id, user_id=ME))


async def test_the_answers_that_are_due_are_those_a_run_may_start_on() -> None:
    due = Find(
        lambda limit: events.due_answers(NOW, limit=limit),
        [
            {"ready_at": NOW - DAY},
            {"task_id": OFF, "ready_at": NOW - MINUTE},
            {"id": "a" * 24, "task_id": MINE_TOO},
            {"id": "b" * 24},
        ],
        [
            {"ready_at": NOW + MINUTE},
            {"task_id": DONE},
            {"task_id": LAPSED},
            {"task_id": BUSY},
            {"run_id": "run-mine"},
            HANDLED,
            AN_EVENT,
        ],
        is_limited=True,
    )

    await finds_only_these(due, _kept)


async def test_an_event_or_an_answer_sent_twice_is_kept_once() -> None:
    first, again = (
        TaskEventDocument.model_validate(
            {"id": new_object_id(), "user_id": ME, "task_id": MINE, "event_key": "mail-1"}
            | {"payload": {}, **AN_EVENT}
        )
        for _ in range(2)
    )
    assert await events.receive(first)
    assert not await events.receive(again)

    answer = TaskAnswer(note="yes")
    assert await events.answer(ME, MINE, "wait-1", answer, NOW - DAY)
    assert not await events.answer(ME, MINE, "wait-1", answer, NOW)
    [kept] = await events.due_answers(NOW, limit=5)
    assert (kept.event_key, kept.received_at, kept.ready_at) == ("wait-1", NOW - DAY, NOW - DAY)


async def test_an_answer_goes_to_one_run_only() -> None:
    answer = await _kept()

    await events.take_answers([answer], "run-mine")
    await events.take_answers([answer], "run-later")

    taken = await _event(answer)
    assert (taken.run_id, taken.tries) == ("run-mine", 1)


@pytest.mark.parametrize(
    ("fields", "is_waiting"),
    [
        ({}, True),
        (AN_EVENT, True),
        ({"task_id": MINE_TOO}, False),
        ({"run_id": "run-mine"}, False),
        (HANDLED, False),
    ],
    ids=["an answer", "an event", "another task's", "a run has it", "dealt with"],
)
async def test_a_task_waits_on_what_no_run_has_taken(
    fields: dict[str, object], is_waiting: bool
) -> None:
    await _kept(**fields)

    assert await events.is_anything_waiting(MINE) is is_waiting


async def test_only_a_tasks_own_answers_are_made_ready() -> None:
    later = NOW + DAY
    mine = await _kept(ready_at=later)
    others = [
        await _kept(ready_at=later, task_id=MINE_TOO),
        await _kept(ready_at=later, run_id="run-mine"),
    ]
    event = await _kept(**AN_EVENT)

    await events.ready_now(MINE, NOW)

    assert (await _event(mine)).ready_at == NOW
    assert [(await _event(other)).ready_at for other in others] == [later, later]
    assert (await _event(event)).ready_at is None


async def test_the_wait_is_counted_from_the_oldest_event_no_run_has() -> None:
    assert await events.first_waiting(MINE) is None
    for fields in (
        AN_EVENT,
        {**AN_EVENT, "received_at": NOW - MINUTE},
        {**AN_EVENT, "received_at": NOW - DAY, "run_id": "run-mine"},
        {**AN_EVENT, "received_at": NOW - DAY, **HANDLED},
        {**AN_EVENT, "received_at": NOW - DAY, "trigger_id": "mail-mine-too", "task_id": MINE_TOO},
        {"received_at": NOW - DAY},
    ):
        await _kept(**fields)

    assert await events.first_waiting(MINE) == NOW - MINUTE


@pytest.mark.usefixtures("scans_in_heap_order")
async def test_a_run_takes_the_oldest_events_and_reads_them_in_order() -> None:
    kept = {
        name: await _kept(**{**AN_EVENT, "id": name * 24, "received_at": at})
        for name, at in (("c", NOW), ("b", NOW), ("a", NOW + MINUTE), ("d", NOW - DAY))
    }

    assert await events.take(MINE, "run-mine", limit=3) == 3

    taken = await events.of_run("run-mine")
    assert [event.id for event in taken] == [kept["d"], kept["b"], kept["c"]]
    assert [event.tries for event in taken] == [1, 1, 1]
    assert (await _event(kept["a"])).run_id is None


async def test_what_was_dealt_with_first_keeps_its_time() -> None:
    first = await _kept(run_id="run-mine")
    await events.handled("run-mine", NOW)
    second = await _kept(run_id="run-mine")
    await events.handled("run-mine", NOW + DAY)

    assert [(await _event(each)).handled_at for each in (first, second)] == [NOW, NOW + DAY]
    assert (await _event(second)).payload is None


@pytest.mark.parametrize(
    ("max_tries", "tries_after"), [(None, 1), (3, 2)], ids=["it never started", "it failed"]
)
async def test_what_a_run_did_not_deal_with_goes_to_a_later_one(
    max_tries: int | None, tries_after: int
) -> None:
    taken = {"run_id": "run-mine", "tries": 2}
    answer, event = await _kept(**taken), await _kept(**taken, **AN_EVENT)
    dealt_with = await _kept(**taken, **HANDLED)
    anothers = await _kept(**{**taken, "run_id": "run-later"})

    await events.give_back("run-mine", NOW + DAY, max_tries=max_tries)

    given_back = [await _event(answer), await _event(event)]
    assert [(each.run_id, each.tries, each.ready_at) for each in given_back] == [
        (None, tries_after, NOW + DAY),
        (None, tries_after, None),
    ]
    assert (await _event(dealt_with)).run_id == "run-mine"
    assert (await _event(anothers)).run_id == "run-later"


async def test_what_has_no_try_left_stays_with_the_run_that_failed() -> None:
    answer = await _kept(run_id="run-mine", tries=3)

    await events.give_back("run-mine", NOW, max_tries=3)

    assert (await _event(answer)).run_id == "run-mine"
