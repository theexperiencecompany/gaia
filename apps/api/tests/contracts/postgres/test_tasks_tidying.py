"""Tasks nobody touches never pile up: asked about on a Sunday, closed on the next, and kept or reopened on a word."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.contracts.postgres.task_world import ME, World
from tests.helpers import connect_postgres_app, present

from app.constants.user_activity import ActivityStatus
from app.db.repositories.tasks import task_repository
from app.models.outbox_models import TellOwed
from app.models.tell_models import TasksTidied
from app.schemas.tasks import TaskResponse
from app.services.tasks import reading, writing
from app.services.tasks.engine import tidying
from app.services.tasks.engine.tidying import settle, tidy_up

KOLKATA = ZoneInfo("Asia/Kolkata")
#: Ten in the morning on a Sunday where the user is, long enough ago that touching a task now comes after it.
SUNDAY = datetime(2026, 11, 1, 10, 5, tzinfo=KOLKATA)
NEXT_SUNDAY = SUNDAY + timedelta(days=7)
DAILY = {"kind": "schedule", "cron": "0 9 * * *"}


@pytest.fixture
async def world(
    pg_engine: AsyncEngine, make_user: MakeUser, make_integration: MakeIntegration
) -> World:
    await make_user(ME)
    await make_integration("gmail")
    await connect_postgres_app(pg_engine, ME, "gmail")
    here = World(pg_engine, datetime.now(UTC))
    await here.move_to("Asia/Kolkata")
    return here


async def _left(world: World, task: str, at: datetime = SUNDAY - timedelta(days=15)) -> str:
    """Have nobody touch a task since then."""
    async with world.db.begin() as connection:
        await connection.execute(
            text("UPDATE tasks SET activity_at = :at WHERE id = :id"), {"at": at, "id": task}
        )
    return task


async def _mine(world: World, title: str) -> str:
    return await _left(world, await world.make(assignee="user", title=title))


async def _shown(task: str) -> TaskResponse:
    return await reading.get_task(ME, task)


async def _told(world: World) -> list[TasksTidied]:
    async with world.db.connect() as connection:
        rows = await connection.execute(text("SELECT payload FROM outbox WHERE effect = 'tell'"))
        facts = [TellOwed.model_validate(row[0]).tell.facts[0] for row in rows]
    return [fact for fact in facts if isinstance(fact, TasksTidied)]


async def test_what_nobody_touches_is_asked_about_and_closed_a_week_later(world: World) -> None:
    task = await _mine(world, "Renew passport")
    assert await tidy_up(SUNDAY.astimezone(UTC)) == 1
    asked = await _shown(task)
    assert asked.closes_at == NEXT_SUNDAY
    assert [fact.asked for fact in await _told(world)] == [("Renew passport",)]

    # The same clock comes by again half an hour later.
    assert await tidy_up(SUNDAY + timedelta(minutes=30)) == 0
    assert await tidy_up(NEXT_SUNDAY.astimezone(UTC)) == 1
    closed = await _shown(task)
    assert (closed.completed_at is not None, closed.is_tidied, closed.closes_at) == (
        True,
        True,
        None,
    )
    assert sorted(fact.closed for fact in await _told(world)) == [(), ("Renew passport",)]


async def test_what_it_closed_stays_on_the_page_for_a_week(world: World) -> None:
    task = await _mine(world, "Renew passport")
    await tidy_up(SUNDAY)
    await tidy_up(NEXT_SUNDAY)
    now = datetime.now(UTC)
    for closed_at, is_shown in ((now - timedelta(days=6), True), (now - timedelta(days=8), False)):
        async with world.db.begin() as connection:
            await connection.execute(
                text("UPDATE tasks SET completed_at = :at WHERE id = :id"),
                {"at": closed_at, "id": task},
            )
        page = await reading.list_tasks(ME, "Asia/Kolkata")
        assert [each.id for each in page.tasks] == ([task] if is_shown else [])


async def test_a_closed_one_is_reopened_and_left_alone_for_two_weeks(world: World) -> None:
    task = await _mine(world, "Renew passport")
    await tidy_up(SUNDAY)
    await tidy_up(NEXT_SUNDAY)
    await world.change(task, is_done=False)
    reopened = await _shown(task)
    assert (reopened.completed_at, reopened.is_tidied, reopened.closes_at) == (None, False, None)


@pytest.mark.parametrize(
    "at",
    [
        pytest.param(SUNDAY + timedelta(minutes=30), id="half an hour late"),
        pytest.param(SUNDAY + timedelta(hours=1), id="an hour late"),
        pytest.param(SUNDAY + timedelta(days=1), id="a Monday"),
        pytest.param(datetime(2026, 11, 1, 10, 5, tzinfo=UTC), id="ten somewhere else"),
    ],
)
async def test_it_asks_only_on_sunday_at_ten_where_the_user_is(world: World, at: datetime) -> None:
    await _mine(world, "Renew passport")
    assert await tidy_up(at) == 0


async def test_what_starts_is_due_or_was_touched_is_never_asked_about(world: World) -> None:
    repeats = await _left(world, await world.make(DAILY))
    later = await _left(
        world, await world.make(assignee="user", title="Taxes", due={"on": "2027-03-01"})
    )
    touched = await world.make(assignee="user", title="Call mom")
    await _left(world, touched, SUNDAY - timedelta(days=13))
    assert await tidy_up(SUNDAY) == 0
    assert [(await _shown(each)).closes_at for each in (repeats, later, touched)] == [None] * 3


async def test_one_switched_off_is_asked_about_even_when_it_repeats(world: World) -> None:
    task = await world.make(DAILY)
    await world.change(task, is_paused=True)
    await _left(world, task)
    assert await tidy_up(SUNDAY) == 1
    assert (await _shown(task)).closes_at is not None


async def test_touching_it_takes_it_back_off_the_list(world: World) -> None:
    renamed, ticked = await _mine(world, "Passport"), await _mine(world, "Garden")
    await tidy_up(SUNDAY)
    await world.change(renamed, title="Renew passport")
    await writing.add_checklist_item(ME, ticked, "Buy soil")
    assert [(await _shown(each)).closes_at for each in (renamed, ticked)] == [None, None]
    assert await tidy_up(NEXT_SUNDAY) == 0


async def test_keeping_some_and_closing_the_rest(world: World) -> None:
    kept, dropped = await _mine(world, "Passport"), await _mine(world, "Garden")
    alone = await world.make(assignee="user", title="Never asked about")
    await tidy_up(SUNDAY)
    await settle(ME, [kept, alone], is_kept=True, now=SUNDAY)
    await settle(ME, [dropped, alone], is_kept=False, now=SUNDAY)
    assert (await _shown(dropped)).completed_at is not None
    assert (await _shown(alone)).completed_at is None
    await _left(world, kept)
    assert await tidy_up(NEXT_SUNDAY) == 0
    assert await tidy_up(SUNDAY + timedelta(days=63)) == 1


async def test_somebody_who_is_away_comes_back_to_all_of_it(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = await _mine(world, "Renew passport")
    away = AsyncMock(return_value=ActivityStatus.DORMANT)
    monkeypatch.setattr(tidying, "activity_status_of", away)
    assert await tidy_up(SUNDAY) == 0
    assert (await _shown(task)).closes_at is None


async def test_the_clocks_own_notes_are_no_touch(world: World) -> None:
    """Regression: nothing moved the time a task was last acted on, so every one looked abandoned."""
    task = await world.make(assignee="user", title="Call mom")
    long_ago = SUNDAY - timedelta(days=400)
    await _left(world, task, long_ago)
    await world.change(task, title="Call mom back")
    assert present(await task_repository.get(task, user_id=ME)).activity_at > long_ago
