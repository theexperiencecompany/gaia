"""One task for a question many people mailed the user, so one answer goes to all of them."""

from datetime import UTC, datetime
import hashlib

from app.constants.mail_groups import SORT_AGAIN_AFTER, SORT_CLAIM_PREFIX
from app.constants.tasks import TASK_TITLE_MAX_CHARS, TaskAssignee, TaskOrigin
from app.db.redis import redis_cache
from app.db.repositories.sorted_mail import sorted_mail_repository
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.db.unit_of_work import unit_of_work
from app.memory.user_time import resolve_user_timezone
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.task_models import TaskDocument, TaskExtras
from app.schemas.tasks import AtTriggerInput, TaskCreateRequest
from app.services.mail.sorting import sort_new_mail
from app.services.tasks.engine.next_look import look_at
from app.services.tasks.making import make_task
from app.utils.general_utils import clip_text

_REF_CHARS = 16


async def sort_inbox(user_id: str, *, now: bool = False) -> None:
    """Sort the user's new mail and open a task for what many of them ask; at most once every few minutes unless now."""
    client = redis_cache.client
    claimed = await client.set(
        f"{SORT_CLAIM_PREFIX}{user_id}", "1", nx=not now, ex=int(SORT_AGAIN_AFTER.total_seconds())
    )
    if not claimed:
        return
    await sort_new_mail(user_id)
    await _follow_same_questions(user_id)


async def threads_answered_together(user_id: str) -> set[str]:
    """Return the threads one answer to many will cover, so none of them is followed on its own."""
    return {
        mail.thread_id
        for question in await sorted_mail_repository.asked_by_many(user_id)
        for mail in await sorted_mail_repository.asking(user_id, question)
    }


def ref_of(question: str) -> ExternalRef:
    """Return what a question's task is about; the same for the same words."""
    digest = hashlib.sha256(question.encode()).hexdigest()
    return ExternalRef(source=ExternalRefSource.MAIL_QUESTION, id=digest[:_REF_CHARS])


async def question_of(task: TaskDocument) -> str | None:
    """Return the question a task answers; None once nobody waits for its answer."""
    waiting = await sorted_mail_repository.questions(task.user_id)
    return next((each for each in waiting if ref_of(each).id == task.external_ref_id), None)


async def _follow_same_questions(user_id: str) -> None:
    zone = await resolve_user_timezone(user_id)
    for question in await sorted_mail_repository.asked_by_many(user_id):
        now = datetime.now(UTC)
        task = await task_repository.latest_about(user_id, ref_of(question))
        if task is not None and task.completed_at is None:
            # More of them asked since: what is ready is counted and written again.
            await _look_again(task, now)
            continue
        await make_task(
            user_id,
            TaskCreateRequest(
                title=clip_text(f"People asked {question}", TASK_TITLE_MAX_CHARS),
                assignee=TaskAssignee.GAIA,
            ),
            zone.value,
            TaskExtras(origin=TaskOrigin.SYSTEM, external_ref=ref_of(question)),
            [AtTriggerInput(run_at=now)],
        )


@unit_of_work
async def _look_again(task: TaskDocument, now: datetime) -> None:
    triggers = await task_trigger_repository.for_tasks(task.user_id, [task.id])
    await look_at(task, now, triggers.get(task.id, []))
