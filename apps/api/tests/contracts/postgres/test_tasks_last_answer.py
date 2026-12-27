"""What a task says of the user's last answer: what it was and the chat it was given in, for whoever has the ask open elsewhere."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.ledger_world import pretend_decisions
from tests.contracts.postgres.task_world import HOUR, ME, World
from tests.contracts.postgres.test_tasks_approvals import _card
from tests.contracts.postgres.test_tasks_ask_buttons import _buttons, _press, _question
from tests.helpers import present
import time_machine

from app.constants.chat import ConversationSource
from app.constants.tasks import TaskNeed
from app.constants.waits import WaiterKind
from app.db.repositories.task_asks import task_ask_repository
from app.models.conversation_log_models import Notice, UserMessage
from app.models.outbox_models import QuestionAnswer
from app.models.task_ask_models import KeptAsk, LastAnswer, LinkAnswer
from app.schemas.tasks import LinkAnswerRequest
from app.services.hil import open_items
from app.services.hil.answer_check import Justification, SaidTurn
from app.services.hil.ledger_decide import decide_ledger
from app.services.hil.open_items import AnswerOutcome, ItemAnswer, answer_open_item
from app.services.question_service import open_question_of, resume_with_answer
from app.services.tasks import reading, talking
from app.services.tasks.answer_place import answering_in
from app.services.tasks.ask_cards import answer_card
from shared.py.analytics.catalog.attribution import Trigger
from shared.py.analytics.context import analytics_context, worker_context

TELEGRAM = ConversationSource.TELEGRAM


@pytest.fixture
def pooled_connections() -> bool:
    return True


@pytest.fixture(autouse=True)
def as_a_user() -> Iterator[None]:
    with analytics_context(worker_context(Trigger.INTERACTIVE)), pretend_decisions():
        yield


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    return World(pg_engine, datetime.now(UTC))


async def _last(task: str) -> LastAnswer | None:
    return (await reading.get_task(ME, task)).last_answer


async def _asked(task: str) -> tuple[str, datetime]:
    """Return the id and the time of what the task asks, as its page has them."""
    ask = present((await reading.get_task(ME, task)).ask)
    return ask.id, present(ask.asked_at)


def _said(last: LastAnswer | None) -> tuple[LinkAnswer, str | None, ConversationSource | None]:
    given = present(last)
    return given.answer, given.words, given.given_in


async def _card_says(task: str, answer: LinkAnswer, **more: object) -> None:
    request = LinkAnswerRequest.model_validate({"answer": answer, **more})
    await answer_card(ME, task, request, "UTC")


async def test_a_button_pressed_in_telegram_says_what_was_picked_and_that_it_was_there(
    world: World,
) -> None:
    task = await _question(world, "Riverside", "Garden house")
    ask_id, asked_at = await _asked(task)
    assert await _last(task) is None

    await _press((await _buttons(task))["Riverside"])

    # At once, while it can still be taken back.
    last = present(await _last(task))
    assert _said(last) == (LinkAnswer.SAY, "Riverside", TELEGRAM)
    assert last.about == [ask_id]
    assert last.at >= asked_at

    async with world.db.connect() as connection:
        payload = await connection.scalar(
            text("SELECT payload FROM outbox WHERE effect = 'question_answer'")
        )
    await talking.give_held_answer(QuestionAnswer.model_validate(payload))
    # Counting it later, in the worker, does not forget where it was given.
    assert await _last(task) == last


async def test_an_answer_taken_back_was_never_given(world: World) -> None:
    question = await _question(world, "Riverside", "Garden house")
    approval = await world.make()
    await _card(approval, "Email Dana")
    for task, answer, more in (
        (question, LinkAnswer.SAY, {"words": "Riverside"}),
        (approval, LinkAnswer.YES, {}),
    ):
        await _card_says(task, answer, **more)
        assert present(await _last(task)).given_in is None
        await _card_says(task, LinkAnswer.UNDO)
        assert await _last(task) is None
        assert (await reading.get_task(ME, task)).ask is not None


async def test_a_yes_or_a_no_names_what_it_was_for(world: World) -> None:
    task = await world.make()
    dana, raj, mei = [await _card(task, f"Email {who}") for who in ("Dana", "Raj", "Mei")]

    await _card_says(
        task, LinkAnswer.YES, approval_ids=[dana, mei], words_for={dana: "Hi Dana, Friday works."}
    )
    last = present(await _last(task))
    assert last.about == [dana, mei]
    assert _said(last) == (LinkAnswer.YES, "Hi Dana, Friday works.", None)

    await _card_says(task, LinkAnswer.NO, approval_ids=[raj])
    last = present(await _last(task))
    assert (last.about, last.answer) == ([raj], LinkAnswer.NO)


async def test_several_decided_by_one_message_are_one_answer_and_a_later_one_is_another(
    world: World,
) -> None:
    task = await world.make()
    first, second, later = [await _card(task, f"Email {who}") for who in ("Dana", "Raj", "Mei")]
    with answering_in(ConversationSource.WHATSAPP):
        for each in (first, second):
            await decide_ledger(each, user_id=ME, kind="approve", via="chat")
        last = present(await _last(task))
        assert last.about == [first, second]
        assert _said(last) == (LinkAnswer.YES, None, ConversationSource.WHATSAPP)

        with time_machine.travel(datetime.now(UTC) + HOUR, tick=True):
            await decide_ledger(later, user_id=ME, kind="approve", via="chat")
        assert present(await _last(task)).about == [later]


async def test_a_yes_with_a_change_is_kept_in_their_words(world: World) -> None:
    task = await world.make()
    approval = await _card(task, "Email Dana")
    await decide_ledger(approval, user_id=ME, kind="approve", feedback="make it 9am", via="chat")
    assert _said(await _last(task)) == (LinkAnswer.SAY, "make it 9am", None)


async def test_what_they_typed_in_a_chat_is_their_answer_and_the_option_it_meant(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The chat's own approvals are read from its log, which nothing here writes.
    monkeypatch.setattr(open_items, "pending_approvals", AsyncMock(return_value=[]))
    task = await _question(world, "Riverside", "Garden house")
    question = present(await open_question_of(ME, WaiterKind.TASK, task))
    said = SaidTurn(
        message=UserMessage(id="m1", text="the garden one", surface=ConversationSource.WEB),
        before=(Notice(id=f"asked:{question.id}", text="Which venue?", origin="task"),),
    )
    answered = await answer_open_item(
        ME,
        question.subject_id,
        question.id,
        ItemAnswer(
            why=Justification(user_words="the garden one", anchor="follows", choice="Garden house"),
            sure=True,
        ),
        said,
    )
    assert answered.outcome is AnswerOutcome.TAKEN
    assert _said(await _last(task)) == (LinkAnswer.SAY, "Garden house", ConversationSource.WEB)


async def test_an_event_that_answered_a_question_is_no_answer_of_theirs(world: World) -> None:
    task = await _question(world)
    question = present(await open_question_of(ME, WaiterKind.TASK, task))
    assert await resume_with_answer(question, "Slack is connected", "event")
    assert await _last(task) is None


async def test_left_for_later_and_read_are_answers_too(world: World) -> None:
    waiting = await _question(world)
    await task_ask_repository.keep(KeptAsk(user_id=ME, task_id=waiting, question="Which venue?"))
    await _card_says(waiting, LinkAnswer.LATER)
    assert _said(await _last(waiting)) == (LinkAnswer.LATER, None, None)
    await _card_says(waiting, LinkAnswer.UNDO)
    assert await _last(waiting) is None

    made = await world.make()
    await world.change(made, is_done=True)
    await task_ask_repository.keep(
        KeptAsk(user_id=ME, task_id=made, question="Take a look?", result="Riverside wins.")
    )
    async with world.db.begin() as connection:
        await connection.execute(
            text("UPDATE tasks SET completed_by = 'gaia' WHERE id = :id"), {"id": made}
        )
    ask_id, _ = await _asked(made)
    with answering_in(TELEGRAM):
        await _card_says(made, LinkAnswer.YES)
    last = present(await _last(made))
    assert (last.answer, last.about, last.given_in) == (LinkAnswer.YES, [ask_id], TELEGRAM)


async def test_what_only_has_to_be_put_right_was_asked_at_no_time(world: World) -> None:
    before = await world.make()
    task = await world.make({"kind": "task", "after_task_id": before})
    async with world.db.begin() as connection:
        await connection.execute(text("DELETE FROM tasks WHERE id = :id"), {"id": before})
    shown = await reading.get_task(ME, task)
    assert shown.needs is TaskNeed.BROKEN_LINK
    assert present(shown.ask).asked_at is None
