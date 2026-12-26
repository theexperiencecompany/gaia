"""The page at the size of the phone or tablet the user drives it from, only while they hold the browser.

GAIA reads and clicks a desktop-sized page, so a viewer's size is applied when a handoff
gives the user the browser and undone before GAIA's next step. The override is cleared by
hand each time: Chromium keeps it when the session that set it merely detaches.
"""

from __future__ import annotations

import asyncio
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict

from app.browser_host.cdp_mux import CdpMux, cdp_call
from app.constants.browser import BROWSER_FIT_MAX_PX, BROWSER_FIT_MAX_SCALE, BROWSER_FIT_MIN_PX


def _within_bounds(px: int) -> int:
    return min(max(px, BROWSER_FIT_MIN_PX), BROWSER_FIT_MAX_PX)


#: One side of a viewer's screen, held to what the host will lay a page out at.
ScreenSide = Annotated[int, AfterValidator(_within_bounds)]


def _drawable_scale(scale: float) -> float:
    return min(max(scale, 1.0), BROWSER_FIT_MAX_SCALE)


#: A viewer's device pixels per CSS pixel, held to what the host will draw a page at.
ScreenScale = Annotated[float, AfterValidator(_drawable_scale)]


class Viewport(BaseModel):
    """The size, in CSS pixels, of the area a viewer shows the page in, and how finely its screen draws one."""

    model_config = ConfigDict(frozen=True)

    width: ScreenSide
    height: ScreenSide
    scale: ScreenScale = 1.0


class PageFit:
    """Who holds one session's browser, and the viewer sizes applied to its pages while the user does."""

    def __init__(self, mux: CdpMux) -> None:
        self._mux = mux
        #: One change of holder or size at a time: a resize never lands on a page GAIA took back meanwhile.
        self._changing = asyncio.Lock()
        self._user_holds = False  # pragma: no mutate — None reads the same
        #: Set (and replaced) whenever the browser changes hands.
        self.changed_hands = asyncio.Event()
        #: The size each viewer asked for, by the page session it streams on.
        self._asked: dict[str, Viewport] = {}
        #: The size each page is held at right now.
        self._fitted: dict[str, Viewport] = {}

    @property
    def user_holds(self) -> bool:
        """Whether the user, not GAIA, holds the browser now."""
        return self._user_holds

    async def give_to_user(self) -> None:
        """Let the user hold the browser: every size already asked for is applied."""
        async with self._changing:
            self._hand_to(user=True)
            for page_session, viewport in list(self._asked.items()):
                await self._apply(page_session, viewport)

    async def give_to_agent(self) -> None:
        """Take the browser back for GAIA: every page returns to its own size before this returns."""
        async with self._changing:
            self._hand_to(user=False)
            for page_session in list(self._fitted):
                await self._clear(page_session)

    def _hand_to(self, *, user: bool) -> None:
        if self._user_holds is user:
            return
        self._user_holds = user
        changed, self.changed_hands = self.changed_hands, asyncio.Event()
        changed.set()

    async def ask(self, page_session: str, viewport: Viewport) -> None:
        """Remember the size a viewer shows the page at, applying it now if the user holds the browser."""
        async with self._changing:
            self._asked[page_session] = viewport
            if self._user_holds:
                await self._apply(page_session, viewport)

    def applied(self, page_session: str) -> Viewport | None:
        """Return the size a page is held at for its viewer; None while it has its own."""
        return self._fitted.get(page_session)

    async def leave(self, page_session: str) -> None:
        """Forget a viewer, returning the page it had sized to its own size."""
        async with self._changing:
            self._asked.pop(page_session, None)
            if page_session in self._fitted:
                await self._clear(page_session)

    def forget(self, page_session: str) -> None:
        """Forget a viewer whose page is already gone, so there is nothing to undo."""
        self._asked.pop(page_session, None)
        self._fitted.pop(page_session, None)

    async def _apply(self, page_session: str, viewport: Viewport) -> None:
        self._fitted[page_session] = viewport
        # First, so the page is laid out once at the full width: hidden after, the engine may stream no picture of it.
        await self._hide_scrollbars(page_session, hidden=True)
        await cdp_call(
            self._mux,
            "Emulation.setDeviceMetricsOverride",
            # mobile stays false: only the window narrows, the browser's desktop identity does not change.
            {
                "width": viewport.width,
                "height": viewport.height,
                "deviceScaleFactor": viewport.scale,
                "mobile": False,
            },
            session_id=page_session,
        )

    async def _clear(self, page_session: str) -> None:
        await cdp_call(self._mux, "Emulation.clearDeviceMetricsOverride", session_id=page_session)
        await self._hide_scrollbars(page_session, hidden=False)
        # Only once it has its size back: a page that failed to is tried again at the next takeover.
        self._fitted.pop(page_session, None)

    async def _hide_scrollbars(self, page_session: str, *, hidden: bool) -> None:
        """Hide the desktop scrollbar, whose width a phone has none to spare for, or show it again."""
        await cdp_call(
            self._mux,
            "Emulation.setScrollbarsHidden",
            {"hidden": hidden},
            session_id=page_session,
        )
