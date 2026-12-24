"""Reminders on the real database: they ring on time, once, and an ignored one is followed up once."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import ExitStack
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import DAY, HOUR, ME, MINUTE, World
from tests.helpers import last_await

from app.constants.tasks import REMINDER_FOLLOW_UP_AFTER
from app.db.repositories.notifications import notification_repository
from app.models.notification.notification_models import NotificationRecord, NotificationRequest
from app.models.outbox_models import TaskReminder
from app.models.task_models import TaskDocument
from app.schemas.tasks import ScheduleTriggerInput
from app.services.notification_service import notification_service
from app.services.tasks import keeping_up
from app.services.tasks.engine import telling
from app.services.tasks.engine.reminding import ring_due
from app.services.tasks.engine.snoozing import snooze
from app.services.tasks.engine.telling import IgnoredReminder, remind
from app.services.tasks.reading import require_task
from app.utils.errors import AppError
from shared.py.analytics.catalog.base import ServerEvent

#: Six in the morning in Kolkata.
START = datetime(2027, 1, 4, 0, 30, tzinfo=UTC)
AT_NINE = {"on": "2027-01-04", "time": "09:00"}
NINE = datetime(2027, 1, 4, 3, 30, tzinfo=UTC)
SOMEONE_ELSE = "6812f0b3c9a14e2b7d5a9b02"
DAILY = {"kind": "schedule", "cron": "0 9 * * *"}


@pytest.fixture
def pooled_connections() -> bool:
    return True


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    here = World(pg_engine, START)
    await here.move_to(here.zone)
    return here


async def _remind_me(world: World, *triggers: Mapping[str, object], **fields: object) -> str:
    due = {} if triggers or "due" in fields else {"due": AT_NINE}
    return await world.make(
        *triggers,
        **{"title": "Call mum", "assignee": "user", "is_reminder": True, **due, **fields},
    )


async def _owed(world: World) -> list[TaskReminder]:
    """Return every reminder message owed so far, oldest first."""
    async with world.db.connect() as connection:
        rows = await connection.execute(
            text("SELECT payload FROM outbox WHERE effect = 'task_reminder' ORDER BY seq")
        )
        return [TaskReminder.model_validate(row[0]) for row in rows]


async def _through(world: World, span: timedelta, step: timedelta = 10 * MINUTE) -> None:
    until = world.now + span
    while world.now < until:
        world.now += step
        await world.tick(schedulers=3)


async def _rings(world: World) -> list[tuple[datetime, bool]]:
    return [(owed.rang_at, owed.is_follow_up) for owed in await _owed(world)]


async def test_a_reminder_rings_at_its_time_and_an_ignored_one_once_more(world: World) -> None:
    await _remind_me(world)
    await _through(world, 5 * DAY, step=30 * MINUTE)
    assert await _rings(world) == [(NINE, False), (NINE, True)]


async def test_a_look_counts_the_reminders_it_rang_and_followed_up(world: World) -> None:
    await _remind_me(world)
    assert await ring_due(NINE - MINUTE) == 0
    assert await ring_due(NINE) == 1
    assert await ring_due(NINE + REMINDER_FOLLOW_UP_AFTER - MINUTE) == 0
    assert await ring_due(NINE + REMINDER_FOLLOW_UP_AFTER) == 1
    assert await ring_due(NINE + 10 * REMINDER_FOLLOW_UP_AFTER) == 0
    assert await _rings(world) == [(NINE, False), (NINE, True)]


async def test_one_you_ticked_off_in_time_never_rings_and_after_it_rang_is_not_chased(
    world: World,
) -> None:
    early, late = await _remind_me(world), await _remind_me(world, title="Pay rent")
    await world.change(early, is_done=True)
    await _through(world, 3 * HOUR)
    await world.change(late, is_done=True)
    await _through(world, DAY)
    assert [(owed.task_id, owed.is_follow_up) for owed in await _owed(world)] == [(late, False)]


async def test_a_day_without_a_time_or_a_todo_for_the_brief_never_rings(world: World) -> None:
    await _remind_me(world, due={"on": "2027-01-04"}, is_reminder=False)
    await _remind_me(world, delivery="brief", is_reminder=False)
    await _through(world, 2 * DAY, step=HOUR)
    assert await _owed(world) == []


async def test_a_todo_with_a_time_but_no_bell_is_told_once_and_never_chased(world: World) -> None:
    await _remind_me(world, is_reminder=False)
    await _through(world, DAY)
    assert await _rings(world) == [(NINE, False)]


async def test_moving_it_rings_only_at_the_new_time_even_after_it_rang(world: World) -> None:
    task = await _remind_me(world)
    await world.change(task, due={"on": "2027-01-04", "time": "10:00"})
    await _through(world, 4 * HOUR)
    await world.change(task, due={"on": "2027-01-04", "time": "11:00"})
    await _through(world, 2 * HOUR)
    assert await _rings(world) == [(NINE + HOUR, False), (NINE + 2 * HOUR, False)]


async def test_a_daily_one_rings_every_day_except_the_day_you_did_it_early(world: World) -> None:
    task = await _remind_me(world, DAILY)
    await _through(world, DAY, step=30 * MINUTE)
    await world.change(task, is_done=True)
    await _through(world, 2 * DAY, step=30 * MINUTE)
    rung = [at for at, is_follow_up in await _rings(world) if not is_follow_up]
    assert rung == [NINE, NINE + 2 * DAY]


async def test_one_switched_off_stays_quiet_and_rings_late_once_it_is_back(world: World) -> None:
    task = await _remind_me(world)
    await world.change(task, is_paused=True)
    await _through(world, DAY, step=HOUR)
    assert await _owed(world) == []
    await world.change(task, is_paused=False)
    await _through(world, HOUR)
    assert len(await _owed(world)) == 1


async def test_a_daily_reminder_moved_to_the_evening_forgets_the_morning(world: World) -> None:
    task = await _remind_me(world, DAILY)
    await world.retime(task, ScheduleTriggerInput(cron="0 20 * * *"))
    await _through(world, DAY, step=30 * MINUTE)
    assert [at for at, late in await _rings(world) if not late] == [NINE + 11 * HOUR]


# ---- what is said ----


@pytest.fixture
def sent() -> Iterator[AsyncMock]:
    """Record the messages; the real clock is long past these reminders, which nothing here reads."""
    notify = AsyncMock()
    notify.return_value.target = None
    with ExitStack() as stack:
        stack.enter_context(patch.object(notification_service, "notify", notify))
        stack.enter_context(patch.object(telling, "is_paid", AsyncMock(return_value=True)))
        yield notify


async def _rung(world: World, *triggers: Mapping[str, object], **fields: object) -> TaskReminder:
    await _remind_me(world, *triggers, **fields)
    await _through(world, 7 * HOUR, step=30 * MINUTE)
    ring, follow_up = await _owed(world)
    assert (ring.is_follow_up, follow_up.is_follow_up) == (False, True)
    return follow_up


async def _answered(owed: TaskReminder, **read: object) -> TaskDocument:
    said = IgnoredReminder.model_validate({"later_at": None, "message": None, **read})
    with patch.object(telling, "ainvoke_structured", AsyncMock(return_value=said)):
        await remind(owed)
    return await require_task(ME, owed.task_id)


async def test_it_rings_in_your_own_words_and_through_quiet_hours(
    world: World, sent: AsyncMock
) -> None:
    await _remind_me(world, body="About Sunday")
    await _through(world, 3 * HOUR)
    [owed] = await _owed(world)
    await remind(owed)
    await remind(owed)
    requests: list[NotificationRequest] = [call.args[0] for call in sent.await_args_list]
    assert requests[0].message == "Call mum\nAbout Sunday"
    assert (requests[0].content.title, requests[0].content.body) == ("Call mum", "About Sunday")
    assert requests[0].message_class.value == "user_timed"
    assert requests[0].id == requests[1].id


async def test_one_with_only_a_title_says_it_once(world: World, sent: AsyncMock) -> None:
    await _remind_me(world)
    await _through(world, 3 * HOUR)
    [owed] = await _owed(world)
    await remind(owed)
    request: NotificationRequest = last_await(sent).args[0]
    assert request.message == "Call mum"
    assert request.content.title == "Call mum"
    assert request.content.body.startswith("Reminder for ")


async def test_a_message_owed_for_an_old_time_is_not_sent(world: World, sent: AsyncMock) -> None:
    task = await _remind_me(world)
    await _through(world, 3 * HOUR)
    [owed] = await _owed(world)
    await world.change(task, due={"on": "2027-01-05", "time": "09:00"})
    await remind(owed)
    sent.assert_not_awaited()


async def test_saying_you_did_it_ticks_it_off_without_another_message(
    world: World, sent: AsyncMock
) -> None:
    task = await _answered(await _rung(world), verdict="done")
    assert task.completed_at is not None
    sent.assert_not_awaited()


async def test_saying_later_moves_it_and_it_rings_then(world: World, sent: AsyncMock) -> None:
    later = datetime.now(UTC).replace(second=0, microsecond=0) + 30 * DAY
    task = await _answered(await _rung(world), verdict="later", later_at=later)
    assert (task.due_at, task.reminded_at, task.reminder_count) == (later, None, 0)
    sent.assert_not_awaited()


async def test_saying_nothing_gets_one_friendly_line(world: World, sent: AsyncMock) -> None:
    await _answered(await _rung(world), verdict="still_open", message="Did you get hold of mum?")
    assert last_await(sent).args[0].message == "Did you get hold of mum?"
    assert last_await(sent).args[0].message_class.value == "routine"


async def test_a_daily_one_you_put_off_just_comes_round_again(
    world: World, sent: AsyncMock
) -> None:
    owed = await _rung(world, DAILY)
    task = await _answered(owed, verdict="later", later_at=datetime.now(UTC) + DAY)
    assert task.due_on is None
    sent.assert_not_awaited()


async def test_a_lapsed_plan_switches_it_off_instead_of_ringing(
    world: World, sent: AsyncMock
) -> None:
    await _remind_me(world)
    await _through(world, 3 * HOUR)
    [owed] = await _owed(world)
    with patch.object(telling, "is_paid", AsyncMock(return_value=False)):
        await remind(owed)
    assert (await require_task(ME, owed.task_id)).pause_reason is not None
    sent.assert_not_awaited()


# ---- putting it off ----


async def _notified(world: World, sent: AsyncMock) -> str:
    """Send the last ring owed, keep its notification as delivery does, and return its id."""
    await remind((await _owed(world))[-1])
    request: NotificationRequest = last_await(sent).args[0]
    await notification_repository.insert_if_absent(
        NotificationRecord(
            id=request.id,
            user_id=request.user_id,
            created_at=request.created_at,
            original_request=request,
        )
    )
    return request.id


async def _snooze(user_id: str, task_id: str, notice: str) -> TaskDocument:
    again = await snooze(user_id, task_id, notice, "Asia/Kolkata")
    return await require_task(user_id, again)


@pytest.fixture
def captured() -> Iterator[list[ServerEvent]]:
    events: list[ServerEvent] = []
    with patch.object(keeping_up, "capture", lambda _user, event: events.append(event)):
        yield events


async def test_one_that_rang_can_be_put_off_an_hour_once_for_each_time_it_rang(
    world: World, sent: AsyncMock, captured: list[ServerEvent]
) -> None:
    task = await _remind_me(world)
    await _through(world, 3 * HOUR)
    first = await _notified(world, sent)

    before = datetime.now(UTC).replace(second=0, microsecond=0)
    put_off = await _snooze(ME, task, first)
    assert put_off.id == task
    assert put_off.due_at is not None
    assert before + HOUR <= put_off.due_at <= datetime.now(UTC) + HOUR
    assert (put_off.reminded_at, put_off.reminder_count) == (None, 0)
    # The same button again changes nothing, nor does it once the reminder has rung anew.
    assert (await _snooze(ME, task, first)).due_at == put_off.due_at
    world.now = put_off.due_at + MINUTE
    await world.tick()
    rang = await _snooze(ME, task, first)
    assert (rang.due_at, rang.reminder_count) == (put_off.due_at, 1)
    # That ring is another, which can be put off too.
    second = await _notified(world, sent)
    assert (await _snooze(ME, task, second)).reminded_at is None
    assert [event.event for event in captured].count("task:reminder_snoozed") == 2


async def test_the_follow_up_can_be_put_off_as_well(world: World, sent: AsyncMock) -> None:
    owed = await _rung(world)
    said = IgnoredReminder(verdict="still_open", later_at=None, message="Did you call?")
    with patch.object(telling, "ainvoke_structured", AsyncMock(return_value=said)):
        notice = await _notified(world, sent)
    assert (await _snooze(ME, owed.task_id, notice)).reminded_at is None


async def test_a_daily_one_keeps_its_time_and_rings_once_more_beside_it(
    world: World, sent: AsyncMock, captured: list[ServerEvent]
) -> None:
    task = await _remind_me(world, DAILY, body="About Sunday")
    await _through(world, 3 * HOUR)
    notice = await _notified(world, sent)
    extra = await _snooze(ME, task, notice)
    assert extra.id != task
    assert (extra.title, extra.body, extra.is_reminder) == ("Call mum", "About Sunday", True)
    assert extra.due_at is not None
    assert datetime.now(UTC) + HOUR - 2 * MINUTE < extra.due_at <= datetime.now(UTC) + HOUR
    assert (await _snooze(ME, task, notice)).id == extra.id
    assert (await require_task(ME, task)).due_on is None
    assert [event.event for event in captured].count("task:reminder_snoozed") == 1


async def test_only_a_ring_of_this_users_open_reminder_can_be_put_off(
    world: World, make_user: MakeUser, sent: AsyncMock
) -> None:
    await make_user(SOMEONE_ELSE)
    task = await _remind_me(world)
    await _through(world, 3 * HOUR)
    notice = await _notified(world, sent)
    other = await _remind_me(world, title="Pay rent", due={"on": "2027-01-09", "time": "09:00"})
    for who, which, ring in ((SOMEONE_ELSE, task, notice), (ME, other, notice), (ME, task, "no")):
        with pytest.raises(AppError) as refused:
            await snooze(who, which, ring, "UTC")
        assert (refused.value.status_code, refused.value.code) == (404, "reminder_not_fired")
    await world.change(task, is_done=True)
    with pytest.raises(AppError, match="can't be snoozed any more"):
        await snooze(ME, task, notice, "UTC")
