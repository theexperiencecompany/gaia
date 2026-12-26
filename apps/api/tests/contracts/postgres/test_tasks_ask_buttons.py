"""The answers a chat app shows as buttons under a message about one task, and what a press does."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import ME, World
from tests.contracts.postgres.test_tasks_approvals import _card

from app.constants.chat import ConversationSource
from app.constants.waits import WaitCondition
from app.db.repositories.approval_ledger import approval_ledger_repository
from app.db.repositories.waits import wait_repository
from app.schemas.bot_cards import BotCardActionOutcome, BotCardActionResult
from app.services.bot.card_actions import perform_card_action
from app.services.conversation_service import get_or_create_task_conversation
from app.services.question_service import ask_for_task, list_in_short
from app.services.tasks import asks, reading
from app.services.tasks.ask_buttons import answer_buttons

ASKED = "Priyanka needs a venue."


@pytest.fixture
def pooled_connections() -> bool:
    return True


@pytest.fixture
async def world(pg_engine: AsyncEngine, make_user: MakeUser) -> World:
    await make_user(ME)
    return World(pg_engine, datetime.now(UTC))


async def _question(world: World, *choices: str, prompt: str = "Which venue?") -> str:
    task_id = await world.make()
    await _ask(task_id, *choices, prompt=prompt)
    return task_id


async def _ask(task_id: str, *choices: str, prompt: str) -> None:
    task = await reading.require_task(ME, task_id)
    chat = await get_or_create_task_conversation(ME, task_id, task.title)
    await ask_for_task(task, chat, prompt, about="Lisbon", choices=choices)


async def _buttons(task: str, text: str = ASKED) -> dict[str, str]:
    return {each.label: each.action_id for each in await answer_buttons(ME, task, text)}


async def _press(action_id: str, user: str = ME) -> BotCardActionResult:
    return await perform_card_action(action_id, user, ConversationSource.TELEGRAM)


async def _is_asking(task: str) -> bool:
    return task in await asks.asks_of(ME, datetime.now(UTC))


async def test_a_question_with_choices_is_answered_by_pressing_one_of_them(world: World) -> None:
    task = await _question(world, "Riverside", "Garden house")
    buttons = await _buttons(task, f"Hi!\n\n{ASKED}")
    assert list(buttons) == ["Riverside", "Garden house"]

    # Somebody else's press is told nothing and does nothing.
    assert (await _press(buttons["Riverside"], "someone-else")).outcome.value == "expired"
    assert await _is_asking(task)

    pressed = await _press(buttons["Riverside"])
    assert (pressed.outcome, pressed.message) == (
        BotCardActionOutcome.DONE,
        "You answered: Riverside",
    )
    assert pressed.text is not None
    assert pressed.text.endswith(f"{ASKED}\n\nYou answered: Riverside")
    assert not await _is_asking(task)
    late = await _press(buttons["Garden house"])
    assert late.outcome is BotCardActionOutcome.ALREADY_DONE


async def test_a_question_told_in_short_can_be_left_for_tomorrow(world: World) -> None:
    task = await _question(world, "Riverside", "Garden house")
    [asked] = await wait_repository.find_open(ME, WaitCondition.QUESTION_ANSWERED)
    await list_in_short(asked, happened=ASKED, question="Which venue?")
    buttons = await _buttons(task)
    assert list(buttons) == ["Riverside", "Garden house", "Tomorrow"]
    assert (await _press(buttons["Tomorrow"])).outcome is BotCardActionOutcome.DONE
    assert not await _is_asking(task)


async def test_a_button_answers_only_what_its_message_asked(world: World) -> None:
    task = await _question(world, "Yes", "No", prompt="Pay the $400?")
    buttons = await _buttons(task)
    await _ask(task, "Yes", "No", prompt="Pay the $4,000?")
    pressed = await _press(buttons["Yes"])
    assert pressed.outcome is BotCardActionOutcome.EXPIRED
    assert pressed.message == "This changed since the message. Open it to see how it is now."
    assert await _is_asking(task)


async def test_one_action_is_allowed_by_a_press_and_several_are_gone_through_instead(
    world: World,
) -> None:
    task = await world.make()
    approval = await _card(task, "Email Dana")
    buttons = await _buttons(task)
    assert list(buttons) == ["Yes", "No"]
    assert (await _press(buttons["Yes"])).outcome is BotCardActionOutcome.DONE
    row = await approval_ledger_repository.get_by_approval_id(approval)
    assert row is not None and row.answer_at is not None

    other = await world.make()
    await _card(other, "Email Raj")
    await _card(other, "Email Mei")
    assert await _buttons(other) == {}


async def test_what_takes_words_gets_no_buttons(world: World) -> None:
    assert await _buttons(await _question(world)) == {}
    assert await _buttons(await _question(world, "a", "b", "c", "d", "e")) == {}
    assert await _buttons(await world.make()) == {}
