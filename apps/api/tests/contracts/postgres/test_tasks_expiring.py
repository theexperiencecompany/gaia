"""The last day of what a task waits for, and of a task itself: ended once, and never left hanging."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import DAY, ME, MINUTE, World, changed_meanwhile
from tests.helpers import captured_wide_event

from app.agents.prompts.task_prompts import LAST_DAY_NOTE, NEVER_CAME_NOTE, WATCH_OVER_NOTE
from app.constants.task_work import TaskCompleter
from app.constants.tasks import TriggerStatus
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.task_models import TaskDocument, TaskExtras, TaskUpdate
from app.schemas.tasks import TaskCreateRequest
from app.services.tasks import making, writing
from app.services.tasks.engine import expiring
from app.services.tasks.engine.expiring import end_expired
from app.services.tasks.engine.starting import run_now

SHOP = "https://shop.example/desk"
#: Half past midnight on Tuesday in Kolkata, still Monday in UTC.
ENDS = datetime(2027, 1, 4, 19, 0, tzinfo=UTC)
TUESDAY = "Tuesday 05 January"
WATCH = {
    "kind": "watch",
    "sentence": "tell me when the desk is under 40",
    "template": "threshold",
    "source": {"rung": "page", "label": "Desk", "url": SHOP, "pick": {"kind": "css", "at": "#p"}},
    "condition": {"direction": "below", "value": 40},
    "every_minutes": 60,
}


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    here = World(pg_engine, ENDS - DAY)
    await here.move_to("Asia/Kolkata")
    here.web.put(SHOP, "<html><body><b id='p'>$50</b></body></html>")
    return here


async def _look(now: datetime) -> int:
    """Look once, and fail if anything it handled broke."""
    async with captured_wide_event() as event:
        ended = await end_expired(now)
    assert event.get("errors") is None
    return ended


async def _notes(world: World, task_id: str) -> list[tuple[str, str, datetime]]:
    """Return what the task's next run is told, by what names it, and when it may start."""
    async with world.db.connect() as connection:
        rows = await connection.execute(
            text(
                "SELECT event_key, payload ->> 'note', ready_at FROM task_events"
                " WHERE task_id = :id AND user_id = :me AND trigger_id IS NULL"
            ),
            {"id": task_id, "me": ME},
        )
        return [(str(key), str(note), at) for key, note, at in rows]


async def _read(task_id: str) -> TaskDocument:
    task = await task_repository.get(task_id, user_id=ME)
    assert task is not None
    return task


# ---- what a task waits for ----


async def test_what_never_came_by_its_last_day_is_told_to_the_task_once(world: World) -> None:
    task = await world.make()
    listener = await world.listen(task, expires_at=ENDS, provider_trigger_ids=["ti_1"])

    assert [await _look(at) for at in (ENDS - MINUTE, ENDS, ENDS + MINUTE)] == [0, 1, 0]

    ended = await world.trigger(task)
    assert (ended.status, ended.provider_trigger_ids) == (TriggerStatus.ENDED, [])
    note = NEVER_CAME_NOTE.format(event="gmail_new_message", day=TUESDAY)
    assert await _notes(world, task) == [(f"never_came:{listener}", note, ENDS)]


async def test_a_watch_is_named_in_the_users_words_and_stops_being_read(world: World) -> None:
    with world.clock(), world.web.open():
        request = TaskCreateRequest.model_validate(
            {"title": "Desk", "assignee": "gaia", "triggers": [{**WATCH, "expires_at": ENDS}]}
        )
        task = (await making.make_task(ME, request, world.zone)).id
    assert (await world.trigger(task)).next_fire_at is not None

    assert await _look(ENDS) == 1

    ended = await world.trigger(task)
    assert (ended.status, ended.next_fire_at) == (TriggerStatus.ENDED, None)
    note = NEVER_CAME_NOTE.format(event='"tell me when the desk is under 40"', day=TUESDAY)
    assert [said for _, said, _ in await _notes(world, task)] == [note]


async def test_a_link_nobody_called_is_named_as_one_on_a_day_of_no_ones_zone(world: World) -> None:
    task = await world.make({"kind": "webhook", "expires_at": ENDS})
    async with world.db.begin() as connection:
        await connection.execute(text("UPDATE users SET timezone = NULL"))

    await _look(ENDS)

    note = NEVER_CAME_NOTE.format(event="a request to its link", day="Monday 04 January")
    assert [said for _, said, _ in await _notes(world, task)] == [note]


async def test_what_was_heard_before_the_last_day_is_still_read_after_it(world: World) -> None:
    task = await world.make()
    listener = await world.listen(task, expires_at=ENDS)
    world.now = ENDS - timedelta(seconds=1)
    await world.mail(listener, "mail-1")

    await _look(ENDS)

    assert (await _read(task)).completed_at is None
    assert await _notes(world, task) == []
    world.now = ENDS + MINUTE
    assert await world.tick() == 1


async def _heard_once(world: World, task: str, set_by: str = "user") -> str:
    """Let the task hear one email and finish the run it started."""
    heard = await world.listen(task, expires_at=ENDS, set_by=set_by)
    await world.mail(heard, "mail-1")
    world.now += 5 * MINUTE
    await world.tick()
    await world.play(task)
    return heard


