"""What one live view holds while it runs: the page it streams, and what it knows of its viewer."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import math
import time
from typing import TYPE_CHECKING

from app.browser_host.native_controls import NativeControl
from app.browser_host.page_fit import Viewport

if TYPE_CHECKING:
    from app.browser_host.host import AgentPointer
    from app.browser_host.page_questions import PageQuestion

# Frames sent and not yet drawn: more only wait in the network's buffers, making the picture older.
_FRAMES_IN_FLIGHT = 2
# A web page that has not said what it drew in this long is older than pacing and never will.
_FIRST_WORD_SECONDS = 3
# The engine streams a page at one pixel per CSS pixel, soft on a phone's screen. A page that has
# not painted for this long is shown as a still at the screen's own scale instead.
SETTLE_SECONDS = 0.25


@dataclass(slots=True)
class PageMeta:
    """Latest url/title/favicon of the streamed page, refreshed on navigation."""

    url: str | None = None
    title: str | None = None
    favicon: str | None = None


@dataclass(slots=True, frozen=True)
class Frame:
    """One picture of the page, plus the page-CSS size it was captured at."""

    data: str
    css_width: int | None
    css_height: int | None
    #: The page had been at rest until this one.
    after_rest: bool = False
    #: It may only be a still's echo: never shown itself, it has the page looked at again.
    in_doubt: bool = False


@dataclass(slots=True)
class Stream:
    """One attach of the live view to one page: its session and meta."""

    target_id: str
    page_session: str
    meta: PageMeta = field(default_factory=PageMeta)
    # Set when the engine lets go of the page (it closed), so the view moves on.
    detached: asyncio.Event = field(default_factory=asyncio.Event)
    # Set when this stream ended to follow another page rather than for the viewer leaving.
    retargeted: bool = False
    # Replaced on each main-frame navigation, so a tab read begun before one is not written after it.
    page_visit: object = field(default_factory=object)
    # Set on each frame, so the page's fields are reread only when it may have changed.
    painted: asyncio.Event = field(default_factory=asyncio.Event)
    #: When its last frame came, on the monotonic clock; its opening until then, so the first is streamed at once.
    # Read off the module each time, so a test's clock is this one's too.
    painted_at: float = field(default_factory=lambda: time.monotonic())
    #: How long without a frame makes it at rest, and when that goes back to the settle time.
    rests_after: float = field(default_factory=lambda: SETTLE_SECONDS)
    hurries_from: float = 0.0
    #: The last still, the frames it set off, and until when a frame may be one of them.
    still: str | None = None
    echoes: set[str] = field(default_factory=set)
    echoes_until: float = -math.inf
    #: Held by a still or an input: the engine rescales the page for a still, so a tap then lands elsewhere.
    page_free: asyncio.Lock = field(default_factory=asyncio.Lock)

    def rested(self, now: float) -> bool:
        """Say whether the page has gone without a frame for long enough to take a still of it."""
        needed = SETTLE_SECONDS if now >= self.hurries_from else self.rests_after
        return now - self.painted_at >= needed


@dataclass(slots=True)
class Viewer:
    """What one live view knows of its viewer, kept across the page streams it follows."""

    #: The last pointer it was sent.
    pointer: AgentPointer | None
    #: The question it is shown, and the controls it lays over the page.
    asked: PageQuestion | None = None
    controls: list[NativeControl] = field(default_factory=list)
    #: The size a phone or tablet shows the page at; None on a desktop.
    viewport: Viewport | None = None
    #: The number of the last frame sent, and of the last one it said it drew.
    sent: int = 0
    drawn: int = 0
    #: Whether it says what it drew; None until it has or could have.
    paces: bool | None = None
    #: Set each time it says what it drew.
    drew: asyncio.Event = field(default_factory=asyncio.Event)

    async def ready(self) -> None:
        """Wait until one more frame would not queue behind frames it has yet to draw."""
        # One until its first word: what a phone is sent before it gives its size is only in the way.
        while self.paces is not False and self.sent - self.drawn >= (
            _FRAMES_IN_FLIGHT if self.paces else 1
        ):
            self.drew.clear()
            try:
                await asyncio.wait_for(
                    self.drew.wait(), None if self.paces else _FIRST_WORD_SECONDS
                )
            except TimeoutError:
                self.paces = False
