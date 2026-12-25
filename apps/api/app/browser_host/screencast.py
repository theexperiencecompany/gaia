"""Authenticated screencast and input for a session's focused page.

WS /live/{session_id} is the backend of the live view the user watches and, during a
handoff, drives. It follows the page in front and streams
"frame" messages, and what viewer_notices.py tells besides; what the viewer does comes back
as CDP input (viewer_input.py). It says which frame it last drew, which
sets how fast it is sent more (live_pace.py). A phone or tablet also gives its size, which the
page takes while the user uses it from there (page_fit.py). The view ends when no page is left.

The session's CdpMux is shared: this viewer borrows it, owns the page session
it attaches so its frames reach nobody else, and never closes it. Acks are
scheduled as tasks, since awaiting a round trip in the mux's read loop deadlocks it.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import Coroutine
import io
import json
import math
import time
from typing import TYPE_CHECKING, Any

from PIL import Image
from pydantic import ValidationError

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
from app.browser_host.live_page import LivePage
from app.browser_host.live_stream import SETTLE_SECONDS, Frame, Stream, Viewer
from app.browser_host.native_controls import pick
from app.browser_host.page_fit import Viewport
from app.browser_host.pasting import taken_by_page
from app.browser_host.pumps import first_set, pump_until_first_close
from app.browser_host.viewer_input import (
    VIEWER_MESSAGE,
    AnswerMessage,
    DrawnMessage,
    KeyMessage,
    MouseMessage,
    PendingInput,
    PickMessage,
    TextMessage,
    ViewerInput,
    ViewportMessage,
    without_engine_paste,
)
from app.browser_host.viewer_notices import send_places, send_pointer, send_questions, send_shape
from app.constants.browser import (
    BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS,
    BROWSER_VIEWPORT_HEIGHT,
    BROWSER_VIEWPORT_WIDTH,
)
from app.constants.log_tags import LogTag
from app.utils.background_tasks import spawn_background_task
from shared.py.wide_events import log

if TYPE_CHECKING:
    from fastapi import WebSocket

    from app.browser_host.host import BrowserHost, HostSession

# JPEG, not PNG: a live view is judged on smoothness, and a PNG frame is ~8-10x
# larger (and slower to encode and decode), which is what makes the stream lag.
_SCREENCAST_FORMAT = "jpeg"
_SCREENCAST_QUALITY = 72
# At twice the scale a still this compressed reads better than a stream frame, for about its bytes.
_STILL_QUALITY = 35
# A page too busy to give a still in this time is shown as it streamed.
_STILL_TIMEOUT_SECONDS = 0.5
# How far a still may round from the size asked of it; further, it is of another size.
_STILL_SLACK_PIXELS = 2
# A still slower than this means a busy host, whose frames come slowly too: stills taken between
# them would freeze the page they make look at rest.
_QUICK_STILL_SECONDS = 0.2
# So a page there must rest this many times longer than its last still took before the next.
_REST_PER_STILL = 5
# But one still in this long is always worth trying: a blinking cursor never lets its page rest.
_RETRY_STILL_SECONDS = 5
# Taking a still makes the engine stream the page again, changed or not, within this long of it.
_ECHO_SECONDS = 0.1
# What the page paints this soon after an input answers it: shown at once, and sharpened only at rest.
_ANSWER_SECONDS = 1

_SCREENCAST_FRAME_EVENT = "Page.screencastFrame"
_FRAME_NAVIGATED_EVENT = "Page.frameNavigated"
# The main frame's document is parsed: its title and icon can be read.
_DOM_CONTENT_EVENT = "Page.domContentEventFired"
# A page restored from the back/forward cache is already loaded, so it fires no DOMContentLoaded.
_BFCACHE_RESTORE = "BackForwardCacheRestore"
# The page opens another: a link to a new tab, or a sign-in popup.
_WINDOW_OPEN_EVENT = "Page.windowOpen"
_DETACHED_EVENT = "Target.detachedFromTarget"


async def run_live_view(host: BrowserHost, session: HostSession, client_ws: WebSocket) -> None:
    """Stream the session's focused page to a live-view client and apply its input."""
    mux = session.mux
    frames: asyncio.Queue[Frame] = asyncio.Queue(maxsize=1)
    background: set[asyncio.Task[Any]] = set()
    # Taken before any stream opens, so a move while the view connects is sent, not mistaken for the past.
    viewer = Viewer(session.pointer)
    try:
        while not mux.closed:
            # Taken before the page is chosen, so a move while attaching still retargets.
            focus_moved = session.focus_moved
            target_id = await host.focused_target_id(session)
            if target_id is None:
                break
            if session.questions.on(target_id) is not None:
                # Chrome shows nothing of a page that waits on an answer to a view that opens now.
                if not await _until_answered(client_ws, session, target_id, viewer):
                    break
                continue
            stream = await _open_stream(host, session, target_id, frames, background)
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


