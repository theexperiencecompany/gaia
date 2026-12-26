"""Questions nobody answered whose time runs out: GAIA picks for the user, once, and asks for one yes."""

from datetime import datetime

from app.constants.tasks import TASK_START_BATCH
from app.db.repositories.tasks import task_repository
from app.db.repositories.waits import wait_repository
from app.db.unit_of_work import unit_of_work
from app.memory.user_time import resolve_user_timezone
from app.models.wait_models import WaitDocument
from app.services.question_service import pick_for_them
from app.services.tasks.engine.one_by_one import one_by_one


async def pick_for_the_silent(now: datetime) -> int:
    """Have GAIA pick on every question whose answer is about to be no use; return how many."""
    due = await wait_repository.due_for_a_pick(now, limit=TASK_START_BATCH)
    return await one_by_one(due, _pick, now)


@unit_of_work
async def _pick(question: WaitDocument, now: datetime) -> bool:
    """Start the run that picks; one the user switched off meanwhile only loses its turn."""
    task = await task_repository.lock(question.waiter_id, user_id=question.user_id)
    if task is None or question.answer_by is None:
        return False
    if not task.is_live:
        await wait_repository.take_pick(question, now)
        return False
    zone = (await resolve_user_timezone(task.user_id)).tzinfo
    return await pick_for_them(
        question, f"{question.answer_by.astimezone(zone):%A, %B %-d at %H:%M}", now
    )
