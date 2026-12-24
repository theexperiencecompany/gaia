"""Authenticated screencast and input for a session's focused page.

WS /live/{session_id} is the backend of the live view the user watches and, during a
handoff, drives. It follows the page the agent last brought to the front and streams
"frame" and "cursor" messages; "mouse", "key" and "text" (a phone keyboard's committed
text) come back as CDP input, and "drawn" names the last frame the viewer drew, so only
_FRAMES_IN_FLIGHT are ever on their way and a slow link shows the present. A phone or tablet also sends its "viewport", the size the
page takes while the user holds the browser (page_fit.py), and is sent "fields", where
the page takes typing. The view ends when no page is left.

The session's CdpMux is shared: this viewer borrows it, owns the page session
it attaches so its frames reach nobody else, and never closes it. Acks are
scheduled as tasks, since awaiting a round trip in the mux's read loop deadlocks it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from dataclasses import dataclass, field
import json
from typing import TYPE_CHECKING, Any

from app.browser_host.cdp_mux import (
    CdpCommandError,
    CdpConnectionClosed,
    CdpFrame,
    CdpMux,
    CDPTimeoutError,
    cdp_attach,
    cdp_call,
    cdp_detach,
)
from app.browser_host.page_fit import Viewport
from app.browser_host.pumps import pump_until_first_close
from app.browser_host.typing_fields import TypingField, read_typing_fields
from app.browser_host.viewer_input import PendingInput, ViewerMessage
from app.constants.browser import (
    BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS,
    BROWSER_VIEWPORT_HEIGHT,
    BROWSER_VIEWPORT_WIDTH,
)
from app.constants.log_tags import LogTag
from shared.py.wide_events import log

if TYPE_CHECKING:
    from fastapi import WebSocket

    from app.browser_host.host import AgentPointer, BrowserHost, HostSession

# JPEG, not PNG: a live view is judged on smoothness, and a PNG frame is ~8-10x
# larger (and slower to encode and decode), which is what makes the stream lag.
_SCREENCAST_FORMAT = "jpeg"
_SCREENCAST_QUALITY = 72
# Frames sent and not yet drawn: more only wait in the network's buffers, making the picture older.
_FRAMES_IN_FLIGHT = 2
# The least time between two reads of where the page takes typing.
_FIELDS_READ_INTERVAL_SECONDS = 0.2

_MOUSE_FIELDS = ("x", "y", "button", "buttons", "clickCount", "deltaX", "deltaY", "modifiers")
_KEY_FIELDS = (
    "key",
    "code",
    "text",
    "unmodifiedText",
    "windowsVirtualKeyCode",
    "nativeVirtualKeyCode",
    "autoRepeat",
    "isKeypad",
    "location",
    "modifiers",
)

_SCREENCAST_FRAME_EVENT = "Page.screencastFrame"
_FRAME_NAVIGATED_EVENT = "Page.frameNavigated"
# The main frame's document is parsed: its title and icon can be read.
_DOM_CONTENT_EVENT = "Page.domContentEventFired"
# A page restored from the back/forward cache is already loaded, so it fires no DOMContentLoaded.
_BFCACHE_RESTORE = "BackForwardCacheRestore"
_DETACHED_EVENT = "Target.detachedFromTarget"

#: Ends a viewer's input: what it did before it left comes first.
_LEFT: ViewerMessage = {"type": "left"}


@dataclass(slots=True)
class _PageMeta:
    """Latest url/title/favicon of the streamed page, refreshed on navigation."""

    url: str | None = None
    title: str | None = None
    favicon: str | None = None


class _Frame:
    """One screencast frame plus the page-CSS size it was captured at."""

    __slots__ = ("css_height", "css_width", "data")

    def __init__(self, data: str, css_width: int | None, css_height: int | None) -> None:
        self.data = data
        self.css_width = css_width
        self.css_height = css_height


@dataclass(slots=True)
class _Stream:
    """One attach of the live view to one page: its session and meta."""

    target_id: str
    page_session: str
    meta: _PageMeta = field(default_factory=_PageMeta)
    # Set when the engine lets go of the page (it closed), so the view moves on.
    detached: asyncio.Event = field(default_factory=asyncio.Event)
    # Set when this stream ended to follow another page rather than for the viewer leaving.
    retargeted: bool = False
    # Replaced on each main-frame navigation, so a tab read begun before one is not written after it.
    page_visit: object = field(default_factory=object)
    # Set on each frame, so the page's fields are reread only when it may have changed.
    painted: asyncio.Event = field(default_factory=asyncio.Event)


@dataclass(slots=True)
class _Viewer:
    """What one live view knows of its viewer, kept across the page streams it follows."""

    #: The last pointer it was sent.
    pointer: AgentPointer | None
    #: The size a phone or tablet shows the page at; None on a desktop.
    viewport: Viewport | None = None
    #: The number of the last frame sent, and of the last one it said it drew; None from a
    #: web page older than pacing, which is sent every frame.
    sent: int = 0
    drawn: int | None = None
    #: Set each time it says what it drew.
    drew: asyncio.Event = field(default_factory=asyncio.Event)

    async def ready(self) -> None:
        """Wait until one more frame would not queue behind frames it has yet to draw."""
        while self.drawn is not None and self.sent - self.drawn >= _FRAMES_IN_FLIGHT:
            self.drew.clear()
            await self.drew.wait()


async def run_live_view(host: BrowserHost, session: HostSession, client_ws: WebSocket) -> None:
    """Stream the session's focused page to a live-view client and apply its input."""
    mux = session.mux
    frames: asyncio.Queue[_Frame] = asyncio.Queue(maxsize=1)
    background: set[asyncio.Task[Any]] = set()
    # Taken before any stream opens, so a move while the view connects is sent, not mistaken for the past.
    viewer = _Viewer(session.pointer)
    try:
        while not mux.closed:
            # Taken before the page is chosen, so a move while attaching still retargets.
            focus_moved = session.focus_moved
            target_id = await host.focused_target_id(session)
            if target_id is None:
                break
            stream = await _open_stream(mux, target_id, frames, background)
            try:
                await _serve_stream(client_ws, session, stream, frames, focus_moved, viewer)
            finally:
                await _close_stream(session, stream)
            if not stream.retargeted:
                break
    except CdpConnectionClosed:
        # The session was torn down under the view: nothing is left to show.
        log.set(browser={"live_view_end": "session_closed"})
    finally:
        for task in background:
            task.cancel()
    log.set(browser={"session_id": session.session_id, "operation": "live_view_closed"})
    log.info(f"{LogTag.BROWSER} browser live view closed")


