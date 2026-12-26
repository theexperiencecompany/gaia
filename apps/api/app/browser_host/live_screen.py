"""One viewer's screen: the page as Chrome paints it, and what lets the viewer move and point at it with no wait.

The engine pushes a sharp picture whenever the page paints. At rest each goes straight to
the viewer, only where it changed. While the user holds the browser their own screen does
the scrolling, over pictures of the screens around them: between their actions the page is
moved ahead, pictured and put back. It is also read for what they can point at, type in and
press, so the cursor and a link's look change on their side at once (page_view.js).
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
from dataclasses import dataclass, field
import json
import time
from typing import TYPE_CHECKING

from pydantic import JsonValue

from app.browser_host.cdp_mux import CdpCommandError, CDPTimeoutError, cdp_call
from app.browser_host.cdp_policy import SCREENSHOT_METHOD
from app.browser_host.cdp_shapes import Screenshot
from app.browser_host.hover_looks import HoverLooks
from app.browser_host.live_pictures import (
    changed_areas,
    is_blank,
    opened,
    packed,
    piece,
    quality_at,
    share_of,
    worth_piecing,
)
from app.browser_host.live_stream import Frame, Stream, Viewer
from app.browser_host.native_controls import read_native_controls
from app.browser_host.page_view import Moved, PageLook, PageScriptError
from app.browser_host.pumps import first_set
from app.constants.browser import BROWSER_VIEWPORT_HEIGHT, BROWSER_VIEWPORT_WIDTH
from app.constants.log_tags import LogTag
from shared.py.wide_events import log

if TYPE_CHECKING:
    from fastapi import WebSocket
    from PIL.Image import Image

    from app.browser_host.host import HostSession

#: Screens pictured past the user's, the way they scroll and behind them.
_SCREENS_AHEAD = 5
_SCREENS_BEHIND = 2
#: Scrolling has stopped once nothing moved for this long.
_SCROLL_STOPPED_SECONDS = 0.18
#: The page is left alone this long after the user did something, and longer before screens it changed are redone.
_AFTER_ACTION_SECONDS = 0.35
_AFTER_CHANGE_SECONDS = 0.8
#: How long the page must not paint before it is read, unless it never stops.
_CALM_SECONDS = 0.2
_LOOK_ANYWAY_SECONDS = 1.5
#: A screen pictured before its photos loaded is pictured again this much later, this many times.
_RETAKE_SECONDS = 1.2
_RETAKES = 2
#: A page still painting is shown this long between two turns away from it.
_TURN_SECONDS = 0.25
#: How long to wait for the engine to push the page somewhere new before asking for a picture.
_PICTURE_SECONDS = 0.35
#: How long to wait for the engine's first picture of a page.
_FIRST_SECONDS = 0.5
#: The size GAIA's own pages have.
_OWN_SIZE = (BROWSER_VIEWPORT_WIDTH, BROWSER_VIEWPORT_HEIGHT)
#: A new document is white until it draws; the last one stays up for as long as this.
_BLANK_SECONDS = 1.5
#: How far the page may stand from where it was sent and still be there.
_SAME_PLACE = 1.5
#: A change this large right after the user pointed or pressed is something they opened.
_OPENED_SHARE = 0.02
_OPENED_SECONDS = 1.2
_IDLE_SECONDS = 0.2
#: What a page mid-navigation, closing or misbehaving answers a question with.
PAGE_TROUBLE = (CDPTimeoutError, CdpCommandError, PageScriptError)


class _UserActedError(Exception):
    """The user did something while the page was away being pictured."""


@dataclass(slots=True)
class _Screen:
    """One screenful as the viewer has it: where it stood, its picture's hash, and when and how often it was taken."""

    y: int
    picture: int
    taken_at: float
    takes: int = 1