async def _until_answered(
    client_ws: WebSocket, session: HostSession, target_id: str, viewer: Viewer
) -> bool:
    """Ask the viewer what the page waits on before showing it; False when it left without an answer."""
    unseen = PendingInput()
    await pump_until_first_close(
        send_questions(client_ws, session, target_id, viewer),
        _read_viewer(client_ws, session, target_id, viewer, unseen),
        session.questions.until_answered(target_id),
        session.mux.wait_closed(),
        sockets=(client_ws,),
    )
    # Its screen's size still counts; what it did to a page it could not see does not.
    while len(unseen):
        said = await unseen.take()
        if isinstance(said, ViewportMessage):
            viewer.viewport = said
    return session.questions.on(target_id) is None


async def _open_stream(
    host: BrowserHost,
    session: HostSession,
    target_id: str,
    frames: asyncio.Queue[Frame],
    background: set[asyncio.Task[Any]],
) -> Stream:
    """Attach to one page, owning its session, and start its screencast."""
    mux = session.mux
    # Before the view attaches, so the page can ask nothing the host did not hear.
    await session.questions.watch(target_id)
    others = {page.target_id for page in await host.pages(session)}
    holder: list[Stream] = []

    def sink(frame: CdpFrame) -> None:
        # Events can arrive before the attach returns; none of them are frames yet.
        if not holder:
            return
        if frame.get("method") == _WINDOW_OPEN_EVENT:
            if session.fit.user_holds:
                _spawn(background, host.follow_opened(session, target_id, others))
            return
        _route_event(session, holder[0], frames, background, frame)

    page_session = await cdp_attach(
        mux, target_id, sink, timeout=BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS
    )
    page = session.live_pages.setdefault(target_id, LivePage())
    stream = Stream(target_id=target_id, page_session=page_session, page=page)
    holder.append(stream)
    await cdp_call(mux, "Page.enable", session_id=page_session)
    await _refresh_meta(mux, stream)
    # Capped at the agent viewport, so frames are 1:1 with the page and takeover input maps exactly.
    await _start_screencast(mux, page_session, BROWSER_VIEWPORT_WIDTH, BROWSER_VIEWPORT_HEIGHT)
    return stream


async def _serve_stream(
    client_ws: WebSocket,
    session: HostSession,
    stream: Stream,
    frames: asyncio.Queue[Frame],
    focus_moved: asyncio.Event,
    viewer: Viewer,
) -> None:
    mux = session.mux
    if viewer.viewport is not None:
        await _fit_screen(session, stream, viewer.viewport)
    await pump_until_first_close(
        _send_frames(client_ws, session, stream, frames, viewer),
        _take_input(session, client_ws, stream, viewer),
        mux.wait_closed(),
        _follow_focus(stream, focus_moved),
        send_pointer(client_ws, session, viewer),
        send_shape(client_ws, session, stream, viewer),
        send_questions(client_ws, session, stream.target_id, viewer),
        send_places(client_ws, session, stream, viewer),
        sockets=(client_ws,),
    )


async def _follow_focus(stream: Stream, focus_moved: asyncio.Event) -> None:
    """Return, marking the stream retargeted, once another page comes to the front or this one closes."""
    await first_set(focus_moved, stream.detached)
    stream.retargeted = True


async def _close_stream(session: HostSession, stream: Stream) -> None:
    """Let go of the page, or have it let go of once it can be: one that waits on an answer takes nothing else."""
    if session.questions.on(stream.target_id) is not None:
        spawn_background_task(_let_go_once_answered(session, stream))
        return
    await _let_go(session, stream)


async def _let_go_once_answered(session: HostSession, stream: Stream) -> None:
    await pump_until_first_close(
        session.questions.until_answered(stream.target_id), session.mux.wait_closed()
    )
    await _let_go(session, stream)


