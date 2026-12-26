"""Authenticated live view and input for a session's focused page.

WS /live/{session_id} is the backend of the live view the user watches and, during a
handoff, drives. It follows the page in front and has the engine push each picture of it;
live_screen.py decides what of them the viewer is sent, and viewer_notices.py tells the rest.
What the viewer does comes back as CDP input (viewer_input.py). It says which picture it last
drew, which sets how fast it is sent more (live_pace.py), and how large and sharp its screen
shows the page, which the page takes while the user holds the browser (page_fit.py). The view
ends when no page is left.

The session's CdpMux is shared: this viewer borrows it, owns the page session
it attaches so its frames reach nobody else, and never closes it. Acks are
scheduled as tasks, since awaiting a round trip in the mux's read loop deadlocks it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
import time
from typing import TYPE_CHECKING, Any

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
from app.browser_host.live_pictures import quality_at
from app.browser_host.live_screen import PAGE_TROUBLE, LiveScreen
from app.browser_host.live_stream import Frame, Stream, Viewer
from app.browser_host.native_controls import pick
from app.browser_host.page_fit import Viewport
from app.browser_host.page_view import PageScriptError, PageView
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
    ScrollMessage,
    TextMessage,
    ViewerInput,
    ViewportMessage,
    without_engine_paste,
)
from app.browser_host.viewer_notices import send_pointer, send_questions
from app.constants.browser import (
    BROWSER_FIT_MAX_PX,
    BROWSER_FIT_MAX_SCALE,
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

# JPEG, not PNG: a picture is ~8-10x larger as one, and slower to encode and decode.
_SCREENCAST_FORMAT = "jpeg"
#: No page is painted larger, so none is ever pushed shrunk.
_LARGEST_PICTURE = round(BROWSER_FIT_MAX_PX * BROWSER_FIT_MAX_SCALE)
#: How often, and how far apart, the engine is asked to push pictures of a page changing documents.
_START_TRIES = 20
_START_AGAIN_SECONDS = 0.1
_BACKSPACE = {"key": "Backspace", "code": "Backspace", "windowsVirtualKeyCode": 8}

_SCREENCAST_FRAME_EVENT = "Page.screencastFrame"
_FRAME_NAVIGATED_EVENT = "Page.frameNavigated"
_NAVIGATION_REQUESTED_EVENT = "Page.frameRequestedNavigation"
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
            stream = await _open_stream(host, session, target_id, background)
            try:
                await _serve_stream(client_ws, session, stream, focus_moved, viewer)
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
        _read_viewer(client_ws, session, target_id, viewer, unseen, None),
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
        _route_event(session, holder[0], background, frame)

    page_session = await cdp_attach(
        mux, target_id, sink, timeout=BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS
    )
    page = session.live_pages.setdefault(target_id, LivePage())
    view = PageView(mux, target_id, page_session)
    stream = Stream(target_id=target_id, page_session=page_session, view=view, page=page)
    holder.append(stream)
    await cdp_call(mux, "Page.enable", session_id=page_session)
    await _refresh_meta(mux, stream)
    await _start_screencast(mux, stream, scale=1.0)
    return stream


async def _serve_stream(
    client_ws: WebSocket,
    session: HostSession,
    stream: Stream,
    focus_moved: asyncio.Event,
    viewer: Viewer,
) -> None:
    mux = session.mux
    if viewer.viewport is not None:
        await _fit(session, stream, viewer.viewport)
    screen = LiveScreen(session, stream, viewer, client_ws)
    await pump_until_first_close(
        screen.show(),
        screen.look_ahead(),
        screen.tell_tab(),
        screen.tell_leaving(),
        _take_input(session, client_ws, screen),
        mux.wait_closed(),
        _follow_focus(stream, focus_moved),
        send_pointer(client_ws, session, viewer),
        send_questions(client_ws, session, stream.target_id, viewer),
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
    if stream.page.driver == page_session:
        stream.page.driver = None
    # Each on its own: a page that keeps its size is still let go, or it streams to nobody.
    for letting_go in (
        stream.page.settle(),
        session.fit.leave(page_session, stream.target_id),
        cdp_call(mux, "Page.stopScreencast", session_id=page_session, timeout=budget),
        cdp_detach(mux, page_session, timeout=budget),
    ):
        try:
            await letting_go
        except (*PAGE_TROUBLE, CdpConnectionClosed) as exc:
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
    background: set[asyncio.Task[Any]],
    frame: CdpFrame,
) -> None:
    """Handle one event on the viewer's own page session, never blocking the read loop."""
    mux = session.mux
    method = frame.get("method")
    params: dict[str, Any] = frame.get("params") or {}
    if method == _SCREENCAST_FRAME_EVENT:
        _on_screencast_frame(session, stream, background, params)
    elif method == _FRAME_NAVIGATED_EVENT and params.get("frame", {}).get("parentId") is None:
        # The new page's frames can arrive before its title is parsed; they must not name the old page.
        stream.page_visit = object()
        stream.view.new_document()
        stream.meta.url = params.get("frame", {}).get("url", stream.meta.url)
        stream.meta_changed.set()
        if params.get("type") == _BFCACHE_RESTORE:
            _spawn(background, _refresh_meta(mux, stream))
    elif method == _DOM_CONTENT_EVENT:
        _spawn(background, _refresh_meta(mux, stream))
    elif method == _NAVIGATION_REQUESTED_EVENT:
        if params.get("frameId") == stream.target_id:
            stream.leaving.set()
    elif method == _DETACHED_EVENT:
        stream.detached.set()


