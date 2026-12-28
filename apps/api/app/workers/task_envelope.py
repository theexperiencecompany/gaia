"""The observability envelope every ARQ task runs behind.

arq_task is applied once per task in app.worker at registration time. It owns
what every task needs and no task body should have to remember:

* the worker_task wide-event boundary, carrying the trace id propagated by
  app.workers.queue.enqueue_worker_job plus ARQ's job_id / job_try.
* the analytics context the producer carried in; a cron fire is system work.
* the Prometheus duration/outcome metrics behind the arq-worker dashboard.
* the task's deadline, cut off here so the event reads failed with reason
  task_timeout; ARQ's own timeout only cancels, and sits past it as a backstop.
* the account lock: a task that takes a user_id does not run while it is being deleted.

Task bodies therefore call log.set(...) directly: the boundary is already
open by the time they run.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine, Mapping
import functools
import inspect
import time
from typing import TypedDict, TypeVar

from arq.connections import ArqRedis
from arq.typing import WorkerCoroutine
from arq.worker import Function, func as arq_func

from app.services.account_deletion.lock import is_being_deleted
from app.utils.callables import callable_name
from app.workers.config.worker_settings import (
    ARQ_BACKSTOP_GRACE_SECONDS,
    WORKER_JOB_TIMEOUT_SECONDS,
)
from app.workers.metrics import TASK_DURATION_SECONDS, TASK_TOTAL
from app.workers.queue import (
    ANALYTICS_CONTEXT_KWARG,
    RESERVED_KWARG_PREFIX,
    TRACE_ID_KWARG,
)
from shared.py.analytics.catalog.attribution import Actor, Trigger
from shared.py.analytics.context import AnalyticsContext, analytics_context, worker_context
from shared.py.wide_events import log, wide_task

T = TypeVar("T")
#: An ARQ task coroutine. ARQ calls it with (ctx, *args, **kwargs) from the job
#: payload, so its parameters are the task's own business; its result is typed.
ArqTask = Callable[..., Coroutine[object, object, T]]

# A retrying task defers try n by its base delay times this to the power n-1.
RETRY_BACKOFF_BASE = 2


class ArqJobContext(TypedDict, total=False):
    """The ARQ job context, narrowed to the keys tasks read.

    job_try is absent only when a caller invokes the task with a bare context.
    """

    job_id: str
    job_try: int
    redis: ArqRedis


#: The worker_task event's reason when the envelope's deadline cut the task off.
REASON_TASK_TIMEOUT = "task_timeout"
#: The job result of a task not run because its owner's account is being deleted.
OWNER_LEAVING_RESULT = "skipped: the owner's account is being deleted"


def arq_task(
    func: ArqTask[T],
    *,
    timeout_seconds: float = WORKER_JOB_TIMEOUT_SECONDS,
    runs_for_leaving_owner: bool = False,
) -> WorkerCoroutine:
    """Wrap an ARQ task coroutine in the wide-event + metrics envelope, cut off at timeout_seconds.

    Skipped while the account its user_id names is being deleted, unless it runs_for_leaving_owner.
    A task given its own timeout_seconds must be registered with ARQ through arq_function,
    or ARQ's default timeout would cancel it first.
    """

    task_name = callable_name(func)
    signature = inspect.signature(func)
    owner_at = None if runs_for_leaving_owner else _position_of(signature, "user_id")

    @functools.wraps(func)
    async def wrapper(ctx: Mapping[str, object], *args: object, **kwargs: object) -> T | str:
        # Absent only when a caller (a test) invokes the task with a bare ctx;
        # omitting the keys beats emitting nulls the dashboards would have to skip.
        job_context = {key: ctx[key] for key in ("job_id", "job_try") if key in ctx}
        start = time.perf_counter()
        status = "success"
        try:
            with analytics_context(_pop_analytics_context(kwargs)):
                async with wide_task(
                    task_name,
                    trace_id=_pop_trace_id(kwargs),
                    **job_context,
                ):
                    deadline = asyncio.timeout(timeout_seconds)
                    try:
                        async with deadline:
                            call = signature.bind(ctx, *args, **_the_tasks_own(kwargs))
                            if owner_at is not None:
                                owner = call.args[owner_at]
                                if isinstance(owner, str) and await is_being_deleted(owner):
                                    log.set(skipped=True, user={"id": owner})
                                    return OWNER_LEAVING_RESULT
                            return await func(*call.args, **call.kwargs)
                    except TimeoutError:
                        # A TimeoutError the task raised itself is its own failure.
                        if deadline.expired():
                            log.fail(REASON_TASK_TIMEOUT, timeout_seconds=timeout_seconds)
                        raise
        except Exception:
            status = "error"
            raise
        finally:
            elapsed = time.perf_counter() - start
            TASK_DURATION_SECONDS.labels(task_name=task_name, status=status).observe(elapsed)
            TASK_TOTAL.labels(task_name=task_name, status=status).inc()

    return wrapper


def _the_tasks_own(kwargs: Mapping[str, object]) -> dict[str, object]:
    """Return the kwargs the task was called with, less reserved ones a newer producer added."""
    unknown = sorted(name for name in kwargs if name.startswith(RESERVED_KWARG_PREFIX))
    if unknown:
        log.warning("job queued by newer code: reserved fields ignored", fields=unknown)
    return {name: value for name, value in kwargs.items() if name not in unknown}


def _position_of(signature: inspect.Signature, parameter: str) -> int | None:
    names = list(signature.parameters)
    return names.index(parameter) if parameter in names else None


def _pop_trace_id(kwargs: dict[str, object]) -> str | None:
    """Take the trace id enqueue_worker_job appended to the job's kwargs, so the task never sees it."""
    trace_id = kwargs.pop(TRACE_ID_KWARG, None)
    return trace_id if isinstance(trace_id, str) else None


def _pop_analytics_context(kwargs: dict[str, object]) -> AnalyticsContext:
    """Take the run enqueue_worker_job carried in, acted on by the agent; a job nobody attributed is system work.

    The human's own action was captured when they made the request; queued work
    running later must not count as theirs or mark them active.
    """
    carried = kwargs.pop(ANALYTICS_CONTEXT_KWARG, None)
    if carried is None:
        return worker_context(Trigger.SYSTEM)
    return AnalyticsContext.model_validate(carried).acting_as(Actor.AGENT)


def arq_function(
    func: ArqTask[T],
    *,
    name: str,
    timeout_seconds: int,
    max_tries: int | None = None,
    keep_result: float | None = None,
) -> Function:
    """Register a task that needs a deadline other than WORKER_JOB_TIMEOUT_SECONDS.

    The envelope's deadline and ARQ's backstop are set from the one number here,
    so they cannot drift into ARQ cutting the task off first.
    """
    return arq_func(
        arq_task(func, timeout_seconds=timeout_seconds),
        name=name,
        timeout=timeout_seconds + ARQ_BACKSTOP_GRACE_SECONDS,
        max_tries=max_tries,
        keep_result=keep_result,
    )
