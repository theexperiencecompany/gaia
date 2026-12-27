"""The page at the size and sharpness of the screen the user drives it from, only while they hold the browser.

GAIA reads and clicks a desktop-sized page, so a viewer's size is applied when a handoff
gives the user the browser and undone before GAIA's next step. The page's window then stands
on a screen as fine as theirs (sharp_windows.py), and every other page is held at one pixel
per CSS pixel. All of it goes through the host's own session on the page: two sessions'
overrides undo each other when one ends.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Annotated

from pydantic import AfterValidator, BaseModel, ConfigDict

from app.browser_host.cdp_mux import CdpMux, cdp_call
from app.browser_host.phone_identity import be_a_computer, be_a_phone
from app.browser_host.sharp_windows import SharpWindows
from app.constants.browser import (
    BROWSER_FIT_FIXED_SCALE,
    BROWSER_FIT_MAX_PX,
    BROWSER_FIT_MAX_SCALE,
    BROWSER_FIT_MIN_PX,
)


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
    #: A finger drives it, on a phone or tablet: sites are to send their mobile version.
    touch: bool = False


class _Held(BaseModel):
    """A page's size now."""

    model_config = ConfigDict(frozen=True)

    viewport: Viewport
    #: The page took it: one that refused is asked again.
    taken: bool = False


class PageFit:
    """Who holds one session's browser, and the one size each page has while the user does.

    A page has one size however many screens show it: that of the viewer using it. Two viewers
    each holding it at their own undid one another at every picture, and neither was shown any.
    """

    def __init__(
        self,
        mux: CdpMux,
        host_session: Callable[[str], Awaitable[str]],
        windows: SharpWindows | None,
    ) -> None:
        self._mux = mux
        #: None on a build that draws every window at BROWSER_FIT_FIXED_SCALE.
        self._windows = windows
        #: Gives the host's own session on a page.
        self._host_session = host_session
        #: One change of holder or size at a time: a resize never lands on a page GAIA took back meanwhile.
        self._changing = asyncio.Lock()
        self._user_holds = False  # pragma: no mutate — None reads the same
        #: Set (and replaced) whenever the browser changes hands.
        self.changed_hands = asyncio.Event()
        #: The page each viewer watches and its screen's size, by its page session; who used a page last comes last.
        self._asked: dict[str, tuple[str, Viewport]] = {}
        #: The viewer that used each page last, a desktop's included; none since a screen last gave its size.
        self._user: dict[str, str] = {}
        #: The pages that say they are a phone's.
        self._phones: set[str] = set()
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
            if self._windows is not None:
                # While the pages still hold their viewer's size: none sees its window change.
                await self._windows.home()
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
        if self._windows is None:
            scale = min(viewport.scale, BROWSER_FIT_FIXED_SCALE)
            viewport = viewport.model_copy(update={"scale": scale})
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
            await self._refit(target_id)

    def forget(self, page_session: str, target_id: str) -> None:
        """Forget a viewer whose page is already gone, so there is nothing to undo."""
        self._drop(page_session, target_id)
        if not any(at == target_id for at, _ in self._asked.values()):
            self._held.pop(target_id, None)
            self._phones.discard(target_id)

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
        _, viewport = wanted
        if held is None or held.viewport != viewport or not held.taken:
            await self._apply(target_id, _Held(viewport=viewport))

    async def hold_plain(self, target_id: str) -> None:
        """Hold a page no viewer sized at its own size, one pixel per CSS pixel."""
        # A zero size leaves the page's own.
        await self._override(target_id, width=0, height=0, scale=1.0)

    async def _apply(self, target_id: str, held: _Held) -> None:
        self._held[target_id] = held
        # First, so the page is laid out once at the full width: hidden after, the engine may stream no picture of it.
        await self._hide_scrollbars(target_id, hidden=True)
        size = held.viewport
        if self._windows is not None:
            move = await self._windows.to_move(target_id, size.scale)
            if move is not None:
                # Held at the viewer's width, so the page never sees its window change. A pixel taller, as
                # Chrome pushes pictures of the window's old size until it is given another one.
                await self._override(
                    target_id, width=size.width, height=size.height + 1, scale=size.scale
                )
                await self._windows.move(move)
        await self._override(target_id, width=size.width, height=size.height, scale=size.scale)
        if size.touch and target_id not in self._phones:
            # Once it has the phone's width, so what it opens again is laid out for it at once.
            await be_a_phone(self._mux, await self._host_session(target_id))
            self._phones.add(target_id)
        elif not size.touch:
            await self._say_computer(target_id)
        if self._held.get(target_id) is held:
            self._held[target_id] = held.model_copy(update={"taken": True})

    async def _clear(self, target_id: str) -> None:
        # First cleared: a zero size alone leaves the page at its viewer's.
        await cdp_call(
            self._mux,
            "Emulation.clearDeviceMetricsOverride",
            session_id=await self._host_session(target_id),
        )
        await self.hold_plain(target_id)
        await self._say_computer(target_id)
        await self._hide_scrollbars(target_id, hidden=False)
        # Only once it has its size back: a page that failed to is tried again at the next takeover.
        self._held.pop(target_id, None)

    async def _say_computer(self, target_id: str) -> None:
        if target_id in self._phones:
            await be_a_computer(self._mux, await self._host_session(target_id))
            self._phones.discard(target_id)

    async def _override(self, target_id: str, *, width: int, height: int, scale: float) -> None:
        await cdp_call(
            self._mux,
            "Emulation.setDeviceMetricsOverride",
            # mobile stays false on a phone too: true lays a page without a phone version out wide, and shrinks it.
            {"width": width, "height": height, "deviceScaleFactor": scale, "mobile": False},
            session_id=await self._host_session(target_id),
        )

    async def _hide_scrollbars(self, target_id: str, *, hidden: bool) -> None:
        """Hide the desktop scrollbar, whose width a phone has none to spare for, or show it again."""
        await cdp_call(
            self._mux,
            "Emulation.setScrollbarsHidden",
            {"hidden": hidden},
            session_id=await self._host_session(target_id),
        )
