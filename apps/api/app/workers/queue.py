"""The one path app code uses to put work on the ARQ queue.

Every enqueue goes through :func:enqueue_worker_job so a job always carries the
trace id, the analytics context (attribution plus PostHog session) and the
timeline cause of whatever queued it. ARQ's ctx is built by the worker and has no
channel for producer-supplied metadata, so all three travel as reserved kwargs in
the job payload; app.workers.task_envelope.arq_task pops them back off before
the task function runs and binds them around it. No task
signature knows about it, and no call site can forget it.

Deploy note: a job outlives the code that queued it, so a worker may be older than its
producer (a rolling deploy, a rollback). It drops a reserved kwarg it does not know.
"""

from datetime import datetime, timedelta
import time

from arq.connections import ArqRedis
from arq.constants import expires_extra_ms
from arq.jobs import Job

from app.db.timeline_context import current_cause
from shared.py.analytics.context import bound_analytics_context
from shared.py.wide_events import get_trace_id

#: What every field of ours in a job's payload starts with, so a worker can tell one it does not know.
RESERVED_KWARG_PREFIX = "_gaia_"
TRACE_ID_KWARG = "_gaia_trace_id"
ANALYTICS_CONTEXT_KWARG = "_gaia_analytics_context"
TIMELINE_CAUSE_KWARG = "_gaia_timeline_cause"


async def enqueue_worker_job(
    pool: ArqRedis,
    function: str,
    *args: object,
    _job_id: str | None = None,
    _queue_name: str | None = None,
    _defer_until: datetime | None = None,
    _defer_by: float | timedelta | None = None,
    _expires: float | timedelta | None = None,
    _job_try: int | None = None,
    **kwargs: object,
) -> Job | None:
    """Enqueue an ARQ job stamped with the caller's trace id, analytics context and timeline cause.

    Returns None when ARQ deduped the job against an existing _job_id,
    exactly like pool.enqueue_job. Outside a wide-event boundary there is no
    trace to propagate and the worker mints a fresh id; outside every analytics
    entry point the job runs as the worker's own system work.
    """
    trace_id = get_trace_id()
    if trace_id:
        kwargs[TRACE_ID_KWARG] = trace_id
    analytics = bound_analytics_context()
    if analytics is not None:
        kwargs[ANALYTICS_CONTEXT_KWARG] = analytics.model_dump(mode="json")
    cause = current_cause()
    if cause is not None:
        kwargs[TIMELINE_CAUSE_KWARG] = cause
    # ARQ keeps a job's key until a day past its start, so a start more than a day gone set a
    # negative expiry and Redis refused the enqueue. An overdue job keeps its start, and with it
    # its place among the other overdue jobs; only its key's life is counted from now.
    if _expires is None and _defer_until is not None and _defer_until.timestamp() <= time.time():
        _expires = timedelta(milliseconds=expires_extra_ms)
    return await pool.enqueue_job(
        function,
        *args,
        _job_id=_job_id,
        _queue_name=_queue_name,
        _defer_until=_defer_until,
        _defer_by=_defer_by,
        _expires=_expires,
        _job_try=_job_try,
        **kwargs,
    )
