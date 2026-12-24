"""Fitting the briefs to the schedule the user stored: on or off, at its hour, and where their tasks go without one."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.brief_schedule_helpers import NO_BRIEFS, WEEKLY_ONLY, make_schedule
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import DAY, ME, World
from tests.helpers import at, present
import time_machine

from app.constants.briefing import DAILY_BRIEFING_TASK_KEY
from app.constants.tasks import TaskDelivery
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.briefings import briefing_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.repositories.users import user_repository
from app.models.briefing_state_models import BriefingStateUpdate
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import TaskDocument, TaskTriggerDocument
from app.models.user_models import UserDocument
from app.services.briefing import schedule
from app.services.briefing.schedule import (
    BriefDeliveryTasksError,
    resync_briefing_schedules,
    set_briefing_schedule,
)
from app.services.system_workflows import provisioner
from app.services.system_workflows.provisioner import provision_briefing_tasks
from app.services.tasks import writing
from app.workers.brief_slots import slot_minute
from shared.py.analytics import UserId
from shared.py.analytics.catalog.settings import (
    SettingsBriefingScheduleUpdated,
    SettingsBriefsOffBlocked,
    SettingsBriefsOffResolved,
)

#: Noon on a Monday in Kolkata, after the brief's own hour.
NOW = datetime(2027, 1, 4, 6, 30, tzinfo=UTC)
MINUTE_OF_MINE = slot_minute(ME)
WEEKLY_CRON = "0 7 * * *"


@dataclass
class Seams:
    capture: MagicMock
    delivered: AsyncMock
    paying: bool = True


@pytest.fixture(autouse=True)
def seams() -> Iterator[Seams]:
    seams = Seams(MagicMock(), AsyncMock(return_value=False))
    is_paid = AsyncMock(side_effect=lambda user_id: seams.paying and user_id == ME)
    with (
        time_machine.travel(NOW, tick=False),
        patch.object(schedule, "is_paid", is_paid),
        patch.object(provisioner, "is_paid", is_paid),
        patch.object(schedule, "capture", seams.capture),
        patch.object(briefing_repository, "was_delivered", seams.delivered),
    ):
        yield seams


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser, seams: Seams) -> World:
    """Return a user in Kolkata whose briefs are set up."""
    await make_user(ME)
    here = World(pg_engine, NOW)
    await here.move_to("Asia/Kolkata")
    await provision_briefing_tasks(ME)
    return here


async def _user() -> UserDocument:
    return present(await user_repository.get(ME))


async def _daily() -> TaskDocument:
    [brief] = [
        task
        for task in await task_repository.system_tasks(ME)
        if task.system_key == DAILY_BRIEFING_TASK_KEY
    ]
    return brief


async def _time_of(task: TaskDocument) -> TaskTriggerDocument:
    [trigger] = (await task_trigger_repository.for_tasks(ME, [task.id]))[task.id]
    return trigger


async def _at(hour: int) -> None:
    await briefing_state_repository.upsert(
        ME, BriefingStateUpdate(schedule=make_schedule(hour=hour))
    )


async def test_a_new_hour_comes_today_unless_todays_brief_went_out(
    world: World, seams: Seams
) -> None:
    await _at(9)
    await resync_briefing_schedules(await _user())
    today = await _time_of(await _daily())
    seams.delivered.return_value = True
    await _at(10)
    await resync_briefing_schedules(await _user())
    tomorrow = await _time_of(await _daily())

    # Nine and ten in Kolkata, both already past by noon.
    assert (today.cron, today.next_fire_at) == (
        f"{MINUTE_OF_MINE} 9 * * *",
        datetime(2027, 1, 4, 3, 30 + MINUTE_OF_MINE, tzinfo=UTC),
    )
    assert (tomorrow.cron, tomorrow.next_fire_at) == (
        f"{MINUTE_OF_MINE} 10 * * *",
        datetime(2027, 1, 5, 4, 30 + MINUTE_OF_MINE, tzinfo=UTC),
    )


async def test_a_schedule_that_changed_nothing_leaves_the_next_brief_where_it_is(
    world: World,
) -> None:
    brief = await _daily()
    async with world.db.begin() as connection:
        await connection.execute(
            text("UPDATE task_triggers SET next_fire_at = :at WHERE task_id = :id"),
            {"at": NOW + 3 * DAY, "id": brief.id},
        )

    await resync_briefing_schedules(await _user())
    assert (await _time_of(brief)).next_fire_at == NOW + 3 * DAY

    await resync_briefing_schedules(await _user(), has_moved=True)
    assert (await _time_of(brief)).next_fire_at != NOW + 3 * DAY


async def test_a_brief_that_is_off_is_given_its_hour_but_no_next_time(world: World) -> None:
    await briefing_state_repository.upsert(
        ME, BriefingStateUpdate(schedule=make_schedule(daily=False, hour=9))
    )

    await resync_briefing_schedules(await _user())

    brief = await _daily()
    slot = await _time_of(brief)
    assert (brief.paused_at, brief.pause_reason) == (NOW, None)
    assert (slot.cron, slot.next_fire_at) == (f"{MINUTE_OF_MINE} 9 * * *", None)


async def test_a_plan_that_lapsed_is_why_a_brief_the_schedule_runs_is_off(
    world: World, seams: Seams
) -> None:
    seams.paying = False

    await resync_briefing_schedules(await _user())

    assert (await _daily()).pause_reason is DeactivationReason.SUBSCRIPTION_LAPSED


async def test_one_the_user_dropped_is_not_left_waiting_for_a_plan(
    world: World, seams: Seams
) -> None:
    seams.paying = False
    await resync_briefing_schedules(await _user())

    await set_briefing_schedule(ME, NO_BRIEFS, "settings")

    brief = await _daily()
    assert (brief.paused_at, brief.pause_reason) == (NOW, None)


async def test_a_brief_already_as_the_schedule_wants_it_is_not_written_again(world: World) -> None:
    await set_briefing_schedule(ME, NO_BRIEFS, "settings")

    with patch.object(writing, "update_task", AsyncMock()) as written:
        await resync_briefing_schedules(await _user())
        written.assert_not_awaited()
        await briefing_state_repository.upsert(ME, BriefingStateUpdate(schedule=make_schedule()))
        await resync_briefing_schedules(await _user())

    assert [call.args[2].is_paused for call in written.await_args_list] == [False, False]


async def test_a_brief_back_on_after_its_hour_comes_the_next_morning_on_the_users_clock(
    world: World,
) -> None:
    await set_briefing_schedule(ME, NO_BRIEFS, "settings")
    await set_briefing_schedule(ME, make_schedule(), "settings")

    due = present((await _time_of(await _daily())).next_fire_at)

    assert due == datetime(2027, 1, 5, 2, 30 + MINUTE_OF_MINE, tzinfo=UTC)


async def test_a_brief_that_lost_its_time_fails_by_its_id(world: World) -> None:
    brief = await _daily()
    async with world.db.begin() as connection:
        await connection.execute(
            text("DELETE FROM task_triggers WHERE task_id = :id"), {"id": brief.id}
        )

    with pytest.raises(LookupError, match=f"^Brief {brief.id} has no time to move$"):
        await resync_briefing_schedules(await _user())


# ---- the tasks told in the brief ----


async def _told_in_brief(world: World, title: str) -> str:
    return await world.make(
        {"kind": "schedule", "cron": WEEKLY_CRON}, title=title, delivery="brief"
    )


def _about_tasks(seams: Seams) -> list[object]:
    """Return what was counted about the tasks told in the brief."""
    assert {call.args[0] for call in seams.capture.call_args_list} == {UserId(ME)}
    counted = [call.args[1] for call in seams.capture.call_args_list]
    return [e for e in counted if not isinstance(e, SettingsBriefingScheduleUpdated)]


async def _delivery(task_id: str) -> TaskDelivery:
    return present(await task_repository.get(task_id, user_id=ME)).delivery


@pytest.mark.parametrize(
    ("titles", "message"),
    [
        (["Papers"], "1 task sends its results to your brief"),
        (["Papers", "Stocks"], "2 tasks send their results to your brief"),
    ],
)
async def test_briefs_stay_on_while_tasks_told_in_them_have_nowhere_to_go(
    world: World, seams: Seams, titles: list[str], message: str
) -> None:
    told = {await _told_in_brief(world, title): title for title in titles}

    with pytest.raises(BriefDeliveryTasksError) as refused:
        await set_briefing_schedule(ME, NO_BRIEFS, "settings")

    assert refused.value.message == message
    named = [at(refused.value.public, "tasks", place) for place in range(len(titles))]
    assert {task["id"]: task["title"] for task in named} == told
    seams.capture.assert_called_once_with(
        UserId(ME), SettingsBriefsOffBlocked(workflow_count=len(titles), via="settings")
    )
    assert (await _daily()).is_live


async def test_each_goes_where_the_user_said_the_rest_together_and_a_one_off_stays(
    world: World, seams: Seams
) -> None:
    papers, stocks, news = [await _told_in_brief(world, t) for t in ("Papers", "Stocks", "News")]
    only_when_asked = await world.make(title="Once", delivery="brief")

    await set_briefing_schedule(
        ME,
        NO_BRIEFS,
        "agent",
        task_deliveries={papers: TaskDelivery.NOW},
        brief_tasks_to=TaskDelivery.SILENT,
    )

    assert [await _delivery(task) for task in (papers, stocks, news, only_when_asked)] == [
        TaskDelivery.NOW,
        TaskDelivery.SILENT,
        TaskDelivery.SILENT,
        TaskDelivery.BRIEF,
    ]
    assert _about_tasks(seams) == [
        SettingsBriefsOffResolved(moved_to_now=1, moved_to_silent=2, via="agent")
    ]


async def test_with_the_weekly_still_on_they_are_told_now_and_nothing_is_counted(
    world: World, seams: Seams
) -> None:
    papers = await _told_in_brief(world, "Papers")

    await set_briefing_schedule(ME, WEEKLY_ONLY, "settings")

    assert await _delivery(papers) is TaskDelivery.NOW
    assert _about_tasks(seams) == []
