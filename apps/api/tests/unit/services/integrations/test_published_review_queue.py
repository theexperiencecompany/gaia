from unittest.mock import AsyncMock, patch

from app.services.integrations.published_review_queue import queue_published_review

_MOD = "app.services.integrations.published_review_queue"


async def test_a_changed_integration_is_queued_by_the_name_the_worker_runs() -> None:
    pool = object()
    with (
        patch(f"{_MOD}.RedisPoolManager.get_pool", AsyncMock(return_value=pool)),
        patch(f"{_MOD}.enqueue_worker_job", AsyncMock()) as enqueue,
    ):
        await queue_published_review("abc")

    enqueue.assert_awaited_once_with(pool, "review_published_integration", "abc")
