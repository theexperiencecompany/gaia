"""What waits for the user as cards to go through one by one, and what each answer to a card does."""

from datetime import UTC, datetime

from app.constants.tasks import TaskNeed
from app.db.repositories.task_asks import task_ask_repository
from app.db.unit_of_work import unit_of_work
from app.models.task_models import TaskAsk
from app.schemas.tasks import (
    LinkAnswer,
    LinkAnswerRequest,
    TaskDecideRequest,
    TaskResponse,
)
from app.services.tasks import allowing, reading, talking, writing
from app.services.tasks.asks import asks_of
from app.services.tasks.errors import nothing_asked, rule_broken
from app.services.tasks.instead import do_instead
from app.services.tasks.jobs.mail_thread import sending
from app.services.tasks.resending import leave_out


async def cards_of(user_id: str, timezone: str) -> list[TaskResponse]:
    """Return the tasks that wait for the user, with nothing on them a message must not open."""
    page = await reading.list_tasks(user_id, timezone)
    return [task.model_copy(update={"triggers": []}) for task in page.tasks if task.ask is not None]


async def answer_card(
    user_id: str, task_id: str, request: LinkAnswerRequest, timezone: str
) -> None:
    """Do what the user answered; raise when the card asks for nothing any more."""
    now = datetime.now(UTC)
    if request.answer is LinkAnswer.UNDO:
        await _undo(user_id, task_id)
        return
    ask = (await asks_of(user_id, now)).get(task_id)
    if ask is None:
        raise nothing_asked()
    match request.answer:
        case LinkAnswer.YES:
            await _say_yes(user_id, ask, request)
        case LinkAnswer.NO:
            await _decide(user_id, ask, request)
        case LinkAnswer.LATER:
            await sending.put_off(user_id, task_id, timezone, now)
        case LinkAnswer.SAY:
            await _hear(user_id, ask, request)


@unit_of_work
async def _undo(user_id: str, task_id: str) -> None:
    if await task_ask_repository.is_going_out(user_id, task_id):
        await sending.take_back(user_id, task_id)
    elif not await talking.take_back(user_id, task_id):
        await allowing.take_back(user_id, task_id)


async def _say_yes(user_id: str, ask: TaskAsk, request: LinkAnswerRequest) -> None:
    match ask.kind:
        case TaskNeed.DRAFT:
            await sending.say_yes(user_id, ask.task_id, request.words)
        case TaskNeed.READ:
            await writing.mark_read(user_id, ask.task_id)
        case TaskNeed.APPROVAL:
            await _decide(user_id, ask, request)
        case _:
            raise rule_broken("This one needs an answer in words")


async def _decide(user_id: str, ask: TaskAsk, request: LinkAnswerRequest) -> None:
    if ask.kind is TaskNeed.UNDELIVERED and request.answer is LinkAnswer.NO:
        await leave_out(user_id, ask.task_id)
        return
    if ask.kind is not TaskNeed.APPROVAL:
        raise nothing_asked()
    is_yes = request.answer is LinkAnswer.YES
    await allowing.answer_soon(
        user_id,
        ask.task_id,
        TaskDecideRequest(
            approval_ids=request.approval_ids or [action.id for action in ask.actions],
            decision="approve" if is_yes else "deny",
            words=request.words if is_yes else None,
            words_for=request.words_for,
        ),
    )


async def _hear(user_id: str, ask: TaskAsk, request: LinkAnswerRequest) -> None:
    """Take the user's words as the answer to what the card asks, or as what to do instead."""
    words = request.words or ""
    match ask.kind:
        case TaskNeed.QUESTION:
            await talking.answer(user_id, ask.task_id, words)
        case TaskNeed.APPROVAL | TaskNeed.UNDELIVERED:
            await do_instead(user_id, ask.task_id, request.approval_ids, words)
        case _:
            raise rule_broken("Open the task in GAIA to talk about this")