async def _let_go(session: HostSession, stream: Stream) -> None:
    """Stop the page's screencast and leave it at its own size, unless it or the connection is already gone."""
    mux = session.mux
    if mux.closed or stream.detached.is_set():
        session.fit.forget(stream.page_session, stream.target_id)
        return
    page_session, budget = stream.page_session, BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS
    # Each on its own: a page that keeps its size is still let go, or it streams to nobody.
    for letting_go in (
        session.fit.leave(page_session, stream.target_id),
        cdp_call(mux, "Page.stopScreencast", session_id=page_session, timeout=budget),
        cdp_detach(mux, page_session, timeout=budget),
    ):
        try:
            await letting_go
        except (CDPTimeoutError, CdpCommandError, CdpConnectionClosed) as exc:
            # The page is closing under us or the engine is wedged; the session's own teardown frees it.
            log.warning(
                f"{LogTag.BROWSER} browser live view left its page attached",
                error_type=type(exc).__name__,
            )
    # The size a viewer gave a page ends with its session.
    session.fit.forget(page_session, stream.target_id)


def _route_event(
    session: HostSession,
    stream: Stream,
    frames: asyncio.Queue[Frame],
    background: set[asyncio.Task[Any]],
    frame: CdpFrame,
) -> None:
    """Handle one event on the viewer's own page session, never blocking the read loop."""
    mux = session.mux
    method = frame.get("method")
    params: dict[str, Any] = frame.get("params") or {}
    if method == _SCREENCAST_FRAME_EVENT:
        _on_screencast_frame(session, stream, frames, background, params)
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
    session: HostSession,
    stream: Stream,
    frames: asyncio.Queue[Frame],
    background: set[asyncio.Task[Any]],
    params: dict[str, Any],
) -> None:
    _spawn(
        background,
        cdp_call(
            session.mux,
            "Page.screencastFrameAck",
            {"sessionId": params["sessionId"]},
            session_id=stream.page_session,
        ),
    )
    # deviceWidth/Height are the page's CSS size, the space Input.dispatchMouseEvent
    # expects; the bitmap may be downscaled, so viewers scale their pointer math by them.
    frame_meta: dict[str, Any] = params.get("metadata") or {}
    css_width = frame_meta.get("deviceWidth")
    finer = _finer_screen(session, stream)
    if finer and css_width == round(finer.width * finer.scale):
        # A still's own surface, which the engine sometimes streams: its width is not the page's.
        return
    now = time.monotonic()
    page = stream.page
    in_doubt = now < page.echoes_until
    if in_doubt:
        if stream.echoes_of != page.still:
            # The page changed, so the frames its last still set off are pictures of what it was.
            stream.echoes_of = page.still
            stream.echoes.clear()
        if params["data"] in stream.echoes:
            return
        stream.echoes.add(params["data"])
    stream.painted.set()
    stream.under_mouse.set()
    after_rest = stream.rested(now) and now >= page.answering_until
    stream.painted_at = now
    frame = Frame(params["data"], css_width, frame_meta.get("deviceHeight"), after_rest, in_doubt)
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


async def _refresh_meta(mux: CdpMux, stream: Stream) -> None:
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


async def _next_frame(frames: asyncio.Queue[Frame], within: float | None) -> Frame | None:
    """Return the next frame, or None when none comes in time; within None waits for good."""
    try:
        return await asyncio.wait_for(frames.get(), within)
    except TimeoutError:
        return None


