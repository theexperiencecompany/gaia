"""Give each live browser's Browser-Use session its own bubus event lock instead of one for the process.

bubus runs every EventBus's handlers under one re-entrant lock (bubus/service.py:951),
so every browser in a worker queues behind every other's. PageDriver.connect calls
isolate_run_events before its session starts; the bus run loops that start then
inherit the browser's lock for good, so a later tool call, in a context of its own,
still runs under it. Outside a browser the process-wide lock is used.
Known gap: a handler awaiting a child event runs every bus's queued events inline
(bubus/models.py:305), another browser's included, beside that browser's own handler.
Measured 2026-12-03, 4 browsers in one process: p50 step 96 ms with this lock, 429 ms
with bubus's global one. Pinned to bubus==1.5.6.
"""

from contextvars import ContextVar

import bubus.service as bubus_service
from bubus.service import ReentrantLock

_original_get_global_lock = bubus_service._get_global_lock

#: The lock every EventBus started inside the current browser connect takes.
_run_lock: ContextVar[ReentrantLock | None] = ContextVar("browser_run_event_lock", default=None)


def _get_run_lock() -> ReentrantLock:
    """Return the current browser's lock, or the process-wide one outside a browser."""
    lock = _run_lock.get()
    return lock if lock is not None else _original_get_global_lock()


def isolate_run_events() -> None:
    """Give the calling browser connect, and every task it starts from here on, its own event lock."""
    _run_lock.set(ReentrantLock())


def apply() -> None:
    """Route bubus's lock lookup through the calling browser's context."""
    bubus_service._get_global_lock = _get_run_lock
