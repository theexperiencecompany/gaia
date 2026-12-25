"""What the user says about a task from its panel: an answer to its question, or a chat of its own."""

from app.constants.waits import WaiterKind
from app.services import question_service
from app.services.conversation_service import get_or_create_task_conversation
from app.services.tasks.errors import nothing_asked
from app.services.tasks.reading import require_task


async def answer(user_id: str, task_id: str, text: str) -> None:
    """Give a task the answer it waits for; the next tick goes on with it."""
    await require_task(user_id, task_id)
    question = await question_service.open_question_of(user_id, WaiterKind.TASK, task_id)
    if question is None or not await question_service.resume_with_answer(
        question, text, "reply", typed=text
    ):
        raise nothing_asked()


async def open_chat(user_id: str, task_id: str) -> str:
    """Return the id of a task's chat, made on first use."""
    task = await require_task(user_id, task_id)
    return await get_or_create_task_conversation(user_id, task_id, task.title)
