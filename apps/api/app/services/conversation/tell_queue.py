"""Queue a tell: what every producer imports, kept apart from the writer so a producer never loads it.

The job that writes and sends it is app.services.conversation.tell.
"""

from app.constants.notifications import TELL_JOB_PREFIX, TELL_TASK
from app.models.tell_models import Tell
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job


async def tell_user(tell: Tell) -> None:
    """Queue the write of the message; keyed by the tell, so a replayed producer tells once."""
    await enqueue_worker_job(
        await RedisPoolManager.get_pool(), TELL_TASK, tell, _job_id=f"{TELL_JOB_PREFIX}{tell.id}"
    )