def _on_screencast_frame(
    session: HostSession,
    stream: Stream,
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
    # deviceWidth/Height are the page's CSS size, the space Input.dispatchMouseEvent expects.
    painted: dict[str, Any] = params.get("metadata") or {}
    stream.paint(
        Frame(
            data=params["data"],
            at=painted.get("timestamp") or time.time(),
            scroll_y=painted.get("scrollOffsetY") or 0,
            css_width=round(painted.get("deviceWidth") or BROWSER_VIEWPORT_WIDTH),
            css_height=round(painted.get("deviceHeight") or BROWSER_VIEWPORT_HEIGHT),
        ),
        time.monotonic(),
    )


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
    stream.meta_changed.set()


def _text(value: object) -> str | None:
    return value if isinstance(value, str) else None


async def _start_screencast(mux: CdpMux, stream: Stream, *, scale: float) -> None:
    """Have the engine push each picture of the page, one pixel for each it paints at any size it is given."""
    quality = quality_at(scale)
    if stream.quality == quality:
        return
    if stream.quality:
        await cdp_call(mux, "Page.stopScreencast", session_id=stream.page_session)
    stream.quality = quality
    params: dict[str, Any] = {
        "format": _SCREENCAST_FORMAT,
        "quality": quality,
        "maxWidth": _LARGEST_PICTURE,
        "maxHeight": _LARGEST_PICTURE,
    }
    for tries_left in reversed(range(_START_TRIES)):
        try:
            await cdp_call(mux, "Page.startScreencast", params, session_id=stream.page_session)
            return
        except CdpCommandError:
            if not tries_left:
                raise
            # Chrome refuses while the page changes documents, which takes a moment.
            await asyncio.sleep(_START_AGAIN_SECONDS)


async def _fit(session: HostSession, stream: Stream, viewport: Viewport) -> None:
    """Give the page a viewer's size, and its pictures the quality that suits how finely they are drawn."""
    # First: the page may open again to be a phone's, and one in between documents pushes nothing.
    await _start_screencast(session.mux, stream, scale=viewport.scale)
    await session.fit.ask(stream.page_session, stream.target_id, viewport)


async def _give_text(mux: CdpMux, stream: Stream, message: TextMessage) -> None:
    """Put in text the viewer's device gave whole, unless the page takes it itself."""
    if message.field is not None and not await stream.view.focus(message.field):
        # The field went away as they typed: its text belongs nowhere else.
        return
    page_session, text, pasted = stream.page_session, message.text, message.paste
    if (
        not message.edited
        and (pasted or len(text) > 1)
        and await taken_by_page(mux, page_session, text, pasted=pasted)
    ):
        return
    if message.replace:
        await _replace_field_text(mux, page_session)
    if text or not message.replace:
        # Not key presses: a phone's keyboard gives none.
        await cdp_call(mux, "Input.insertText", {"text": text}, session_id=page_session)
        return
    for event in ("keyDown", "keyUp"):
        await cdp_call(
            mux, "Input.dispatchKeyEvent", {"type": event, **_BACKSPACE}, session_id=page_session
        )


async def _replace_field_text(mux: CdpMux, page_session: str) -> None:
    """Select all the focused field holds, so the text inserted next replaces it."""
    for event in ({"type": "rawKeyDown", "commands": ["selectAll"]}, {"type": "keyUp"}):
        await cdp_call(mux, "Input.dispatchKeyEvent", event, session_id=page_session)


async def _take_input(session: HostSession, client_ws: WebSocket, screen: LiveScreen) -> None:
    """Read the viewer's messages as they come, applying its input to the page at the page's own pace."""
    pending = PendingInput()
    applying = asyncio.ensure_future(_apply_input(session, screen, pending))
    reading = asyncio.ensure_future(
        _read_viewer(client_ws, session, screen.stream.target_id, screen.viewer, pending, screen)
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
    screen: LiveScreen | None,
) -> None:
    """Take in what the viewer says; screen is None while they are shown a question and no page."""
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
        elif isinstance(message, ScrollMessage):
            if screen is not None and screen.user_drives:
                pending.add(message)
        elif isinstance(message, AnswerMessage):
            # Never queued: the click that opened the question holds the queue until it is answered.
            if session.fit.user_holds:
                await session.questions.answer(
                    target_id, message.number, accept=message.accept, text=message.text
                )
        elif (allowed := without_engine_paste(message)) is not None:
            pending.add(allowed)


async def _apply_input(session: HostSession, screen: LiveScreen, pending: PendingInput) -> None:
    stream, was_held = screen.stream, False
    while (message := await pending.take()) is not None:
        if isinstance(message, ScrollMessage):
            # Not the page's to take: it follows between pictures.
            screen.scroll_to(message.y)
            continue
        if isinstance(message, ViewportMessage):
            # Not while holding the page: what its other viewers do behind the question would wait and then land.
            await session.questions.until_answered(stream.target_id)
        # A mouse only passing over gives no hurry: the viewer has already answered it.
        hurried = not (isinstance(message, MouseMessage) and message.event == "mouseMoved")
        if hurried:
            stream.page.ask()
        try:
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
                await _apply_until_asked(session, screen, message)
        except PAGE_TROUBLE as exc:
            # The page closed or changed under it: this input is lost, never the view.
            log.warning(
                f"{LogTag.BROWSER} A live viewer's input met no page",
                error_type=type(exc).__name__,
            )
        finally:
            if hurried:
                stream.page.served()
        await _applied(screen, message)


async def _applied(screen: LiveScreen, message: ViewerInput) -> None:
    """Note that the page took an input, and tell the viewer when it was one of their moves."""
    if isinstance(message, MouseMessage) and message.move is not None:
        await screen.say({"type": "moved", "move": message.move})
    screen.wake.set()


async def _apply_until_asked(
    session: HostSession, screen: LiveScreen, message: ViewerInput
) -> None:
    """Apply one input; one that opens a question is let go of, since Chrome answers it only after the user does."""
    applying = asyncio.ensure_future(_apply(session, screen, message))
    asked = asyncio.ensure_future(session.questions.until_asked(screen.stream.target_id))
    try:
        await asyncio.wait((applying, asked), return_when=asyncio.FIRST_COMPLETED)
        if applying.done():
            await applying
    finally:
        applying.cancel()
        asked.cancel()


async def _apply(session: HostSession, screen: LiveScreen, message: ViewerInput) -> None:
    stream = screen.stream
    if isinstance(message, ViewportMessage):
        screen.viewer.viewport, screen.viewer.touch = message, message.touch
        await _fit(session, stream, message)
        screen.start_over()
        return
    if session.fit.user_holds:
        if not (isinstance(message, MouseMessage) and message.event == "mouseMoved"):
            screen.take_over()
        # Aimed at the page as its user sees it, not at wherever it was moved to be pictured.
        if not stream.page.at_rest.is_set() and stream.page.put_back is not None:
            try:
                await stream.page.put_back()
            except PageScriptError:
                # Another document came in between: it stands where it opened, never moved.
                stream.page.at_rest.set()
    screen.acted_at = time.monotonic()
    await _give(session, screen, message)
    # After it, since it was aimed at the page as it was; never between a press and its release.
    if not isinstance(message, MouseMessage) or message.event in ("mouseReleased", "mouseWheel"):
        await session.fit.used_by(stream.page_session, stream.target_id)


async def _give(
    session: HostSession,
    screen: LiveScreen,
    message: MouseMessage | KeyMessage | TextMessage | PickMessage,
) -> None:
    """Give the page one input, as the engine takes it."""
    mux, stream = session.mux, screen.stream
    page_session = stream.page_session
    if isinstance(message, MouseMessage):
        await cdp_call(
            mux, "Input.dispatchMouseEvent", message.cdp_params(), session_id=page_session
        )
        if not screen.viewer.touch:
            screen.mouse = (message.x, message.y)
    elif isinstance(message, KeyMessage):
        await cdp_call(mux, "Input.dispatchKeyEvent", message.cdp_params(), session_id=page_session)
    elif isinstance(message, PickMessage):
        if session.fit.user_holds:
            await pick(mux, stream.target_id, page_session, message.id, message.choice)
            # A choice the page's own picture may not show changed (a colour behind a label) is read back.
            screen.looked_at = 0
    else:
        await _give_text(mux, stream, message)
