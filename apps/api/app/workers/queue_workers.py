"""The arq Workers that run background jobs inside the API process, one per queue.

The shared queue runs every job and cron not given a queue of its own. A queue of its own keeps
one kind of job's concurrency, and the in-progress TTL ARQ derives from its longest timeout,
apart from the shared queue (briefs, scout refreshes). Each runs as a background
task: started once the process is ready, closed first on shutdown, and a queue worker that
stops on its own takes the process down with it.
"""

import asyncio
from collections.abc import Callable, Iterable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
import signal
import socket
from typing import TypedDict

from arq.worker import Function, Worker

from app.constants.log_tags import LogTag
from app.utils.background_tasks import IfCut, spawn_background_task
from app.workers.config.worker_settings import WorkerSettings, worker_poll_delay
from shared.py.wide_events import log

#: Where the running queue workers live in the mapping shutdown stops them from.
QUEUE_WORKERS_CTX_KEY = "queue_workers"


@dataclass(frozen=True)
class RunningQueueWorker:
    """One queue's Worker and the task serving it."""

    worker: Worker
    task: asyncio.Task[None]


@dataclass(frozen=True)
class RunningQueueWorkers:
    """The queue workers this process started."""

    started: list[RunningQueueWorker] = field(default_factory=list)


class _SignalOptions(TypedDict):
    """The arq Worker option that decides who owns SIGTERM/SIGINT."""

    handle_signals: bool


# uvicorn owns the process's signals. arq reads the flag only for truth, so a
# None here is the same worker: the one mutant of this line is equivalent.
_SIGNALS_STAY_WITH_UVICORN: _SignalOptions = {"handle_signals": False}  # pragma: no mutate


def queue_worker_health_key(queue: str) -> str:
    """Return the key this host's worker for queue refreshes while it polls (ARQ's health check)."""
    return f"{queue}:health:{socket.gethostname()}"


def queue_worker(queue: str, functions: Sequence[Function], *, max_jobs: int) -> Worker:
    """Build the arq Worker serving queue, max_jobs at a time; signals stay with uvicorn."""
    return Worker(
        functions=functions,
        queue_name=queue,
        redis_settings=WorkerSettings.redis_settings,
        **_SIGNALS_STAY_WITH_UVICORN,
        max_jobs=max_jobs,
        poll_delay=worker_poll_delay(),
        keep_result=0,
        health_check_interval=WorkerSettings.health_check_interval,
        health_check_key=queue_worker_health_key(queue),
        allow_abort_jobs=True,
    )


def start_queue_workers(
    ctx: MutableMapping[str, object], builders: Iterable[Callable[[], Worker]]
) -> None:
    """Start serving each built Worker's queue in the background, once the process is ready."""
    # In the ctx before the first starts, so a later build that raises leaves the started ones stoppable.
    running = RunningQueueWorkers()
    ctx[QUEUE_WORKERS_CTX_KEY] = running
    for build in builders:
        worker = build()
        task = spawn_background_task(
            worker.async_run(),
            name=f"{worker.queue_name}:worker",
            on_done=_stop_process_if_it_ended,
            if_cut=IfCut.ENDLESS,
        )
        running.started.append(RunningQueueWorker(worker=worker, task=task))


def pause_queue_workers(ctx: Mapping[str, object]) -> None:
    """Take no more jobs here: they wait on the queue for the next process, while the running ones go on."""
    for queue in _running(ctx):
        queue.worker.allow_pick_jobs = False


def running_jobs(ctx: Mapping[str, object]) -> set[asyncio.Task[None]]:
    """Return the jobs every queue worker is still running."""
    return {job for queue in _running(ctx) for job in queue.worker.tasks.values() if not job.done()}


def _running(ctx: Mapping[str, object]) -> list[RunningQueueWorker]:
    running = ctx.get(QUEUE_WORKERS_CTX_KEY)
    # Absent when startup failed, or was stopped, before it started any.
    return running.started if isinstance(running, RunningQueueWorkers) else []


async def stop_queue_workers(ctx: MutableMapping[str, object]) -> None:
    """Cancel every queue worker's jobs (each ends through its cancel path) and close it."""
    started = _running(ctx)
    ctx.pop(QUEUE_WORKERS_CTX_KEY, None)
    if not started:
        return
    for queue in started:
        await queue.worker.close()
        # close() only cancels a run that had got as far as starting its poll loop.
        queue.task.cancel()
    await asyncio.wait({queue.task for queue in started})


def _stop_process_if_it_ended(task: asyncio.Task[None]) -> None:
    """Shut the process down when a queue worker stops on its own.

    A process whose queue worker died would keep serving requests while that queue's
    jobs wait unserved; stopping it lets the orchestrator restart it whole.
    """
    if task.cancelled():
        return
    log.error(
        f"{LogTag.WORKER} Queue worker stopped; shutting the process down", task=task.get_name()
    )
    signal.raise_signal(signal.SIGTERM)
