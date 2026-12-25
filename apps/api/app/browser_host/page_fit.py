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


class _Held(BaseModel):
    """A page's size now, and the page session whose override holds it."""

    model_config = ConfigDict(frozen=True)

    by: str
    viewport: Viewport
    #: The page took it: one that refused is asked again.
    taken: bool = False


class PageFit:
    """Who holds one session's browser, and the one size each page has while the user does.

    A page has one size however many screens show it: that of the viewer using it. Two viewers
    each holding it at their own undid one another at every picture, and neither was shown any.
    """

    def __init__(self, mux: CdpMux) -> None:
        self._mux = mux
        #: One change of holder or size at a time: a resize never lands on a page GAIA took back meanwhile.
        self._changing = asyncio.Lock()
        self._user_holds = False  # pragma: no mutate — None reads the same
        #: Set (and replaced) whenever the browser changes hands.
        self.changed_hands = asyncio.Event()
        #: The page each viewer watches and its screen's size, by its page session; who used a page last comes last.
        self._asked: dict[str, tuple[str, Viewport]] = {}
        #: The viewer that used each page last, a desktop's included; none since a screen last gave its size.
        self._user: dict[str, str] = {}
        #: The size each page is held at right now.
        self._held: dict[str, _Held] = {}

    @property
    def user_holds(self) -> bool:
        """Whether the user, not GAIA, holds the browser now."""
        return self._user_holds

    async def give_to_user(self) -> None:
        """Let the user hold the browser: each page takes the size of the viewer that asked last."""
        async with self._changing:
            self._hand_to(user=True)
            for target_id in {target_id for target_id, _ in self._asked.values()}:
                await self._refit(target_id)

    async def give_to_agent(self) -> None:
        """Take the browser back for GAIA: every page returns to its own size before this returns."""
        async with self._changing:
            self._hand_to(user=False)
            for target_id in list(self._held):
                await self._clear(target_id)

    def _hand_to(self, *, user: bool) -> None:
        if self._user_holds is user:
            return
        self._user_holds = user
        changed, self.changed_hands = self.changed_hands, asyncio.Event()
        changed.set()

    async def ask(self, page_session: str, target_id: str, viewport: Viewport) -> None:
        """Remember the size a viewer shows the page at, applying it now if the user holds the browser."""
        async with self._changing:
            self._asked.pop(page_session, None)
            self._asked[page_session] = (target_id, viewport)
            self._user.pop(target_id, None)
            await self._refit(target_id)

    async def used_by(self, page_session: str, target_id: str) -> None:
        """Give the page the size of the viewer now using it: its own, if that is a desktop."""
        async with self._changing:
            if (asked := self._asked.pop(page_session, None)) is not None:
                self._asked[page_session] = asked
            self._user[target_id] = page_session
            await self._refit(target_id)

    def applied(self, target_id: str) -> Viewport | None:
        """Return the size a page is held at; None while it has its own."""
        held = self._held.get(target_id)
        return held.viewport if held is not None else None

    async def leave(self, page_session: str, target_id: str) -> None:
        """Forget a viewer, giving the page the size of whoever still watches it."""
        async with self._changing:
            self._drop(page_session, target_id)
            held = self._held.get(target_id)
            if held is not None and held.by == page_session:
                # Its override goes with its session, so the next size needs a session that stays.
                await self._clear(target_id)
            await self._refit(target_id)

    def forget(self, page_session: str, target_id: str) -> None:
        """Forget a viewer whose page is already gone, so there is nothing to undo."""
        self._drop(page_session, target_id)
        held = self._held.get(target_id)
        if held is not None and held.by == page_session:
            del self._held[target_id]

    def _drop(self, page_session: str, target_id: str) -> None:
        self._asked.pop(page_session, None)
        if self._user.get(target_id) == page_session:
            del self._user[target_id]

    def _wanted(self, target_id: str) -> tuple[str, Viewport] | None:
        """Return the viewer whose size the page should have, and that size; None for the page's own."""
        user = self._user.get(target_id)
        if user is not None:
            asked = self._asked.get(user)
            return (user, asked[1]) if asked is not None else None
        watching = [(page, size) for page, (at, size) in self._asked.items() if at == target_id]
        return watching[-1] if watching else None

    async def _refit(self, target_id: str) -> None:
        """Bring the page to the size it should have now."""
        wanted = self._wanted(target_id) if self._user_holds else None
        held = self._held.get(target_id)
        if wanted is None:
            if held is not None:
                await self._clear(target_id)
            return
        page_session, viewport = wanted
        if held is None or held.viewport != viewport or not held.taken:
            # Through the session that holds it already: two sessions' overrides undo each other when one ends.
            await self._apply(
                target_id, _Held(by=held.by if held else page_session, viewport=viewport)
            )

    async def _apply(self, target_id: str, held: _Held) -> None:
        self._held[target_id] = held
        # First, so the page is laid out once at the full width: hidden after, the engine may stream no picture of it.
        await self._hide_scrollbars(held.by, hidden=True)
        await cdp_call(
            self._mux,
            "Emulation.setDeviceMetricsOverride",
            # mobile stays false: only the window narrows, the browser's desktop identity does not change.
            {
                "width": held.viewport.width,
                "height": held.viewport.height,
                "deviceScaleFactor": held.viewport.scale,
                "mobile": False,
            },
            session_id=held.by,
        )
        if self._held.get(target_id) is held:
            self._held[target_id] = held.model_copy(update={"taken": True})

    async def _clear(self, target_id: str) -> None:
        page_session = self._held[target_id].by
        await cdp_call(self._mux, "Emulation.clearDeviceMetricsOverride", session_id=page_session)
        await self._hide_scrollbars(page_session, hidden=False)
        # Only once it has its size back: a page that failed to is tried again at the next takeover.
        self._held.pop(target_id, None)

    async def _hide_scrollbars(self, page_session: str, *, hidden: bool) -> None:
        """Hide the desktop scrollbar, whose width a phone has none to spare for, or show it again."""
        await cdp_call(
            self._mux,
            "Emulation.setScrollbarsHidden",
            {"hidden": hidden},
            session_id=page_session,
        )
