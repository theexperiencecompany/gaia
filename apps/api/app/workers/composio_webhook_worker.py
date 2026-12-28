"""The worker for Composio webhook deliveries, on a queue of its own (app.constants.composio_webhooks)."""

from arq.worker import Worker

from app.constants.composio_webhooks import (
    COMPOSIO_WEBHOOK_QUEUE,
    COMPOSIO_WEBHOOK_QUEUE_MAX_JOBS,
    DISPATCH_TRIGGER_EVENT_TASK,
    EXPIRE_CONNECTION_TASK,
)
from app.constants.timeline import Kind
from app.db.timeline_rules import NotRecorded
from app.services.timeline.job import NoProof, Work
from app.workers.config.worker_settings import WORKER_JOB_TIMEOUT_SECONDS
from app.workers.queue_workers import queue_worker
from app.workers.task_envelope import arq_function
from app.workers.tasks.composio_webhook_tasks import (
    dispatch_trigger_event,
    expire_composio_connection,
)


def build_composio_webhook_worker() -> Worker:
    """Build the arq Worker that does webhook deliveries' work, COMPOSIO_WEBHOOK_QUEUE_MAX_JOBS at a time."""
    # mutmut reads a keyword argument's pragma on its call's first line.
    dispatch = arq_function(  # pragma: no mutate — name=None registers the same name
        dispatch_trigger_event,
        timeline=Work(Kind.EVENT_RECEIVED, proof=NoProof("what it started names it as the cause")),
        name=DISPATCH_TRIGGER_EVENT_TASK,
        timeout_seconds=WORKER_JOB_TIMEOUT_SECONDS,
    )
    expire = arq_function(  # pragma: no mutate — name=None registers the same name
        expire_composio_connection,
        timeline=NotRecorded("the app it disconnects is recorded"),
        name=EXPIRE_CONNECTION_TASK,
        timeout_seconds=WORKER_JOB_TIMEOUT_SECONDS,
    )
    return queue_worker(
        COMPOSIO_WEBHOOK_QUEUE, [dispatch, expire], max_jobs=COMPOSIO_WEBHOOK_QUEUE_MAX_JOBS
    )
