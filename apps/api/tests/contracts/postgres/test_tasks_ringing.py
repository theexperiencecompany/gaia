"""One look at the reminders: what it rings, what changed under it, and what putting one off makes."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, time, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import DAY, HOUR, ME, MINUTE, World
from tests.helpers import captured_wide_event, ensure_postgres_conversation
import time_machine

from app.constants.notifications import NotificationKind
from app.constants.tasks import REMINDER_FOLLOW_UP_AFTER
from app.db.repositories.notifications import notification_repository
from app.db.repositories.tasks import task_repository
from app.models.notification.details_models import TaskNotification
from app.models.notification.notification_models import (
    NotificationContent,
    NotificationRecord,
    NotificationRequest,
    NotificationSourceEnum,
)
from app.models.task_models import TaskDocument, TaskUpdate
from app.services.tasks import keeping_up, writing
from app.services.tasks.engine import reminding
from app.services.tasks.engine.reminding import ring_due
from app.services.tasks.engine.snoozing import snooze
from app.services.tasks.engine.telling import reminder_notice_id
from app.utils.errors import AppError

KOLKATA = "Asia/Kolkata"
CHAT = "8f2a1c4e-0b3d-4a71-9c62-5d8e1f0a7b34"
#: Nine in the morning in Kolkata.
NINE = datetime(2027, 1, 4, 3, 30, tzinfo=UTC)
IGNORED = NINE + REMINDER_FOLLOW_UP_AFTER


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    return World(pg_engine, NINE - HOUR, KOLKATA)


async def _remind_me(world: World, *triggers: dict[str, object], **fields: object) -> str:
    due = {} if triggers else {"due": {"on": "2027-01-04", "time": "09:00"}}
    return await world.make(
        *triggers, **{"title": "Call mum", "assignee": "user", "is_reminder": True, **due, **fields}
    )


async def _owed(world: World) -> list[tuple[str, str, bool]]:
    """Return whose reminder messages are owed, for which task, and which are follow-ups."""
    async with world.db.connect() as connection:
        rows = await connection.execute(
            text(
                "SELECT user_id, payload ->> 'task_id', (payload ->> 'is_follow_up')::bool"
                " FROM outbox WHERE effect = 'task_reminder' ORDER BY seq"
            )
        )
        return [(str(user), str(task), bool(late)) for user, task, late in rows]


@asynccontextmanager
async def _meanwhile(finder: str, change: Callable[[], Awaitable[None]]) -> AsyncGenerator[None]:
    """Have something change between a look's list of what is due and its handling of it."""
    read = getattr(task_repository, finder)

    async def _then_changed(*args: object, **kwargs: object) -> list[TaskDocument]:
        found: list[TaskDocument] = await read(*args, **kwargs)
        await change()
        return found

    with patch.object(task_repository, finder, _then_changed):
        yield


async def _look(now: datetime) -> int:
    """Look once, and fail if anything it handled broke."""
    async with captured_wide_event() as event:
        handled = await ring_due(now)
    assert event.get("errors") is None
    return handled


async def test_a_reminder_rings_for_its_own_user_and_an_ignored_one_once_more(
    world: World,
) -> None:
    task = await _remind_me(world)

    assert [await _look(at) for at in (NINE, NINE + HOUR, IGNORED, IGNORED + DAY)] == [1, 0, 1, 0]
    assert await _owed(world) == [(ME, task, False), (ME, task, True)]


async def test_one_look_takes_a_bounded_number_and_the_next_the_rest(world: World) -> None:
    for _ in range(3):
        await _remind_me(world)

    with patch.object(reminding, "TASK_START_BATCH", 2):
        assert [await _look(NINE), await _look(NINE + MINUTE)] == [2, 1]
        assert [await _look(IGNORED + MINUTE), await _look(IGNORED + HOUR)] == [2, 1]


async def test_a_daily_one_ticked_after_it_rang_is_left_alone_and_the_next_day_it_is_not(
    world: World,
) -> None:
    task = await _remind_me(world, {"kind": "schedule", "cron": "0 9 * * *"})
    world.now = NINE
    await world.tick()
    world.now += MINUTE
    await world.change(task, is_done=True)
    # Held up until the next morning, the look must still not ask about the day that was done.
    assert await _look(NINE + DAY) == 0
    world.now = NINE + DAY
    await world.tick()
    assert await _look(IGNORED + DAY) == 1
    assert [late for _, _, late in await _owed(world)] == [False, False, True]


async def test_a_ticked_one_is_looked_at_once_and_not_on_every_look_after(world: World) -> None:
    task = await _remind_me(world, {"kind": "schedule", "cron": "0 9 * * *"})
    world.now = NINE
    await world.tick()
    await world.change(task, is_done=True)

    await _look(IGNORED)

    assert await task_repository.ignored_since(IGNORED, limit=10) == []
    looked_at = await task_repository.get(task, user_id=ME)
    assert looked_at is not None and looked_at.reminder_count == 2


async def _set(task_id: str, **columns: object) -> None:
    await task_repository.update(
        task_id, user_id=ME, update=TaskUpdate.model_validate(dict(columns))
    )


