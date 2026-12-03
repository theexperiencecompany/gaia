"""The focused tab as Jev drives it over CDP: its scripts, real input, and what the tab reports.

The tab is kept rendering as if focused and reporting its page events; it hears
which tab opened which, when a document finishes parsing, and the requests an
input sets off. Input is real key and mouse events, never Input.insertText, so a
field that listens for keys (an autocomplete, a masked input) gets the value.
"""

from __future__ import annotations

import asyncio
from typing import TypedDict

from browser_use.browser.events import SwitchTabEvent
from browser_use.browser.session import CDPSession
from cdp_use.cdp.input.commands import DispatchKeyEventParameters, DispatchMouseEventParameters
from cdp_use.cdp.network.events import (
    LoadingFailedEvent,
    LoadingFinishedEvent,
    RequestWillBeSentEvent,
)
from cdp_use.cdp.page.events import DomContentEventFiredEvent
from cdp_use.cdp.target.events import TargetCreatedEvent
from cdp_use.cdp.target.types import TargetInfo
from cdp_use.client import CDPClient

from app.constants.browser import BrowserEngine
from app.services.browser.native.driver.cdp import TabUnavailable, bounded, evaluate
from app.services.browser.native.driver.session import GaiaBrowserSession

#: Ctrl on every platform the hosts run (Linux); select-all before text replaces a field.
_CTRL = 2
_SHIFT = 8
_SELECT_ALL: tuple[DispatchKeyEventParameters, ...] = (
    {
        "type": "keyDown",
        "key": "a",
        "code": "KeyA",
        "windowsVirtualKeyCode": 65,
        "modifiers": _CTRL,
        "commands": ["selectAll"],
    },
    {"type": "keyUp", "key": "a", "code": "KeyA", "windowsVirtualKeyCode": 65, "modifiers": _CTRL},
)
_ENTER: tuple[DispatchKeyEventParameters, ...] = (
    {"type": "keyDown", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13, "text": "\r"},
    {"type": "keyUp", "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13, "text": "\r"},
)
#: Where the wheel turns to scroll the page itself: over its main column, inside the viewport.
_WHEEL_X, _WHEEL_Y = 550, 400
#: Request types that stay open by design; a page waiting on one is still quiet.
_STREAMS = frozenset({"EventSource"})
_SESSION_CALL = "the page's CDP session"


class Point(TypedDict):
    """Where on the viewport a press or the wheel lands, in CSS pixels."""

    x: float
    y: float


def _key_events(char: str) -> tuple[DispatchKeyEventParameters, DispatchKeyEventParameters]:
    """Return the key down and up a US keyboard sends for one typed character."""
    down: DispatchKeyEventParameters = {"type": "keyDown", "key": char, "text": char}
    up: DispatchKeyEventParameters = {"type": "keyUp", "key": char}
    if char.isascii() and (char.isalpha() or char.isdigit() or char == " "):
        code = (
            "Space" if char == " " else f"Key{char.upper()}" if char.isalpha() else f"Digit{char}"
        )
        for params in (down, up):
            params["code"] = code
            params["windowsVirtualKeyCode"] = ord(char.upper())
            if char.isupper():
                params["modifiers"] = _SHIFT
    return down, up


class _Requests:
    """The requests one tab started since an input and has not finished, as CDP reports them."""

    def __init__(self, session_id: str, frame_id: str) -> None:
        self._session = session_id
        #: The tab's main frame, whose new document ends every load of the one before.
        self._frame = frame_id
        self._open: set[str] = set()
        self._idle = asyncio.Event()
        self._idle.set()

    @property
    def pending(self) -> bool:
        return bool(self._open)

    def started(self, event: RequestWillBeSentEvent, session_id: str | None) -> None:
        if session_id != self._session or event.get("type") in _STREAMS:
            return
        if event.get("type") == "Document" and event.get("frameId") == self._frame:
            # A new top document: the old one's loads end with it, reported or not, and its
            # own start only after its response.
            self._open = set()
        self._open.add(event["requestId"])
        self._idle.clear()

    def ended(
        self, event: LoadingFinishedEvent | LoadingFailedEvent, session_id: str | None
    ) -> None:
        if session_id == self._session:
            self._open.discard(event["requestId"])
            if not self._open:
                self._idle.set()

    async def idle(self) -> None:
        await self._idle.wait()


class _Openers:
    """Which tab opened which while the tab listened, and the tab the last press was on."""

    def __init__(self) -> None:
        #: (opener, target) for every tab the browser opened.
        self.opened: list[tuple[str, str]] = []
        #: The tab the last press was on, and how many tabs had opened before it.
        self.mark: tuple[str, int] | None = None

    def on_target_created(self, event: TargetCreatedEvent, session_id: str | None) -> None:
        del session_id
        info: TargetInfo = event["targetInfo"]
        opener = info.get("openerId")
        if info["type"] == "page" and opener:
            self.opened.append((opener, info["targetId"]))

    def pressed_on(self, target_id: str) -> None:
        self.mark = (target_id, len(self.opened))

    def opened_by_last_press(self) -> str | None:
        """Return the newest tab the last press opened, once: None when it opened none."""
        if self.mark is None:
            return None
        acting, seen = self.mark
        self.mark = None
        opened = [target for opener, target in self.opened[seen:] if opener == acting]
        return opened[-1] if opened else None


class TabInput:
    """One action's input to the tab, and the requests the tab starts from then on."""

    def __init__(self, session: CDPSession, requests: _Requests, openers: _Openers) -> None:
        self._session = session
        self._requests = requests
        self._openers = openers

    @property
    def requests_pending(self) -> bool:
        return self._requests.pending

    async def requests_idle(self) -> None:
        await self._requests.idle()

    async def press(self, point: Point) -> None:
        """Press and release the left button at point."""
        self._openers.pressed_on(self._session.target_id)
        for event in ("mousePressed", "mouseReleased"):
            await self._mouse(
                {
                    "type": event,
                    "x": point["x"],
                    "y": point["y"],
                    "button": "left",
                    "clickCount": 1,
                }
            )

    async def wheel(self, delta: int, point: Point | None) -> None:
        """Turn the wheel at point, or over the page's main column for the page itself."""
        x, y = (point["x"], point["y"]) if point is not None else (_WHEEL_X, _WHEEL_Y)
        await self._mouse({"type": "mouseWheel", "x": x, "y": y, "deltaX": 0, "deltaY": delta})

    async def type_text(self, text: str) -> None:
        """Replace the focused field's text, one key event per character as a person types."""
        await self._keys(_SELECT_ALL)
        for char in text:
            await self._keys(_ENTER if char == "\n" else _key_events(char))

    async def enter(self) -> None:
        await self._keys(_ENTER)

    async def _keys(self, events: tuple[DispatchKeyEventParameters, ...]) -> None:
        for params in events:
            await bounded(
                self._session.cdp_client.send.Input.dispatchKeyEvent(
                    params=params, session_id=self._session.session_id
                ),
                "Input.dispatchKeyEvent",
            )

    async def _mouse(self, params: DispatchMouseEventParameters) -> None:
        await bounded(
            self._session.cdp_client.send.Input.dispatchMouseEvent(
                params=params, session_id=self._session.session_id
            ),
            "Input.dispatchMouseEvent",
        )


class CdpTab:
    """The focused tab of one Browser-Use session, as Jev observes and drives it."""

    def __init__(self, session: GaiaBrowserSession, engine: BrowserEngine) -> None:
        self._browser = session
        #: The engine under the session, as the host reported it.
        self._engine = engine
        #: Page sessions already told to render as if focused and to report their page's events.
        self._prepared: set[str] = set()
        #: Page session -> the read waiting for its document to finish parsing.
        self._parsing: dict[str, asyncio.Event] = {}
        self._openers = _Openers()

    async def _page(self) -> CDPSession:
        try:
            session = await bounded(
                self._browser.get_or_create_cdp_session(focus=False), _SESSION_CALL
            )
        except ValueError as exc:
            # Browser-Use's own word that the tab it focused is gone (a popup that closed).
            raise TabUnavailable(str(exc)) from exc
        # Again on every call: a reconnect brings a new client, and registering replaces a handler.
        self._listen(session.cdp_client)
        if session.session_id not in self._prepared:
            # A tab behind another (a page that opened a window, a tab the run left)
            # stops producing frames, so requestAnimationFrame never fires and reads
            # that wait for a frame hang. jev-ultrafast keeps its tab focused the same way.
            await bounded(
                session.cdp_client.send.Emulation.setFocusEmulationEnabled(
                    params={"enabled": True}, session_id=session.session_id
                ),
                "Emulation.setFocusEmulationEnabled",
            )
            # The page's events (DOMContentLoaded) reach this connection only once enabled.
            await bounded(
                session.cdp_client.send.Page.enable(session_id=session.session_id), "Page.enable"
            )
            self._prepared.add(session.session_id)
        return session

    def _listen(self, client: CDPClient) -> None:
        """Hear which tab opened which, and each tab's document finishing its parse, on this connection."""
        client.register.Target.targetCreated(self._openers.on_target_created)
        client.register.Page.domContentEventFired(self._on_parsed)

    def _on_parsed(self, event: DomContentEventFiredEvent, session_id: str | None) -> None:
        del event
        waiting = self._parsing.get(session_id) if session_id is not None else None
        if waiting is not None:
            waiting.set()

    async def evaluate(self, expression: str) -> object:
        """Return what expression evaluates to in the tab's page, a promise awaited (cdp.evaluate)."""
        return await evaluate(await self._page(), expression)

    async def parsed(self) -> asyncio.Event:
        """Return what is set once the tab's current document fires DOMContentLoaded from now on."""
        session = await self._page()
        event = self._parsing[session.session_id] = asyncio.Event()
        return event

    async def input(self) -> TabInput:
        """Start one action's input: the requests the tab starts from here on replace the last action's."""
        session = await self._page()
        # Chrome gives a tab's main frame its target's id.
        requests = _Requests(session.session_id, session.target_id)
        # Obscura reports a page's requests only once its navigation is done, never as they
        # finish, so there the read after an input waits on the DOM alone.
        if self._engine is not BrowserEngine.OBSCURA:
            client = session.cdp_client
            client.register.Network.requestWillBeSent(requests.started)
            client.register.Network.loadingFinished(requests.ended)
            client.register.Network.loadingFailed(requests.ended)
        return TabInput(session, requests, self._openers)

    async def follow_new_tab(self) -> bool:
        """Focus the tab the last press opened, as a person would; True when it opened one."""
        opened = self._openers.opened_by_last_press()
        if opened is None:
            return False
        await self._browser.event_bus.dispatch(SwitchTabEvent(target_id=opened))
        return True
