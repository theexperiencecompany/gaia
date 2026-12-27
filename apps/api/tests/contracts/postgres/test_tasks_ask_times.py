"""The times a user is free at, as answers to a question about when: worked out by code from their calendar."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import ME, World
from tests.helpers import present

from app.constants.tasks import TaskNeed
from app.constants.waits import WaiterKind
from app.models.agent_config import AgentConfigurableView
from app.models.task_ask_models import AskFreeTimes, ButtonNeeds
from app.services.calendar_events import Span
from app.services.question_service import (
    InShort,
    ask_question,
    list_in_short,
    open_question_of,
)
from app.services.tasks import ask_times, reading, talking
from app.services.tasks.ask_times import starts_in, times_for
from app.utils.errors import AppError

BERLIN = ZoneInfo("Europe/Berlin")
QUESTION = "When suits you?"


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    world = World(pg_engine, datetime.now(UTC))
    await world.move_to("Europe/Berlin")
    return world


def _span(day: int, since: str, until: str) -> Span:
    starts, ends = (datetime.fromisoformat(f"2027-01-{day:02}T{clock}") for clock in (since, until))
    return starts.replace(tzinfo=BERLIN), ends.replace(tzinfo=BERLIN)


async def _asks(world: World, *, takes_minutes: int | None) -> str:
    task = await world.make(title="Call with Northwind")
    run = AgentConfigurableView(
        execution_mode="background",
        task_run_id="run",
        active_task_id=task,
        conversation_id=await talking.open_chat(ME, task),
        stream_id="stream",
        user_id=ME,
    )
    asked = present(await ask_question(run, ME, QUESTION, about="the call"))
    await list_in_short(asked, InShort(question=QUESTION, takes_minutes=takes_minutes))
    present(await open_question_of(ME, WaiterKind.TASK, task))
    return task


async def _times(task: str, free: list[Span] | None) -> AskFreeTimes:
    with patch.object(ask_times, "free_times", AsyncMock(return_value=free)):
        return await times_for(ME, task)


async def test_every_time_it_fits_can_be_picked_and_says_its_day(world: World) -> None:
    task = await _asks(world, takes_minutes=60)
    ask = present((await reading.get_task(ME, task)).ask)
    assert (ask.kind, ask.takes_minutes) == (TaskNeed.QUESTION, 60)
    assert [each.needs for each in ask.ways.buttons] == [ButtonNeeds.PICK]

    times = await _times(task, [_span(7, "14:10", "15:40"), _span(8, "09:00", "10:30")])

    assert times.is_calendar_read
    assert [(day.weekday, day.day) for day in times.days] == [
        ("Thursday", "Jan 7"),
        ("Friday", "Jan 8"),
    ]
    assert [[slot.label for slot in day.slots] for day in times.days] == [
        ["2:30 PM"],
        ["9 AM", "9:30 AM"],
    ]
    assert times.days[0].slots[0].words == "Thu, Jan 7, 2:30 PM"


@pytest.mark.parametrize(
    ("until", "last", "count"), [("15:00", "2:30 PM", 12), ("15:30", "3 PM", 7)]
)
async def test_a_day_that_is_wide_open_offers_the_full_hours(
    world: World, until: str, last: str, count: int
) -> None:
    task = await _asks(world, takes_minutes=30)
    [day] = (await _times(task, [_span(7, "09:00", until)])).days
    assert (day.slots[0].label, day.slots[-1].label, len(day.slots)) == ("9 AM", last, count)


async def test_a_calendar_nobody_can_read_is_not_a_full_one(world: World) -> None:
    task = await _asks(world, takes_minutes=30)
    unread, full = await _times(task, None), await _times(task, [])
    assert (unread.is_calendar_read, unread.days) == (False, [])
    assert (full.is_calendar_read, full.days) == (True, [])


async def test_a_question_about_anything_else_has_no_times(world: World) -> None:
    task = await _asks(world, takes_minutes=None)
    assert present((await reading.get_task(ME, task)).ask).ways.buttons == []
    with pytest.raises(AppError, match="isn't waiting"):
        await _times(task, [])


@pytest.mark.parametrize(
    ("since", "until", "minutes", "starts"),
    [
        ("09:00", "10:00", 30, ["09:00", "09:30"]),
        ("09:00", "10:00", 60, ["09:00"]),
        ("09:01", "10:00", 30, ["09:30"]),
        ("09:00", "09:59", 60, []),
        ("09:31", "10:29", 30, []),
    ],
)
def test_a_start_is_on_the_half_hour_and_leaves_time_for_all_of_it(
    since: str, until: str, minutes: int, starts: list[str]
) -> None:
    found = starts_in([_span(7, since, until)], timedelta(minutes=minutes))
    assert [f"{at:%H:%M}" for at in found] == starts