@pytest.mark.parametrize("change", ["done", "deleted", "moved", "timeless", "rung by another"])
async def test_one_that_changed_since_the_look_began_does_not_ring(
    world: World, change: str
) -> None:
    task = await _remind_me(world)

    async def _change() -> None:
        match change:
            case "done":
                await world.change(task, is_done=True)
            case "deleted":
                await writing.delete_task(ME, task)
            case "moved":
                await world.change(task, due={"on": "2027-01-04", "time": "09:01"})
            case "timeless":
                await world.change(task, due={"on": "2027-01-04"}, is_reminder=False)
            case _:
                await _set(task, reminded_at=NINE, reminder_count=1)

    async with _meanwhile("due_to_ring", _change):
        assert await _look(NINE) == 0
    assert await _owed(world) == []


@pytest.mark.parametrize("change", ["done", "deleted", "moved", "rang anew", "asked by another"])
async def test_one_answered_since_the_look_began_is_not_followed_up(
    world: World, change: str
) -> None:
    task = await _remind_me(world)
    await _look(NINE)

    async def _change() -> None:
        match change:
            case "done":
                await world.change(task, is_done=True)
            case "deleted":
                await writing.delete_task(ME, task)
            case "moved":
                await world.change(task, due={"on": "2027-01-05", "time": "09:00"})
            case "rang anew":
                await _set(task, reminded_at=NINE + MINUTE, reminder_count=1)
            case _:
                await _set(task, reminder_count=2)

    async with _meanwhile("ignored_since", _change):
        assert await _look(IGNORED) == 0
    assert [late for _, _, late in await _owed(world)] == [False]


# ---- putting it off ----


@pytest.fixture
def searched() -> Iterator[AsyncMock]:
    """Record the tasks search is told to read again."""
    with patch.object(keeping_up, "index_task", AsyncMock()) as searched:
        yield searched


async def _notice(task_id: str) -> str:
    """Keep the notification the ring at nine sent, as delivery does, and return its id."""
    task = await task_repository.get(task_id, user_id=ME)
    assert task is not None
    request = NotificationRequest(
        id=reminder_notice_id(task, NINE, is_follow_up=False),
        user_id=ME,
        source=NotificationSourceEnum.AI_REMINDER,
        priority=1,
        content=NotificationContent(title="Call mum", body="Call mum"),
        details=TaskNotification(kind=NotificationKind.TASK, task_id=task_id),
        created_at=NINE,
    )
    await notification_repository.insert_if_absent(
        NotificationRecord(id=request.id, user_id=ME, created_at=NINE, original_request=request)
    )
    return request.id


async def _put_off(task_id: str, notice: str, timezone: str = KOLKATA) -> TaskDocument:
    with time_machine.travel(NINE + timedelta(minutes=20, seconds=41, microseconds=7), tick=False):
        again = await snooze(ME, task_id, notice, timezone)
    task = await task_repository.get(again, user_id=ME)
    assert task is not None
    return task


async def test_one_put_off_rings_an_hour_later_on_the_minute_on_the_users_clock(
    world: World,
) -> None:
    task = await _remind_me(world)
    await _look(NINE)

    put_off = await _put_off(task, await _notice(task))

    assert (put_off.id, put_off.due_on, put_off.due_time, put_off.due_timezone) == (
        task,
        date(2027, 1, 4),
        time(10, 20),
        KOLKATA,
    )


async def test_the_extra_ring_of_a_repeating_one_is_the_same_reminder_for_one_time(
    world: World, searched: AsyncMock
) -> None:
    task = await _remind_me(
        world,
        {"kind": "schedule", "cron": "0 9 * * *"},
        body="About Sunday",
        delivery_channel="telegram",
    )
    await ensure_postgres_conversation(world.db, CHAT, ME)
    async with world.db.begin() as connection:
        await connection.execute(
            text("UPDATE tasks SET source_conversation_id = :chat WHERE id = :id"),
            {"chat": CHAT, "id": task},
        )
    world.now = NINE
    await world.tick()
    searched.reset_mock()

    extra = await _put_off(task, await _notice(task))

    asked = await task_repository.get(task, user_id=ME)
    assert asked is not None
    kept = {"title", "body", "delivery", "delivery_channel", "origin", "source_conversation_id"}
    assert extra.model_dump(include=kept) == asked.model_dump(include=kept)
    assert (extra.id != task, extra.is_reminder, extra.assignee) == (True, True, asked.assignee)
    assert (extra.due_on, extra.due_time, extra.due_timezone) == (
        date(2027, 1, 4),
        time(10, 20),
        KOLKATA,
    )
    searched.assert_called_once_with(ME, extra.id)


async def test_a_finished_one_and_a_ring_that_never_was_are_refused_by_the_tasks_id(
    world: World,
) -> None:
    task = await _remind_me(world)
    await _look(NINE)
    notice = await _notice(task)
    with pytest.raises(AppError) as never_rang:
        await snooze(ME, task, "no-such-notice", KOLKATA)
    await world.change(task, is_done=True)
    with pytest.raises(AppError) as finished:
        await snooze(ME, task, notice, KOLKATA)

    assert [refused.value.meta for refused in (never_rang, finished)] == [{"task_id": task}] * 2
