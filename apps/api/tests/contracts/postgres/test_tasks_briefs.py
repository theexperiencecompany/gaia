"""The briefs as tasks: made once, on time as the user moves, and reporting the work as it stands."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.contracts.postgres.task_world import DAY, HARMFUL, HOUR, ME, MINUTE, World
from tests.helpers import present
import time_machine

from app.constants.briefing import (
    DAILY_BRIEFING_TASK_KEY,
    WEEKLY_DIGEST_TASK_KEY,
    BriefingKind,
)
from app.constants.tasks import TaskAssignee, TaskDelivery, TaskFlag
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.briefings import briefing_repository
from app.db.repositories.task_runs import task_run_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.repositories.users import user_repository
from app.models.agent_config import AgentConfigurableView
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import TaskDocument
from app.models.user_models import UserDocument
from app.services.briefing import held, schedule
from app.services.briefing.clock import resolve_clock
from app.services.briefing.work import read_work
from app.services.question_service import ask_question
from app.services.system_workflows import provisioner
from app.services.system_workflows.provisioner import (
    provision_briefing_tasks,
    provision_built_in_tasks,
    reset_to_default,
)
from app.services.tasks import talking
from app.services.user_timezone import set_user_timezone
from app.services.workflow.trigger_service import TriggerService
from app.utils.errors import AppError
from shared.py.analytics.catalog.settings import BriefingScheduleChangedVia

DAILY, WEEKLY = DAILY_BRIEFING_TASK_KEY, WEEKLY_DIGEST_TASK_KEY
VIA: BriefingScheduleChangedVia = "settings"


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
    await make_integration("googlecalendar")
    return here


@pytest.fixture(autouse=True)
def plan() -> Iterator[AsyncMock]:
    """Put the user on a paid plan; nothing is sent."""
    is_paid = AsyncMock(return_value=True)
    with (
        patch.object(provisioner, "is_paid", is_paid),
        patch.object(schedule, "is_paid", is_paid),
        patch.object(schedule, "capture"),
        patch.object(provisioner, "tell_user", AsyncMock()),
        patch.object(held, "tell_user", AsyncMock()),
        patch.object(TriggerService, "register_triggers", AsyncMock(return_value=["ti_1"])),
    ):
        yield is_paid


async def _user() -> UserDocument:
    user = await user_repository.get(ME)
    assert user is not None
    return user


async def _brief(key: str = DAILY) -> TaskDocument:
    found = {task.system_key: task for task in await task_repository.system_tasks(ME)}
    return found[key]


async def _due(key: str = DAILY) -> datetime | None:
    return await task_trigger_repository.system_task_due(ME, key)


def _hour(at: datetime | None, zone: str) -> int:
    assert at is not None
    return at.astimezone(ZoneInfo(zone)).hour


async def test_five_provisionings_at_once_make_two_briefs(world: World) -> None:
    await asyncio.gather(*(provision_briefing_tasks(ME) for _ in range(5)))
    assert {task.system_key for task in await task_repository.system_tasks(ME)} == {DAILY, WEEKLY}
    assert await _due() is not None


async def test_the_brief_keeps_its_hour_wherever_the_user_goes(world: World) -> None:
    await provision_briefing_tasks(ME)
    mine = await world.make({"kind": "schedule", "cron": "0 18 * * *"})
    fixed = await world.make({"kind": "schedule", "cron": "0 18 * * *", "timezone": "UTC"})
    at_home = _hour(await _due(), "Asia/Kolkata")
    await set_user_timezone(ME, "America/New_York")
    assert _hour(await _due(), "America/New_York") == at_home
    assert _hour((await world.trigger(mine)).next_fire_at, "America/New_York") == 18
    assert _hour((await world.trigger(fixed)).next_fire_at, "UTC") == 18


async def test_a_brief_already_sent_today_is_not_sent_again_after_flying_west(world: World) -> None:
    await provision_briefing_tasks(ME)
    with patch.object(briefing_repository, "was_delivered", AsyncMock(return_value=True)) as sent:
        await set_user_timezone(ME, "Pacific/Honolulu")
    due = await _due()
    assert due is not None
    clock = resolve_clock("Pacific/Honolulu")
    assert clock.day_of(due) > clock.today
    assert {call.args[2] for call in sent.await_args_list} <= set(BriefingKind)


async def test_without_a_plan_the_briefs_wait_and_upgrading_starts_them(
    world: World, plan: AsyncMock
) -> None:
    plan.return_value = False
    await provision_briefing_tasks(ME)
    assert (await _brief()).pause_reason is DeactivationReason.SUBSCRIPTION_LAPSED
    assert await _due() is None
    plan.return_value = True
    await schedule.resync_briefing_schedules(await _user())
    assert (await _brief()).is_live
    assert await _due() is not None


async def test_turning_the_daily_brief_off_and_on_again(world: World) -> None:
    await provision_briefing_tasks(ME)
    stored = (await briefing_state_repository.state_for(ME)).schedule
    off = stored.model_copy(update={"daily": stored.daily.model_copy(update={"enabled": False})})
    await schedule.set_briefing_schedule(ME, off, VIA)
    assert await _due() is None
    assert (await _brief()).pause_reason is None
    # The plan coming back must not revive what the user turned off.
    await schedule.resync_briefing_schedules(await _user())
    assert await _due() is None
    await schedule.set_briefing_schedule(ME, stored, VIA)
    assert await _due() is not None


async def test_briefs_cannot_go_while_a_repeating_task_is_told_in_them(world: World) -> None:
    await provision_briefing_tasks(ME)
    digest = await world.make(
        {"kind": "schedule", "cron": "0 7 * * *"}, title="Papers", delivery="brief"
    )
    once = await world.make(
        {"kind": "at", "run_at": (world.now + DAY).isoformat()}, delivery="brief"
    )
    stored = (await briefing_state_repository.state_for(ME)).schedule
    none = stored.model_copy(
        update={
            "daily": stored.daily.model_copy(update={"enabled": False}),
            "weekly": stored.weekly.model_copy(update={"enabled": False}),
        }
    )
    with pytest.raises(AppError, match="1 task sends its results"):
        await schedule.set_briefing_schedule(ME, none, VIA)
    assert await _due() is not None
    await schedule.set_briefing_schedule(
        ME, none, VIA, task_deliveries={digest: TaskDelivery.SILENT}
    )
    moved = await task_repository.get(digest, user_id=ME)
    left = await task_repository.get(once, user_id=ME)
    assert moved is not None and left is not None
    assert (moved.delivery, left.delivery) == (TaskDelivery.SILENT, TaskDelivery.BRIEF)


async def test_weekly_only_tells_repeating_tasks_now_and_keeps_the_digest(world: World) -> None:
    await provision_briefing_tasks(ME)
    digest = await world.make({"kind": "schedule", "cron": "0 7 * * *"}, delivery="brief")
    stored = (await briefing_state_repository.state_for(ME)).schedule
    weekly = stored.model_copy(update={"daily": stored.daily.model_copy(update={"enabled": False})})
    await schedule.set_briefing_schedule(ME, weekly, VIA)
    moved = await task_repository.get(digest, user_id=ME)
    assert moved is not None
    assert moved.delivery is TaskDelivery.NOW
    assert (await _brief(WEEKLY)).is_live
    assert (await _brief(DAILY)).paused_at is not None


async def test_a_brief_moved_to_an_hour_already_past_still_comes_today(world: World) -> None:
    await provision_briefing_tasks(ME)
    clock = resolve_clock(world.zone)
    with patch.object(briefing_repository, "was_delivered", AsyncMock(return_value=False)):
        await schedule._move(
            await _brief(), await _user(), "0 1 * * *", BriefingKind.DAILY, has_moved=False
        )
    due = await _due()
    assert due is not None
    # One this morning is behind us, so it is due at once rather than tomorrow.
    assert due <= datetime.now(UTC) or clock.day_of(due) == clock.today


async def test_a_calendar_brings_its_two_tasks_once_and_a_reset_undoes_an_edit(
    world: World,
) -> None:
    for _ in range(2):
        await provision_built_in_tasks(ME, "googlecalendar", "Google Calendar")
    prep = await _brief("calendar:meeting_prep")
    assert len(await task_repository.system_tasks(ME)) == 2
    await world.change(prep.id, title="Mine now", delivery="silent")
    await reset_to_default(ME, prep.id)
    again = await _brief("calendar:meeting_prep")
    assert (again.id, again.title, again.delivery) == (prep.id, prep.title, prep.delivery)
    assert present((await world.trigger(prep.id)).config)["minutes_before_start"] == 60


async def test_only_a_task_gaia_set_up_can_be_reset(world: World) -> None:
    task = await world.make({"kind": "schedule", "cron": "0 7 * * *"})
    with pytest.raises(AppError):
        await reset_to_default(ME, task)


async def test_a_result_waits_only_while_a_daily_brief_is_coming(world: World) -> None:
    assert not await held.brief_will_carry(ME)
    await provision_briefing_tasks(ME)
    assert await held.brief_will_carry(ME)
    await world.change((await _brief()).id, is_paused=True)
    assert not await held.brief_will_carry(ME)


async def _flag(world: World, task: str, *flags: TaskFlag, **columns: object) -> None:
    async with world.db.begin() as connection:
        await connection.execute(
            text(
                "UPDATE tasks SET flags = :flags, external_ref_source = :source,"
                " external_ref_id = :ref WHERE id = :id"
            ),
            {"flags": [f.value for f in flags], "source": None, "ref": None, "id": task, **columns},
        )


async def test_the_brief_sees_each_task_where_it_belongs(world: World) -> None:
    await provision_briefing_tasks(ME)
    soon = {"kind": "at", "run_at": (world.now + DAY).isoformat()}
    working = await world.make(soon, title="Research flights")
    await world.make({"kind": "schedule", "cron": "0 7 * * *"}, title="Every morning")
    await world.make(title="Only when I press run")
    switched_off = await world.make(soon, title="Off")
    await world.change(switched_off, is_paused=True)
    owed = await world.make(soon, title="Reply to Sam")
    await _flag(world, owed, TaskFlag.NEEDS_REPLY, source="gmail_thread", ref="th1")
    broken = await world.make(
        {"kind": "at", "run_at": (world.now + MINUTE).isoformat()}, title="Book it"
    )
    await world.live_through(HOUR, result=HARMFUL)
    mine = await world.make(assignee="user", title="Buy milk")
    today = world.now.astimezone(ZoneInfo(world.zone)).date()
    dated = await world.make(
        assignee="user", title="Tax", due={"on": (today - timedelta(days=2)).isoformat()}
    )
    bell = await world.make(
        assignee="user",
        title="Call mum",
        is_reminder=True,
        due={"on": (today + timedelta(days=1)).isoformat(), "time": "09:00"},
    )
    reads = await read_work(ME, world.now - 2 * DAY)
    work = reads.tracked_work(world.now - 2 * DAY)
    assert [t.id for t in work.blocked] == [owed]
    assert [t.id for t in work.failed] == [broken]
    assert working in {t.id for t in work.running}
    assert {t.title for t in work.running} <= {"Research flights", "Only when I press run"}
    assert {t.id for t in reads.open_own} == {mine, dated}
    assert [t.id for t in reads.reminders] == [bell]
    assert reads.own_todos(resolve_clock(world.zone)).overdue == 1


async def test_one_ticked_for_the_day_is_open_again_the_moment_its_next_day_begins(
    world: World,
) -> None:
    daily = {"kind": "schedule", "cron": "0 0 * * *"}
    task = await world.make(daily, assignee="user", title="Stretch")
    await world.change(task, is_done=True)
    again = present(present(await task_repository.get(task, user_id=ME)).done_until)
    for moment, is_open in ((again - timedelta(seconds=1), False), (again, True)):
        with time_machine.travel(moment, tick=False):
            reads = await read_work(ME, world.now)
        assert [t.id for t in reads.open_own] == ([task] if is_open else [])


async def test_what_gaia_set_up_for_everyone_is_not_told_as_work_in_hand(world: World) -> None:
    given = {"user_id": ME, "assignee": TaskAssignee.GAIA}
    for id_, key in (("built-in", "a_built_in"), ("asked-for", None)):
        await task_repository.create(
            TaskDocument.model_validate({"id": id_, "title": id_, "system_key": key, **given})
        )
    assert [t.id for t in (await read_work(ME, world.now)).open_tracked] == ["asked-for"]


async def test_what_was_done_is_told_by_who_did_it(world: World) -> None:
    mine = await world.make(assignee="user", title="Buy milk")
    await world.change(mine, is_done=True)
    reads = await read_work(ME, world.now - DAY)
    assert [t.id for t in reads.completed.user] == [mine]
    assert reads.completed.gaia == []
    assert (await read_work(ME, world.now + DAY)).completed.docs == []


async def test_the_brief_knows_when_a_day_ends_for_them_and_what_gaia_asks(world: World) -> None:
    day = {"on": "2027-01-05", "timezone": "America/New_York"}
    dated = await world.make(assignee="user", title="Tax", due=day)
    asking = await world.make(title="Book it")
    view = AgentConfigurableView(
        execution_mode="background",
        task_run_id="run",
        active_task_id=asking,
        conversation_id=await talking.open_chat(ME, asking),
        user_id=ME,
    )
    await ask_question(view, ME, "Window or aisle?", about="the seat", choices=("Window",))
    reads = await read_work(ME, world.now)
    assert [(t.id, t.due_at) for t in reads.open_own] == [
        # Due all that day, so late only once it is over there.
        (dated, datetime(2027, 1, 6, 4, 59, tzinfo=UTC))
    ]
    (blocked,) = reads.tracked_work(world.now).blocked
    assert (blocked.id, blocked.question) == (asking, "Window or aisle?")


async def test_runs_are_counted_by_day_without_gaias_own(world: World) -> None:
    await provision_briefing_tasks(ME)
    await world.make({"kind": "schedule", "cron": "0 * * * *"})
    began = world.now
    await world.live_through(6 * HOUR)
    starts = [began - DAY, began, began + DAY]
    counted = await task_run_repository.count_by_day(ME, starts)
    assert (counted.succeeded, counted.failed) == ([0, 6], [0, 0])
