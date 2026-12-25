"""What waits for the user as cards to go through one by one, and what each answer to a card does."""

from datetime import UTC, datetime

from app.constants.mail_threads import DRAFT_CHANGE_ASKED
from app.constants.tasks import TaskNeed
from app.db.repositories.task_asks import task_ask_repository
from app.db.repositories.task_events import task_event_repository
from app.models.task_models import TaskAnswer, TaskAsk
from app.schemas.hil_schemas import BatchDecisionItem
from app.schemas.tasks import (
    LinkAnswer,
    LinkAnswerRequest,
    TaskDecideRequest,
    TaskResponse,
)
from app.services.hil.ledger_decide import decide_ledger_batch
from app.services.tasks import allowing, reading, talking, writing
from app.services.tasks.asks import asks_of
from app.services.tasks.errors import nothing_asked, rule_broken
from app.services.tasks.jobs.mail_thread import sending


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
            await _hear(user_id, ask, request, now)


async def _undo(user_id: str, task_id: str) -> None:
    if await task_ask_repository.is_going_out(user_id, task_id):
        await sending.take_back(user_id, task_id)
    else:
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
        ),
    )


async def _hear(user_id: str, ask: TaskAsk, request: LinkAnswerRequest, now: datetime) -> None:
    """Take the user's words as the answer to what the card asks, or as a change to what it shows."""
    words = request.words or ""
    match ask.kind:
        case TaskNeed.QUESTION:
            await talking.answer(user_id, ask.task_id, words)
        case TaskNeed.DRAFT:
            await task_event_repository.answer(
                user_id,
                ask.task_id,
                f"draft_change:{now.isoformat()}",
                TaskAnswer(note=DRAFT_CHANGE_ASKED.format(words=words)),
                now,
            )
        case TaskNeed.APPROVAL:
            await _change_each(user_id, ask, request.approval_ids, words)
        case _:
            raise rule_broken("Open the task in GAIA to talk about this")


async def _change_each(user_id: str, ask: TaskAsk, chosen: list[str], words: str) -> None:
    """Allow every action the user chose, each with their change; raise when one of them did not take it."""
    waiting = [action.id for action in ask.actions if not chosen or action.id in chosen]
    if not waiting:
        raise nothing_asked()
    outcomes = await decide_ledger_batch(
        user_id,
        [
            BatchDecisionItem(approval_id=each, decision="approve", feedback=words)
            for each in waiting
        ],
    )
    if not all(outcome.resolved for outcome in outcomes):
        raise nothing_asked()
