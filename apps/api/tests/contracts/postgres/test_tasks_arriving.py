"""An event reaching a task: whether it is wanted, kept once, and how soon its run may start."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import DAY, HOUR, ME, MINUTE, World

from app.constants.tasks import EVENT_QUIET, EVENT_QUIET_CAP
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import TaskTriggerDocument, TaskUpdate
from app.services.tasks import writing
from app.services.tasks.engine.arriving import Pace, receive, tell_followers

NOW = datetime(2027, 1, 4, 3, 30, tzinfo=UTC)


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    return World(pg_engine, NOW)


async def _listener(world: World, **columns: object) -> TaskTriggerDocument:
    """Return a listener of a new task of GAIA's."""
    task = await world.make()
    listener = await world.listen(task)
    async with world.db.begin() as connection:
        for name, value in columns.items():
            await connection.execute(_SET[name], {"value": value, "id": listener})
    return await world.trigger(task)


_SET = {
    "status": text("UPDATE task_triggers SET status = :value WHERE id = :id"),
    "expires_at": text("UPDATE task_triggers SET expires_at = :value WHERE id = :id"),
    "max_fires": text("UPDATE task_triggers SET max_fires = :value WHERE id = :id"),
    "fire_count": text("UPDATE task_triggers SET fire_count = :value WHERE id = :id"),
    "next_fire_at": text("UPDATE task_triggers SET next_fire_at = :value WHERE id = :id"),
}


async def _kept(world: World) -> list[tuple[str, dict[str, object], str | None]]:
    async with world.db.connect() as connection:
        rows = await connection.execute(
            text(
                "SELECT event_key, payload, interrupts_because FROM task_events ORDER BY received_at"
            )
        )
        return [(str(key), dict(payload), why) for key, payload, why in rows]


async def _starts(listener: TaskTriggerDocument) -> datetime | None:
    stored = await task_trigger_repository.get(listener.id, user_id=ME)
    assert stored is not None
    return stored.next_fire_at


async def test_an_event_is_kept_once_and_starts_its_task_after_a_quiet_minute(
    world: World,
) -> None:
    listener = await _listener(world)

    assert await receive(listener, "mail-1", {"subject": "Rent"}, NOW)
    assert not await receive(listener, "mail-1", {"subject": "Rent"}, NOW + MINUTE)

    assert await _kept(world) == [("mail-1", {"subject": "Rent"}, None)]
    stored = await task_trigger_repository.get(listener.id, user_id=ME)
    assert stored is not None
    assert (stored.next_fire_at, stored.last_event_at) == (NOW + EVENT_QUIET, NOW)


async def test_a_burst_starts_one_run_a_quiet_minute_after_its_last_but_never_past_the_cap(
    world: World,
) -> None:
    listener = await _listener(world)
    pause = EVENT_QUIET - timedelta(seconds=1)
    at, starts = NOW, []
    while at < NOW + EVENT_QUIET_CAP + EVENT_QUIET:
        await receive(listener, at.isoformat(), {}, at)
        starts.append((at, await _starts(listener)))
        at += pause

    capped = NOW + EVENT_QUIET_CAP
    assert [start for _, start in starts] == [
        # Past the cap the run is due already, and no later email puts it off.
        min(moment + EVENT_QUIET, capped) if moment < capped else moment
        for moment, _ in starts
    ]


@pytest.mark.parametrize(
    ("pace", "starts"),
    [
        (Pace(is_urgent=True), NOW),
        (Pace(interrupts_because="the flight is cancelled"), NOW),
        (Pace(not_before=NOW + 8 * HOUR), NOW + 8 * HOUR),
        (Pace(not_before=NOW - HOUR), NOW + EVENT_QUIET),
    ],
    ids=["urgent", "worth waking for", "in quiet hours", "after quiet hours"],
)
async def test_an_event_sets_its_own_pace(world: World, pace: Pace, starts: datetime) -> None:
    listener = await _listener(world)

    await receive(listener, "mail-1", {}, NOW, pace)

    assert await _starts(listener) == starts
    assert [why for _, _, why in await _kept(world)] == [pace.interrupts_because]


async def test_a_run_already_due_is_not_put_off_by_one_more_event(world: World) -> None:
    listener = await _listener(world, next_fire_at=NOW)

    await receive(listener, "mail-1", {}, NOW)

    assert await _starts(listener) == NOW


async def test_events_that_waited_longer_than_the_cap_start_now_and_not_in_the_past(
    world: World,
) -> None:
    listener = await _listener(world)
    await receive(listener, "mail-1", {}, NOW - DAY)
    later = await task_trigger_repository.get(listener.id, user_id=ME)
    assert later is not None
    async with world.db.begin() as connection:
        await connection.execute(_SET["next_fire_at"], {"value": NOW + DAY, "id": listener.id})

    await receive(listener, "mail-2", {}, NOW)

    assert await _starts(listener) == NOW


@pytest.mark.parametrize(
    "columns",
    [{"status": "ended"}, {"expires_at": NOW}, {"max_fires": 2, "fire_count": 2}],
    ids=["ended", "on its last moment", "heard as often as asked"],
)
async def test_a_listener_that_is_over_hears_nothing(
    world: World, columns: dict[str, object]
) -> None:
    listener = await _listener(world, **columns)

    assert not await receive(listener, "mail-1", {}, NOW)
    assert await _kept(world) == []


async def test_one_with_a_moment_and_a_time_left_still_hears(world: World) -> None:
    listener = await _listener(
        world, expires_at=NOW + timedelta(seconds=1), max_fires=2, fire_count=1
    )

    assert await receive(listener, "mail-1", {}, NOW)


@pytest.mark.parametrize(
    "what", ["done", "deleted", "switched off by the user", "listener removed"]
)
async def test_a_task_that_wants_nothing_more_hears_nothing(world: World, what: str) -> None:
    listener = await _listener(world)
    match what:
        case "done":
            await world.change(listener.task_id, is_done=True)
        case "deleted":
            await writing.delete_task(ME, listener.task_id)
        case "switched off by the user":
            await world.change(listener.task_id, is_paused=True)
        case _:
            await writing.remove_trigger(ME, listener.task_id, listener.id)

    assert not await receive(listener, "mail-1", {}, NOW)
    assert await _kept(world) == []


async def test_a_to_do_of_the_users_own_is_started_by_no_event(world: World) -> None:
    listener = await _listener(world)
    async with world.db.begin() as connection:
        await connection.execute(text("UPDATE task_triggers SET status = 'ended'"))
        await connection.execute(text("UPDATE tasks SET assignee = 'user', delivery = 'now'"))
        await connection.execute(text("UPDATE task_triggers SET status = 'active'"))

    assert not await receive(listener, "mail-1", {}, NOW)


async def test_a_task_gaia_switched_off_keeps_it_and_starts_nothing_yet(world: World) -> None:
    listener = await _listener(world)
    off = TaskUpdate(paused_at=NOW, pause_reason=DeactivationReason.SUBSCRIPTION_LAPSED)
    await task_repository.update(listener.task_id, user_id=ME, update=off)

    assert await receive(listener, "mail-1", {}, NOW)

    assert len(await _kept(world)) == 1
    assert await _starts(listener) is None


async def test_the_tasks_that_wait_for_one_hear_which_it_was_at_once(world: World) -> None:
    first = await world.make()
    after = await world.make({"kind": "task", "after_task_id": first})

    await tell_followers(ME, first, "finish-1", NOW)

    assert await _kept(world) == [("finish-1", {"task_id": first}, None)]
    assert await _starts(await world.trigger(after)) == NOW
