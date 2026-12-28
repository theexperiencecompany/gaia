"""Fire-and-forget task spawning and guarding with GC-safe lifetime management."""

import asyncio
from collections.abc import Callable, Coroutine
from enum import StrEnum
from types import CoroutineType
from typing import TypeVar, assert_never, cast
from weakref import WeakSet

from app.constants.startup import BACKGROUND_CANCEL_SECONDS
from shared.py.wide_events import (
    emit_unobserved_task_failure,
    get_trace_id,
    log,
    running_logged_tasks,
)

T = TypeVar("T")


class IfCut(StrEnum):
    """What becomes of a task its process ends before it finished; whoever spawns one must say.

    Every process ends: a deploy lets tasks finish for SHUTDOWN_DRAIN_SECONDS, a crash for none.
    """

    #: Nobody misses it: short, and redone or not needed when it never happened.
    LOST = "lost"
    #: The next process goes on with it: it hands itself on at a stop request, and a record
    #: written before it started lets a sweep pick it up after a crash.
    GOES_ON = "goes_on"
    #: Never finishes on its own (a heartbeat, a listener): a stopping process does not wait for it.
    ENDLESS = "endless"


# asyncio.create_task holds only a weak reference, so an unreferenced
# fire-and-forget task can be GC'd before it finishes; this set strong-refs
# each task until its done-callback discards it.
_background_tasks: set[asyncio.Task[object]] = set()
#: The ones that only stop with the process or with something else, which a drain never waits for.
_endless_tasks: WeakSet[asyncio.Task[object]] = WeakSet()


def spawn_background_task(
    coro: Coroutine[object, object, T],
    *,
    if_cut: IfCut,
    name: str | None = None,
    on_done: Callable[[asyncio.Task[T]], None] | None = None,
) -> asyncio.Task[T]:
    """Schedule coro as a fire-and-forget task kept alive until it finishes; the single canonical way to run a detached coroutine.

    Requires a running event loop (raises RuntimeError otherwise, like asyncio.create_task). An exception the task raises emits a failed background_task event named name (the coroutine's name when unset) under the spawner's trace id; on_done runs as an additional done-callback for whatever else the caller needs from the outcome. if_cut says what a process ending under the task means for its work.
    """
    task_name = name or cast("CoroutineType[object, object, T]", coro).__qualname__
    try:
        task = asyncio.create_task(coro, name=task_name)
    except RuntimeError:
        # create_task never took ownership without a loop, so coro would leak as
        # un-awaited; close it before re-raising to avoid that warning.
        coro.close()
        raise
    guard_task(task)
    match if_cut:
        case IfCut.ENDLESS:
            _endless_tasks.add(task)
        case IfCut.LOST | IfCut.GOES_ON:
            pass
        case _:
            assert_never(if_cut)
    task.add_done_callback(_failure_reporter(task_name, get_trace_id()))
    if on_done is not None:
        task.add_done_callback(on_done)
    return task


def guard_task(task: asyncio.Task[T]) -> asyncio.Task[T]:
    """Strong-reference an already-created task until it finishes, then release it.

    For a task the caller built and may await but which must survive beyond the awaiting scope; use spawn_background_task instead when starting from a coroutine.
    """
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


def _nothing() -> set[asyncio.Task[None]]:
    return set()


async def drain_background_tasks(
    grace_seconds: float,
    *,
    also: Callable[[], set[asyncio.Task[None]]] = _nothing,
    before_cut: Callable[[], None] | None = None,
) -> int:
    """Wait up to grace_seconds for the detached tasks to finish, and any they start; return how many were cut off.

    Both kinds count, spawn_background_task's and spawn_logged_task's, with the running tasks also() names. before_cut runs once the grace is over. One cut off is cancelled and waited for, so its cleanup runs while the services are up.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + grace_seconds

    def unfinished() -> set[asyncio.Task[object]]:
        return (_background_tasks | running_logged_tasks() | also()) - set(_endless_tasks)

    # pragma: no mutate start — a wait of exactly 0 s changes nothing
    while (running := unfinished()) and (left := deadline - loop.time()) > 0:
        # pragma: no mutate end
        await asyncio.wait(running, timeout=left)
    if before_cut is not None:
        before_cut()
    cut_off = unfinished()
    for task in cut_off:
        task.cancel()
    if cut_off:
        log.warning(
            "background tasks cut off by the shutdown",
            tasks=sorted(task.get_name() for task in cut_off),
        )
        await asyncio.wait(cut_off, timeout=BACKGROUND_CANCEL_SECONDS)
    return len(cut_off)


def _failure_reporter(task_name: str, trace_id: str) -> Callable[[asyncio.Task[T]], None]:
    """Build the done-callback that emits a failed event when the task raised.

    A cancelled task is a clean exit, not a failure: it is checked first because
    Task.exception() on a cancelled task raises CancelledError into the loop.
    """

    def _report(task: asyncio.Task[T]) -> None:
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            emit_unobserved_task_failure(task_name, exc, trace_id=trace_id)

    return _report