async def _open_stream(
    mux: CdpMux,
    target_id: str,
    frames: asyncio.Queue[_Frame],
    background: set[asyncio.Task[Any]],
) -> _Stream:
    """Attach to one page, owning its session, and start its screencast."""
    holder: list[_Stream] = []

    def sink(frame: CdpFrame) -> None:
        # Events can arrive before the attach returns; none of them are frames yet.
        if holder:
            _route_event(mux, holder[0], frames, background, frame)

    page_session = await cdp_attach(
        mux, target_id, sink, timeout=BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS
    )
    stream = _Stream(target_id=target_id, page_session=page_session)
    holder.append(stream)
    await cdp_call(mux, "Page.enable", session_id=page_session)
    await _refresh_meta(mux, stream)
    # Capped at the agent viewport, so frames are 1:1 with the page and takeover input maps exactly.
    await _start_screencast(mux, page_session, BROWSER_VIEWPORT_WIDTH, BROWSER_VIEWPORT_HEIGHT)
    return stream


async def _serve_stream(
    client_ws: WebSocket,
    session: HostSession,
    stream: _Stream,
    frames: asyncio.Queue[_Frame],
    focus_moved: asyncio.Event,
    viewer: _Viewer,
) -> None:
    mux = session.mux
    if viewer.viewport is not None:
        await _fit_screen(session, stream, viewer.viewport)
    await pump_until_first_close(
        _send_frames(client_ws, frames, stream.meta, viewer),
        _take_input(session, client_ws, stream, viewer),
        mux.wait_closed(),
        _follow_focus(stream, focus_moved),
        _send_pointer(client_ws, session, viewer),
        _send_fields(client_ws, mux, stream, viewer),
        sockets=(client_ws,),
    )


