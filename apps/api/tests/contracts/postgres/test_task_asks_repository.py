"""What each task has ready for its user: read and changed for that user and that task alone."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.task_work import TaskCompleter
from app.constants.tasks import SEND_HOLD
from app.db.repositories.task_asks import task_ask_repository as asks
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.task_ask_models import AskDraft, KeptAsk
from app.models.task_models import TaskUpdate
from app.schemas.tasks import TaskCreateRequest
from app.services.tasks import writing

ME, OTHER = "6812f0b3c9a14e2b7d5a9b01", "6812f0b3c9a14e2b7d5a9b02"
NOW = datetime(2027, 1, 4, 12, tzinfo=UTC)
MAIL = AskDraft(to_name="Dana Whitlock", call_name="Dana", to=["d@x.co"], subject="Hi", body="Yes")


@pytest.fixture(autouse=True)
async def people(pg_engine: AsyncEngine, make_user: MakeUser) -> None:
    for user in (ME, OTHER):
        await make_user(user)


async def _task(user: str, **ask: object) -> str:
    """Make a task with something ready on it, and return its id."""
    request = TaskCreateRequest.model_validate({"title": "Task", "assignee": "gaia"})
    task = await writing.create_task(user, request, "UTC")
    said = {"happened": "Dana wrote.", "question": "Say yes?", **ask}
    await asks.keep(KeptAsk.model_validate({"user_id": user, "task_id": task.id, **said}))
    return task.id


async def _finished(user: str, by: TaskCompleter, at: datetime, **ask: object) -> str:
    task_id = await _task(user, **ask)
    done = TaskUpdate(completed_at=at, completed_by=by)
    await task_repository.update(task_id, user_id=user, update=done)
    return task_id


async def _held(user: str, task_id: str) -> bool:
    kept = await asks.get(task_id, user_id=user)
    assert kept is not None
    return kept.send_at is not None


async def test_what_is_ready_is_the_users_own_on_tasks_still_open() -> None:
    mine = await _task(ME, draft=MAIL)
    await _finished(ME, TaskCompleter.USER, NOW, draft=MAIL)
    await _task(OTHER, draft=MAIL)
    assert (await asks.of_open_tasks(ME)).keys() == {mine}


async def test_what_is_to_read_is_a_result_gaia_finished_for_the_user_since_then() -> None:
    mine = await _finished(ME, TaskCompleter.GAIA, NOW, result="$19")
    await _finished(ME, TaskCompleter.GAIA, NOW - timedelta(microseconds=1), result="$19")
    await _finished(ME, TaskCompleter.USER, NOW, result="$19")
    await _finished(ME, TaskCompleter.GAIA, NOW)
    await _finished(OTHER, TaskCompleter.GAIA, NOW, result="$19")
    await _task(ME, result="$19")
    assert (await asks.to_read(ME, NOW)).keys() == {mine}


async def test_reading_puts_away_that_result_alone() -> None:
    read, unread = await _task(ME, result="$19"), await _task(ME, result="$20")
    theirs, asked = await _task(OTHER, result="$21"), await _task(ME)
    assert not await asks.was_read(ME, theirs)
    assert not await asks.was_read(ME, asked)
    assert await asks.was_read(ME, read)
    assert not await asks.was_read(ME, read)
    assert await asks.get(read, user_id=ME) is None
    for user, task_id in ((ME, unread), (OTHER, theirs), (ME, asked)):
        assert await asks.get(task_id, user_id=user) is not None


async def test_a_yes_holds_that_mail_alone_and_clears_why_the_last_one_failed() -> None:
    mine, also_mine = await _task(ME, draft=MAIL, problem="No"), await _task(ME, draft=MAIL)
    theirs = await _task(OTHER, draft=MAIL)
    ask = await asks.get(mine, user_id=ME)
    assert ask is not None
    reworded = MAIL.model_copy(update={"body": "On Friday.", "is_reworded": True})
    assert (
        await asks.hold_to_send(ask.model_copy(update={"user_id": OTHER}), reworded, SEND_HOLD)
        is None
    )
    held = await asks.hold_to_send(ask, reworded, SEND_HOLD)
    assert held is not None
    assert (held.draft, held.problem) == (reworded, None)
    assert [await _held(ME, mine), await _held(ME, also_mine), await _held(OTHER, theirs)] == [
        True,
        False,
        False,
    ]
    assert await asks.is_going_out(ME, mine)
    assert not await asks.is_going_out(ME, also_mine)
    assert not await asks.is_going_out(OTHER, mine)


async def test_only_its_owner_takes_a_yes_back_and_only_that_one() -> None:
    mine, also_mine = await _task(ME, draft=MAIL), await _task(ME, draft=MAIL)
    for task_id in (mine, also_mine):
        ask = await asks.get(task_id, user_id=ME)
        assert ask is not None and await asks.hold_to_send(ask, MAIL, SEND_HOLD) is not None
    assert not await asks.take_back(OTHER, mine)
    assert await asks.take_back(ME, mine)
    assert [await _held(ME, mine), await _held(ME, also_mine)] == [False, True]


async def test_the_moment_a_hold_ends_it_is_too_late_to_take_it_back() -> None:
    mine = await _task(ME, draft=MAIL)

    @unit_of_work
    async def _as_it_ends() -> bool:
        await current_unit().execute(text("UPDATE task_asks SET send_at = now()"))
        return await asks.take_back(ME, mine)

    assert not await _as_it_ends()
    assert await _held(ME, mine)
