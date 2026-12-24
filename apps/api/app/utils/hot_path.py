"""The gate that keeps a reply's first visible output ahead of the writes nothing on its path needs.

A comms attempt holds the gate from its start until its reply opens, or the attempt ends.
Optional writers spawned inside it (the metering ledger, the log flush) wait on it, so they
still run exactly once, just after the reply opened; a writer outside any attempt runs at once.
"""

import asyncio
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar

_gate: ContextVar[asyncio.Event | None] = ContextVar("reply_shown_gate", default=None)


@contextmanager
def reply_shown_gate() -> Generator[None]:
    """Hold the gate for writers spawned inside; it opens when the reply opens, or when the block ends."""
    event = asyncio.Event()
    token = _gate.set(event)
    try:
        yield
    finally:
        event.set()
        _gate.reset(token)


def reply_shown() -> None:
    """Open the enclosing gate: the reply's first visible output, its text or a tool card, is out."""
    event = _gate.get()
    if event is not None:
        event.set()


async def after_reply_shown() -> None:
    """Wait until the enclosing attempt's reply opened or the attempt ended; at once outside any attempt."""
    event = _gate.get()
    if event is not None:
        await event.wait()
