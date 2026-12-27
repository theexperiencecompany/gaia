"""A task's question nobody answered, and one the user asks something back on: neither is ever lost."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import ME, World
from tests.helpers import present

from app.constants.tasks import AskGroup, RunCause, TaskState
from app.constants.waits import QUESTION_TTL, WaiterKind
from app.db.repositories.task_events import task_event_repository
from app.models.agent_config import AgentConfigurableView
from app.models.jev_models import JevDecisionsResponse
from app.models.task_ask_models import LinkAnswer
from app.models.task_models import RunResult, TaskAnswer
from app.models.wait_models import WaitDocument
from app.models.workflow_execution_models import RunEndReason
from app.schemas.tasks import LinkAnswerRequest, TaskAskResponse
from app.services.question_service import (
    InShort,
    ask_question,
    give_until,
    keep_reply,
    list_in_short,
    open_question_of,
)
from app.services.tasks import judging, reading, talking
from app.services.tasks.ask_cards import answer_card
from app.services.tasks.engine.unanswered import pick_for_the_silent
from app.utils.errors import AppError
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.context import analytics_context, worker_context

ASKED = RunResult(status="success", is_waiting=True)
MINUTE, HOUR, DAY = timedelta(minutes=1), timedelta(hours=1), timedelta(days=1)
QUESTION = "Which flight should I take?"


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    return World(pg_engine, datetime.now(UTC))


@pytest.fixture(autouse=True)
def as_a_user() -> Iterator[None]:
    with analytics_context(worker_context(Trigger.INTERACTIVE)):
        yield


async def _asks(
    task: str, *, answer_by: datetime | None = None, reply: str | None = None
) -> WaitDocument:
    """Have a run of the task ask its question the way ask_user does."""
    run = AgentConfigurableView(
        execution_mode="background",
        task_run_id="run",
        active_task_id=task,
        conversation_id=await talking.open_chat(ME, task),
        stream_id="stream",
        user_id=ME,
    )
    asked = present(await ask_question(run, ME, QUESTION, about="the flight"))
    if answer_by is not None:
        await give_until(asked, answer_by)
    await list_in_short(asked, InShort(question=QUESTION))
    if reply is not None:
        await keep_reply(asked, reply)
    return present(await open_question_of(ME, WaiterKind.TASK, task))


async def _asked_ago(world: World, age: timedelta) -> None:
    async with world.db.begin() as connection:
        await connection.execute(
            text("UPDATE waits SET created_at = :at"), {"at": datetime.now(UTC) - age}
        )


async def _shown(task: str) -> TaskAskResponse | None:
    return (await reading.get_task(ME, task)).ask


async def _next_brief(world: World, task: str) -> TaskAnswer:
    """Let the clock start the task's next run, and return what it is told."""
    world.now = max(world.now, datetime.now(UTC)) + MINUTE
    await world.tick()
    run = await world.live(task)
    assert run.cause is RunCause.RESUME
    [event] = await task_event_repository.of_run(run.id)
    return TaskAnswer.model_validate(event.payload)


def _means_to_ask(likely: float) -> AsyncMock:
    answer = {"answers": {"asks_back": {"type": "noul", "noul": likely}}}
    return AsyncMock(return_value=JevDecisionsResponse.model_validate(answer))


async def test_a_missed_question_stays_and_can_still_be_answered_or_asked_again(
    world: World,
) -> None:
    """Regression: a task the user started themselves was stuck for good once its question lapsed."""
    task = await world.make()
    await _asks(task)
    fresh = present(await _shown(task))
    assert (fresh.is_missed, fresh.group) == (False, AskGroup.DECIDE)
    with pytest.raises(AppError, match="isn't waiting"):
        await talking.ask_again(ME, task)

    await _asked_ago(world, QUESTION_TTL + MINUTE)
    missed = present(await _shown(task))
    assert (missed.is_missed, missed.group, missed.prompt) == (True, AskGroup.MISSED, QUESTION)

    await talking.ask_again(ME, task)
    told = await _next_brief(world, task)
    assert QUESTION in told.note
    assert "want to be asked again" in told.note
    assert told.conversation_id == await talking.open_chat(ME, task)
    assert await _shown(task) is None


