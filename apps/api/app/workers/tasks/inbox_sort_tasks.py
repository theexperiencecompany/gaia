"""Sorting the inbox as mail comes, so what many people ask is found the same day and not the next morning."""

from datetime import datetime, timedelta

from app.constants.tasks import SORT_INBOX
from app.db.repositories.tasks import task_repository
from app.services.tasks.clocks import spread_offset
from app.services.tasks.desk import INBOX_DESK_REF
from app.services.tasks.same_questions import sort_inbox
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from app.workers.task_envelope import ArqJobContext

_HOUR = timedelta(hours=1)


async def sort_next_hour(user_id: str, now: datetime) -> None:
    """Queue one sort for everything that comes to a user within this hour, soon after it ends."""
    hour = now.replace(minute=0, second=0, microsecond=0)
    await enqueue_worker_job(
        await RedisPoolManager.get_pool(),
        SORT_INBOX,
        user_id,
        _job_id=f"{SORT_INBOX}:{user_id}:{hour.isoformat()}",
        # Everybody's share of the hour differs, so the sorts do not all start on it.
        _defer_until=hour + _HOUR + spread_offset(user_id),
    )


async def sort_inbox_task(_ctx: ArqJobContext, user_id: str) -> str:
    """Sort a user's new mail; only for someone whose inbox desk is on."""
    desk = await task_repository.latest_about(user_id, INBOX_DESK_REF)
    if desk is None or not desk.is_live:
        return "no inbox desk"
    await sort_inbox(user_id)
    return "sorted"
