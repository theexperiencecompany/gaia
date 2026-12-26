"""What a live view's viewer says to the host, and what it did that the page has not taken yet.

A page takes one input at a time and a busy one takes long, while a finger's drag sends
sixty scrolls a second. Held here, a run of the same movement becomes one step, so the
page catches up in one go instead of replaying the drag late.
"""

from __future__ import annotations

import asyncio
from collections import deque
from typing import Annotated, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from pydantic.alias_generators import to_camel

from app.browser_host.page_fit import Viewport
from app.browser_host.shared_clipboard import MIDDLE_BUTTON, NEW_TAB_MODIFIER, pastes


class _CdpMessage(BaseModel):
    """One Input.dispatch*Event the viewer asks for, its fields named as CDP names them."""

    model_config = ConfigDict(alias_generator=to_camel, validate_by_name=True, frozen=True)

    event: str

    def cdp_params(self) -> dict[str, object]:
        """Return the event's CDP params: its kind, and only the fields the viewer gave."""
        params = cast(
            "dict[str, object]",
            self.model_dump(by_alias=True, exclude_unset=True, exclude={"event", "type", "move"}),
        )
        params["type"] = self.event
        return params


class MouseMessage(_CdpMessage):
    """A pointer's move, press or release, or a wheel's turn, at a point on the page."""

    type: Literal["mouse"]
    #: Counts the viewer's moves, to be told once the page has taken one.
    move: int | None = None
    event: Literal["mouseMoved", "mousePressed", "mouseReleased", "mouseWheel"]
    x: float
    y: float
    button: str | None = None
    buttons: int | None = None
    click_count: int | None = None
    delta_x: float = 0
    delta_y: float = 0
    modifiers: int | None = None


class KeyMessage(_CdpMessage):
    """A key going down or up."""

    type: Literal["key"]
    event: Literal["keyDown", "keyUp"]
    key: str | None = None
    code: str | None = None
    text: str | None = None
    unmodified_text: str | None = None
    windows_virtual_key_code: int = 0
    native_virtual_key_code: int | None = None
    auto_repeat: bool | None = None
    is_keypad: bool | None = None
    location: int | None = None
    modifiers: int = 0


class TextMessage(BaseModel):
    """Text the viewer's device gives whole: a phone keyboard's, an autofill (replace) or a paste."""

    type: Literal["text"]
    text: str
    replace: bool = False
    paste: bool = False
    #: The field it was typed in, as the viewer was told of it; None for wherever the page's caret is.
    field: int | None = None
    #: The field's text after an edit in its middle, never offered to the page as a paste.
    edited: bool = False


class PickMessage(BaseModel):
    """What the user picked in a control Chrome draws outside the page: a list's line, or a value."""

    type: Literal["pick"]
    id: int
    choice: int | str


class AnswerMessage(BaseModel):
    """The user's answer to the question a page waits on."""

    type: Literal["answer"]
    number: int
    accept: bool
    text: str = ""


class ViewportMessage(Viewport):
    """The size a viewer shows the page at, and whether a finger drives it."""

    type: Literal["viewport"]
    touch: bool = False


class ScrollMessage(BaseModel):
    """How far down the page the viewer scrolled, on their own screen."""

    type: Literal["scroll"]
    y: int


class DrawnMessage(BaseModel):
    """The last frame the viewer drew."""

    type: Literal["drawn"]
    seq: int


#: What the page has to take, in the order it was given.
ViewerInput = MouseMessage | KeyMessage | TextMessage | PickMessage | ViewportMessage
ViewerMessage = Annotated[
    ViewerInput | ScrollMessage | DrawnMessage | AnswerMessage, Field(discriminator="type")
]
VIEWER_MESSAGE: TypeAdapter[ViewerInput | ScrollMessage | DrawnMessage | AnswerMessage] = (
    TypeAdapter(ViewerMessage)
)


#: CDP's bitmask of held buttons: the middle one, and the left that stands in for it.
_MIDDLE_HELD, _LEFT_HELD = 4, 1


def without_engine_paste(message: ViewerInput) -> ViewerInput | None:
    """Return the input as the page may take it, never pasting the engine's clipboard; None when it only pastes."""
    if isinstance(message, KeyMessage):
        return None if pastes(message.windows_virtual_key_code, message.modifiers) else message
    if isinstance(message, MouseMessage) and message.button == MIDDLE_BUTTON:
        as_left: dict[str, object] = {
            "button": "left",
            "modifiers": (message.modifiers or 0) | NEW_TAB_MODIFIER,
        }
        if message.buttons == _MIDDLE_HELD:
            as_left["buttons"] = _LEFT_HELD
        return message.model_copy(update=as_left)
    return message


def _as_one(
    earlier: ViewerInput | ScrollMessage | None, later: ViewerInput | ScrollMessage
) -> ViewerInput | ScrollMessage | None:
    """Return the one step two consecutive movements amount to; None when they must stay two."""
    if isinstance(earlier, ScrollMessage) and isinstance(later, ScrollMessage):
        # Each says how far down the user is, not how far they went.
        return later
    if not isinstance(earlier, MouseMessage) or not isinstance(later, MouseMessage):
        return None
    if (earlier.event, earlier.buttons, earlier.modifiers) != (
        later.event,
        later.buttons,
        later.modifiers,
    ):
        return None
    if later.event == "mouseMoved":
        return later
    if later.event == "mouseWheel" and (earlier.x, earlier.y) == (later.x, later.y):
        return later.model_copy(
            update={
                "delta_x": earlier.delta_x + later.delta_x,
                "delta_y": earlier.delta_y + later.delta_y,
            }
        )
    return None


class PendingInput:
    """A viewer's input in the order it was given, a run of moves or wheels held as one."""

    def __init__(self) -> None:
        #: None once the viewer has left: what it did before it left comes first.
        self._steps: deque[ViewerInput | ScrollMessage | None] = deque()
        self._added = asyncio.Event()
        #: The viewer has gone; nothing is added after.
        self.left = False

    def __len__(self) -> int:
        return len(self._steps)

    def add(self, message: ViewerInput | ScrollMessage) -> None:
        """Hold one message, joined to the last one held when both are the same movement."""
        joined = _as_one(self._steps[-1], message) if self._steps else None
        if joined is None:
            self._steps.append(message)
        else:
            self._steps[-1] = joined
        self._added.set()

    def leave(self) -> None:
        """Mark the end of the viewer's input."""
        self.left = True
        self._steps.append(None)
        self._added.set()

    async def take(self) -> ViewerInput | ScrollMessage | None:
        """Return the oldest step once there is one, joined to nothing after; None once the viewer has left."""
        while not self._steps:
            self._added.clear()
            await self._added.wait()
        return self._steps.popleft()