async def _send_frames(
    client_ws: WebSocket,
    session: HostSession,
    stream: Stream,
    frames: asyncio.Queue[Frame],
    viewer: Viewer,
) -> None:
    """Show the page: fast frames while it moves, a sharp still when it rests on a finer screen."""
    meta = stream.meta
    # pragma: no mutate start — any falsy start is not moving, and no picture is an empty one
    moving = False
    showing: str | None = None
    # pragma: no mutate end
    #: A frame that may only be an echo, kept for a page that then gives no still to tell by.
    doubted: Frame | None = None
    while True:
        # Before the frame is taken, so the one sent is the newest there is by then.
        await viewer.pace.ready()
        settling = doubted is not None or (moving and _finer_screen(session, stream) is not None)
        frame = await _next_frame(frames, stream.rests_after if settling else None)
        if frame is not None and frame.in_doubt:
            doubted = frame
            continue
        moving = frame is not None and not frame.after_rest
        frame, doubted = frame or doubted, None
        # Read after the wait: the page may have been sized to the phone, or given back, meanwhile.
        finer = _finer_screen(session, stream)
        if finer and not moving:
            try:
                async with stream.page.free:
                    frame = await _still(session.mux, stream, finer) or frame
            except _StillOutOfDate:
                # Nothing else may ever repaint a page at rest: it is taken again once it has rested as long.
                moving = True
        if frame is None or frame.data == showing:
            continue
        showing = frame.data
        seq = viewer.pace.send()
        await client_ws.send_text(
            json.dumps(
                {
                    "type": "frame",
                    "seq": seq,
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


def _finer_screen(session: HostSession, stream: Stream) -> Viewport | None:
    """Return the size the page is held at when its viewer's screen draws finer than the stream."""
    fitted = session.fit.applied(stream.target_id)
    return fitted if fitted is not None and fitted.scale > 1 else None


class _StillOutOfDate(Exception):
    """The engine gave a still of the size the page had before its viewer's screen changed."""


async def _still(mux: CdpMux, stream: Stream, fitted: Viewport) -> Frame | None:
    """Take the page as it is now, at its viewer's own scale; None when it gives none in time.

    One another viewer took since this one was last shown a change is this one's too.
    """
    page = stream.page
    if page.sharp is not None and page.sharp[1] == fitted and page.sharp[2] > stream.painted_at:
        return Frame(page.sharp[0], fitted.width, fitted.height)
    asked_at = time.monotonic()
    page.echoes_until = math.inf
    # Given up on, by a viewer who left too, it sets off nothing the page's other viewers should doubt.
    echoes_until = -math.inf
    try:
        still = await cdp_call(
            mux,
            "Page.captureScreenshot",
            {"format": _SCREENCAST_FORMAT, "quality": _STILL_QUALITY},
            session_id=stream.page_session,
            timeout=_STILL_TIMEOUT_SECONDS,
        )
        echoes_until = time.monotonic() + _ECHO_SECONDS
    except (CDPTimeoutError, CdpCommandError) as exc:
        # Busy or between documents: what it streamed stands, and its next frame tries again.
        log.warning(
            f"{LogTag.BROWSER} Could not sharpen the live page", error_type=type(exc).__name__
        )
        return None
    finally:
        now = time.monotonic()
        page.echoes_until = echoes_until
        took = now - asked_at
        quick = took <= _QUICK_STILL_SECONDS
        stream.rests_after = SETTLE_SECONDS if quick else _REST_PER_STILL * took
        stream.hurries_from = now + _RETRY_STILL_SECONDS
    page.still = still["data"]
    # Its header alone says its size.
    with Image.open(io.BytesIO(base64.b64decode(still["data"]))) as picture:
        width, height = picture.size
    off_width = abs(width - fitted.width * fitted.scale)
    off_height = abs(height - fitted.height * fitted.scale)
    if max(off_width, off_height) > _STILL_SLACK_PIXELS:
        raise _StillOutOfDate
    page.sharp = (still["data"], fitted, asked_at)
    return Frame(still["data"], fitted.width, fitted.height)


async def _fit_screen(session: HostSession, stream: Stream, viewport: Viewport) -> None:
    """Size the page to the viewer's screen while the user holds the browser, streaming it whole."""
    # Before the stream starts over: a size changed right after a start can lose its only picture.
    await session.fit.ask(stream.page_session, stream.target_id, viewport)
    # Newer Chromes refuse to start a screencast that is running, to change its size included.
    await cdp_call(session.mux, "Page.stopScreencast", session_id=stream.page_session)
    await _start_screencast(
        session.mux,
        stream.page_session,
        max(viewport.width, BROWSER_VIEWPORT_WIDTH),
        max(viewport.height, BROWSER_VIEWPORT_HEIGHT),
    )
    stream.painted.set()


async def _give_text(mux: CdpMux, page_session: str, message: TextMessage) -> None:
    """Put in text the viewer's device gave whole, unless the page takes it itself."""
    text, pasted = message.text, message.paste
    if (pasted or len(text) > 1) and await taken_by_page(mux, page_session, text, pasted=pasted):
        return
    if message.replace:
        await _replace_field_text(mux, page_session)
    # Not key presses: a phone's keyboard gives none.
    await cdp_call(mux, "Input.insertText", {"text": text}, session_id=page_session)


async def _replace_field_text(mux: CdpMux, page_session: str) -> None:
    """Select all the focused field holds, so the text inserted next replaces it."""
    for event in ({"type": "rawKeyDown", "commands": ["selectAll"]}, {"type": "keyUp"}):
        await cdp_call(mux, "Input.dispatchKeyEvent", event, session_id=page_session)


async def _take_input(
    session: HostSession, client_ws: WebSocket, stream: Stream, viewer: Viewer
) -> None:
    """Read the viewer's messages as they come, applying its input to the page at the page's own pace."""
    pending = PendingInput()
    applying = asyncio.ensure_future(_apply_input(session, stream, viewer, pending))
    reading = asyncio.ensure_future(
        _read_viewer(client_ws, session, stream.target_id, viewer, pending)
    )
    try:
        await asyncio.wait((applying, reading), return_when=asyncio.FIRST_COMPLETED)
        if not applying.done():
            # What the viewer did before leaving still reaches the page, unless GAIA has it back.
            pending.leave()
        await applying
        await reading
    finally:
        applying.cancel()
        reading.cancel()


async def _read_viewer(
    client_ws: WebSocket,
    session: HostSession,
    target_id: str,
    viewer: Viewer,
    pending: PendingInput,
) -> None:
    while True:
        try:
            message = VIEWER_MESSAGE.validate_json(await client_ws.receive_text())
        except ValidationError as exc:
            # A newer web page may say more than this host reads: the rest of what it says still counts.
            log.warning(
                f"{LogTag.BROWSER} Could not read a live viewer's message",
                error_type=exc.errors()[0]["type"],
            )
            continue
        if isinstance(message, DrawnMessage):
            viewer.pace.heard(message.seq)
        elif isinstance(message, AnswerMessage):
            # Never queued: the click that opened the question holds the queue until it is answered.
            if session.fit.user_holds:
                await session.questions.answer(
                    target_id, message.number, accept=message.accept, text=message.text
                )
        elif (allowed := without_engine_paste(message)) is not None:
            pending.add(allowed)


async def _apply_input(
    session: HostSession, stream: Stream, viewer: Viewer, pending: PendingInput
) -> None:
    was_held = False
    while (message := await pending.take()) is not None:
        if isinstance(message, ViewportMessage):
            # Not while holding the page: what its other viewers do behind the question would wait and then land.
            await session.questions.until_answered(stream.target_id)
        async with stream.page.free:
            held = session.fit.user_holds
            if pending.left and was_held and not held:
                return
            was_held = held
            if session.questions.on(stream.target_id) is not None:
                # It is in front of the page: what is done to the page behind it goes nowhere, but a size still counts.
                if isinstance(message, ViewportMessage):
                    pending.add(message)
                continue
            await _apply_until_asked(session, stream, viewer, message)


async def _apply_until_asked(
    session: HostSession, stream: Stream, viewer: Viewer, message: ViewerInput
) -> None:
    """Apply one input; one that opens a question is let go of, since Chrome answers it only after the user does."""
    applying = asyncio.ensure_future(_apply(session, stream, viewer, message))
    asked = asyncio.ensure_future(session.questions.until_asked(stream.target_id))
    try:
        await asyncio.wait((applying, asked), return_when=asyncio.FIRST_COMPLETED)
        if applying.done():
            await applying
    finally:
        applying.cancel()
        asked.cancel()


async def _apply(
    session: HostSession, stream: Stream, viewer: Viewer, message: ViewerInput
) -> None:
    mux, page_session = session.mux, stream.page_session
    # What the page paints now answers the viewer, so none of it is taken for an echo or held for a still.
    stream.page.echoes_until = -math.inf
    if isinstance(message, ViewportMessage):
        viewer.viewport = message
        await _fit_screen(session, stream, message)
        return
    stream.page.answering_until = time.monotonic() + _ANSWER_SECONDS
    if isinstance(message, MouseMessage):
        await cdp_call(
            mux, "Input.dispatchMouseEvent", message.cdp_params(), session_id=page_session
        )
        if viewer.viewport is None:
            viewer.mouse = (message.x, message.y)
            stream.under_mouse.set()
    elif isinstance(message, KeyMessage):
        await cdp_call(mux, "Input.dispatchKeyEvent", message.cdp_params(), session_id=page_session)
    elif isinstance(message, PickMessage):
        if session.fit.user_holds:
            await pick(mux, stream.target_id, page_session, message.id, message.choice)
            # A choice the page's own picture may not show changed (a colour behind a label) is read back.
            stream.painted.set()
    else:
        await _give_text(mux, page_session, message)
    # After it, since it was aimed at the page as it was; never between a press and its release.
    if not isinstance(message, MouseMessage) or message.event in ("mouseReleased", "mouseWheel"):
        await session.fit.used_by(page_session, stream.target_id)
