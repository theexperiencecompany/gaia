"""What one live view holds while it runs: the page it streams, and what it knows of its viewer."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
import time
from typing import TYPE_CHECKING

from app.browser_host.live_pace import LivePace
from app.browser_host.live_page import LivePage
from app.browser_host.native_controls import NativeControl
from app.browser_host.page_fit import Viewport
from app.browser_host.pointer_shape import DEFAULT_SHAPE

if TYPE_CHECKING:
    from app.browser_host.host import AgentPointer
    from app.browser_host.page_questions import PageQuestion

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
    page: LivePage = field(default_factory=LivePage)
    meta: PageMeta = field(default_factory=PageMeta)
    # Set when the engine lets go of the page (it closed), so the view moves on.
    detached: asyncio.Event = field(default_factory=asyncio.Event)
    # Set when this stream ended to follow another page rather than for the viewer leaving.
    retargeted: bool = False
    # Replaced on each main-frame navigation, so a tab read begun before one is not written after it.
    page_visit: object = field(default_factory=object)
    # Set on each frame, so the page's fields are reread only when it may have changed.
    painted: asyncio.Event = field(default_factory=asyncio.Event)
    # Set on each frame and each move of the viewer's mouse: either can change what is under it.
    under_mouse: asyncio.Event = field(default_factory=asyncio.Event)
    #: When its last frame came, on the monotonic clock; its opening until then, so the first is streamed at once.
    painted_at: float = field(default_factory=time.monotonic)
    #: How long without a frame makes it at rest, and when that goes back to the settle time.
    rests_after: float = field(default_factory=lambda: SETTLE_SECONDS)
    hurries_from: float = 0.0
    #: The frames the page's still set off here, and the still they belong to.
    echoes: set[str] = field(default_factory=set)
    echoes_of: str | None = None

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
    #: How fast its link takes pictures.
    pace: LivePace = field(default_factory=LivePace)
    #: Where its mouse is on the page; None until it moves, and on a phone.
    mouse: tuple[float, float] | None = None
    #: The shape its mouse was last sent.
    shape: str = DEFAULT_SHAPE
