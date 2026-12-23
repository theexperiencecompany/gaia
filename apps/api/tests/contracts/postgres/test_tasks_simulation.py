"""Hard things real life throws at a task, each played out on the real engine and database."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import (
    DAY,
    HARMFUL,
    HARMLESS,
    HOUR,
    ME,
    MINUTE,
    OK,
    World,
    resume_paused_for,
)

from app.db.repositories.task_runs import task_run_repository
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import RunResult
from app.models.workflow_execution_models import RunEndReason
from app.schemas.tasks import AtTriggerInput, ScheduleTriggerInput
from app.services.tasks import writing
from app.services.tasks.engine.finishing import begin, finish
from app.services.tasks.engine.pausing import pause_for
from app.services.tasks.engine.starting import run_now
from app.services.tasks.reading import require_task
from app.utils.errors import AppError

NEW_YORK = "America/New_York"
START = datetime(2027, 1, 4, 0, 30, tzinfo=UTC)


@pytest.fixture
def pooled_connections() -> bool:
    return True


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    here = World(pg_engine, START)
    await here.move_to(here.zone)
    return here


def _daily(at: str = "0 9") -> dict[str, object]:
    return {"kind": "schedule", "cron": f"{at} * * *"}


def _days(moments: list[datetime], zone: str) -> list[date]:
    return [moment.astimezone(ZoneInfo(zone)).date() for moment in moments]


# ---- clocks, calendars and travel ----


async def test_half_past_two_at_night_runs_once_a_day_when_the_clocks_go_forward(
    world: World,
) -> None:
    await world.move_to(NEW_YORK)
    world.now = datetime(2027, 3, 12, 12, tzinfo=UTC)
    task = await world.make(_daily("30 2"))
    await world.live_through(4 * DAY)
    assert _days(await world.ran_at(task), NEW_YORK) == [date(2027, 3, d) for d in (13, 14, 15, 16)]


async def test_half_past_one_at_night_runs_once_when_the_clocks_go_back(world: World) -> None:
    await world.move_to(NEW_YORK)
    world.now = datetime(2027, 11, 5, 12, tzinfo=UTC)
    task = await world.make(_daily("30 1"))
    await world.live_through(4 * DAY)
    assert _days(await world.ran_at(task), NEW_YORK) == [date(2027, 11, d) for d in (6, 7, 8, 9)]


async def test_a_morning_task_follows_you_from_india_to_california(world: World) -> None:
    task = await world.make(_daily())
    await world.live_through(2 * DAY)
    await world.move_to("America/Los_Angeles")
    await world.live_through(4 * DAY)
    after = (await world.ran_at(task))[-2:]
    assert {moment.astimezone(ZoneInfo("America/Los_Angeles")).hour for moment in after} == {9}


async def test_a_task_pinned_to_london_stays_on_london_time_when_you_move(world: World) -> None:
    task = await world.make({**_daily(), "timezone": "Europe/London"})
    await world.move_to("Asia/Tokyo")
    await world.live_through(3 * DAY)
    assert {m.astimezone(ZoneInfo("Europe/London")).hour for m in await world.ran_at(task)} == {9}


async def test_the_thirty_first_skips_the_months_that_have_none(world: World) -> None:
    task = await world.make({"kind": "schedule", "cron": "0 9 31 * *"})
    await world.live_through(150 * DAY)
    assert [d.month for d in _days(await world.ran_at(task), world.zone)] == [1, 3, 5]


async def test_the_twenty_ninth_of_february_waits_for_a_leap_year(world: World) -> None:
    task = await world.make({"kind": "schedule", "cron": "0 9 29 2 *"})
    due = (await world.trigger(task)).next_fire_at
    assert due is not None
    assert due.astimezone(ZoneInfo(world.zone)).date() == date(2028, 2, 29)


async def test_three_days_of_downtime_give_one_run_not_three(world: World) -> None:
    task = await world.make(_daily())
    await world.live_through(DAY)
    before = len(await world.ran_at(task))
    world.now += 3 * DAY
    await world.tick()
    await world.play(task)
    await world.live_through(HOUR)
    assert len(await world.ran_at(task)) == before + 1


# ---- changing your mind at the worst moment ----


async def test_moving_the_time_a_minute_before_it_never_runs_at_the_old_time(world: World) -> None:
    old = world.now + HOUR
    task = await world.make({"kind": "at", "run_at": old.isoformat()})
    world.now = old - MINUTE
    await world.retime(task, AtTriggerInput(run_at=old + 5 * HOUR))
    world.now = old + HOUR
    assert await world.tick() == 0
    world.now = old + 5 * HOUR
    assert await world.tick() == 1


async def test_moving_the_time_while_it_starts_never_runs_it_twice(world: World) -> None:
    for _ in range(8):
        due = world.now + HOUR
        task = await world.make({"kind": "at", "run_at": due.isoformat()})
        world.now = due
        await asyncio.gather(
            world.tick(),
            world.retime(task, AtTriggerInput(run_at=due + DAY)),
            return_exceptions=True,
        )
        early = len(await world.runs(task))
        if early:
            await world.play(task)
        world.now = due + DAY
        await world.tick()
        assert early <= 1
        assert len(await world.runs(task)) in (1, early + 1)


async def test_switching_off_mid_run_lets_it_finish_and_starts_nothing_after(world: World) -> None:
    task = await world.make(_daily())
    world.now += 5 * HOUR
    await world.tick()
    await world.change(task, is_paused=True)
    assert (await world.play(task)).status == "running"
    await world.live_through(3 * DAY)
    assert len(await world.runs(task)) == 1


async def test_switching_off_and_on_again_mid_run_does_not_start_a_second(world: World) -> None:
    task = await world.make(_daily())
    world.now += 5 * HOUR
    await world.tick()
    await world.change(task, is_paused=True)
    await world.change(task, is_paused=False)
    assert await world.tick() == 0
    await world.play(task)
    await world.live_through(DAY)
    assert len(await world.ran_at(task)) == 2


async def test_deleting_a_task_mid_run_breaks_nothing(world: World) -> None:
    task = await world.make(_daily())
    world.now += 5 * HOUR
    await world.tick()
    run = await task_run_repository.live(task)
    assert run is not None
    await begin(run.id, world.now)
    await writing.delete_task(ME, task)
    assert not await finish(run, OK, world.now)
    await world.live_through(DAY)


async def test_ticking_it_off_mid_run_ends_it_for_good(world: World) -> None:
    task = await world.make(_daily())
    await world.listen(task)
    world.now += 5 * HOUR
    await world.tick()
    await world.change(task, is_done=True)
    await world.play(task, HARMLESS)
    await world.live_through(2 * DAY)
    assert not await world.mail(f"mail-{task}", "late")
    assert len(await world.runs(task)) == 1


async def test_reopening_a_finished_task_does_not_replay_what_it_missed(world: World) -> None:
    task = await world.make(_daily())
    await world.change(task, is_done=True)
    world.now += 10 * DAY
    await world.change(task, is_done=False)
    assert await world.tick() == 0
    await world.live_through(DAY)
    assert len(await world.ran_at(task)) == 1


async def test_a_one_time_task_that_came_due_while_off_runs_once_when_back_on(world: World) -> None:
    task = await world.make({"kind": "at", "run_at": (world.now + HOUR).isoformat()})
    await world.change(task, is_paused=True)
    world.now += 3 * DAY
    assert await world.tick() == 0
    await world.change(task, is_paused=False)
    await world.live_through(20 * HOUR)
    assert len(await world.ran_at(task)) == 1


async def test_a_one_time_task_already_run_does_not_run_again_after_off_and_on(
    world: World,
) -> None:
    task = await world.make({"kind": "at", "run_at": (world.now + HOUR).isoformat()})
    await world.live_through(2 * HOUR)
    await world.change(task, is_paused=True)
    await world.change(task, is_paused=False)
    await world.live_through(20 * HOUR)
    assert len(await world.ran_at(task)) == 1


async def test_tapping_run_now_ten_times_runs_it_once(world: World) -> None:
    task = await world.make()
    taps = await asyncio.gather(
        *(run_now(ME, task, world.now) for _ in range(10)), return_exceptions=True
    )
    assert sum(not isinstance(tap, BaseException) for tap in taps) == 1
    assert all(isinstance(tap, AppError) for tap in taps if isinstance(tap, BaseException))


async def test_run_now_a_moment_before_the_schedule_does_not_lose_the_day(world: World) -> None:
    task = await world.make(_daily())
    due = (await world.trigger(task)).next_fire_at
    assert due is not None
    world.now = due - MINUTE
    await run_now(ME, task, world.now)
    world.now = due
    await world.tick()
    await world.play(task)
    skipped = [run for run in await world.runs(task) if run.status == "skipped"]
    assert [run.end_reason for run in skipped] == [RunEndReason.OVERLAPPED]
    await world.live_through(DAY)
    assert len(await world.ran_at(task)) == 2


# ---- floods, repeats and things out of order ----


async def test_five_hundred_emails_in_a_minute_are_each_read_exactly_once(world: World) -> None:
    task = await world.make()
    listener = await world.listen(task)
    for batch in range(10):
        await asyncio.gather(*(world.mail(listener, f"{batch}-{n}") for n in range(50)))
    await world.live_through(HOUR)
    read = [key for keys in world.read.values() for key in keys]
    assert len(read) == 500
    assert len(set(read)) == 500


async def test_an_email_app_that_sends_everything_five_times_changes_nothing(world: World) -> None:
    task = await world.make()
    listener = await world.listen(task)
    for n in range(12):
        await asyncio.gather(*(world.mail(listener, f"m{n}") for _ in range(5)))
        await world.live_through(3 * MINUTE)
        await world.mail(listener, f"m{n}")
    read = [key for keys in world.read.values() for key in keys]
    assert read == [f"m{n}" for n in range(12)]


async def test_a_listener_for_one_reply_ends_after_it_and_drops_nothing_from_its_burst(
    world: World,
) -> None:
    task = await world.make()
    listener = await world.listen(task, max_fires=1)
    for n in range(60):
        await world.mail(listener, f"m{n}")
    await world.live_through(HOUR)
    assert sorted(key for keys in world.read.values() for key in keys) == sorted(
        f"m{n}" for n in range(60)
    )
    assert not await world.mail(listener, "too late")


async def test_an_email_on_its_last_day_still_counts_and_the_day_after_does_not(
    world: World,
) -> None:
    task = await world.make()
    listener = await world.listen(task, expires_at=world.now + HOUR)
    world.now += HOUR - timedelta(seconds=10)
    assert await world.mail(listener, "just in time")
    world.now += MINUTE
    assert not await world.mail(listener, "too late")
    await world.live_through(10 * MINUTE)
    assert list(world.read.values()) == [["just in time"]]


async def test_two_listeners_and_a_clock_at_the_same_moment_make_one_run_that_reads_it_all(
    world: World,
) -> None:
    task = await world.make({"kind": "at", "run_at": (world.now + HOUR).isoformat()})
    inbox, work = await world.listen(task, "inbox"), await world.listen(task, "work")
    world.now += HOUR
    await world.mail(inbox, "a", is_urgent=True)
    await world.mail(work, "b", is_urgent=True)
    assert await world.tick(schedulers=5) == 1
    await world.play(task)
    assert await world.tick() == 0
    assert sorted(*world.read.values()) == ["a", "b"]


async def test_a_night_of_emails_becomes_one_run_when_quiet_hours_end(world: World) -> None:
    task = await world.make()
    listener = await world.listen(task)
    morning = world.now + 8 * HOUR
    for n in range(30):
        await world.mail(listener, f"m{n}", not_before=morning)
        await world.live_through(10 * MINUTE)
    await world.live_through(4 * HOUR)
    assert await world.ran_at(task) == [morning]


async def test_one_urgent_email_at_night_takes_the_held_ones_with_it_once(world: World) -> None:
    task = await world.make()
    listener = await world.listen(task)
    morning = world.now + 8 * HOUR
    await world.mail(listener, "newsletter", not_before=morning)
    world.now += MINUTE
    await world.mail(listener, "server down", interrupts_because="the site is down")
    await world.live_through(9 * HOUR)
    assert list(world.read.values()) == [["newsletter", "server down"]]


# ---- failures and crashes ----


async def test_a_worker_that_dies_with_your_emails_never_sends_twice_and_hears_the_next(
    world: World,
) -> None:
    task = await world.make()
    listener = await world.listen(task)
    await world.mail(listener, "pay the invoice", is_urgent=True)
    await world.tick()
    run = await task_run_repository.live(task)
    assert run is not None
    await begin(run.id, world.now)
    await world.live_through(DAY)
    assert world.read == {}
    await world.mail(listener, "next")
    await world.live_through(HOUR)
    assert list(world.read.values()) == [["next"]]


async def test_a_worker_back_from_the_dead_cannot_change_the_run_that_replaced_it(
    world: World,
) -> None:
    task = await world.make()
    first = await run_now(ME, task, world.now)
    await begin(first.id, world.now)
    world.now += HOUR
    await world.tick()
    second = await run_now(ME, task, world.now)
    assert not await finish(first, OK, world.now)
    still = await task_run_repository.live(task)
    assert still is not None
    assert still.id == second.id


async def test_emails_that_keep_failing_are_let_go_after_three_tries_not_kept_forever(
    world: World,
) -> None:
    task = await world.make()
    listener = await world.listen(task)
    await world.mail(listener, "poison")
    await world.live_through(2 * DAY, result=HARMLESS)
    assert list(world.read.values()) == [["poison"]] * 3
    await world.mail(listener, "fine")
    await world.live_through(HOUR)
    assert list(world.read.values())[-1] == ["fine"]


async def test_an_email_during_the_hour_before_a_retry_joins_it_instead_of_racing_it(
    world: World,
) -> None:
    task = await world.make()
    listener = await world.listen(task)
    await world.mail(listener, "first", is_urgent=True)
    await world.tick()
    await world.play(task, HARMLESS)
    world.now += 10 * MINUTE
    await world.mail(listener, "second")
    await world.live_through(3 * HOUR)
    assert list(world.read.values()) == [["first"], ["first", "second"]]


async def test_retries_do_not_use_up_a_task_that_runs_five_times(world: World) -> None:
    task = await world.make({**_daily(), "max_fires": 5})
    for day in range(8):
        await world.live_through(DAY, result=HARMLESS if day % 2 else OK)
    first_tries = [run for run in await world.runs(task) if run.attempt == 1]
    assert len(first_tries) == 5


async def test_a_task_with_a_last_day_stops_on_it(world: World) -> None:
    task = await world.make({**_daily(), "expires_at": (world.now + 3 * DAY).isoformat()})
    await world.live_through(10 * DAY)
    assert len(await world.ran_at(task)) == 3
    assert (await require_task(ME, task)).completed_at is not None


async def test_a_task_gaia_forgets_to_close_is_looked_at_less_and_less(world: World) -> None:
    task = await world.make({"kind": "at", "run_at": (world.now + HOUR).isoformat()})
    await world.live_through(60 * DAY)
    ran = await world.ran_at(task)
    gaps = [round((after - before) / DAY) for before, after in pairwise(ran)]
    assert gaps == [1, 2, 4, 8, 14, 14, 14]


async def test_a_month_of_an_app_that_is_down_never_kills_the_schedule(world: World) -> None:
    task = await world.make(_daily())
    await world.live_through(30 * DAY, result=HARMFUL)
    await world.live_through(DAY)
    runs = await world.runs(task)
    assert len(runs) == 31
    assert runs[-1].status == "success"


# ---- a plan that lapses, people who leave ----


async def test_a_week_without_a_plan_then_one_run_with_everything_that_came(world: World) -> None:
    task = await world.make(_daily())
    listener = await world.listen(task)
    await pause_for(await require_task(ME, task), DeactivationReason.SUBSCRIPTION_LAPSED, world.now)
    for day in range(7):
        assert await world.mail(listener, f"day {day}")
        await world.live_through(DAY)
    assert await world.runs(task) == []
    await resume_paused_for(ME, DeactivationReason.SUBSCRIPTION_LAPSED, world.zone, world.now)
    await world.tick()
    await world.play(task)
    assert list(world.read.values()) == [[f"day {day}" for day in range(7)]]


async def test_paying_again_does_not_switch_on_what_you_switched_off(world: World) -> None:
    mine, theirs = await world.make(_daily()), await world.make(_daily())
    await world.change(mine, is_paused=True)
    for task in (mine, theirs):
        await pause_for(
            await require_task(ME, task), DeactivationReason.SUBSCRIPTION_LAPSED, world.now
        )
    await resume_paused_for(ME, DeactivationReason.SUBSCRIPTION_LAPSED, world.zone, world.now)
    await world.live_through(DAY)
    assert (len(await world.runs(mine)), len(await world.runs(theirs))) == (0, 1)


# ---- tasks that wait for each other ----


async def test_a_chain_stops_where_it_fails_and_goes_on_when_the_retry_works(world: World) -> None:
    first = await world.make(_daily())
    second = await world.make({"kind": "task", "after_task_id": first})
    third = await world.make({"kind": "task", "after_task_id": second})
    await world.change(third, title="Last")
    world.now += 5 * HOUR
    await world.tick()
    await world.play(first)
    await world.tick()
    await world.play(second, HARMLESS)
    await world.tick()
    assert await world.runs(third) == []
    await world.live_through(2 * HOUR)
    assert [run.status for run in await world.runs(second)] == ["failed", "success"]


async def test_one_finish_starts_twenty_followers_once_each(world: World) -> None:
    first = await world.make(_daily())
    followers = [await world.make({"kind": "task", "after_task_id": first}) for _ in range(20)]
    world.now += 5 * HOUR
    await world.tick()
    await world.play(first)
    assert await world.tick(schedulers=3) == 20
    assert [len(await world.runs(each)) for each in followers] == [1] * 20


async def test_a_slow_follower_catches_up_without_missing_a_finish(world: World) -> None:
    first = await world.make({"kind": "schedule", "cron": "0 * * * *"})
    slow = await world.make({"kind": "task", "after_task_id": first})
    for _ in range(4):
        world.now += HOUR
        await world.tick()
        if await task_run_repository.live(first):
            await world.play(first)
        await world.tick()
    await world.play(slow)
    await world.tick()
    await world.play(slow)
    assert await world.tick() == 0
    assert sum(len(keys) for keys in world.read.values()) == 4


async def test_a_question_holds_back_the_tasks_that_wait_for_the_answer(world: World) -> None:
    first = await world.make(_daily())
    after = await world.make({"kind": "task", "after_task_id": first})
    world.now += 5 * HOUR
    await world.tick()
    await world.play(first, RunResult(status="success", is_waiting=True))
    await world.tick()
    assert await world.runs(after) == []


# ---- all at once ----


async def test_nine_in_the_morning_for_two_hundred_tasks_with_five_schedulers(
    world: World,
) -> None:
    tasks = [await world.make(_daily()) for _ in range(200)]
    world.now += 5 * HOUR
    assert await world.tick(schedulers=5) == 200
    async with world.db.connect() as connection:
        most = await connection.scalar(
            text("SELECT max(n) FROM (SELECT count(*) n FROM task_runs GROUP BY task_id) t")
        )
    assert (len(tasks), most) == (200, 1)


async def test_a_year_of_weekday_mornings_misses_none(world: World) -> None:
    await world.move_to(NEW_YORK)
    task = await world.make({"kind": "schedule", "cron": "0 9 * * 1-5"})
    retimed = ScheduleTriggerInput(cron="0 9 * * 1-5")
    await world.retime(task, retimed)
    await world.live_through(364 * DAY)
    days = _days(await world.ran_at(task), NEW_YORK)
    assert len(days) == len(set(days)) == 260
    assert all(day.weekday() < 5 for day in days)


# ---- things with an end ----


async def test_a_listener_that_ends_after_it_was_heard_never_leaves_its_task_forgotten(
    world: World,
) -> None:
    task = await world.make()
    ends = world.now + 3 * DAY
    listener = await world.listen(task, set_by="gaia", expires_at=ends)
    await world.mail(listener, "she replied")
    await world.live_through(DAY)
    assert len(await world.ran_at(task)) == 1
    await world.live_through(3 * DAY)
    after = [moment for moment in await world.ran_at(task) if moment >= ends]
    assert after, "nothing will ever look at this task again"


async def test_what_you_asked_to_hear_until_friday_is_done_after_friday(world: World) -> None:
    task = await world.make()
    listener = await world.listen(task, expires_at=world.now + 3 * DAY)
    await world.mail(listener, "one")
    await world.live_through(DAY)
    assert (await require_task(ME, task)).completed_at is None
    await world.live_through(3 * DAY)
    assert (await require_task(ME, task)).completed_at is not None
    assert len(await world.ran_at(task)) == 1


async def _tick_for_today(world: World, task_id: str) -> None:
    await world.change(task_id, is_done=True)


@pytest.mark.parametrize(
    "ending",
    [{"expires_at": (START + 3 * DAY).isoformat()}, {"max_fires": 3}],
    ids=["by date", "by count"],
)
async def test_a_course_of_tablets_ticked_to_the_last_day_does_not_come_back(
    world: World, ending: dict[str, object]
) -> None:
    task = await world.make({**_daily(), **ending}, assignee="user", title="Take the tablet")
    for _ in range(3):
        await world.live_through(12 * HOUR)
        await _tick_for_today(world, task)
        await world.live_through(12 * HOUR)
    await world.live_through(5 * DAY)
    assert (await require_task(ME, task)).completed_at is not None


async def test_a_last_tablet_never_ticked_stays_on_your_list(world: World) -> None:
    ends = (world.now + 2 * DAY).isoformat()
    task = await world.make({**_daily(), "expires_at": ends}, assignee="user")
    await world.live_through(12 * HOUR)
    await _tick_for_today(world, task)
    await world.live_through(5 * DAY)
    left = await require_task(ME, task)
    assert left.completed_at is None
    await _tick_for_today(world, task)
    assert (await require_task(ME, task)).completed_at is not None
