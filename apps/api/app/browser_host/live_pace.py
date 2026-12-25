"""How fast one viewer is sent pictures: as fast as its link carries them, and no faster.

A picture sent before the link has room only waits in the network, so everything after it
arrives late. The time from sending one to hearing it was drawn says which it is: near the
shortest seen lately, the link has room for more on their way; well above it, they queue.
"""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
import time

#: The least time between two pictures: thirty a second read as motion.
_PICTURE_SECONDS = 1 / 30
#: On their way at first, and the least there ever are.
_FEWEST_ON_THE_WAY = 2
#: Thirty a second to a viewer half a second away.
_MOST_ON_THE_WAY = 15
#: Waiting less than this in the network leaves room for one more; more than this is a queue.
_ROOM_SECONDS = 0.03
_QUEUE_SECONDS = 0.12
#: How long the shortest trip counts, so a viewer who changed networks is measured afresh.
_TRIP_MEMORY_SECONDS = 10.0
#: A web page that has not said what it drew in this long is older than pacing and never will.
_FIRST_WORD_SECONDS = 3


@dataclass(slots=True)
class LivePace:
    """The pictures on their way to one viewer, and how many its link has room for."""

    #: The number of the last picture sent, and of the last one it said it drew.
    sent: int = 0
    drawn: int = 0
    #: Whether it says what it drew; None until it has or could have.
    reports: bool | None = None
    room_for: int = _FEWEST_ON_THE_WAY
    _last_sent_at: float = float("-inf")
    #: When each picture on its way was sent.
    _sent_at: dict[int, float] = field(default_factory=dict)
    #: How long recent pictures took to be drawn, shortest first and each later than the one before.
    _trips: deque[tuple[float, float]] = field(default_factory=deque)
    #: Pictures up to this one were sent before the last cut, so they say nothing about it.
    _cut_at: int = 0
    _heard: asyncio.Event = field(default_factory=asyncio.Event)

    async def ready(self) -> None:
        """Wait until the link has room for one more picture."""
        # One until its first word: what a phone is sent before it gives its size is only in the way.
        while self.reports is not False and self.sent - self.drawn >= (
            self.room_for if self.reports else 1
        ):
            self._heard.clear()
            try:
                await asyncio.wait_for(
                    self._heard.wait(), None if self.reports else _FIRST_WORD_SECONDS
                )
            except TimeoutError:
                self.reports = False
        early = self._last_sent_at + _PICTURE_SECONDS - time.monotonic()
        if early > 0:
            await asyncio.sleep(early)

    def send(self) -> int:
        """Count one more picture as on its way, and return its number."""
        self.sent += 1
        self._last_sent_at = time.monotonic()
        if self.reports is not False:
            self._sent_at[self.sent] = self._last_sent_at
        return self.sent

    def heard(self, drawn: int) -> None:
        """Take the viewer's word for the last picture it drew, making room for more or fewer."""
        self.reports = True
        self.drawn = drawn
        sent_at = self._sent_at.get(drawn)
        self._sent_at = {seq: at for seq, at in self._sent_at.items() if seq > drawn}
        if sent_at is not None and drawn > self._cut_at:
            now = time.monotonic()
            self._make_room(now - sent_at, now)
        self._heard.set()

    def _make_room(self, trip: float, now: float) -> None:
        while self._trips and self._trips[-1][1] >= trip:
            self._trips.pop()
        self._trips.append((now, trip))
        while now - self._trips[0][0] > _TRIP_MEMORY_SECONDS:
            self._trips.popleft()
        queued = trip - self._trips[0][1]
        if queued <= _ROOM_SECONDS:
            self.room_for = min(self.room_for + 1, _MOST_ON_THE_WAY)
        elif queued > _QUEUE_SECONDS:
            self.room_for = max(self.room_for * 3 // 4, _FEWEST_ON_THE_WAY)
            self._cut_at = self.sent
