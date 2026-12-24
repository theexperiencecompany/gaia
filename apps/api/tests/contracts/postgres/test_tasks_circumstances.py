"""Life around a user's tasks: plans lapse, apps sign out, people leave and return, in any order."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.contracts.postgres.task_world import DAY, ME, World
from tests.helpers import present

from app.constants.briefing import DAILY_BRIEFING_TASK_KEY
from app.constants.tasks import HEAR_APP_EVENT, TaskNeed, TriggerStatus
from app.db.repositories.tasks import task_repository
from app.models.app_event_models import AppEvent
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import TaskDocument
from app.services.tasks import reading
from app.services.tasks.engine import circumstances
from app.services.tasks.engine.circumstances import (
    account_removed,
    app_connected,
    app_lost,
    plan_lapsed,
    plan_restored,
    user_returned,
)
from app.services.tasks.engine.hearing import hear
from app.services.tasks.engine.pausing import pause_for
from app.services.triggers import base, get_handler_by_event
from app.utils.redis_utils import RedisPoolManager

DAILY = {"kind": "schedule", "cron": "0 9 * * *"}
WORK, HOME = "acct_work", "acct_home"


@pytest.fixture
def pooled_connections() -> bool:
    return True


@pytest.fixture
async def world(
    pg_engine: AsyncEngine, make_user: MakeUser, make_integration: MakeIntegration
) -> World:
    await make_user(ME)
    here = World(pg_engine, datetime.now(UTC))
    await here.move_to(here.zone)
    for app in ("gmail", "slack"):
        await make_integration(app)
        await _connection(here, app, "connected")
    async with pg_engine.begin() as connection:
        for position, account in enumerate((WORK, HOME)):
            await connection.execute(
                text(
                    "INSERT INTO user_integration_accounts (id, user_id, integration_id, position,"
                    " connected_account_id, label, connected_at)"
                    " VALUES (:id, :me, 'gmail', :position, :id, :id, now())"
                ),
                {"id": account, "me": ME, "position": position},
            )
    return here


async def _connection(world: World, app: str, status: str) -> None:
    async with world.db.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO user_integrations (user_id, integration_id, status)"
                " VALUES (:me, :app, :status)"
                " ON CONFLICT (user_id, integration_id) DO UPDATE SET status = excluded.status"
            ),
            {"me": ME, "app": app, "status": status},
        )


async def _task(task_id: str) -> TaskDocument:
    found = await task_repository.get(task_id, user_id=ME)
    assert found is not None
    return found


async def _needs(task_id: str) -> TaskNeed | None:
    return (await reading.get_task(ME, task_id)).needs


async def test_a_lapsed_plan_stops_gaia_and_paying_again_brings_back_only_that(
    world: World,
) -> None:
    daily, off = await world.make(DAILY), await world.make(DAILY)
    mine = await world.make(assignee="user", title="Buy milk")
    brief = await world.make(DAILY)
    async with world.db.begin() as connection:
        await connection.execute(
            text("UPDATE tasks SET system_key = :key WHERE id = :id"),
            {"key": DAILY_BRIEFING_TASK_KEY, "id": brief},
        )
    await world.change(off, is_paused=True)
    assert await plan_lapsed(ME) == 1
    assert (await _task(daily)).pause_reason is DeactivationReason.SUBSCRIPTION_LAPSED
    # The briefs wind themselves down, and nobody's own list is touched.
    assert (await _task(brief)).is_live and (await _task(mine)).is_live
    assert await plan_restored(ME) == 1
    assert (await _task(daily)).is_live
    assert (await world.trigger(daily)).next_fire_at is not None
    assert not (await _task(off)).is_live


async def test_switching_it_off_yourself_while_the_plan_is_lapsed_keeps_it_off(
    world: World,
) -> None:
    task = await world.make(DAILY)
    await plan_lapsed(ME)
    await world.change(task, is_paused=True)
    assert await plan_restored(ME) == 0
    assert not (await _task(task)).is_live


async def test_an_app_that_dies_stops_what_uses_it_until_it_is_back(world: World) -> None:
    mail = await world.make(DAILY, title="Sort mail", app_ids=["gmail"])
    both = await world.make(DAILY, title="Post mail", app_ids=["gmail", "slack"])
    other = await world.make(DAILY, app_ids=["slack"])
    await _connection(world, "gmail", "expired")
    stopped = await app_lost(ME, "gmail", WORK, is_primary=True, is_last=True)
    assert sorted(stopped) == ["Post mail", "Sort mail"]
    assert await _needs(mail) is TaskNeed.RECONNECT
    assert (await _task(other)).is_live
    # Slack goes too: Gmail coming back is not enough for the one that needs both.
    await _connection(world, "slack", "expired")
    await app_lost(ME, "slack", "acct_slack", is_primary=True, is_last=True)
    await _connection(world, "gmail", "connected")
    assert await app_connected(ME, "gmail", WORK, is_primary_live=True) == 1
    assert (await _task(mail)).is_live
    assert not (await _task(both)).is_live
    await _connection(world, "slack", "connected")
    assert await app_connected(ME, "slack", None, is_primary_live=True) == 2
    assert (await _task(both)).is_live


async def _status(world: World, task: str) -> TriggerStatus:
    return (await world.trigger(task)).status


async def test_losing_one_of_two_accounts_deafens_only_what_listens_to_it(world: World) -> None:
    work, home, every = [await world.make() for _ in range(3)]
    await world.listen(work, account_id=WORK)
    await world.listen(home, account_id=HOME)
    await world.listen(every)
    assert await app_lost(ME, "gmail", HOME, is_primary=False, is_last=False) == []
    assert [await _status(world, t) for t in (work, home, every)] == [
        TriggerStatus.ACTIVE,
        TriggerStatus.PAUSED,
        TriggerStatus.ACTIVE,
    ]
    assert await _needs(home) is TaskNeed.RECONNECT
    await app_lost(ME, "gmail", WORK, is_primary=True, is_last=True)
    assert await _status(world, every) is TriggerStatus.PAUSED
    await app_connected(ME, "gmail", WORK, is_primary_live=True)
    assert [await _status(world, t) for t in (work, home, every)] == [
        TriggerStatus.ACTIVE,
        TriggerStatus.PAUSED,
        TriggerStatus.ACTIVE,
    ]


async def test_an_account_taken_away_ends_its_listeners_for_good(world: World) -> None:
    task = await world.make()
    await world.listen(task, account_id=HOME)
    assert await account_removed(ME, "gmail", HOME) == 1
    await app_connected(ME, "gmail", HOME, is_primary_live=True)
    assert await _status(world, task) is TriggerStatus.ENDED


async def test_mail_that_came_while_the_user_was_away_is_read_when_they_return(
    world: World,
) -> None:
    task = await world.make()
    mail = await world.listen(task)
    await pause_for(await _task(task), DeactivationReason.USER_DORMANT, world.now)
    assert await world.mail(mail, "m1")
    world.now += 3 * DAY
    assert await world.tick() == 0
    assert await user_returned(ME) == 1
    world.now = max(world.now, datetime.now(UTC))
    assert await world.tick() == 1
    run = await world.play(task)
    assert world.read[run.id] == ["m1"]


async def test_a_lapse_stops_nothing_while_another_subscription_still_pays(world: World) -> None:
    task = await world.make(DAILY)
    still = AsyncMock(side_effect=lambda user_id: ["another"] if user_id == ME else [])

    with patch.object(circumstances.subscription_repository, "get_active_for_user", still):
        assert await plan_lapsed(ME) == 0

    assert (await _task(task)).is_live


async def test_a_brief_that_reads_the_app_goes_on_without_it_and_what_was_off_is_not_named(
    world: World,
) -> None:
    brief, off = [await world.make(DAILY, app_ids=["gmail"]) for _ in range(2)]
    async with world.db.begin() as connection:
        await connection.execute(
            text("UPDATE tasks SET system_key = :key WHERE id = :id"),
            {"key": DAILY_BRIEFING_TASK_KEY, "id": brief},
        )
    await world.change(off, is_paused=True)

    assert await app_lost(ME, "gmail", WORK, is_primary=True, is_last=True) == []

    assert (await _task(brief)).is_live
    assert (await _task(off)).pause_reason is None


async def test_only_listeners_still_on_the_account_taken_away_are_ended(world: World) -> None:
    gone, already, other = [await world.make() for _ in range(3)]
    await world.listen(gone, account_id=HOME)
    await world.listen(already, account_id=HOME, status="ended")
    await world.listen(other, account_id=WORK)

    assert await account_removed(ME, "gmail", HOME) == 1

    assert await _status(world, gone) is TriggerStatus.ENDED
    assert await _status(world, other) is TriggerStatus.ACTIVE


async def test_an_account_beside_a_dead_primary_brings_no_task_back(world: World) -> None:
    await world.make(DAILY, app_ids=["gmail"])
    await app_lost(ME, "gmail", WORK, is_primary=True, is_last=False)

    assert await app_connected(ME, "gmail", HOME, is_primary_live=False) == 0


async def test_mail_that_came_while_its_app_was_gone_is_read_once_the_app_is_back(
    world: World,
) -> None:
    task = await world.make(app_ids=["gmail"])
    mail = await world.listen(task)
    await app_lost(ME, "gmail", WORK, is_primary=True, is_last=False)
    assert await world.mail(mail, "m1")

    assert await app_connected(ME, "gmail", WORK, is_primary_live=True) == 1

    world.now = datetime.now(UTC)
    assert await world.tick() == 1


async def test_a_task_off_for_an_app_it_no_longer_uses_comes_back_with_any_app(
    world: World,
) -> None:
    task = await world.make(DAILY)
    await pause_for(await _task(task), DeactivationReason.INTEGRATION_EXPIRED, world.now)

    assert await app_connected(ME, "slack", None, is_primary_live=True) == 1
    assert (await _task(task)).is_live


@pytest.mark.parametrize("zone", ["America/New_York", None])
async def test_what_comes_back_keeps_its_hour_on_the_users_clock(
    world: World, zone: str | None
) -> None:
    for_app, for_plan = await world.make(DAILY, app_ids=["gmail"]), await world.make(DAILY)
    also_for_plan = await world.make(DAILY)
    async with world.db.begin() as connection:
        await connection.execute(text("UPDATE users SET timezone = :zone"), {"zone": zone})
    await app_lost(ME, "gmail", WORK, is_primary=True, is_last=True)
    assert await plan_lapsed(ME) == 2

    assert await app_connected(ME, "gmail", WORK, is_primary_live=True) == 1
    assert await plan_restored(ME) == 2

    for task in (for_app, for_plan, also_for_plan):
        due = present((await world.trigger(task)).next_fire_at)
        assert due.astimezone(ZoneInfo(zone or "UTC")).hour == 9
        assert world.now < due <= datetime.now(UTC) + DAY


async def test_one_task_that_breaks_does_not_hold_up_the_rest(world: World) -> None:
    tasks = [await world.make(DAILY) for _ in range(3)]

    async def _breaks(task: TaskDocument, reason: DeactivationReason, now: datetime) -> None:
        if task.id == tasks[1]:
            raise ConnectionError("lost")
        await pause_for(task, reason, now)

    with patch.object(circumstances, "pause_for", _breaks), pytest.raises(ExceptionGroup):
        await plan_lapsed(ME)
    assert [(await _task(t)).is_live for t in tasks] == [False, True, False]
    assert await plan_lapsed(ME) == 1


@pytest.fixture
def queued() -> Iterator[list[AppEvent]]:
    """Catch the events the webhook hands to the worker."""
    caught: list[AppEvent] = []

    async def _enqueue(_pool: object, job: str, event: AppEvent, **_: object) -> None:
        assert job == HEAR_APP_EVENT
        caught.append(event)

    with (
        patch.object(base, "enqueue_worker_job", _enqueue),
        patch.object(RedisPoolManager, "get_pool", AsyncMock()),
    ):
        yield caught


async def test_one_email_from_the_webhook_reaches_its_task_once_however_often_it_is_sent(
    world: World, queued: list[AppEvent]
) -> None:
    task = await world.make()
    await world.listen(task)
    handler = get_handler_by_event("GMAIL_NEW_GMAIL_MESSAGE")
    assert handler is not None
    for _ in range(2):
        await handler.process_event(
            "GMAIL_NEW_GMAIL_MESSAGE",
            "ti_1",
            ME,
            {"message_id": "m1", "thread_id": "t1", "sender": "sam@acme.com", "subject": "Hi"},
        )
    heard = [await hear(event, world.now) for event in queued]
    assert sum(heard) == 1
    assert not any(event.is_timed for event in queued)


async def test_a_meeting_on_two_calendars_is_one_event_that_cannot_wait(
    world: World, queued: list[AppEvent]
) -> None:
    name = "GOOGLECALENDAR_EVENT_STARTING_SOON_TRIGGER"
    handler = get_handler_by_event(name)
    assert handler is not None
    for calendar in ("me@acme.com", "team@acme.com"):
        await handler.process_event(
            name,
            "ti_1",
            ME,
            {"event_id": "e1", "calendar_id": calendar, "start_time": "2027-01-04T10:00:00+00:00"},
        )
    assert len({event.key for event in queued}) == 1
    assert all(event.is_timed for event in queued)
