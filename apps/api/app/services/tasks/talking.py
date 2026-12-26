"""What the user says about a task from its page: an answer to its question, held for a moment so it can be taken back, or a chat of its own."""

from app.constants.tasks import SEND_HOLD
from app.constants.waits import WaiterKind
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.waits import wait_repository
from app.db.unit_of_work import unit_of_work
from app.models.outbox_models import Owed, QuestionAnswer
from app.services import question_service
from app.services.conversation_service import get_or_create_task_conversation
from app.services.tasks.errors import nothing_asked
from app.services.tasks.keeping_up import state_changed
from app.services.tasks.reading import require_task
from shared.py.analytics.context import analytics_context, current_analytics_context


@unit_of_work
async def answer(user_id: str, task_id: str, text: str) -> None:
    """Have the user's answer to a task's question count in a moment; raise when it asks nothing."""
    await require_task(user_id, task_id)
    question = await question_service.open_question_of(user_id, WaiterKind.TASK, task_id)
    answer_at = await wait_repository.hold_answer(question) if question is not None else None
    if question is None or answer_at is None:
        raise nothing_asked()
    await outbox_repository.add(
        [
            Owed(
                payload=QuestionAnswer(
                    user_id=user_id,
                    wait_id=question.id,
                    text=text,
                    answer_at=answer_at,
                    given_in=current_analytics_context(),
                ),
                key=f"{question.id}:{answer_at.isoformat()}",
                wait=SEND_HOLD,
            )
        ],
        user_id=user_id,
    )
    state_changed(user_id)


@unit_of_work
async def take_back(user_id: str, task_id: str) -> bool:
    """Undo an answer to a question that is still held; False when none is."""
    is_undone = await wait_repository.take_back_answer(user_id, task_id)
    if is_undone:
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
