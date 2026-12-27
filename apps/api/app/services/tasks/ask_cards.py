"""What waits for the user as cards to go through one by one, and what each answer to a card does."""

from datetime import UTC, datetime

from app.constants.tasks import MailFate, TaskNeed
from app.db.repositories.put_off_asks import put_off_ask_repository
from app.db.repositories.task_asks import task_ask_repository
from app.db.unit_of_work import unit_of_work
from app.models.task_ask_models import LinkAnswer
from app.models.task_models import TaskAsk
from app.schemas.tasks import (
    LinkAnswerRequest,
    TaskDecideRequest,
    TaskResponse,
    TaskUpdateRequest,
)
from app.services.tasks import allowing, reading, talking, writing
from app.services.tasks.answered import drop_last_answer
from app.services.tasks.app_missing import go_on_without
from app.services.tasks.asking_about import answer_about, ask_about_result
from app.services.tasks.asks import asks_of
from app.services.tasks.errors import nothing_asked, rule_broken
from app.services.tasks.instead import do_instead
from app.services.tasks.jobs.mail_thread import sending
from app.services.tasks.judging import only_asks
from app.services.tasks.keeping_up import state_changed
from app.services.tasks.new_address import require_reachable
from app.services.tasks.putting_off import put_off
from app.services.tasks.resending import leave_out
from app.services.tasks.state import APP_NEEDS
from app.services.tasks.watching import rehoming


async def cards_of(user_id: str, timezone: str) -> list[TaskResponse]:
    """Return the tasks that wait for the user, with nothing on them a message must not open."""
    page = await reading.list_tasks(user_id, timezone)
    return [task.model_copy(update={"triggers": []}) for task in page.tasks if task.ask is not None]


async def answer_card(
    user_id: str, task_id: str, request: LinkAnswerRequest, timezone: str
) -> bool:
    """Do what the user answered; raise when the card asks for nothing any more.

    True when they asked something back, so what the card asks is still open.
    """
    now = datetime.now(UTC)
    if request.answer is LinkAnswer.UNDO:
        await _undo(user_id, task_id, timezone)
        return False
    if request.answer is LinkAnswer.LATER:
        await put_off(user_id, task_id, request.at, timezone, now)
        return False
    ask = (await asks_of(user_id, now)).get(task_id)
    if ask is None:
        if request.answer is LinkAnswer.YES and await task_ask_repository.is_going_out(
            user_id, task_id
        ):
            # A second press of the same button is the same yes.
            return False
        await _put_right(user_id, task_id, request, timezone)
        return False
    match request.answer:
        case LinkAnswer.YES:
            await _say_yes(user_id, ask, request)
        case LinkAnswer.NO:
            await _decide(user_id, ask, request)
        case LinkAnswer.SAY:
            return await _hear(user_id, ask, request, timezone)
        case LinkAnswer.AGAIN:
            await talking.ask_again(user_id, task_id)
        case LinkAnswer.DROP:
            await _drop(user_id, ask, timezone)
    return False


async def _drop(user_id: str, ask: TaskAsk, timezone: str) -> None:
    """Switch a task off whose question they missed and no longer care for."""
    if not ask.is_missed:
        raise nothing_asked()
    await _switch_off(user_id, ask.task_id, timezone)


async def _switch_off(user_id: str, task_id: str, timezone: str) -> None:
    await writing.update_task(user_id, task_id, TaskUpdateRequest(is_paused=True), timezone)


async def _switch_on(user_id: str, task_id: str, timezone: str) -> None:
    await writing.update_task(user_id, task_id, TaskUpdateRequest(is_paused=False), timezone)


async def _put_right(user_id: str, task_id: str, request: LinkAnswerRequest, timezone: str) -> None:
    """Do what the user said about what keeps a task from going on: an app it can't reach, or a watch that can't see."""
    shown = await reading.ask_of(user_id, task_id)
    if shown is None or shown.kind not in APP_NEEDS:
        await _about_a_watch(user_id, task_id, request, timezone)
    elif request.answer is LinkAnswer.SAY:
        await go_on_without(user_id, task_id, shown, request.words or "", timezone)
    else:
        raise nothing_asked()


async def _about_a_watch(
    user_id: str, task_id: str, request: LinkAnswerRequest, timezone: str
) -> None:
    """Say where a watch that can't see its page looks from now on, or stop it; raise when none is lost."""
    match request.answer:
        case LinkAnswer.YES:
            await rehoming.watch_elsewhere(user_id, task_id, None, timezone)
        case LinkAnswer.SAY:
            await rehoming.watch_elsewhere(user_id, task_id, request.words, timezone)
        case LinkAnswer.DROP:
            await rehoming.require_lost(user_id, task_id)
            await _switch_off(user_id, task_id, timezone)
        case _:
            raise nothing_asked()


@unit_of_work
async def _undo(user_id: str, task_id: str, timezone: str) -> None:
    """Take back the answer that is held, ask at once what was put off, or go on with the task it switched off."""
    if await put_off_ask_repository.delete(task_id, user_id=user_id):
        await drop_last_answer(user_id, task_id)
        state_changed(user_id)
    elif (await reading.require_task(user_id, task_id)).paused_at is not None:
        await _switch_on(user_id, task_id, timezone)
    elif await task_ask_repository.is_going_out(user_id, task_id):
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
            without_files=request.without_files,
        ),
    )


def _lost_of(ask: TaskAsk) -> list[str]:
    """Return the addresses a mail of this ask did not reach; none when it is about something else."""
    return [mail.to for mail in ask.mails if mail.fate is not MailFate.WENT_OUT]


async def _hear(user_id: str, ask: TaskAsk, request: LinkAnswerRequest, timezone: str) -> bool:
    """Take the user's words as the answer to what the card asks, or as what to do instead; True when it still asks."""
    words = request.words or ""
    match ask.kind:
        case TaskNeed.QUESTION | TaskNeed.CONNECT:
            return await talking.answer(user_id, ask.task_id, words)
        case TaskNeed.READ:
            return await ask_about_result(user_id, ask.task_id, words, timezone)
        case TaskNeed.APPROVAL | TaskNeed.UNDELIVERED:
            if await only_asks(user_id, ask.prompt, words):
                await answer_about(user_id, ask, words)
                return True
            await require_reachable(words, _lost_of(ask))
            await do_instead(user_id, ask.task_id, request.approval_ids, words)
        case _:
            raise rule_broken("Open the task in GAIA to talk about this")
    return False
