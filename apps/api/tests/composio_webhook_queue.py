"""A stand-in for the Composio webhook queue: holds one job per id, as ARQ does, and runs them when told."""

from collections.abc import Callable, Coroutine, Generator
from contextlib import contextmanager
from unittest.mock import AsyncMock, patch

from app.api.v1.endpoints import webhook_composio
from app.constants.composio_webhooks import (
    COMPOSIO_WEBHOOK_QUEUE,
    DISPATCH_TRIGGER_EVENT_TASK,
    EXPIRE_CONNECTION_TASK,
)
from app.models.timeline_models import Outcome
from app.workers.tasks.composio_webhook_tasks import (
    dispatch_trigger_event,
    expire_composio_connection,
)

#: ARQ calls a task with whatever the job carried.
_TASKS: dict[str, Callable[..., Coroutine[object, object, Outcome | None]]] = {
    DISPATCH_TRIGGER_EVENT_TASK: dispatch_trigger_event,
    EXPIRE_CONNECTION_TASK: expire_composio_connection,
}


class WebhookQueue:
    """The jobs the endpoint queued and nothing has run yet."""

    def __init__(self) -> None:
        self.jobs: dict[str, tuple[str, tuple[object, ...]]] = {}

    async def enqueue(
        self,
        _pool: object,
        task: str,
        *args: object,
        _job_id: str | None = None,
        _queue_name: str | None = None,
    ) -> object | None:
        assert _queue_name == COMPOSIO_WEBHOOK_QUEUE
        job_id = _job_id or f"unnamed-{len(self.jobs)}"
        if job_id in self.jobs:
            return None
        self.jobs[job_id] = (task, args)
        return job_id

    async def run(self) -> None:
        """Run every queued job through its real task."""
        while self.jobs:
            task, args = self.jobs.pop(next(iter(self.jobs)))
            await _TASKS[task]({}, *args)


@contextmanager
def webhook_queue() -> Generator[WebhookQueue]:
    """Put the endpoint's work on a WebhookQueue instead of Redis."""
    queue = WebhookQueue()
    with (
        patch.object(webhook_composio, "enqueue_worker_job", queue.enqueue),
        patch.object(webhook_composio.RedisPoolManager, "get_pool", AsyncMock()),
    ):
        yield queue