async def _send_pointer(client_ws: WebSocket, session: HostSession, viewer: _Viewer) -> None:
    """Send each move of the agent's pointer after the last one delivered, so a late viewer is not shown a stale one."""
    while True:
        # Taken before the read, so a move between the read and the wait still wakes this.
        moved = session.pointer_moved
        pointer = session.pointer
        if pointer is not None and pointer is not viewer.pointer:
            clicks_before = viewer.pointer.clicks if viewer.pointer else 0
            await client_ws.send_text(
                json.dumps(
                    {
                        "type": "cursor",
                        "x": pointer.x,
                        "y": pointer.y,
                        "clicks": pointer.clicks,
                        "pressed": pointer.clicks > clicks_before,
                    }
                )
            )
            viewer.pointer = pointer
        await moved.wait()


async def _send_fields(client_ws: WebSocket, mux: CdpMux, stream: _Stream, viewer: _Viewer) -> None:
    """Send a phone or tablet where the page takes typing, each time that changes."""
    sent: list[TypingField] | None = None
    while True:
        await stream.painted.wait()
        stream.painted.clear()
        if viewer.viewport is None:
            continue
        try:
            fields = await read_typing_fields(mux, stream.page_session)
        except (CDPTimeoutError, CdpCommandError) as exc:
            # The page is between documents; its next frame rereads it.
            log.warning(
                f"{LogTag.BROWSER} Could not read where the live page takes typing",
                error_type=type(exc).__name__,
            )
            continue
        if fields != sent:
            sent = fields
            await client_ws.send_text(
                json.dumps({"type": "fields", "fields": [f.model_dump() for f in fields]})
            )
        await asyncio.sleep(_FIELDS_READ_INTERVAL_SECONDS)


