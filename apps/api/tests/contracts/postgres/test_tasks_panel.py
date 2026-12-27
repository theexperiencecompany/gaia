"""What the task panel sends and shows, against real Postgres: answers, the chat, and an event's own settings."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.tasks import TASKS_CHANGED_EVENT, AskGroup, TaskNeed, TaskState
from app.models.agent_config import AgentConfigurableView
from app.models.outbox_models import QuestionAnswer
from app.models.task_models import RunResult, TaskAnswer
from app.models.typed_answer import TypedAnswer
from app.models.wait_models import WaitDocument
from app.schemas.tasks import TaskCreateRequest, TaskDetailResponse
from app.services.question_service import InShort, ask_question, list_in_short
from app.services.tasks import reading, talking, templates, writing
from app.services.tasks.engine.finishing import finish
from app.services.tasks.engine.starting import run_now, start_due
from app.utils.errors import AppError
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.context import analytics_context, worker_context

ME = "6812f0b3c9a14e2b7d5a9b01"
OTHER = "6812f0b3c9a14e2b7d5a9b02"
KOLKATA = "Asia/Kolkata"


@pytest.fixture
async def db(pg_engine: AsyncEngine, make_user: MakeUser) -> AsyncEngine:
    for user in (ME, OTHER):
        await make_user(user)
    return pg_engine


@pytest.fixture(autouse=True)
def announced() -> Iterator[AsyncMock]:
    with patch(
        "app.services.tasks.keeping_up.websocket_manager.announce", new_callable=AsyncMock
    ) as announce:
        yield announce


async def _make(**fields: object) -> TaskDetailResponse:
    request = TaskCreateRequest.model_validate(
        {"title": "Book the flights", "assignee": "gaia", "body": "Find cheap ones", **fields}
    )
    task = await writing.create_task(ME, request, KOLKATA)
    return await reading.get_task(ME, task.id)


async def _ask(
    task_id: str,
    stream_id: str | None = None,
    question: str = "Window or aisle?",
    connects: str | None = None,
) -> WaitDocument:
    asked = await ask_question(
        AgentConfigurableView(
            execution_mode="background",
            task_run_id="run",
            stream_id=stream_id,
            active_task_id=task_id,
            conversation_id=await talking.open_chat(ME, task_id),
            user_id=ME,
        ),
        ME,
        question,
        about="the seat",
        choices=("Window", "Aisle"),
        connects_integration=connects,
    )
    assert asked is not None
    return asked


async def _answer(user_id: str, task_id: str, words: str) -> None:
    with analytics_context(worker_context(Trigger.INTERACTIVE)):
        await talking.answer(user_id, task_id, words)


async def _hold_is_over(db: AsyncEngine) -> None:
    """Give every answer that is held, as the outbox does once its time comes."""
    async with db.begin() as connection:
        owed = (
            await connection.scalars(
                text("DELETE FROM outbox WHERE effect = 'question_answer' RETURNING payload")
            )
        ).all()
    for payload in owed:
        await talking.give_held_answer(QuestionAnswer.model_validate(payload))


async def test_a_runs_question_is_listed_as_what_came_up_and_what_is_asked(
    db: AsyncEngine,
) -> None:
    task = await _make()
    asked = await _ask(task.id, None, "Only two seats are left. Which one? Window or Aisle?")
    await list_in_short(asked, InShort(question="Which one?", happened="Only two seats are left."))
    ask = (await reading.get_task(ME, task.id)).ask
    assert ask is not None
    assert (ask.happened, ask.prompt, ask.choices) == (
        "Only two seats are left.",
        "Which one?",
        ["Window", "Aisle"],
    )

    # Another question, asked in one line, never borrows what the last one was about.
    await _ask(task.id)
    ask = (await reading.get_task(ME, task.id)).ask
    assert ask is not None
    assert (ask.happened, ask.prompt) == (None, "Window or aisle?")


async def test_a_question_a_sign_in_answers_is_asked_as_that_sign_in(db: AsyncEngine) -> None:
    """Regression: a run's long plea to reconnect WHOOP was listed as something to decide."""
    task = await _make()
    plea = "WHOOP is still disconnected, so please reconnect it at ..."
    await _ask(task.id, None, plea, connects="gmail")
    shown = await reading.get_task(ME, task.id)
    assert shown.ask is not None
    assert (shown.needs, shown.ask.group, shown.ask.connects) == (
        TaskNeed.CONNECT,
        AskGroup.FIX,
        "gmail",
    )
    assert (shown.ask.happened, shown.ask.prompt) == (
        f"“{task.title}” needs Gmail, which isn't connected.",
        "Connect Gmail?",
    )


