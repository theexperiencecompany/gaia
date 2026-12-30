"""Queue a published integration's next review; apart from the review, which imports what queues it."""

from app.constants.integrations import REVIEW_PUBLISHED_TASK
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job


async def queue_published_review(integration_id: str) -> None:
    """Have a published integration whose name, words, server or tools changed reviewed again."""
    await enqueue_worker_job(
        await RedisPoolManager.get_pool(), REVIEW_PUBLISHED_TASK, integration_id
    )
