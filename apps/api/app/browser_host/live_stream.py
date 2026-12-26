"""What one live view holds while it runs: the page it streams, and what it knows of its viewer."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from app.browser_host.live_pace import LivePace
from app.browser_host.live_page import LivePage
from app.browser_host.native_controls import NativeControl
from app.browser_host.page_fit import Viewport
from app.browser_host.page_view import PageView

if TYPE_CHECKING:
    from app.browser_host.host import AgentPointer
    from app.browser_host.page_questions import PageQuestion


@dataclass(slots=True)
class PageMeta:
    """Latest url/title/favicon of the streamed page, refreshed on navigation."""

    url: str | None = None
    title: str | None = None
    favicon: str | None = None


@dataclass(slots=True, frozen=True)
class Frame:
    """One picture the engine pushed of the page."""

    data: str
    #: The engine's clock when it was painted, and how far down the page then was.
    at: float
    scroll_y: float
    #: The page's size in CSS pixels, the space its input is measured in.
    css_width: int
    css_height: int


@dataclass(slots=True)
class Stream:
    """One attach of the live view to one page: its session, its script and the last picture pushed."""

    target_id: str
    page_session: str
    view: PageView
    page: LivePage = field(default_factory=LivePage)
    meta: PageMeta = field(default_factory=PageMeta)
    #: The JPEG quality the engine pushes its pictures at; 0 before it pushes any.
    quality: int = 0
    # Set when the engine lets go of the page (it closed), so the view moves on.
    detached: asyncio.Event = field(default_factory=asyncio.Event)
    # Set when this stream ended to follow another page rather than for the viewer leaving.
    retargeted: bool = False
    # Replaced on each main-frame navigation, so what was read of one document is never told of the next.
    page_visit: object = field(default_factory=object)
    #: The newest picture, and when it came on the monotonic clock.
    frame: Frame | None = None
    painted_at: float = 0
    #: Set on each picture, for whoever waits for one of the page somewhere else.
    painted: asyncio.Event = field(default_factory=asyncio.Event)
    #: Set on each picture too, for showing the page at rest.
    to_show: asyncio.Event = field(default_factory=asyncio.Event)
    #: Set when the tab's address, title or icon may have changed.
    meta_changed: asyncio.Event = field(default_factory=asyncio.Event)
    #: Set when the page starts to open another document.
    leaving: asyncio.Event = field(default_factory=asyncio.Event)

    def paint(self, frame: Frame, now: float) -> None:
        """Take the picture the engine just pushed."""
        self.frame = frame
        self.painted_at = now
        self.painted.set()
        self.to_show.set()


@dataclass(slots=True)
class Viewer:
    """What one live view knows of its viewer, kept across the page streams it follows."""

    #: The last pointer it was sent.
    pointer: AgentPointer | None
    #: The question it is shown, and the controls it lays over the page.
    asked: PageQuestion | None = None
    controls: list[NativeControl] = field(default_factory=list)
    #: The size its screen shows the page at; None until it says one.
    viewport: Viewport | None = None
    #: Whether a finger drives it, so nothing is ever only pointed at.
    touch: bool = False
    #: How fast its link takes pictures.
    pace: LivePace = field(default_factory=LivePace)