async def test_an_answer_from_the_panel_closes_the_question_and_starts_the_next_run(
    db: AsyncEngine,
) -> None:
    task = await _make()
    await _ask(task.id)
    waiting = await reading.get_task(ME, task.id)
    assert waiting.needs is TaskNeed.QUESTION
    assert waiting.ask is not None
    assert (waiting.ask.prompt, waiting.ask.choices) == ("Window or aisle?", ["Window", "Aisle"])

    await _answer(ME, task.id, "Aisle")
    held = await reading.get_task(ME, task.id)
    assert (held.ask, held.state) == (None, TaskState.RUNNING)
    assert await start_due(datetime.now(UTC)) == 0
    await _hold_is_over(db)

    async with db.connect() as connection:
        (payload,) = (await connection.execute(text("SELECT payload FROM task_events"))).scalars()
    kept = TaskAnswer.model_validate(payload)
    assert kept.note.endswith("\n\nAisle")
    assert kept.answered == TypedAnswer(question="Window or aisle?", words="Aisle")
    given = await reading.get_task(ME, task.id)
    assert (given.ask, given.state) == (None, TaskState.RUNNING)
    assert await start_due(datetime.now(UTC)) == 1
    assert (await reading.get_task(ME, task.id)).state is TaskState.RUNNING


@pytest.mark.parametrize("stream_id", ["stream-1", None], ids=["an agent", "code of ours"])
async def test_an_answer_goes_on_in_the_thread_of_whoever_asked(
    db: AsyncEngine, stream_id: str | None
) -> None:
    """A question no agent asked has no thread to go on with."""
    task = await _make()
    await _ask(task.id, stream_id)

    await _answer(ME, task.id, "Aisle")
    await _hold_is_over(db)

    chat = await talking.open_chat(ME, task.id)
    async with db.connect() as connection:
        kept = await connection.execute(
            text("SELECT payload ->> 'conversation_id' FROM task_events")
        )
        assert kept.scalar_one() == (chat if stream_id is not None else None)


async def test_a_second_answer_is_refused_and_starts_nothing(db: AsyncEngine) -> None:
    task = await _make()
    await _ask(task.id)
    await _answer(ME, task.id, "Aisle")

    with pytest.raises(AppError, match="isn't waiting for an answer") as refused:
        await _answer(ME, task.id, "Window")

    assert refused.value.status_code == 409
    await _hold_is_over(db)
    assert await start_due(datetime.now(UTC)) == 1
    assert await start_due(datetime.now(UTC)) == 0


async def test_an_answer_taken_back_is_asked_again_and_starts_nothing(db: AsyncEngine) -> None:
    task = await _make()
    await _ask(task.id)
    await _answer(ME, task.id, "Aisle")

    assert not await talking.take_back(OTHER, task.id)
    assert await talking.take_back(ME, task.id)
    assert not await talking.take_back(ME, task.id)

    await _hold_is_over(db)
    shown = await reading.get_task(ME, task.id)
    assert shown.ask is not None
    assert (shown.ask.prompt, shown.state) == ("Window or aisle?", TaskState.WAITING)
    assert await start_due(datetime.now(UTC)) == 0

    await _answer(ME, task.id, "Window")
    await _hold_is_over(db)
    assert await start_due(datetime.now(UTC)) == 1


async def test_an_answer_given_too_late_to_take_back_stands(db: AsyncEngine) -> None:
    task = await _make()
    await _ask(task.id)
    await _answer(ME, task.id, "Aisle")
    async with db.begin() as connection:
        await connection.execute(text("UPDATE waits SET answer_at = now() - interval '1 second'"))
    assert not await talking.take_back(ME, task.id)


async def test_a_question_whose_answer_got_lost_is_asked_again(db: AsyncEngine) -> None:
    task = await _make()
    await _ask(task.id)
    await _answer(ME, task.id, "Aisle")
    async with db.begin() as connection:
        await connection.execute(text("UPDATE waits SET answer_at = now() - interval '11 minutes'"))
    shown = await reading.get_task(ME, task.id)
    assert (shown.needs, shown.state) == (TaskNeed.QUESTION, TaskState.WAITING)
    await _answer(ME, task.id, "Window")
    assert (await reading.get_task(ME, task.id)).ask is None


async def test_nobody_answers_or_opens_someone_elses_task(db: AsyncEngine) -> None:
    task = await _make()
    await _ask(task.id)
    for attempt in (talking.answer(OTHER, task.id, "Aisle"), talking.open_chat(OTHER, task.id)):
        with pytest.raises(AppError, match="doesn't exist"):
            await attempt
    assert (await reading.get_task(ME, task.id)).needs is TaskNeed.QUESTION


async def test_a_task_has_one_chat_however_often_it_is_opened(db: AsyncEngine) -> None:
    task = await _make()
    assert task.conversation_id is None
    first = await talking.open_chat(ME, task.id)
    assert await talking.open_chat(ME, task.id) == first
    assert (await reading.get_task(ME, task.id)).conversation_id == first


async def test_the_panel_knows_whether_a_copy_is_on_explore(db: AsyncEngine) -> None:
    task = await _make()
    assert not task.is_published
    await templates.publish(ME, task.id)
    assert (await reading.get_task(ME, task.id)).is_published
    await templates.unpublish(ME, task.id)
    assert not (await reading.get_task(ME, task.id)).is_published


async def test_open_pages_hear_when_a_run_starts_and_when_it_ends(
    db: AsyncEngine, announced: AsyncMock
) -> None:
    task = await _make()
    announced.reset_mock()

    run = await run_now(ME, task.id, datetime.now(UTC))
    announced.assert_awaited_once_with(ME, {"type": TASKS_CHANGED_EVENT})

    announced.reset_mock()
    await finish(run, RunResult(status="success", summary="Done"), datetime.now(UTC))
    announced.assert_awaited_with(ME, {"type": TASKS_CHANGED_EVENT})
