"""What GAIA asks the user about a followed thread, and when they hear it.

The brief lists what a task has open, so the next one asks it. A user no brief comes to is asked
once a day, everything together. One that cannot wait rides on the message that says why.
"""

from datetime import UTC, datetime, time

from app.constants.mail_threads import QUESTIONS_HOUR
from app.constants.waits import WaitCondition, WaiterKind
from app.db.repositories.tasks import task_repository
from app.db.repositories.waits import wait_repository
from app.db.unit_of_work import unit_of_work
from app.models.task_models import TaskDocument
from app.models.wait_models import WaitDocument
from app.services.briefing.held import brief_will_carry
from app.services.conversation_service import get_or_create_task_conversation
from app.services.delivery.chat_channel import (
    ChatChannel,
    bot_chat_address,
    resolve_proactive_target,
)
from app.services.hil.notify import queue_for_ask_batch
from app.services.question_service import ask_for_task, take_question_of
from app.utils.timezone import Timezone


@unit_of_work
async def ask(task: TaskDocument, question: str, *, is_told_now: bool) -> None:
    """Ask the user one thing about a task, in place of what it asked before.

    is_told_now: a message sent at once carries it, so nothing else has to.
    """
    await take_question_of(task.user_id, WaiterKind.TASK, task.id, "new_run")
    chat_id = await get_or_create_task_conversation(task.user_id, task.id, task.title)
    asked = await ask_for_task(task, chat_id, question, about=task.title)
    target = await resolve_proactive_target(task.user_id)
    if isinstance(target, ChatChannel):
        # Whatever message brings it, a brief included, a reply in that chat answers it.
        await wait_repository.address(
            asked.id, reply_to=bot_chat_address(target.source, task.user_id)
        )
    if is_told_now:
        await wait_repository.mark_told(asked.id)


async def ask_the_days_questions(now: datetime) -> int:
    """Send each user no brief comes to what their followed mail has asked since yesterday; return how many."""
    sent = 0
    for user_id, timezone in (await task_repository.followers_of_mail()).items():
        waiting = await _unasked(user_id, timezone, now)
        if waiting and not await brief_will_carry(user_id):
            await queue_for_ask_batch(*waiting)
            sent += len(waiting)
    return sent


async def _unasked(user_id: str, timezone: str | None, now: datetime) -> list[WaitDocument]:
    """Return the questions code asked before this morning's hour that nobody has been told."""
    zone = Timezone.parse_strict(timezone).tzinfo
    hour = datetime.combine(now.astimezone(zone).date(), time(QUESTIONS_HOUR), tzinfo=zone)
    if now < hour:
        return []
    asked = await wait_repository.find_open(
        user_id, WaitCondition.QUESTION_ANSWERED, waiter=WaiterKind.TASK
    )
    return [
        wait
        for wait in asked
        if wait.stream_id is None
        and wait.announcement is None
        and wait.created_at < hour.astimezone(UTC)
    ]
