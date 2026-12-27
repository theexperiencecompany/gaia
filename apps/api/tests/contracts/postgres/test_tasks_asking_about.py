"""What the user asks about a result or an ask: answered under it from what the task has, or found out by going on."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import ME, World
from tests.contracts.postgres.test_tasks_approvals import _card
from tests.helpers import present

from app.constants.task_work import TaskCompleter
from app.constants.tasks import TaskDocumentKind, TaskNeed, TaskState
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.task_events import task_event_repository
from app.db.repositories.tasks import task_repository
from app.models.task_ask_models import KeptAsk, LinkAnswer, StepBy
from app.models.task_models import TaskAnswer, TaskUpdate
from app.schemas.tasks import LinkAnswerRequest, TaskAskResponse, TaskRewriteRequest
from app.services.checked_call import CheckedCall, CheckedCallExhausted, Rejected
from app.services.tasks import ask_cards, asking_about, instead, knowing, reading, rewriting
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

    with patch.object(knowing, "checked_structured_call", call):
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
    # Its own replies are never taken for what somebody else wrote back.
    assert "The user: Who has 1 seat?\nYou: Larkbase, at $15." in prompt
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
        await asking_about.ask_about_result(ME, await world.make(), "Why?", "UTC")


@pytest.fixture
def judged() -> Iterator[AsyncMock]:
    """Stand in for the judge: how likely what they wrote is a question."""
    with (
        patch.object(ask_cards, "only_asks", AsyncMock(return_value=True)) as asks,
        patch.object(rewriting, "only_asks", asks),
        patch.object(instead, "how_likely", AsyncMock(return_value=0.0)),
    ):
        yield asks


async def test_a_question_about_what_gaia_wants_to_do_is_answered_and_it_still_waits(
    world: World, judged: AsyncMock
) -> None:
    """Regression: "Who else gets this?" on an email counted as a no to sending it."""
    task = await world.make()
    approval = await _card(task, "Email Dana")
    stays, prompt = await _asks(task, "Who gets this?", _says("Only Dana."))
    assert stays
    assert "Email Dana" in prompt and "NOT DONE YET" in prompt
    ask = await _ask_of(task)
    assert [action.id for action in ask.actions] == [approval]
    assert [step.text for step in ask.talk] == ["Who gets this?", "Only Dana."]
    judged.assert_awaited_once_with(ME, "Email Dana?", "Who gets this?")


async def test_what_it_does_not_know_it_says_and_nothing_it_had_ready_is_lost(
    world: World, judged: AsyncMock
) -> None:
    """Regression: a question GAIA had no answer to dropped four things waiting for a yes."""
    task = await world.make()
    approval = await _card(task, "Email Dana")
    stays, _ = await _asks(task, "Is he back from leave?", _says(""))
    assert stays
    ask = await _ask_of(task)
    assert [action.id for action in ask.actions] == [approval]
    assert (ask.talk[-1].text or "").startswith("I don't have that here.")


async def test_words_that_ask_nothing_are_what_to_do_instead(
    world: World, judged: AsyncMock
) -> None:
    judged.return_value = False
    task = await world.make()
    await _card(task, "Email Dana")
    say = LinkAnswerRequest(answer=LinkAnswer.SAY, words="Look it up first")
    with patch.object(ask_cards, "do_instead", AsyncMock()) as instead_of_it:
        assert await answer_card(ME, task, say, "UTC") is False
    instead_of_it.assert_awaited_once()
    assert (await _ask_of(task)).talk == []


async def test_a_question_typed_where_a_text_is_changed_leaves_the_text_and_the_ask(
    world: World, judged: AsyncMock
) -> None:
    """Regression: "what does it come to?" was worked into the mail as "It comes to [amount]."."""
    task = await world.make()
    approval = await _card(task, "Email Dana")
    asked = TaskRewriteRequest(text="Hi Dana", change="Who gets this?", approval_ids=[approval])

    async def finds_no_way(_user: str, _prompt: str, checked: CheckedCall) -> object:
        raise CheckedCallExhausted("left to fill in: [name]", call=checked.name)

    with (
        patch.object(rewriting, "checked_structured_call", finds_no_way),
        patch.object(asking_about, "from_what_it_has", AsyncMock(return_value="Only Dana.")),
    ):
        rewritten = await rewriting.rewrite(ME, task, asked)
    assert (rewritten.text, rewritten.is_answered) == (None, True)
    ask = await _ask_of(task)
    assert (ask.kind, len(ask.talk)) == (TaskNeed.APPROVAL, 2)

    judged.return_value = False
    with (
        patch.object(rewriting, "checked_structured_call", finds_no_way),
        pytest.raises(AppError, match="couldn't make that change") as refused,
    ):
        await rewriting.rewrite(ME, task, asked)
    assert refused.value.status_code == 422
