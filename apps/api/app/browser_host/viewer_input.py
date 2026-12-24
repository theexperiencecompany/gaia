"""What a live view's viewer did that the page has not taken yet.

A page takes one input at a time and a busy one takes long, while a finger's drag sends
sixty scrolls a second. Held here, a run of the same movement becomes one step, so the
page catches up in one go instead of replaying the drag late.
"""

from __future__ import annotations

import asyncio
from collections import deque
from typing import Required, TypedDict


class ViewerMessage(TypedDict, total=False):
    """One message a viewer sends; its type says which of the other fields it carries."""

    type: Required[str]
    # drawn: the newest frame on the viewer's screen.
    seq: int
    # mouse and key: the engine's own name for the event, and its fields under the engine's names.
    event: str
    x: float
    y: float
    button: str
    buttons: int
    clickCount: int
    deltaX: float
    deltaY: float
    modifiers: int
    key: str
    code: str
    unmodifiedText: str
    windowsVirtualKeyCode: int
    nativeVirtualKeyCode: int
    autoRepeat: bool
    isKeypad: bool
    location: int
    # key and text; a text that replaces is the whole field, not an addition.
    text: str
    replace: bool
    # viewport: the size and pixel ratio of the viewer's screen.
    width: float
    height: float
    scale: float


def _held_alike(earlier: ViewerMessage, later: ViewerMessage) -> bool:
    """Whether the viewer held the pointer the same way through both."""
    return (earlier["type"], earlier.get("buttons"), earlier.get("modifiers")) == (
        later["type"],
        later.get("buttons"),
        later.get("modifiers"),
    )


def _as_one(earlier: ViewerMessage, later: ViewerMessage) -> ViewerMessage | None:
    """Return the one step two consecutive movements amount to; None when they must stay two."""
    event = later.get("event")
    if event != earlier.get("event") or not _held_alike(earlier, later):
        return None
    if event == "mouseMoved":
        return later
    at, now_at = (earlier.get("x"), earlier.get("y")), (later.get("x"), later.get("y"))
    if event == "mouseWheel" and at == now_at:
        joined = later.copy()
        joined["deltaX"] = earlier.get("deltaX", 0) + later.get("deltaX", 0)
        joined["deltaY"] = earlier.get("deltaY", 0) + later.get("deltaY", 0)
        return joined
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
