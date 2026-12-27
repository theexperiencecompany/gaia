"""What the user asks about a result: answered under it from what the task has, or found out by going on with the task."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import ME, World
from tests.helpers import present

from app.constants.task_work import TaskCompleter
from app.constants.tasks import TaskDocumentKind, TaskNeed, TaskState
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.tasks import task_repository
from app.models.task_ask_models import KeptAsk, LinkAnswer, StepBy
from app.models.task_models import TaskAnswer, TaskUpdate
from app.schemas.tasks import LinkAnswerRequest, TaskAskResponse
from app.services.checked_call import CheckedCall, Rejected
from app.services.tasks import about_result, reading
from app.services.tasks.ask_cards import answer_card
from app.utils.errors import AppError

RESULT = "You are the third cheapest of 11. Larkbase costs $15, you $19."
Model = Callable[[str, CheckedCall], Awaitable[object]]


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    return World(pg_engine, datetime.now(UTC))


async def _finished(world: World) -> str:
    task = await world.make(title="Compare rivals on price")
    await task_repository.write_note(task, TaskDocumentKind.CANVAS, "Larkbase: 1 seat")
    await task_ask_repository.keep(
        KeptAsk(user_id=ME, task_id=task, question="Take a look?", result=RESULT)
    )
    done = TaskUpdate(completed_at=datetime.now(UTC), completed_by=TaskCompleter.GAIA)
    await task_repository.update(task, user_id=ME, update=done)
    return task


async def _asks(task: str, words: str, model: Model) -> tuple[bool, str]:
    """Return whether the result still stands there to read, and what the model was given."""
    given: list[str] = []

    async def call(_user: str, prompt: str, checked: CheckedCall) -> object:
        given.append(prompt)
        return await model(prompt, checked)

    with patch.object(about_result, "checked_structured_call", call):
        say = LinkAnswerRequest(answer=LinkAnswer.SAY, words=words)
        return await answer_card(ME, task, say, "UTC"), given[0]


async def _ask_of(task: str) -> TaskAskResponse:
    return present((await reading.get_task(ME, task)).ask)


def _says(reply: str) -> Model:
    async def answer(_prompt: str, checked: CheckedCall) -> object:
        return await checked.check(checked.schema(is_known=bool(reply), reply=reply))

    return answer


async def test_what_the_task_knows_is_answered_under_the_result_which_stays(world: World) -> None:
    task = await _finished(world)
    stays, prompt = await _asks(task, "Who has 1 seat?", _says("Larkbase, at $15."))
    assert stays
    assert RESULT in prompt and "Larkbase: 1 seat" in prompt and "Who has 1 seat?" in prompt
    ask = await _ask_of(task)
    assert (ask.kind, ask.result) == (TaskNeed.READ, RESULT)
    assert [(step.by, step.text) for step in ask.talk] == [
        (StepBy.YOU, "Who has 1 seat?"),
        (StepBy.GAIA, "Larkbase, at $15."),
    ]
    assert not {step.text for step in ask.talk} & {step.text for step in ask.story}

    _, prompt = await _asks(task, "And me?", _says("$19."))
    assert "Larkbase, at $15." in prompt
    assert len((await _ask_of(task)).talk) == 4


async def test_what_it_does_not_know_is_found_out_and_takes_the_results_place(
    world: World,
) -> None:
    task = await _finished(world)
    stays, _ = await _asks(task, "What do they charge in euros?", _says(""))
    assert not stays
    opened = await reading.get_task(ME, task)
    assert (opened.ask, opened.state) == (None, TaskState.RUNNING)
    [event] = await task_event_repository.due_answers(datetime.now(UTC), limit=5)
    told = TaskAnswer.model_validate(event.payload)
    assert "What do they charge in euros?" in told.note and RESULT in told.note

    await task_ask_repository.keep(
        KeptAsk(user_id=ME, task_id=task, question="Take a look?", result="Larkbase: €14.")
    )
    done = TaskUpdate(completed_at=datetime.now(UTC), completed_by=TaskCompleter.GAIA)
    await task_repository.update(task, user_id=ME, update=done)
    ask = await _ask_of(task)
    assert (ask.result, ask.talk) == ("Larkbase: €14.", [])
    assert "asked “What do they charge in euros?”" in [step.did for step in ask.story]


@pytest.mark.parametrize(
    ("reply", "is_held"),
    [
        ("Larkbase, at $15.", True),
        ("All 3 are dearer.", True),
        ("You pay $19.00.", True),
        ("Larkbase costs $1,500.", False),
        ("They charge $17.", False),
        ("They are 12% dearer.", False),
        ("They have 40 seats.", False),
    ],
)
async def test_a_figure_that_stands_nowhere_is_sent_back(
    world: World, reply: str, is_held: bool
) -> None:
    held: list[bool] = []

    async def answer(_prompt: str, checked: CheckedCall) -> object:
        checks = await checked.check(checked.schema(is_known=True, reply=reply))
        held.append(not isinstance(checks, Rejected))
        assert checked.salvage is not None
        return checks if held[0] else checked.salvage(None)

    stays, _ = await _asks(await _finished(world), "And the rest?", answer)
    assert held == [is_held]
    assert stays == is_held


async def test_a_task_that_left_nothing_to_read_takes_no_question(world: World) -> None:
    with pytest.raises(AppError, match="isn't waiting"):
        await about_result.ask_about(ME, await world.make(), "Why?", "UTC")