async def test_a_task_that_heard_what_the_user_asked_to_hear_is_done_with_its_last_day(
    world: World,
) -> None:
    task = await world.make()
    await _heard_once(world, task)

    assert await _look(ENDS) == 1

    done = await _read(task)
    assert (done.completed_by, done.completed_at) == (TaskCompleter.SYSTEM, ENDS)
    assert await _notes(world, task) == []


async def test_a_task_gaia_was_listening_for_is_looked_at_once_more(world: World) -> None:
    task = await world.make()
    heard = await _heard_once(world, task, set_by="gaia")

    await _look(ENDS)

    note = WATCH_OVER_NOTE.format(event="gmail_new_message")
    assert await _notes(world, task) == [(f"watch_over:{heard}", note, ENDS)]


@pytest.mark.parametrize("what", ["another start", "a live run", "a waiting email", "switched off"])
async def test_a_task_with_anything_left_to_go_on_is_left_open(world: World, what: str) -> None:
    task = await world.make()
    await _heard_once(world, task)
    match what:
        case "another start":
            await world.listen(task, "invoices")
        case "a live run":
            await run_now(ME, task, world.now)
        case "a waiting email":
            await world.mail(f"mail-{task}", "mail-2")
        case _:
            await world.change(task, is_paused=True)

    await _look(ENDS)

    assert (await _read(task)).completed_at is None
    assert await _notes(world, task) == []


async def test_a_task_that_waited_for_another_which_was_never_done_is_over_with_it(
    world: World,
) -> None:
    first = await world.make()
    task = await world.make({"kind": "task", "after_task_id": first, "expires_at": ENDS})

    await _look(ENDS)

    assert (await _read(task)).completed_by is TaskCompleter.SYSTEM
    assert await _notes(world, task) == []


@pytest.mark.parametrize(
    "change", ["the task deleted", "taken off", "ended by another", "given longer", "for good"]
)
async def test_a_listener_that_changed_since_the_look_began_is_not_ended(
    world: World, change: str
) -> None:
    task = await world.make()
    listener = await world.listen(task, expires_at=ENDS)

    async def _change() -> None:
        updates = {
            "ended by another": text("UPDATE task_triggers SET status = 'ended'"),
            "given longer": text(
                "UPDATE task_triggers SET expires_at = expires_at + interval '1 day'"
            ),
            "for good": text("UPDATE task_triggers SET expires_at = NULL"),
        }
        if change == "the task deleted":
            await writing.delete_task(ME, task)
        elif change == "taken off":
            await writing.remove_trigger(ME, task, listener)
        else:
            async with world.db.begin() as connection:
                await connection.execute(updates[change])

    async with changed_meanwhile(task_trigger_repository, "past_last_day", _change):
        assert await _look(ENDS) == 0
    assert await _notes(world, task) == []


# ---- a task itself ----


async def _until(world: World, ends: datetime, **fields: object) -> str:
    task = await world.make(**fields)
    await task_repository.update(task, user_id=ME, update=TaskUpdate(expires_at=ends))
    return task


async def test_a_task_past_its_last_day_is_wrapped_up_by_gaia_once(world: World) -> None:
    task = await _until(world, ENDS)

    assert [await _look(at) for at in (ENDS - MINUTE, ENDS, ENDS + MINUTE)] == [0, 1, 0]

    note = LAST_DAY_NOTE.format(day=TUESDAY)
    assert await _notes(world, task) == [(f"last_day:{ENDS.isoformat()}", note, ENDS)]
    assert (await _read(task)).expires_at is None


async def test_the_users_own_and_a_mail_thread_gone_quiet_are_simply_closed(world: World) -> None:
    own = await _until(world, ENDS, assignee="user")
    thread = await making.make_task(
        ME,
        TaskCreateRequest.model_validate({"title": "Lease", "assignee": "gaia"}),
        "UTC",
        TaskExtras(external_ref=ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="t-1")),
    )
    await task_repository.update(thread.id, user_id=ME, update=TaskUpdate(expires_at=ENDS))

    assert await _look(ENDS) == 2

    for task in (own, thread.id):
        done = await _read(task)
        assert (done.completed_by, done.completed_at) == (TaskCompleter.SYSTEM, ENDS)
        assert await _notes(world, task) == []


@pytest.mark.parametrize("change", ["deleted", "done", "given longer", "for good"])
async def test_a_task_that_changed_since_the_look_began_is_not_wrapped_up(
    world: World, change: str
) -> None:
    task = await _until(world, ENDS)

    async def _change() -> None:
        match change:
            case "deleted":
                await writing.delete_task(ME, task)
            case "done":
                await world.change(task, is_done=True)
            case _:
                later = ENDS + DAY if change == "given longer" else None
                await task_repository.update(task, user_id=ME, update=TaskUpdate(expires_at=later))

    async with changed_meanwhile(task_repository, "past_last_day", _change):
        assert await _look(ENDS) == 0
    assert await _notes(world, task) == []


async def test_one_look_ends_a_bounded_number_and_the_next_the_rest(world: World) -> None:
    for _ in range(3):
        await world.listen(await world.make(), expires_at=ENDS)
        await _until(world, ENDS)

    with patch.object(expiring, "TASK_START_BATCH", 2):
        assert [await _look(ENDS), await _look(ENDS + MINUTE), await _look(ENDS + DAY)] == [4, 2, 0]
