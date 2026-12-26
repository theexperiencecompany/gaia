"""What every viewer of one page shares: the page is one, so it is moved, pictured and driven one at a time."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field


@dataclass(slots=True, weakref_slot=True)
class LivePage:
    """One page under one or more live views, kept for as long as one of them streams it."""

    #: Held by an input, or by whoever moves the page to picture it.
    free: asyncio.Lock = field(default_factory=asyncio.Lock)
    #: How many of the user's own actions wait for the page: picturing ahead gives way to them.
    waiting: int = 0
    #: Set while any do, for whoever is in the middle of picturing.
    wanted: asyncio.Event = field(default_factory=asyncio.Event)
    #: Set while the page stands where its user is, looking as it does: only then are its pictures shown.
    at_rest: asyncio.Event = field(default_factory=asyncio.Event)
    #: The engine's clock when it last came to rest: a picture from before shows it elsewhere.
    rested_at: float = 0
    #: The page session of the viewer whose scrolling the page follows: the last one that used it.
    driver: str | None = None
    #: Puts the page back where its driver is; set by the driver as it moves the page away.
    put_back: Callable[[], Awaitable[None]] | None = None

    def __post_init__(self) -> None:
        self.at_rest.set()

    def ask(self) -> None:
        """Say that something the user did waits for the page."""
        self.waiting += 1
        self.wanted.set()

    def served(self) -> None:
        """Say that one such action has been done."""
        self.waiting -= 1
        if not self.waiting:
            self.wanted.clear()

    async def settle(self) -> None:
        """Have the page where its user left it, looking as it does, before anyone else takes it."""
        async with self.free:
            if not self.at_rest.is_set() and self.put_back is not None:
                await self.put_back()
