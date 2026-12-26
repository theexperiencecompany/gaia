"""What the user says about a task from its page: an answer to its question, held for a moment so it can be taken back, or a chat of its own."""

from datetime import UTC, datetime

from app.constants.hil import (
    ASKS_BACK_CRITERIA,
    ASKS_BACK_INSTRUCTIONS,
    ASKS_BACK_LINE,
    ASKS_BACK_QUESTION_KEY,
)
from app.constants.llm_ledger import ASKS_BACK_LABEL
from app.constants.tasks import SEND_HOLD
from app.constants.waits import WaiterKind
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.waits import wait_repository
from app.db.unit_of_work import unit_of_work
from app.models.outbox_models import Owed, QuestionAnswer
from app.models.task_ask_models import LinkAnswer
from app.models.wait_models import WaitDocument
from app.services import question_service
from app.services.conversation_service import get_or_create_task_conversation
from app.services.tasks.answered import drop_last_answer, keep_last_answer
from app.services.tasks.errors import nothing_asked, still_replying
from app.services.tasks.judging import how_likely
from app.services.tasks.keeping_up import state_changed
from app.services.tasks.reading import require_task
from shared.py.analytics.context import analytics_context, current_analytics_context


async def answer(user_id: str, task_id: str, text: str) -> bool:
    """Have the user's answer to a task's question count in a moment; raise when it asks nothing.

    True when they asked something back instead: GAIA replies to it first, and its own question stays.
    """
    await require_task(user_id, task_id)
    question = await question_service.open_question_of(user_id, WaiterKind.TASK, task_id)
    if question is None:
        raise nothing_asked()
    if question.asked_back is not None:
        raise still_replying()
    if await _asks_back(question, text):
        await _ask_back(question, text)
        return True
    await _hold(question, text)
    return False


async def _asks_back(question: WaitDocument, text: str) -> bool:
    """Whether they want to know something before they answer; words nobody could read are the answer."""
    if text in question.choices:
        return False
    likely = await how_likely(
        ASKS_BACK_QUESTION_KEY,
        ASKS_BACK_INSTRUCTIONS,
        ASKS_BACK_CRITERIA,
        {
            "gaia_asked": question.subject_name,
            "choices": question.choices,
            "user_wrote": text,
        },
        label=ASKS_BACK_LABEL,
        user_id=question.user_id,
    )
    return likely is not None and likely >= ASKS_BACK_LINE


@unit_of_work
async def _ask_back(question: WaitDocument, text: str) -> None:
    """Hand GAIA what the user wants to know before they answer."""
    if not await question_service.reply_first(question, text):
        raise nothing_asked()
    state_changed(question.user_id)


@unit_of_work
async def _hold(question: WaitDocument, text: str) -> None:
    """Hold an answer for the moment it can be taken back."""
    answer_at = await wait_repository.hold_answer(question)
    if answer_at is None:
        raise nothing_asked()
    await outbox_repository.add(
        [
            Owed(
                payload=QuestionAnswer(
                    user_id=question.user_id,
                    wait_id=question.id,
                    text=text,
                    answer_at=answer_at,
                    given_in=current_analytics_context(),
                ),
                key=f"{question.id}:{answer_at.isoformat()}",
                wait=SEND_HOLD,
            )
        ],
        user_id=question.user_id,
    )
    await keep_last_answer(
        question.user_id, question.waiter_id, LinkAnswer.SAY, [question.id], text
    )
    state_changed(question.user_id)


@unit_of_work
async def ask_again(user_id: str, task_id: str) -> None:
    """Have GAIA ask a question the user missed again, with what holds now; raise when none was missed."""
    await require_task(user_id, task_id)
    question = await question_service.open_question_of(user_id, WaiterKind.TASK, task_id)
    if question is None or not question.is_missed(datetime.now(UTC)):
        raise nothing_asked()
    if not await question_service.ask_again(question):
        raise nothing_asked()
    state_changed(user_id)


@unit_of_work
async def take_back(user_id: str, task_id: str) -> bool:
    """Undo an answer to a question that is still held; False when none is."""
    is_undone = await wait_repository.take_back_answer(user_id, task_id)
    if is_undone:
        await drop_last_answer(user_id, task_id)
        state_changed(user_id)
    return is_undone


async def give_held_answer(owed: QuestionAnswer) -> None:
    """Give a task the answer whose hold is over, if it still stands; the next tick goes on with it."""
    question = await wait_repository.held_until(
        owed.wait_id, user_id=owed.user_id, answer_at=owed.answer_at
    )
    if question is None:
        return
    with analytics_context(owed.given_in):
        await question_service.resume_with_answer(question, owed.text, "reply", typed=owed.text)


async def open_chat(user_id: str, task_id: str) -> str:
    """Return the id of a task's chat, made on first use."""
    task = await require_task(user_id, task_id)
    return await get_or_create_task_conversation(user_id, task_id, task.title)
