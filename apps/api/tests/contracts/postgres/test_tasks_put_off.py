"""What a task asks left for later: out of sight until its time, then asked again once, and never lost."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import DAY, HOUR, ME, MINUTE, World
from tests.contracts.postgres.test_tasks_approvals import _card
from tests.helpers import present

from app.constants.notifications import ProactiveMessageClass
from app.constants.task_work import TaskCompleter
from app.constants.tasks import TaskNeed, TaskState
from app.db.repositories.put_off_asks import put_off_ask_repository
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.tasks import task_repository
from app.models.outbox_models import TellOwed
from app.models.task_ask_models import AskDraft, KeptAsk, LinkAnswer
from app.models.task_models import TaskUpdate
from app.models.tell_models import AskedAgain
from app.schemas.tasks import LinkAnswerRequest, TaskUpdateRequest
from app.services.conversation.fixed_text import fixed_message
from app.services.tasks import reading, writing
from app.services.tasks.ask_cards import answer_card
from app.services.tasks.putting_off import bring_back, put_off
from app.utils.errors import AppError

KOLKATA = "Asia/Kolkata"
MAIL = AskDraft(to_name="Dana Whitlock", call_name="Dana", to=["d@x.co"], subject="Hi", body="Yes")
LATER, UNDO = (LinkAnswerRequest(answer=each) for each in (LinkAnswer.LATER, LinkAnswer.UNDO))


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    return World(pg_engine, datetime.now(UTC))


async def _asking(world: World, **said: object) -> str:
    task = await world.make(title="Dana's offer")
    ask = {"happened": "Dana wrote.", "question": "Say yes?", "draft": MAIL, **said}
    await task_ask_repository.keep(KeptAsk.model_validate({"user_id": ME, "task_id": task, **ask}))
    return task


async def _told(world: World) -> list[TellOwed]:
    async with world.db.begin() as connection:
        rows = await connection.execute(text("SELECT payload FROM outbox WHERE effect = 'tell'"))
        return [TellOwed.model_validate(row[0]) for row in rows]


async def test_it_is_out_of_sight_until_then_and_asked_again_once(world: World) -> None:
    task = await _asking(world)
    now = datetime.now(UTC)
    await put_off(ME, task, now + HOUR, KOLKATA, now)
    hidden = await reading.get_task(ME, task)
    assert (hidden.ask, hidden.asks_again_at) == (None, now + HOUR)
    assert hidden.state is TaskState.WAITING
    assert await bring_back(now + HOUR - MINUTE) == 0

    assert await bring_back(now + HOUR) == 1
    back = await reading.get_task(ME, task)
    assert back.ask is not None and back.asks_again_at is None
    [owed] = await _told(world)
    assert owed.tell.asks_for_task == task
    assert owed.tell.message_class is ProactiveMessageClass.USER_TIMED
    assert owed.tell.facts == (AskedAgain(task="Dana's offer", asks="Dana wrote. Say yes?"),)
    said = present(fixed_message(owed.tell.facts))
    assert said.message == "You wanted this back now. Dana wrote. Say yes?"
    assert await bring_back(now + DAY) == 0


async def test_with_no_time_named_it_is_back_in_the_morning_and_undo_brings_it_at_once(
    world: World,
) -> None:
    task = await _asking(world)
    await answer_card(ME, task, LATER, KOLKATA)
    again_at = present((await reading.get_task(ME, task)).asks_again_at).astimezone(
        ZoneInfo(KOLKATA)
    )
    tomorrow = datetime.now(ZoneInfo(KOLKATA)).date() + timedelta(days=1)
    assert (again_at.date(), again_at.hour, again_at.minute) == (tomorrow, 9, 0)
    await answer_card(ME, task, UNDO, KOLKATA)
    assert (await reading.get_task(ME, task)).ask is not None
    assert await put_off_ask_repository.get(task, user_id=ME) is None


async def test_a_yes_to_send_can_wait_and_anything_new_it_asks_shows_at_once(world: World) -> None:
    task = await world.make()
    await _card(task, "Email Dana")
    await answer_card(ME, task, LATER, "UTC")
    assert (await reading.get_task(ME, task)).ask is None
    await _card(task, "Email Raj")
    ask = present((await reading.get_task(ME, task)).ask)
    assert (ask.kind, len(ask.actions)) == (TaskNeed.APPROVAL, 2)


async def test_a_new_result_shows_though_the_last_one_was_put_off(world: World) -> None:
    first = {"question": "Take a look?", "draft": None}
    task = await _asking(world, result="It is $19.", **first)
    done = TaskUpdate(completed_at=datetime.now(UTC), completed_by=TaskCompleter.GAIA)
    await task_repository.update(task, user_id=ME, update=done)
    await answer_card(ME, task, LATER, "UTC")
    assert (await reading.get_task(ME, task)).ask is None
    await task_ask_repository.keep(
        KeptAsk(user_id=ME, task_id=task, question="Take a look?", result="It is $17.")
    )
    assert present((await reading.get_task(ME, task)).ask).result == "It is $17."


async def test_nobody_is_told_of_what_is_over_by_then(world: World) -> None:
    now = datetime.now(UTC)
    gone, stopped = await _asking(world), await _asking(world)
    for task in (gone, stopped):
        await put_off(ME, task, now + HOUR, "UTC", now)
    await task_ask_repository.delete(gone, user_id=ME)
    await writing.update_task(ME, stopped, TaskUpdateRequest(is_paused=True), "UTC")
    assert await bring_back(now + HOUR) == 0
    assert await _told(world) == []
    assert await put_off_ask_repository.due(now + DAY, limit=5) == []


@pytest.mark.parametrize("away", [timedelta(0), -MINUTE, 367 * DAY])
async def test_only_a_time_ahead_and_within_a_year_is_taken(world: World, away: timedelta) -> None:
    task = await _asking(world)
    now = datetime.now(UTC)
    with pytest.raises(AppError, match="still ahead"):
        await put_off(ME, task, now + away, "UTC", now)
    assert (await reading.get_task(ME, task)).ask is not None


async def test_what_asks_nothing_cannot_be_put_off(world: World) -> None:
    now = datetime.now(UTC)
    with pytest.raises(AppError, match="isn't waiting"):
        await put_off(ME, await world.make(), now + HOUR, "UTC", now)


async def test_a_sign_in_can_wait_too_and_the_task_still_says_what_it_needs(world: World) -> None:
    """Regression: Later on a card that needs a sign-in was refused."""
    task = await world.make(app_ids=["gmail"])
    assert present((await reading.get_task(ME, task)).ask).kind is TaskNeed.CONNECT
    await answer_card(ME, task, LATER, "UTC")
    hidden = await reading.get_task(ME, task)
    assert (hidden.ask, hidden.needs) == (None, TaskNeed.CONNECT)
    assert hidden.asks_again_at is not None
    assert await bring_back(hidden.asks_again_at) == 1
    assert (await reading.get_task(ME, task)).ask is not None
