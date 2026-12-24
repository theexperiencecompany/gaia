"""Switching a task off for a reason of GAIA's and back on: only what GAIA switched off, and with what it kept."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import DAY, HOUR, ME, World
from tests.helpers import captured_wide_event

from app.constants.briefing import DAILY_BRIEFING_TASK_KEY
from app.constants.tasks import TaskAssignee
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.tasks import task_repository
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import TaskAnswer, TaskDocument
from app.services.system_workflows.behaviour import SystemWorkflowBehaviour
from app.services.tasks import writing
from app.services.tasks.engine import pausing
from app.services.tasks.engine.pausing import pause_for, resume_one
from shared.py.ids import new_object_id

NOW = datetime(2027, 1, 4, 3, 30, tzinfo=UTC)
LAPSED = DeactivationReason.SUBSCRIPTION_LAPSED
DAILY = {"kind": "schedule", "cron": "0 9 * * *"}


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    return World(pg_engine, NOW)


async def _read(task_id: str) -> TaskDocument:
    task = await task_repository.get(task_id, user_id=ME)
    assert task is not None
    return task


async def test_a_task_back_on_starts_at_its_own_hour_on_the_users_clock(world: World) -> None:
    task = await world.make(DAILY)
    await pause_for(await _read(task), LAPSED, NOW)
    off = await _read(task)
    assert (off.paused_at, off.pause_reason, (await world.trigger(task)).next_fire_at) == (
        NOW,
        LAPSED,
        None,
    )

    await resume_one(off, "Europe/Paris", NOW + DAY)

    on = await _read(task)
    next_time = (await world.trigger(task)).next_fire_at
    assert (on.paused_at, on.pause_reason) == (None, None)
    assert next_time is not None
    assert next_time.astimezone(ZoneInfo("Europe/Paris")).hour == 9


async def test_mail_that_came_while_it_was_off_starts_it_once_it_is_back(world: World) -> None:
    task = await world.make()
    listener = await world.listen(task)
    await world.mail(listener, "mail-1", not_before=NOW + DAY)
    await pause_for(await _read(task), LAPSED, NOW)
    assert await world.tick() == 0

    await resume_one(await _read(task), "UTC", NOW + HOUR)

    world.now = NOW + HOUR
    assert await world.tick() == 1


async def test_an_answer_whose_run_was_to_be_tried_later_is_read_the_moment_it_is_back(
    world: World,
) -> None:
    task = await world.make()
    await task_event_repository.answer(ME, task, "yes", TaskAnswer(note="Aisle"), NOW + DAY)
    await pause_for(await _read(task), LAPSED, NOW)

    await resume_one(await _read(task), "UTC", NOW + HOUR)

    world.now = NOW + HOUR
    assert await world.tick() == 1


@pytest.mark.parametrize("meanwhile", ["deleted", "taken over by the user"])
async def test_one_that_is_no_longer_gaias_to_switch_on_is_left_alone(
    world: World, meanwhile: str
) -> None:
    task = await world.make(DAILY)
    await pause_for(await _read(task), LAPSED, NOW)
    seen = await _read(task)
    if meanwhile == "deleted":
        await writing.delete_task(ME, task)
    else:
        await world.change(task, is_paused=True)

    async with captured_wide_event() as event:
        await resume_one(seen, "UTC", NOW)

    assert event.get("errors") is None
    left = await task_repository.get(task, user_id=ME)
    assert left is None or left.paused_at is not None


async def test_one_the_user_switched_off_keeps_its_own_reason(world: World) -> None:
    task = await world.make(DAILY)
    await world.change(task, is_paused=True)
    before = await _read(task)

    await pause_for(before, LAPSED, NOW + HOUR)

    assert await _read(task) == before


async def test_what_a_task_of_gaias_own_carried_is_let_go_for_its_user(world: World) -> None:
    release = AsyncMock()
    behaviour = SystemWorkflowBehaviour(
        notify_on_failure=False, pausable=False, on_switched_off=release
    )
    brief = await task_repository.create(
        TaskDocument(
            id=new_object_id(),
            user_id=ME,
            title="Daily Briefing",
            assignee=TaskAssignee.GAIA,
            system_key=DAILY_BRIEFING_TASK_KEY,
        )
    )

    with patch.object(pausing, "behaviour_of", {DAILY_BRIEFING_TASK_KEY: behaviour}.get):
        await pause_for(brief, LAPSED, NOW)

    release.assert_awaited_once_with(ME)