async def test_a_missed_question_can_be_dropped_and_that_taken_back(world: World) -> None:
    task = await world.make()
    await _asks(task)
    drop, undo = (LinkAnswerRequest(answer=each) for each in (LinkAnswer.DROP, LinkAnswer.UNDO))
    with pytest.raises(AppError, match="isn't waiting"):
        await answer_card(ME, task, drop, "UTC")
    await _asked_ago(world, QUESTION_TTL + MINUTE)
    assert await answer_card(ME, task, drop, "UTC") is False
    assert (await reading.get_task(ME, task)).state is TaskState.PAUSED
    await answer_card(ME, task, undo, "UTC")
    assert present(await _shown(task)).is_missed


async def test_before_an_answer_is_no_use_gaia_picks_once_and_never_without_a_yes(
    world: World,
) -> None:
    task = await world.make()
    leaves = datetime.now(UTC) + 4 * DAY
    asked = await _asks(task, answer_by=leaves)
    pick_at = present(asked.pick_at)
    assert pick_at == leaves - 12 * HOUR

    assert await pick_for_the_silent(pick_at - MINUTE) == 0
    assert await pick_for_the_silent(pick_at) == 1
    assert await pick_for_the_silent(pick_at + MINUTE) == 0
    told = await _next_brief(world, task)
    assert QUESTION in told.note
    assert "Never go ahead without their yes" in told.note
    # What GAIA picked is no word of the user's, so nothing may read it as a permission.
    assert told.answered is None

    again = await _asks(task, answer_by=leaves)
    assert (again.id, again.pick_at) == (asked.id, None)


async def test_nobody_is_picked_for_once_they_answered_or_switched_it_off(world: World) -> None:
    answered, stopped = await world.make(), await world.make()
    leaves = datetime.now(UTC) + 4 * DAY
    for task in (answered, stopped):
        await _asks(task, answer_by=leaves)
    with patch.object(judging, "post_decisions", _means_to_ask(0.1)):
        await talking.answer(ME, answered, "The 8:45")
    await world.change(stopped, is_paused=True)
    async with world.db.begin() as connection:
        await connection.execute(text("UPDATE waits SET pick_at = now()"))
    # The answer is still held, and counts all the same.
    assert await pick_for_the_silent(datetime.now(UTC)) == 0


async def test_a_question_back_is_replied_to_and_the_question_stays(world: World) -> None:
    """Regression: "Why do you need that?" counted as the answer and closed the question."""
    task = await world.make()
    asked = await _asks(task)
    with patch.object(judging, "post_decisions", _means_to_ask(0.9)):
        await talking.answer(ME, task, "Which one has wifi?")
        waiting = present(await _shown(task))
        assert (waiting.id, waiting.asked_back) == (asked.id, "Which one has wifi?")
        with pytest.raises(AppError, match="still looking into"):
            await talking.answer(ME, task, "The 8:45")

    told = await _next_brief(world, task)
    assert "Which one has wifi?" in told.note
    assert present(told.answered).words == "Which one has wifi?"

    await _asks(task, reply="Only the 8:45 has wifi.")
    await world.play(task, ASKED)
    replied = present(await _shown(task))
    assert (replied.asked_back, replied.prompt) == (None, QUESTION)
    assert [step.did for step in replied.story][-2:] == [
        "asked “Which one has wifi?”",
        "Only the 8:45 has wifi.",
    ]


@pytest.mark.parametrize("is_done", [True, False], ids=["it settled the matter", "it broke off"])
async def test_a_question_back_nobody_asks_again_on_is_closed_or_waits_again(
    world: World, is_done: bool
) -> None:
    task = await world.make()
    await _asks(task)
    with patch.object(judging, "post_decisions", _means_to_ask(0.9)):
        await talking.answer(ME, task, "Is it still worth going?")
    await _next_brief(world, task)
    how = (
        RunResult(status="success")
        if is_done
        else RunResult(status="failed", end_reason=RunEndReason.AGENT_ERROR)
    )
    await world.play(task, how)
    left = await _shown(task)
    assert (left is None) is is_done
    if left is not None:
        assert (left.asked_back, left.story[-1].did) == (None, "couldn't find that out")


@pytest.mark.parametrize("likely", [0.1, None], ids=["an answer", "nobody could read it"])
async def test_an_answer_is_held_as_before(world: World, likely: float | None) -> None:
    task = await world.make()
    await _asks(task)
    judge = AsyncMock(side_effect=TimeoutError) if likely is None else _means_to_ask(likely)
    with patch.object(judging, "post_decisions", judge):
        await talking.answer(ME, task, "The 8:45")
    question = present(await open_question_of(ME, WaiterKind.TASK, task))
    assert question.is_answered(datetime.now(UTC))
    assert question.asked_back is None