@dataclass(slots=True)
class LiveScreen:
    """What one viewer has been shown of one page, and the loops that keep it so."""

    session: HostSession
    stream: Stream
    viewer: Viewer
    socket: WebSocket
    #: Where the user is on the page, and which way they last went.
    y: int = 0
    direction: int = 1
    height: int = 0
    screens: dict[int, _Screen] = field(default_factory=dict)
    #: The picture the viewer shows of the page at rest, and where the page stood in it.
    shown: Image | None = None
    shown_y: int = 0
    #: The page's size in the last picture, in CSS pixels.
    size: tuple[int, int] = (0, 0)
    #: When the user last scrolled and last acted, on the monotonic clock.
    scrolled_at: float = 0
    acted_at: float = 0
    #: Something the user opened by pointing or pressing: moving the page would close it.
    opened: bool = False
    #: The mouse on the page; None on a touch screen.
    mouse: tuple[float, float] | None = None
    #: When the page was last read; 0 once it changed since.
    looked_at: float = 0
    #: What to picture as pointed at, once the page is let go of.
    to_point_at: PageLook | None = None
    #: The page changed enough for the screens around to be out of date.
    outdated: bool = False
    #: When the page last came to rest, and by when a picture of it there must have come; None once one has.
    back_at: float = 0
    due_at: float | None = None
    opened_at: float = field(default_factory=time.monotonic)
    said_look: str = ""
    said_meta: str = ""
    wake: asyncio.Event = field(default_factory=asyncio.Event)
    hover: HoverLooks = field(init=False)
    _visit: object = field(init=False)

    def __post_init__(self) -> None:
        self._visit = self.stream.page_visit
        self.hover = HoverLooks(self.session.mux, self.stream.view)

    # --- who has the page

    @property
    def user_drives(self) -> bool:
        """Whether the user holds the browser and no question is in front of its page."""
        return (
            self.session.fit.user_holds and self.session.questions.on(self.stream.target_id) is None
        )

    @property
    def _drives(self) -> bool:
        """Whether the page follows this viewer's scrolling, of all those watching it."""
        page = self.stream.page
        if page.driver is None:
            page.driver = self.stream.page_session
        return page.driver == self.stream.page_session

    def take_over(self) -> None:
        """Have the page follow this viewer from now: they used it last."""
        self.stream.page.driver = self.stream.page_session

    def scroll_to(self, y: int) -> None:
        """Take the viewer's word for where they scrolled; the page follows between pictures."""
        self.take_over()
        if y != self.y:
            self.direction = 1 if y > self.y else -1
        self.y = max(0, y)
        self.scrolled_at = time.monotonic()
        self.opened = False
        self.stream.page.at_rest.clear()
        self.stream.page.put_back = self.come_to_rest
        self.wake.set()

    # --- what is sent

    async def say(self, message: dict[str, JsonValue]) -> None:
        """Send one message that is no picture."""
        await self.socket.send_text(json.dumps(message))

    async def _send_picture(self, header: dict[str, JsonValue], jpeg: bytes) -> None:
        width, height = self.size
        header |= {"seq": self.viewer.pace.send(), "width": width, "height": height}
        await self.socket.send_bytes(packed(header, jpeg))

    def _new_document(self) -> None:
        self._visit = self.stream.page_visit
        self.y = self.height = 0
        self.screens.clear()
        self.shown = None
        self.opened = self.outdated = False
        self.looked_at = 0
        self.to_point_at = None
        self.said_look = ""
        self.opened_at = time.monotonic()
        self.hover.new_document()

    # --- the page at rest

    async def show(self) -> None:
        """Send what the page paints at rest, for as long as the view is open."""
        stream = self.stream
        while True:
            await stream.to_show.wait()
            # Before the picture is taken, so the one sent is the newest there is by then.
            await self.viewer.pace.ready()
            await stream.page.at_rest.wait()
            stream.to_show.clear()
            frame = stream.frame
            if frame is None or frame.at < stream.page.rested_at:
                continue
            await self._show(frame)

    def _size_in(self, image: Image, frame: Frame) -> tuple[int, int]:
        """Return the page's size in a picture, in CSS pixels."""
        fitted = self.session.fit.applied(self.stream.target_id)
        if fitted is not None and image.size == (
            round(fitted.width * fitted.scale),
            round(fitted.height * fitted.scale),
        ):
            # Chrome still says the size before with the first picture of a page just resized.
            return fitted.width, fitted.height
        return frame.css_width, frame.css_height

    async def _show(self, frame: Frame) -> None:
        """Send one picture of the page at rest: whole, or only where it changed."""
        jpeg, y = base64.b64decode(frame.data), round(frame.scroll_y)
        if self._visit is not self.stream.page_visit:
            self._new_document()
            await self.say({"type": "document"})
        visit = self._visit
        image = await asyncio.to_thread(opened, jpeg)
        if visit is not self.stream.page_visit or not self.stream.page.at_rest.is_set():
            return
        self.size = self._size_in(image, frame)
        if not self.user_drives:
            # Watching GAIA, the viewer has one screen: the one GAIA is on.
            y = 0
        elif abs(y - self.y) > _SAME_PLACE:
            # The page moved itself (a jump link, its own script) or another viewer moved it: the user goes along.
            self.y = y
            await self.say({"type": "jump", "y": y})
        blank_for = _BLANK_SECONDS - (time.monotonic() - self.opened_at)
        if self.shown is None and blank_for > 0 and is_blank(image):
            # Shown after all if it stays so: a page may be empty.
            asyncio.get_running_loop().call_later(blank_for, self.stream.to_show.set)
            return
        before = self.shown if self.shown_y == y else None
        areas = (
            await asyncio.to_thread(changed_areas, before, image)
            if before is not None and before.size == image.size
            else None
        )
        if areas == []:
            return
        self.shown, self.shown_y = image, y
        if areas is None or not worth_piecing(areas, image):
            await self._send_picture({"type": "picture", "y": y}, jpeg)
        else:
            scale = image.width / self.size[0]
            for x0, y0, x1, y1 in areas:
                box: list[JsonValue] = [v / scale for v in (x0, y0, x1 - x0, y1 - y0)]
                part = await asyncio.to_thread(piece, image, (x0, y0, x1, y1), scale)
                await self._send_picture({"type": "patch", "y": y, "box": box}, part)
        self._changed(share_of(areas, image) if areas else 1.0, whole=areas is None)

    def _changed(self, share: float, *, whole: bool) -> None:
        soon = time.monotonic() - self.acted_at < _OPENED_SECONDS
        if soon and not whole and share > _OPENED_SHARE:
            self.opened = True
        self.outdated = self.outdated or share > _OPENED_SHARE / 2
        self.looked_at = 0
        self.wake.set()

    async def _picture_after(self, moved: Moved) -> bytes:
        """Return the page as a move left it; raise _UserActedError once the user wants the page instead."""
        stream, page = self.stream, self.stream.page
        since = moved.at if moved.change == "place" else page.rested_at
        give_up = time.monotonic() + _PICTURE_SECONDS
        # A new look alone may have been pushed before the page could say so: that one is asked for.
        while moved.change != "look":
            if (frame := stream.frame) is not None and self._is_of(frame, since, moved.y):
                return base64.b64decode(frame.data)
            if page.waiting:
                raise _UserActedError
            stream.painted.clear()
            try:
                await asyncio.wait_for(
                    first_set(stream.painted, page.wanted), max(give_up - time.monotonic(), 0.001)
                )
            except TimeoutError:
                break
        taking = asyncio.ensure_future(self._still(moved.at, moved.y))
        wanted = asyncio.ensure_future(page.wanted.wait())
        try:
            # Chrome can sit on one for seconds: the user never waits behind it.
            await asyncio.wait((taking, wanted), return_when=asyncio.FIRST_COMPLETED)
        finally:
            taking.cancel()
            wanted.cancel()
        if page.waiting:
            raise _UserActedError
        return base64.b64decode(taking.result().data)

    @staticmethod
    def _is_of(frame: Frame, since: float, y: float) -> bool:
        # The page's clock has whole milliseconds.
        return frame.at >= since - 0.002 and abs(frame.scroll_y - y) < _SAME_PLACE

    async def _still(self, at: float, y: float) -> Frame:
        """Ask for a picture of the page as it stands, painted or not."""
        fitted = self.session.fit.applied(self.stream.target_id)
        quality = quality_at(fitted.scale if fitted else 1.0)
        still = await cdp_call(
            self.session.mux,
            SCREENSHOT_METHOD,
            {"format": "jpeg", "quality": quality, "optimizeForSpeed": True},
            # The host's own session: over the viewer's, Chrome drops the size the page is held at.
            session_id=await self.session.questions.watch(self.stream.target_id),
        )
        width, height = (fitted.width, fitted.height) if fitted else _OWN_SIZE
        return Frame(Screenshot.model_validate(still).data, at, y, width, height)

    async def come_to_rest(self) -> None:
        """Put the page back where the user is, looking as it does. Hold the page's lock."""
        page, wanted = self.stream.page, self.y
        moved = await self.stream.view.go_to(wanted, None)
        if self.mouse is not None:
            # Moving under a still mouse, the page is no longer pointed at where it was.
            await self.point(*self.mouse)
        if self.y != wanted:
            return
        if abs(moved.y - wanted) > _SAME_PLACE:
            # The page ends sooner than the user had scrolled.
            self.y = round(moved.y)
            await self.say({"type": "jump", "y": self.y})
        # Not waited for: what the user does next must not wait either.
        self.back_at = time.monotonic()
        self.due_at = self.back_at + (_PICTURE_SECONDS if moved.change == "place" else 0)
        page.rested_at = moved.at
        page.at_rest.set()
        self.wake.set()

    async def _catch_up(self) -> None:
        """Ask for the picture of the page at rest that the engine did not push."""
        page, now = self.stream.page, time.monotonic()
        if self.due_at is None or not page.at_rest.is_set():
            return
        frame, rested_at = self.stream.frame, page.rested_at
        if frame is not None and self._is_of(frame, rested_at, self.y):
            self.due_at = None
        elif now >= self.due_at:
            self.due_at = None
            still = await self._still(time.time(), self.y)
            if page.at_rest.is_set() and page.rested_at == rested_at:
                self.stream.paint(still, self.stream.painted_at)

    async def point(self, x: float, y: float) -> None:
        """Put the mouse on the page."""
        await cdp_call(
            self.session.mux,
            "Input.dispatchMouseEvent",
            {"type": "mouseMoved", "x": x, "y": y},
            session_id=self.stream.page_session,
        )

    # --- between the user's actions

    async def look_ahead(self) -> None:
        """Keep the screens around the user pictured and the page read, whenever they leave it a moment."""
        changed_hands = self.session.fit.changed_hands
        while True:
            busy = False
            try:
                if changed_hands.is_set():
                    changed_hands = self.session.fit.changed_hands
                    await self._changed_hands()
                if self.stream.frame is None and time.monotonic() - self.opened_at > _FIRST_SECONDS:
                    # The engine pushes nothing of a page that was already drawn and stands still.
                    self.stream.paint(await self._still(time.time(), 0), time.monotonic())
                await self._catch_up()
                if self.user_drives and self._drives:
                    # Before the page is held: a slow link must not keep the user's own actions waiting.
                    await self.viewer.pace.ready()
                    busy = await self._step()
                if self.to_point_at is not None:
                    look, self.to_point_at = self.to_point_at, None
                    await self._picture_hover(look)
            except _UserActedError:
                # What the user did puts the page back, and wakes this.
                busy = False
            except PAGE_TROUBLE as exc:
                # Between documents or closing: its next picture starts this again.
                log.warning(
                    f"{LogTag.BROWSER} Could not look ahead on the live page",
                    error_type=type(exc).__name__,
                )
            if not busy:
                self.wake.clear()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self.wake.wait(), _IDLE_SECONDS)

    def start_over(self) -> None:
        """Have everything the viewer was sent sent again: the page has another size or another holder."""
        self.shown = None
        self.screens.clear()
        self.height = 0
        self.said_look = ""
        self.looked_at = 0
        self.stream.to_show.set()
        self.wake.set()

    async def _changed_hands(self) -> None:
        """Start over: who holds the browser decides how much of the page the viewer is given."""
        self.start_over()
        if self.viewer.controls:
            self.viewer.controls = []
            await self.say({"type": "controls", "controls": [], "y": 0})

    async def _step(self) -> bool:
        """Do the one most useful thing for the user; False when there is nothing to do now."""
        page = self.stream.page
        if page.waiting or self._visit is not self.stream.page_visit:
            return False
        async with page.free:
            if not self.user_drives or not await self.stream.view.ready():
                return False
            visit = self._visit
            place = await self.stream.view.place()
            if visit is not self.stream.page_visit or not self.size[1]:
                return False
            await self._set_height(round(place.height))
            now = time.monotonic()
            stopped = now - self.scrolled_at > _SCROLL_STOPPED_SECONDS
            missing = [i for i in self._around() if i not in self.screens]
            if not stopped:
                if missing:
                    await self._picture_screen(missing[0])
                return bool(missing)
            if not page.at_rest.is_set():
                await self.come_to_rest()
                return True
            if self.shown is None or self.shown_y != self.y:
                return False
            return await self._while_at_rest(now, missing)

    async def _while_at_rest(self, now: float, missing: list[int]) -> bool:
        painted = now - self.stream.painted_at
        if not self.looked_at and (
            painted > _CALM_SECONDS or now - self.acted_at > _LOOK_ANYWAY_SECONDS
        ):
            await self._look()
            return True
        if self.opened:
            return False
        idle = now - self.acted_at
        shown_a_while = painted > _CALM_SECONDS or now - self.back_at > _TURN_SECONDS
        if missing and idle > _AFTER_ACTION_SECONDS and shown_a_while:
            await self._picture_screen(missing[0])
            return True
        if idle > _AFTER_CHANGE_SECONDS and painted > _CALM_SECONDS:
            if self.outdated:
                self.outdated = False
                for screen in self.screens.values():
                    screen.takes, screen.taken_at = 1, 0
            for i in self._around():
                screen = self.screens[i]
                if screen.takes <= _RETAKES and now - screen.taken_at > _RETAKE_SECONDS:
                    await self._picture_screen(i)
                    return True
        return False

    async def _set_height(self, height: int) -> None:
        if height == self.height:
            return
        self.height = height
        screen = self.size[1]
        # What was the page's end is somewhere else now.
        for i, had in list(self.screens.items()):
            if had.y != i * screen or had.y >= height:
                del self.screens[i]
        await self.say({"type": "height", "height": height})

    def _around(self) -> list[int]:
        """Return the screens worth having, the user's own first."""
        screen = self.size[1]
        at, last = self.y // screen, max(0, (self.height - 1) // screen)
        ahead = [at + self.direction * k for k in range(_SCREENS_AHEAD + 1)]
        behind = [at - self.direction * k for k in range(1, _SCREENS_BEHIND + 1)]
        return [i for i in dict.fromkeys([at, at + 1, *ahead, *behind]) if 0 <= i <= last]

    async def _picture_screen(self, index: int) -> None:
        """Move the page to one screen, without the parts stuck to it, and send that."""
        page, visit = self.stream.page, self._visit
        page.put_back, rested = self.come_to_rest, page.at_rest.is_set()
        page.at_rest.clear()
        moved = await self.stream.view.go_to(index * self.size[1], "ahead")
        if rested and moved.change == "none":
            page.at_rest.set()
        jpeg = await self._picture_after(moved)
        if visit is not self.stream.page_visit:
            return
        had, picture, y = self.screens.get(index), hash(jpeg), round(moved.y)
        self.screens[index] = _Screen(y, picture, time.monotonic(), had.takes + 1 if had else 1)
        if had is None or had.picture != picture:
            await self._send_picture({"type": "screen", "index": index, "y": y}, jpeg)

    async def _look(self) -> None:
        """Read what the viewer needs to answer the user by itself, and send what changed of it."""
        self.looked_at, y = time.monotonic(), self.y
        look = await self.stream.view.look()
        said = look.model_dump_json(exclude={"hover"})
        if said != self.said_look:
            self.said_look = said
            await self.socket.send_text(f'{{"type":"look","look":{said}}}')
        controls = await read_native_controls(
            self.session.mux, self.stream.target_id, self.stream.page_session
        )
        if controls != self.viewer.controls:
            self.viewer.controls = controls
            await self.say(
                {"type": "controls", "controls": [c.model_dump() for c in controls], "y": y}
            )
        self.to_point_at = None if self.viewer.touch or not look.hover else look

    async def _picture_hover(self, look: PageLook) -> None:
        """Send how each new link and button looks under the mouse, so the viewer can show it at once."""
        page, visit, y = self.stream.page, self._visit, self.y
        await self.hover.prepare()
        async with page.free:
            shown, still_there = self.shown, visit is self.stream.page_visit and self.y == y
            if (
                shown is None
                or not still_there
                or page.waiting
                or self.opened
                or not self.user_drives
                or not page.at_rest.is_set()
            ):
                if visit is self.stream.page_visit:
                    await self.stream.view.ask_hover_again()
                return
            page.at_rest.clear()
            page.put_back = self.come_to_rest
            try:
                pointed_at = await self.hover.picture(self._picture_after)
            finally:
                page.rested_at = (await self.stream.view.dress(None)).at
                # What changed meanwhile was painted under the mouse: it is asked for once more.
                self.due_at = time.monotonic()
                page.at_rest.set()
        looks, body = await self.hover.differing(
            look, shown, pointed_at, shown.width / self.size[0]
        )
        if body:
            await self._send_picture({"type": "hover", "y": y, "looks": looks}, body)

    # --- the tab

    async def tell_tab(self) -> None:
        """Send the page's address, title and icon, and when it starts to open another page."""
        stream = self.stream
        stream.meta_changed.set()
        while True:
            await stream.meta_changed.wait()
            stream.meta_changed.clear()
            meta = stream.meta
            tab: dict[str, JsonValue] = {
                "type": "tab",
                "url": meta.url,
                "title": meta.title,
                "favicon": meta.favicon,
            }
            if (said := json.dumps(tab)) != self.said_meta:
                self.said_meta = said
                await self.say(tab)

    async def tell_leaving(self) -> None:
        """Say each time the page starts to open another document."""
        while True:
            await self.stream.leaving.wait()
            self.stream.leaving.clear()
            await self.say({"type": "leaving"})
