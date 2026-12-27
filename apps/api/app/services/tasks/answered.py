"""What the user last answered to what a task asked, kept so a page with the same ask still open can show it."""

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Final

from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.models.task_ask_models import LastAnswer, LinkAnswer
from app.models.task_models import TaskUpdate
from app.services.tasks.answer_place import answered_in

#: Decisions of one kind within this of each other were one press, or one message.
ONE_PRESS: Final = timedelta(minutes=1)


@unit_of_work
async def keep_last_answer(
    user_id: str, task_id: str, answer: LinkAnswer, about: Sequence[str], words: str | None = None
) -> None:
    """Keep an answer as the task's last; approvals decided one after another in one go are one answer."""
    task = await task_repository.lock(task_id, user_id=user_id)
    if task is None:
        return
    given = LastAnswer(
        about=list(about), answer=answer, words=words, given_in=answered_in(), at=datetime.now(UTC)
    )
    before = task.last_answer
    if (
        before is not None
        and given.at - before.at < ONE_PRESS
        and (before.answer, before.words, before.given_in) == (answer, words, given.given_in)
    ):
        given = given.model_copy(update={"about": list(dict.fromkeys([*before.about, *about]))})
    await task_repository.update(task_id, user_id=user_id, update=TaskUpdate(last_answer=given))


@unit_of_work
async def drop_last_answer(user_id: str, task_id: str) -> None:
    """Let go of an answer the user took back, or one that came to nothing."""
    await task_repository.update(task_id, user_id=user_id, update=TaskUpdate(last_answer=None))