async def _follow_focus(stream: _Stream, focus_moved: asyncio.Event) -> None:
    """Return, marking the stream retargeted, once the agent moves tabs or the page closes."""
    waits = [
        asyncio.ensure_future(focus_moved.wait()),
        asyncio.ensure_future(stream.detached.wait()),
    ]
    try:
        await asyncio.wait(waits, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for wait in waits:
            wait.cancel()
    stream.retargeted = True


async def _close_stream(session: HostSession, stream: _Stream) -> None:
    """Stop the page's screencast and let go of it at its own size, unless it or the connection is already gone."""
    mux = session.mux
    if mux.closed or stream.detached.is_set():
        session.fit.forget(stream.page_session)
        return
    try:
        await session.fit.leave(stream.page_session)
        await cdp_call(
            mux,
            "Page.stopScreencast",
            session_id=stream.page_session,
            timeout=BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS,
        )
        await cdp_detach(mux, stream.page_session, timeout=BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS)
    except (CDPTimeoutError, CdpCommandError, CdpConnectionClosed) as exc:
        # The page is closing under us or the engine is wedged; the session's own teardown frees it.
        log.warning(
            f"{LogTag.BROWSER} browser live view left its page attached",
            error_type=type(exc).__name__,
        )


def _route_event(
    mux: CdpMux,
    stream: _Stream,
    frames: asyncio.Queue[_Frame],
    background: set[asyncio.Task[Any]],
    frame: CdpFrame,
) -> None:
    """Handle one event on the viewer's own page session, never blocking the read loop."""
    method = frame.get("method")
    params: dict[str, Any] = frame.get("params") or {}
    if method == _SCREENCAST_FRAME_EVENT:
        _on_screencast_frame(mux, stream, frames, background, params)
    elif method == _FRAME_NAVIGATED_EVENT and params.get("frame", {}).get("parentId") is None:
        # The new page's frames can arrive before its title is parsed; they must not name the old page.
        stream.page_visit = object()
        stream.meta.url = params.get("frame", {}).get("url", stream.meta.url)
        if params.get("type") == _BFCACHE_RESTORE:
            _spawn(background, _refresh_meta(mux, stream))
    elif method == _DOM_CONTENT_EVENT:
        _spawn(background, _refresh_meta(mux, stream))
    elif method == _DETACHED_EVENT:
        stream.detached.set()


def _on_screencast_frame(
    mux: CdpMux,
    stream: _Stream,
    frames: asyncio.Queue[_Frame],
    background: set[asyncio.Task[Any]],
    params: dict[str, Any],
) -> None:
    _spawn(
        background,
        cdp_call(
            mux,
            "Page.screencastFrameAck",
            {"sessionId": params["sessionId"]},
            session_id=stream.page_session,
        ),
    )
    # deviceWidth/Height are the page's CSS size, the space Input.dispatchMouseEvent
    # expects; the bitmap may be downscaled, so viewers scale their pointer math by them.
    frame_meta: dict[str, Any] = params.get("metadata") or {}
    stream.painted.set()
    frame = _Frame(params["data"], frame_meta.get("deviceWidth"), frame_meta.get("deviceHeight"))
    # Only the newest waits: a page that then goes still sends no other to correct an old one.
    if frames.full():
        frames.get_nowait()
    frames.put_nowait(frame)


def _spawn(background: set[asyncio.Task[Any]], coro: Coroutine[object, object, object]) -> None:
    task = asyncio.ensure_future(coro)
    background.add(task)
    task.add_done_callback(background.discard)


# Read in the document, not via Target.getTargetInfo: the browser process can still
# answer an empty url for a commit the renderer has already painted. Icon: largest declared, else /favicon.ico.
_PAGE_META_JS = """(() => {
  const links = [...document.querySelectorAll('link[rel~="icon" i]')];
  const score = (l) => {
    const s = (l.getAttribute('sizes') || '').match(/\\d+/);
    return s ? parseInt(s[0], 10) : 0;
  };
  const best = links.sort((a, b) => score(b) - score(a))[0];
  const href = best && best.getAttribute('href');
  let favicon = null;
  try {
    favicon = new URL(href || '/favicon.ico', document.baseURI).href;
  } catch (e) {}
  return {url: location.href, title: document.title, favicon};
})()"""


async def _refresh_meta(mux: CdpMux, stream: _Stream) -> None:
    """Reread the tab from the page the frames show, keeping the last one when the page will not answer.

    A page mid-navigation (or blocking evaluation) is reread at its next
    DOMContentLoaded; its address meanwhile follows Page.frameNavigated.
    """
    page_visit = stream.page_visit
    try:
        result = await cdp_call(
            mux,
            "Runtime.evaluate",
            {"expression": _PAGE_META_JS, "returnByValue": True},
            session_id=stream.page_session,
        )
    except (CDPTimeoutError, CdpCommandError) as exc:
        log.warning(
            f"{LogTag.BROWSER} Could not read the live page's tab", error_type=type(exc).__name__
        )
        return
    value = result.get("result", {}).get("value")
    if not isinstance(value, dict) or stream.page_visit is not page_visit:
        return
    stream.meta.url = _text(value.get("url"))
    stream.meta.title = _text(value.get("title"))
    stream.meta.favicon = _text(value.get("favicon"))


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


async def _start_screencast(
    mux: CdpMux, page_session: str, max_width: int, max_height: int
) -> None:
    params: dict[str, Any] = {
        "format": _SCREENCAST_FORMAT,
        "quality": _SCREENCAST_QUALITY,
        "maxWidth": max_width,
        "maxHeight": max_height,
    }
    await cdp_call(mux, "Page.startScreencast", params, session_id=page_session)


async def _send_frames(
    client_ws: WebSocket, frames: asyncio.Queue[_Frame], meta: _PageMeta, viewer: _Viewer
) -> None:
    while True:
        # Before the frame is taken, so the one sent is the newest there is by then.
        await viewer.ready()
        frame = await frames.get()
        viewer.sent += 1
        await client_ws.send_text(
            json.dumps(
                {
                    "type": "frame",
                    "seq": viewer.sent,
                    "data": frame.data,
                    "format": _SCREENCAST_FORMAT,
                    "url": meta.url,
                    "title": meta.title,
                    "favicon": meta.favicon,
                    "cssWidth": frame.css_width,
                    "cssHeight": frame.css_height,
                }
            )
        )


async def _fit_screen(session: HostSession, stream: _Stream, viewport: Viewport) -> None:
    """Size the page to the viewer's screen while the user holds the browser, streaming it whole."""
    # Newer Chromes refuse to start a screencast that is running, to change its size included.
    await cdp_call(session.mux, "Page.stopScreencast", session_id=stream.page_session)
    await _start_screencast(
        session.mux,
        stream.page_session,
        max(viewport.width, BROWSER_VIEWPORT_WIDTH),
        max(viewport.height, BROWSER_VIEWPORT_HEIGHT),
    )
    await session.fit.ask(stream.page_session, viewport)
    stream.painted.set()


async def _replace_field_text(mux: CdpMux, page_session: str) -> None:
    """Select all the focused field holds, so the text inserted next replaces it."""
    for event in ({"type": "rawKeyDown", "commands": ["selectAll"]}, {"type": "keyUp"}):
        await cdp_call(mux, "Input.dispatchKeyEvent", event, session_id=page_session)


async def _take_input(
    session: HostSession, client_ws: WebSocket, stream: _Stream, viewer: _Viewer
) -> None:
    """Read the viewer's messages as they come, applying its input to the page at the page's own pace."""
    pending = PendingInput()
    applying = asyncio.ensure_future(_apply_input(session, stream, viewer, pending))
    reading = asyncio.ensure_future(_read_viewer(client_ws, viewer, pending))
    try:
        await asyncio.wait((applying, reading), return_when=asyncio.FIRST_COMPLETED)
        if not applying.done():
            # The viewer left: what it did before leaving still reaches the page.
            pending.add(_LEFT)
        await applying
        await reading
    finally:
        applying.cancel()
        reading.cancel()
        await asyncio.gather(applying, reading, return_exceptions=True)


async def _read_viewer(client_ws: WebSocket, viewer: _Viewer, pending: PendingInput) -> None:
    while True:
        message: ViewerMessage = json.loads(await client_ws.receive_text())
        if message.get("type") == "drawn":
            viewer.drawn = message["seq"]
            viewer.drew.set()
        else:
            pending.add(message)


async def _apply_input(
    session: HostSession, stream: _Stream, viewer: _Viewer, pending: PendingInput
) -> None:
    mux, page_session = session.mux, stream.page_session
    while (message := await pending.take()) is not _LEFT:
        kind = message.get("type")
        if kind == "mouse":
            await cdp_call(
                mux,
                "Input.dispatchMouseEvent",
                _mouse_params(message),
                session_id=page_session,
            )
        elif kind == "key":
            await cdp_call(
                mux,
                "Input.dispatchKeyEvent",
                _key_params(message),
                session_id=page_session,
            )
        elif kind == "text":
            # A phone's soft keyboard yields committed text, not key presses.
            if message.get("replace"):
                await _replace_field_text(mux, page_session)
            await cdp_call(
                mux,
                "Input.insertText",
                {"text": message["text"]},
                session_id=page_session,
            )
        elif kind == "viewport":
            viewer.viewport = Viewport.model_validate(message)
            await _fit_screen(session, stream, viewer.viewport)


def _mouse_params(message: dict[str, Any]) -> dict[str, Any]:
    params: dict[str, Any] = {"type": message["event"]}
    for field_name in _MOUSE_FIELDS:
        if field_name in message:
            params[field_name] = message[field_name]
    return params


def _key_params(message: dict[str, Any]) -> dict[str, Any]:
    params: dict[str, Any] = {"type": message["event"]}
    for field_name in _KEY_FIELDS:
        if field_name in message:
            params[field_name] = message[field_name]
    return params
