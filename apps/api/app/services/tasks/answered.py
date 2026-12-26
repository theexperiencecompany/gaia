"""What the user last answered to what a task asked, kept so a page with the same ask still open can show it."""

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from typing import Final

from app.constants.chat import ConversationSource
from app.constants.tasks import AnswerWay
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.task_ask_models import LastAnswer
from app.models.task_models import TaskUpdate

#: Decisions of one kind within this of each other were one press, or one message.
ONE_PRESS: Final = timedelta(minutes=1)

_chat: ContextVar[ConversationSource | None] = ContextVar("answering_in", default=None)


@contextmanager
def answering_in(chat: ConversationSource) -> Generator[None]:
    """Have every answer given in the block known as given in this chat."""
    token = _chat.set(chat)
    try:
        yield
    finally:
        _chat.reset(token)


@unit_of_work
async def keep_last_answer(
    user_id: str, task_id: str, way: AnswerWay, about: Sequence[str], words: str | None = None
) -> None:
    """Keep an answer as the task's last; approvals decided one after another in one go are one answer."""
    task = await task_repository.lock(task_id, user_id=user_id)
    if task is None:
        return
    given = LastAnswer(
        about=list(about), way=way, words=words, given_in=_chat.get(), at=datetime.now(UTC)
    )
    before = task.last_answer
    if (
        before is not None
        and given.at - before.at < ONE_PRESS
        and (before.way, before.words, before.given_in) == (way, words, given.given_in)
    ):
        given = given.model_copy(update={"about": list(dict.fromkeys([*before.about, *about]))})
    await task_repository.update(task_id, user_id=user_id, update=TaskUpdate(last_answer=given))


@unit_of_work
async def drop_last_answer(user_id: str, task_id: str) -> None:
    """Let go of an answer the user took back, or one that came to nothing."""
    await task_repository.update(task_id, user_id=user_id, update=TaskUpdate(last_answer=None))
