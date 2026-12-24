"""What a live view's viewer did that the page has not taken yet.

A page takes one input at a time and a busy one takes long, while a finger's drag sends
sixty scrolls a second. Held here, a run of the same movement becomes one step, so the
page catches up in one go instead of replaying the drag late.
"""

from __future__ import annotations

import asyncio
from collections import deque
from typing import Any

ViewerMessage = dict[str, Any]

#: What two movements must share to be one: how the viewer holds the pointer, and where a wheel turns.
_SAME_MOVE = ("type", "event", "buttons", "modifiers")
_SAME_WHEEL = (*_SAME_MOVE, "x", "y")
_WHEEL_DELTAS = ("deltaX", "deltaY")


def _as_one(earlier: ViewerMessage, later: ViewerMessage) -> ViewerMessage | None:
    """Return the one step two consecutive movements amount to; None when they must stay two."""

    def share(fields: tuple[str, ...]) -> bool:
        return all(earlier.get(name) == later.get(name) for name in fields)

    if later.get("event") == "mouseMoved" and share(_SAME_MOVE):
        return later
    if later.get("event") == "mouseWheel" and share(_SAME_WHEEL):
        turned = {
            name: earlier.get(name, 0) + later.get(name, 0)
            for name in _WHEEL_DELTAS
            if name in earlier or name in later
        }
        return {**later, **turned}
    return None


class PendingInput:
    """A viewer's input in the order it was given, a run of moves or wheels held as one."""

    def __init__(self) -> None:
        self._steps: deque[ViewerMessage] = deque()
        self._added = asyncio.Event()

    def __len__(self) -> int:
        return len(self._steps)

    def add(self, message: ViewerMessage) -> None:
        """Hold one message, joined to the last one held when both are the same movement."""
        joined = _as_one(self._steps[-1], message) if self._steps else None
        if joined is None:
            self._steps.append(message)
        else:
            self._steps[-1] = joined
        self._added.set()

    async def take(self) -> ViewerMessage:
        """Return the oldest step once there is one; it is the caller's, joined to nothing after."""
        while not self._steps:
            self._added.clear()
            await self._added.wait()
        return self._steps.popleft()
