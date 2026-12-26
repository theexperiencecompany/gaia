"""How a test waits: on what it waits for, never on a guess at how long that takes.

never() stands in for something that does not answer. quiet() ends when every other task on the
loop has run as far as it can. until() polls something outside the loop (a process, a server, a
row) and says what never came and what it last saw; until_blocking() does it where no loop runs.
listened() ends once a Redis channel has a subscriber. outlast() is for a product limit another
process counts, where no clock of ours reaches; hold_the_loop() is a busy process.

No other test file sleeps (tests/meta/test_no_fixed_sleeps.py).
"""

import asyncio
from asyncio import sleep
from collections.abc import Awaitable, Callable
import inspect
import time
from typing import Any, Never, TypeVar, cast

from redis.asyncio import Redis

_T = TypeVar("_T")
#: Between two looks at something outside the loop.
_POLL_SECONDS = 0.05
#: The tasks inside quiet() now, by loop: each keeps one turn of its own queued.
_quieting: dict[int, int] = {}


async def never(*_args: object, **_kwargs: object) -> Never:
    """Wait until cancelled, whatever it is called with: a provider, socket or tool that hangs."""
    await asyncio.Event().wait()
    raise AssertionError("an event nothing holds was set")


async def quiet() -> None:
    """Return once every other task on the loop waits on something: a lock, an event, a timer, a socket.

    Not for work on real stores or threads, which is out of the loop's sight while it runs.
    """
    loop = asyncio.get_running_loop()
    key = id(loop)
    _quieting[key] = _quieting.get(key, 0) + 1
    try:
        while True:
            await sleep(0)
            if len(vars(loop)["_ready"]) < _quieting[key]:
                return
    finally:
        _quieting[key] -= 1
        if not _quieting[key]:
            del _quieting[key]


async def until(
    look: Callable[[], _T | Awaitable[_T]],
    what: str,
    *,
    within: float = 10.0,
    every: float = _POLL_SECONDS,
    seen: Callable[[], object] | None = None,
) -> _T:
    """Return the first truthy answer look gives, else fail with what never came and what was last seen.

    For what no event of this loop announces. seen reads what to show when the answer itself says
    too little; an error look raises ends the wait at once.
    """
    deadline = time.monotonic() + within
    while True:
        answer = look()
        found = cast("_T", await answer if inspect.isawaitable(answer) else answer)
        if found:
            return found
        if time.monotonic() >= deadline:
            raise _never_came(what, within, found if seen is None else seen())
        await sleep(every)


def until_blocking(
    look: Callable[[], _T],
    what: str,
    *,
    within: float = 10.0,
    every: float = _POLL_SECONDS,
    seen: Callable[[], object] | None = None,
) -> _T:
    """Do what until does where no loop runs: a sync test, a thread, a script."""
    deadline = time.monotonic() + within
    while not (found := look()):
        if time.monotonic() >= deadline:
            raise _never_came(what, within, found if seen is None else seen())
        time.sleep(every)
    return found


def _never_came(what: str, within: float, last: object) -> AssertionError:
    return AssertionError(f"not within {within:g}s: {what}; last seen: {last}")


async def listened(client: Redis, channel: str, *, within: float = 30.0) -> None:
    """Return once something is subscribed to channel: what is published before that is lost."""

    async def subscribers() -> Any:
        [(_, count)] = await client.pubsub_numsub(channel)
        return count

    await until(subscribers, f"a subscriber on {channel}", within=within)


async def outlast(limit_seconds: float, *, of: str) -> None:
    """Outwait a product limit counted by the process named in of, to see what is still there after it."""
    assert of, "say whose clock this outwaits"
    await sleep(limit_seconds)


def hold_the_loop(seconds: float) -> None:
    """Keep the loop's thread as a booting process's own work does; how long is the test's input."""
    time.sleep(seconds)
