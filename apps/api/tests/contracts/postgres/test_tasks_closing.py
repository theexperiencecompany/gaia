"""Finishing a task: what hangs on it is finished, let go, started or woken in the same moment."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import DAY, HOUR, ME, MINUTE, World

from app.constants.task_work import TaskCompleter, WaitingOn
from app.constants.tasks import TriggerStatus
from app.constants.waits import WaiterKind
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.models.agent_config import AgentConfigurableView
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import TaskDocument
from app.services.question_service import ask_question, open_question_of
from app.services.tasks import talking
from app.services.tasks.engine.asking import stop_asking
from app.services.tasks.engine.closing import close
from app.services.tasks.engine.pausing import pause_for

NOW = datetime(2026, 11, 3, 9, 30, tzinfo=UTC)
SOON = NOW + timedelta(seconds=30)


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    return World(pg_engine, NOW)


async def _read(task_id: str) -> TaskDocument:
    task = await task_repository.get(task_id, user_id=ME)
    assert task is not None
    return task


async def _running(world: World) -> str:
    """Return a task a worker is doing right now."""
    world.now = NOW - MINUTE
    task = await world.make({"kind": "at", "run_at": NOW.isoformat()})
    world.now = NOW
    await world.tick()
    return task


async def _heard(world: World, task_id: str) -> list[tuple[str, datetime]]:
    """Return the finishes a follower was told of: which one, and when."""
    async with world.db.connect() as connection:
        rows = await connection.execute(
            text("SELECT event_key, received_at FROM task_events WHERE task_id = :id"),
            {"id": task_id},
        )
        return [(str(key), at) for key, at in rows]


async def _looks(task_id: str) -> list[datetime | None]:
    """Return when GAIA looks at a task again."""
    triggers = (await task_trigger_repository.for_tasks(ME, [task_id])).get(task_id, [])
    return [trigger.next_fire_at for trigger in triggers]


async def _wait(world: World, task_id: str, waiting_on: WaitingOn | None) -> None:
    async with world.db.begin() as connection:
        await connection.execute(
            text("UPDATE tasks SET waiting_on = :on WHERE id = :id"),
            {"on": waiting_on, "id": task_id},
        )


async def test_its_open_subtasks_are_finished_with_it_and_a_done_one_keeps_its_own_finish(
    world: World,
) -> None:
    trip = await world.make(title="Plan the trip")
    still_open = await world.make(title="Find a hotel", parent_id=trip)
    done = await world.make(title="Book the train", parent_id=trip)
    await close(await _read(done), TaskCompleter.GAIA, NOW - DAY)

    await close(await _read(trip), TaskCompleter.USER, NOW)

    finishes = [
        (task.completed_by, task.completed_at)
        for task in [await _read(trip), await _read(still_open), await _read(done)]
    ]
    assert finishes == [
        (TaskCompleter.USER, NOW),
        (TaskCompleter.USER, NOW),
        (TaskCompleter.GAIA, NOW - DAY),
    ]


async def test_what_it_waited_for_is_forgotten(world: World) -> None:
    task = await world.make()
    async with world.db.begin() as connection:
        await connection.execute(
            text("UPDATE tasks SET waiting_on = 'time', waiting_for = 'the bank' WHERE id = :id"),
            {"id": task},
        )

    await close(await _read(task), TaskCompleter.USER, NOW)

    done = await _read(task)
    assert (done.waiting_on, done.waiting_for) == (None, None)


async def test_it_stops_starting_and_the_app_behind_it_is_told_nobody_listens(
    world: World,
) -> None:
    task = await world.make({"kind": "schedule", "cron": "0 9 * * *"})
    await world.listen(task, provider_trigger_ids=["ti_1"])

    await close(await _read(task), TaskCompleter.USER, NOW)

    triggers = (await task_trigger_repository.for_tasks(ME, [task]))[task]
    assert [trigger.next_fire_at for trigger in triggers] == [None, None]
    assert [trigger.provider_trigger_ids for trigger in triggers] == [[], []]


async def test_the_cards_it_left_open_are_taken_back_once_for_each_time_it_is_finished(
    world: World,
) -> None:
    task = await world.make()

    await close(await _read(task), TaskCompleter.USER, NOW)
    await close(await _read(task), TaskCompleter.USER, NOW + DAY)

    async with world.db.connect() as connection:
        owed = await connection.execute(
            text("SELECT count(*) FROM outbox WHERE effect = 'task_asks' AND user_id = :me"),
            {"me": ME},
        )
        assert owed.scalar_one() == 2


async def test_what_waited_for_it_starts_when_the_user_finishes_it(world: World) -> None:
    task = await world.make()
    after = await world.make({"kind": "task", "after_task_id": task})

    await close(await _read(task), TaskCompleter.USER, NOW)

    [(finish, at)] = await _heard(world, after)
    assert (bool(finish), at) == (True, NOW)


async def test_a_run_the_user_cuts_short_by_finishing_its_task_is_the_finish_they_hear(
    world: World,
) -> None:
    task = await _running(world)
    after = await world.make({"kind": "task", "after_task_id": task})
    run = await world.live(task)

    await close(await _read(task), TaskCompleter.USER, NOW)

    assert await _heard(world, after) == [(run.id, NOW)]


async def test_what_waited_for_it_hears_nothing_until_the_run_that_finished_it_ends(
    world: World,
) -> None:
    task = await _running(world)
    after = await world.make({"kind": "task", "after_task_id": task})

    await close(await _read(task), TaskCompleter.GAIA, NOW)

    assert await _heard(world, after) == []


async def test_a_task_waiting_on_its_subtasks_looks_at_what_one_did_half_a_minute_later(
    world: World,
) -> None:
    trip = await world.make(title="Plan the trip")
    hotel = await world.make(title="Find a hotel", parent_id=trip)
    train = await world.make(title="Book the train", parent_id=trip)
    await _wait(world, trip, WaitingOn.SUBTASKS)

    await close(await _read(hotel), TaskCompleter.GAIA, NOW)
    assert await _looks(trip) == [SOON]
    # The look is planned already: a second subtask done meanwhile does not push it back.
    await close(await _read(train), TaskCompleter.GAIA, NOW + timedelta(seconds=20))

    assert await _looks(trip) == [SOON]


async def test_a_later_look_is_brought_forward(world: World) -> None:
    trip = await world.make(title="Plan the trip")
    hotel = await world.make(title="Find a hotel", parent_id=trip)
    train = await world.make(title="Book the train", parent_id=trip)
    await _wait(world, trip, WaitingOn.SUBTASKS)
    await close(await _read(hotel), TaskCompleter.GAIA, NOW + MINUTE)

    await close(await _read(train), TaskCompleter.GAIA, NOW)

    assert await _looks(trip) == [SOON]


@pytest.mark.parametrize(
    ("waiting_on", "is_paused"),
    [(WaitingOn.TIME, False), (None, False), (WaitingOn.SUBTASKS, True)],
    ids=["waiting on something else", "waiting on nothing", "paused"],
)
async def test_any_other_parent_is_left_alone(
    world: World, waiting_on: WaitingOn | None, is_paused: bool
) -> None:
    trip = await world.make(title="Plan the trip")
    hotel = await world.make(title="Find a hotel", parent_id=trip)
    await _wait(world, trip, waiting_on)
    if is_paused:
        await pause_for(await _read(trip), DeactivationReason.USER_DORMANT, NOW - DAY)

    await close(await _read(hotel), TaskCompleter.GAIA, NOW)

    assert await _looks(trip) == []


async def test_the_look_gaia_already_took_is_planned_anew(world: World) -> None:
    trip = await world.make(title="Plan the trip")
    first = await world.make(title="Find a hotel", parent_id=trip)
    second = await world.make(title="Book the train", parent_id=trip)
    await _wait(world, trip, WaitingOn.SUBTASKS)
    await close(await _read(first), TaskCompleter.GAIA, NOW)
    async with world.db.begin() as connection:
        await connection.execute(
            text(
                "UPDATE task_triggers SET status = 'ended', next_fire_at = NULL WHERE task_id = :id"
            ),
            {"id": trip},
        )

    await close(await _read(second), TaskCompleter.GAIA, NOW + HOUR)

    [look] = (await task_trigger_repository.for_tasks(ME, [trip]))[trip]
    assert (look.status, look.next_fire_at) == (TriggerStatus.ACTIVE, SOON + HOUR)


async def test_only_its_own_question_is_closed_and_its_cards_are_owed_by_its_own_user(
    world: World,
) -> None:
    task, other = await world.make(), await world.make()
    for asker in (task, other):
        run = AgentConfigurableView(
            execution_mode="background",
            task_run_id="run",
            active_task_id=asker,
            conversation_id=await talking.open_chat(ME, asker),
            user_id=ME,
        )
        await ask_question(run, ME, "Which one?", about="the seat")

    await stop_asking(await _read(task), "once")

    left = [await open_question_of(ME, WaiterKind.TASK, asker) for asker in (task, other)]
    assert [question is None for question in left] == [True, False]
    async with world.db.connect() as connection:
        rows = await connection.execute(
            text("SELECT user_id, payload FROM outbox WHERE effect = 'task_asks'")
        )
        [(owner, owed)] = rows.all()
    assert (owner, owed["user_id"], owed["task_id"]) == (ME, ME, task)
