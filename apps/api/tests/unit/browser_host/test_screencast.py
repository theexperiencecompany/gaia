"""The live view: it streams the page the agent is on, follows it, and lets go cleanly.

A real run_live_view drives a FakeMux and a fake viewer socket; the host is
reduced to the one thing the view asks of it, which page to stream.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock, call

from fastapi import WebSocketDisconnect
import pytest
from starlette.websockets import WebSocketState

from app.browser_host import (
    live_pace,
    live_stream,
    native_controls,
    pointer_shape,
    screencast,
    typing_fields,
    viewer_notices,
)
from app.browser_host.cdp_mux import CdpCommandError, CdpConnectionClosed, CDPTimeoutError
from app.browser_host.cdp_shapes import TargetInfo
from app.browser_host.host import HostSession
from app.browser_host.page_inspector import FOCUSED_ELEMENT_SCRIPT
from app.browser_host.viewer_input import PendingInput, TextMessage
from app.constants.browser import (
    BROWSER_FIT_MAX_PX,
    BROWSER_FIT_MIN_PX,
    BROWSER_VIEWPORT_HEIGHT,
    BROWSER_VIEWPORT_WIDTH,
)
from shared.py.wide_events import log
from tests._harness.loop_clock import LoopClock
from tests.unit.browser_host.conftest import FakeMux, make_session

pytestmark = pytest.mark.unit

_FAVICON = "https://example.com/icon.png"


@pytest.fixture(autouse=True)
def _pictures_back_to_back(monkeypatch: pytest.MonkeyPatch) -> None:
    """Send each picture as soon as there is room: the least time between two is test_live_pace.py's."""
    monkeypatch.setattr(live_pace, "_PICTURE_SECONDS", 0)


class _Viewer:
    """The viewer's socket: what it sends in, and every frame the view sent out."""

    def __init__(self) -> None:
        self.inbound: asyncio.Queue[str | None] = asyncio.Queue()
        self.sent: list[dict[str, Any]] = []
        self.got_frame = asyncio.Event()
        self.client_state = WebSocketState.CONNECTED
        self.application_state = WebSocketState.CONNECTED
        # Starlette's way of reporting a read after the socket closed, instead of a disconnect.
        self.closed_under_read = False

    async def receive_text(self) -> str:
        raw = await self.inbound.get()
        if raw is None:
            if self.closed_under_read:
                self.client_state = WebSocketState.DISCONNECTED
                raise RuntimeError('WebSocket is not connected. Need to call "accept" first.')
            raise WebSocketDisconnect
        return raw

    async def send_text(self, raw: str) -> None:
        self.sent.append(json.loads(raw))
        self.got_frame.set()

    def say(self, **message: Any) -> None:
        self.inbound.put_nowait(json.dumps(message))

    def leave(self) -> None:
        self.inbound.put_nowait(None)


class _Host:
    """Answers which page to stream: whatever the test says is open, the focus first."""

    def __init__(self, session: HostSession, pages: list[str]) -> None:
        self.session = session
        self.pages_open = pages
        #: Teardown has closed the connection a page lookup rides.
        self.connection_gone = False
        #: The openers whose new page the view asked to bring forward, and the pages open before.
        self.followed: list[tuple[str, set[str]]] = []

    async def follow_opened(self, session: HostSession, opener: str, before: set[str]) -> None:
        assert session is self.session
        self.followed.append((opener, before))

    async def focused_target_id(self, session: HostSession) -> str | None:
        if self.connection_gone:
            raise CdpConnectionClosed("browser session connection closed")
        if session.focused_target_id in self.pages_open:
            return session.focused_target_id
        return self.pages_open[-1] if self.pages_open else None

    async def pages(self, session: HostSession) -> list[TargetInfo]:
        assert session is self.session
        return [TargetInfo(target_id=page) for page in self.pages_open]

    def move_focus(self, target_id: str) -> None:
        self.session.focused_target_id = target_id
        moved, self.session.focus_moved = self.session.focus_moved, asyncio.Event()
        moved.set()


def _mux() -> FakeMux:
    mux = FakeMux(
        {
            "Runtime.evaluate": {
                "result": {
                    "value": {"url": "https://example.com/", "title": "Ex", "favicon": _FAVICON}
                }
            },
        }
    )
    for places in (typing_fields._TYPING_FIELDS_SCRIPT, native_controls._READ_SCRIPT):
        mux.evaluations[places] = {"result": {"value": []}}
    # Nothing on the page has focus.
    mux.evaluations[FOCUSED_ELEMENT_SCRIPT] = {"result": {"value": None}}
    return mux


class _Run:
    def __init__(self, pages: list[str] | None = None) -> None:
        self.mux = _mux()
        self.session = make_session(mux=self.mux, target_id="t1")
        self.host = _Host(self.session, pages if pages is not None else ["t1"])
        self.viewer = _Viewer()
        self.task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        self.task = asyncio.create_task(
            screencast.run_live_view(cast(Any, self.host), self.session, cast(Any, self.viewer))
        )
        await self.attached(1)

    async def attached(self, count: int) -> None:
        for _ in range(200):
            if len(self.streams) >= count:
                return
            await asyncio.sleep(0)
        raise AssertionError(f"never attached {count} times: {self.mux.methods}")

    @property
    def streams(self) -> list[str]:
        """The page sessions the view streamed on, in order; the host's own are not among them."""
        started = [on for method, _, on in self.mux.calls if method == "Page.startScreencast"]
        return list(dict.fromkeys(on for on in started if on is not None))

    @property
    def page_session(self) -> str:
        return self.streams[-1]

    def frame(self, data: str, session: str | None = None) -> None:
        self.mux.emit(
            {
                "method": "Page.screencastFrame",
                "sessionId": session or self.page_session,
                "params": {
                    "data": data,
                    "sessionId": 7,
                    "metadata": {"deviceWidth": 800, "deviceHeight": 600},
                },
            }
        )

    async def finish(self) -> None:
        assert self.task is not None
        await asyncio.wait_for(self.task, 1.0)


async def _settle() -> None:
    for _ in range(10):
        await asyncio.sleep(0)


async def test_its_own_pages_frames_reach_the_viewer_with_the_tab_and_its_css_size() -> None:
    run = _Run()
    await run.start()

    run.frame("<jpeg>")
    await asyncio.wait_for(run.viewer.got_frame.wait(), 1.0)
    run.viewer.leave()
    await run.finish()

    assert run.viewer.sent == [
        {
            "type": "frame",
            "seq": 1,
            "data": "<jpeg>",
            "format": "jpeg",
            "url": "https://example.com/",
            "title": "Ex",
            "favicon": _FAVICON,
            "cssWidth": 800,
            "cssHeight": 600,
        }
    ]
    assert run.mux.params_for("Page.startScreencast")[0] == {
        "format": "jpeg",
        "quality": 72,
        "maxWidth": BROWSER_VIEWPORT_WIDTH,
        "maxHeight": BROWSER_VIEWPORT_HEIGHT,
    }


async def test_every_frame_is_acked_even_when_the_viewer_is_behind(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _Run()
    stuck = asyncio.Event()

    async def _behind(_raw: str) -> None:
        await stuck.wait()

    monkeypatch.setattr(run.viewer, "send_text", _behind)
    await run.start()

    for index in range(5):
        run.frame(f"f{index}")
    await _settle()

    acks = [c for c in run.mux.calls if c[0] == "Page.screencastFrameAck"]
    assert len(acks) == 5
    assert all(
        session == run.page_session and params == {"sessionId": 7} for _, params, session in acks
    )
    run.viewer.leave()
    await run.finish()


async def test_a_main_frame_navigation_names_the_new_page_and_a_subframes_does_not() -> None:
    run = _Run()
    await run.start()
    run.viewer.say(type="drawn", seq=0)
    await _settle()

    run.mux.emit(
        {
            "method": "Page.frameNavigated",
            "sessionId": run.page_session,
            "params": {"frame": {"parentId": "p", "url": "https://ads.example/frame"}},
        }
    )
    run.frame("<subframe>")
    await asyncio.wait_for(run.viewer.got_frame.wait(), 1.0)
    run.viewer.got_frame.clear()
    run.mux.emit(
        {
            "method": "Page.frameNavigated",
            "sessionId": run.page_session,
            "params": {"frame": {"url": "https://example.com/next"}},
        }
    )
    run.frame("<main>")
    await asyncio.wait_for(run.viewer.got_frame.wait(), 1.0)
    run.viewer.leave()
    await run.finish()

    assert [frame["url"] for frame in run.viewer.sent] == [
        "https://example.com/",
        "https://example.com/next",
    ]


@pytest.mark.regression
async def test_the_first_frame_after_a_navigation_names_the_new_page_before_the_tab_is_reread() -> (
    None
):
    run = _Run()
    await run.start()
    run.mux.hang_on = "Runtime.evaluate"

    run.mux.emit(
        {
            "method": "Page.frameNavigated",
            "sessionId": run.page_session,
            "params": {"frame": {"url": "https://example.com/secure"}},
        },
        {"method": "Page.domContentEventFired", "sessionId": run.page_session, "params": {}},
    )
    await run.mux.until_hanging(1)
    run.frame("<jpeg>")
    await asyncio.wait_for(run.viewer.got_frame.wait(), 1.0)
    run.viewer.leave()
    await run.finish()

    assert run.viewer.sent[0]["url"] == "https://example.com/secure"


@pytest.mark.regression
async def test_the_tab_names_the_page_on_screen_while_the_engines_record_of_it_lags_the_commit() -> (
    None
):
    """Chrome answers Target.getTargetInfo with an empty url until its browser process has seen a commit its renderer already reported."""
    run = _Run()
    run.mux.responses["Target.getTargetInfo"] = {"targetInfo": {"url": "", "title": "The Internet"}}
    run.mux.responses["Runtime.evaluate"] = {
        "result": {
            "value": {"url": "https://example.com/secure", "title": "Secure", "favicon": _FAVICON}
        }
    }
    await run.start()

    run.mux.emit(
        {
            "method": "Page.frameNavigated",
            "sessionId": run.page_session,
            "params": {"frame": {"url": "https://example.com/secure"}},
        },
        {"method": "Page.domContentEventFired", "sessionId": run.page_session, "params": {}},
    )
    await _settle()
    run.frame("<jpeg>")
    await asyncio.wait_for(run.viewer.got_frame.wait(), 1.0)
    run.viewer.leave()
    await run.finish()

    assert (run.viewer.sent[0]["url"], run.viewer.sent[0]["title"]) == (
        "https://example.com/secure",
        "Secure",
    )


@pytest.mark.regression
async def test_a_tab_read_begun_before_a_navigation_never_overwrites_the_new_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _Run()
    await run.start()
    answer_stale_read = asyncio.Event()
    send_raw = run.mux.send_raw

    async def _slow_evaluate(
        method: str, params: dict[str, Any] | None = None, session_id: str | None = None
    ) -> dict[str, Any]:
        if method == "Runtime.evaluate":
            await answer_stale_read.wait()
            return {
                "result": {
                    "value": {"url": "https://example.com/old", "title": "Old", "favicon": None}
                }
            }
        return await send_raw(method, params, session_id)

    monkeypatch.setattr(run.mux, "send_raw", _slow_evaluate)
    # The stale read starts on a page that was itself navigated to, so each visit must be its own.
    run.mux.emit(
        {
            "method": "Page.frameNavigated",
            "sessionId": run.page_session,
            "params": {"frame": {"url": "https://example.com/old"}},
        }
    )
    run.mux.emit(
        {"method": "Page.domContentEventFired", "sessionId": run.page_session, "params": {}}
    )
    await _settle()
    run.mux.emit(
        {
            "method": "Page.frameNavigated",
            "sessionId": run.page_session,
            "params": {"frame": {"url": "https://example.com/new"}},
        }
    )
    answer_stale_read.set()
    await _settle()
    run.frame("<jpeg>")
    await asyncio.wait_for(run.viewer.got_frame.wait(), 1.0)
    run.viewer.leave()
    await run.finish()

    assert (run.viewer.sent[0]["url"], run.viewer.sent[0]["title"]) == (
        "https://example.com/new",
        "Ex",
    )


@pytest.mark.regression
async def test_a_page_restored_from_the_back_forward_cache_is_reread_without_a_dom_content_event() -> (
    None
):
    run = _Run()
    await run.start()
    run.mux.responses["Runtime.evaluate"] = {
        "result": {
            "value": {"url": "https://example.com/back", "title": "Back", "favicon": _FAVICON}
        }
    }

    run.mux.emit(
        {
            "method": "Page.frameNavigated",
            "sessionId": run.page_session,
            "params": {
                "frame": {"url": "https://example.com/back"},
                "type": "BackForwardCacheRestore",
            },
        }
    )
    await _settle()
    run.frame("<jpeg>")
    await asyncio.wait_for(run.viewer.got_frame.wait(), 1.0)
    run.viewer.leave()
    await run.finish()

    assert (run.viewer.sent[0]["url"], run.viewer.sent[0]["title"]) == (
        "https://example.com/back",
        "Back",
    )


async def test_a_navigation_that_names_no_address_keeps_the_last_one_until_the_tab_is_reread() -> (
    None
):
    run = _Run()
    await run.start()

    run.mux.emit({"method": "Page.frameNavigated", "sessionId": run.page_session, "params": {}})
    run.frame("<jpeg>")
    await asyncio.wait_for(run.viewer.got_frame.wait(), 1.0)
    run.viewer.leave()
    await run.finish()

    assert run.viewer.sent[0]["url"] == "https://example.com/"


async def test_the_viewers_input_drives_the_page_it_sees() -> None:
    run = _Run()
    await run.start()

    run.viewer.say(
        type="mouse", event="mousePressed", x=10, y=20, button="left", clickCount=1, junk=1
    )
    run.viewer.say(type="key", event="keyDown", key="a", text="a", modifiers=0)
    run.viewer.say(type="text", text="hello wörld")
    run.viewer.say(type="viewport", width=390, height=900)
    run.viewer.leave()
    await run.finish()

    session = run.page_session
    assert (
        "Input.dispatchMouseEvent",
        {"type": "mousePressed", "x": 10, "y": 20, "button": "left", "clickCount": 1},
        session,
    ) in run.mux.calls
    assert (
        "Input.dispatchKeyEvent",
        {"type": "keyDown", "key": "a", "text": "a", "modifiers": 0},
        session,
    ) in run.mux.calls
    # A phone's soft keyboard commits text, inserted as one edit on the same page.
    assert ("Input.insertText", {"text": "hello wörld"}, session) in run.mux.calls
    assert run.mux.params_for("Page.startScreencast")[-1] == {
        "format": "jpeg",
        "quality": 72,
        "maxWidth": BROWSER_VIEWPORT_WIDTH,
        "maxHeight": 900,
    }


async def test_a_message_the_host_does_not_know_is_reported_and_the_rest_still_work(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A newer web page may say more than this host reads; its taps must still land."""
    warning = MagicMock()
    monkeypatch.setattr(log, "warning", warning)
    run = _Run()
    await run.start()

    run.viewer.say(type="from-the-future")
    run.viewer.say(type="text", text="still here")
    run.viewer.leave()
    await run.finish()

    assert ("Input.insertText", {"text": "still here"}, run.page_session) in run.mux.calls
    assert warning.call_args.kwargs == {"error_type": "union_tag_invalid"}


async def test_the_view_follows_the_agent_to_another_tab() -> None:
    run = _Run(pages=["t1", "t2"])
    await run.start()
    first = run.page_session

    run.host.move_focus("t2")
    await run.attached(2)
    run.frame("<second>")
    await asyncio.wait_for(run.viewer.got_frame.wait(), 1.0)
    run.viewer.leave()
    await run.finish()

    assert first in run.mux.detached
    assert ("Page.stopScreencast", None, first) in run.mux.calls
    assert run.mux.params_for("Target.attachToTarget")[-1] == {"targetId": "t2", "flatten": True}
    assert run.viewer.sent[0]["data"] == "<second>"


async def test_when_its_page_closes_the_view_moves_to_what_is_left_then_ends() -> None:
    run = _Run(pages=["t1", "t2"])
    await run.start()
    first = run.page_session

    run.host.pages_open.remove("t1")
    run.mux.emit({"method": "Target.detachedFromTarget", "params": {"sessionId": first}})
    await run.attached(2)
    run.host.pages_open.clear()
    run.mux.emit({"method": "Target.detachedFromTarget", "params": {"sessionId": run.page_session}})
    await run.finish()

    assert run.mux.params_for("Target.attachToTarget")[-1] == {"targetId": "t2", "flatten": True}
    assert ("Page.stopScreencast", None, first) not in run.mux.calls
    assert run.mux.closed is False


async def test_a_session_torn_down_under_the_view_ends_it_cleanly() -> None:
    run = _Run()
    await run.start()

    # Teardown disposes the page, then closes the connection the next page lookup rides.
    run.host.connection_gone = True
    run.mux.emit({"method": "Target.detachedFromTarget", "params": {"sessionId": run.page_session}})
    await run.finish()

    assert run.task is not None and run.task.exception() is None


async def test_a_viewer_leaving_stops_the_screencast_and_lets_go_of_the_page() -> None:
    run = _Run()
    await run.start()
    page = run.page_session

    run.viewer.leave()
    await run.finish()

    assert ("Page.stopScreencast", None, page) in run.mux.calls
    # What stays is the host's own session, which hears the page's questions.
    assert run.mux.detached == [page]
    assert page not in [on for _, on in run.mux.sinks]
    assert run.mux.closed is False


async def test_the_connection_closing_ends_the_view_without_another_word_to_the_engine() -> None:
    run = _Run()
    await run.start()
    sent = len(run.mux.calls)

    await run.mux.close()
    await run.finish()

    assert len(run.mux.calls) == sent


async def test_a_page_that_will_not_let_go_is_left_to_the_sessions_teardown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _Run()
    await run.start()
    warning = MagicMock()
    monkeypatch.setattr(log, "warning", warning)
    run.mux.send_error = CdpCommandError({"message": "Target closed"})

    run.viewer.leave()
    await run.finish()

    assert warning.call_args.kwargs == {"error_type": "CdpCommandError"}


async def test_a_session_with_no_page_open_shows_nothing() -> None:
    run = _Run(pages=[])

    await screencast.run_live_view(cast(Any, run.host), run.session, cast(Any, run.viewer))

    assert run.streams == []
    assert run.viewer.sent == []


async def test_a_page_whose_read_names_nothing_streams_without_a_tab() -> None:
    run = _Run()
    run.mux.responses["Runtime.evaluate"] = {"result": {"value": 5}}
    await run.start()

    run.frame("<jpeg>")
    await asyncio.wait_for(run.viewer.got_frame.wait(), 1.0)
    run.viewer.leave()
    await run.finish()

    sent = run.viewer.sent[0]
    assert (sent["url"], sent["title"], sent["favicon"]) == (None, None, None)


async def test_a_tab_read_that_fails_is_warned_about_and_the_last_tab_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _Run()
    await run.start()
    warning = MagicMock()
    monkeypatch.setattr(log, "warning", warning)
    answer = run.mux.send_raw

    async def _no_context(
        method: str, params: Any = None, session_id: Any = None
    ) -> dict[str, Any]:
        if method == "Runtime.evaluate":
            raise CdpCommandError({"message": "Execution context was destroyed."})
        return await answer(method, params, session_id)

    monkeypatch.setattr(run.mux, "send_raw", _no_context)
    run.mux.emit(
        {"method": "Page.domContentEventFired", "sessionId": run.page_session, "params": {}}
    )
    await _settle()
    run.frame("<jpeg>")
    await asyncio.wait_for(run.viewer.got_frame.wait(), 1.0)
    run.viewer.leave()
    await run.finish()

    sent = run.viewer.sent[0]
    assert (sent["url"], sent["title"], sent["favicon"]) == ("https://example.com/", "Ex", _FAVICON)
    assert warning.call_args.kwargs == {"error_type": "CdpCommandError"}
    assert "Could not read the live page's tab" in warning.call_args.args[0]


_ON_ITS_PAGE = {
    "Page.enable",
    "Page.startScreencast",
    "Page.stopScreencast",
    "Page.screencastFrameAck",
    "Runtime.evaluate",
    "Input.dispatchMouseEvent",
    "Input.dispatchKeyEvent",
}


async def test_everything_the_view_does_to_its_page_rides_its_own_page_session() -> None:
    run = _Run()
    await run.start()
    run.frame("<jpeg>")
    run.viewer.say(type="mouse", event="mouseMoved", x=1, y=2)
    run.viewer.say(type="key", event="keyUp", key="a")
    run.viewer.say(type="viewport", width=390, height=700)
    await _settle()
    page = run.page_session
    run.viewer.leave()
    await run.finish()

    # The host's own session, which hears the page's questions, comes before the view's.
    opened = next(i for i, c in enumerate(run.mux.calls) if c[2] == page)
    on_page = [c for c in run.mux.calls[opened:] if c[0] in _ON_ITS_PAGE]
    assert {c[0] for c in on_page} == _ON_ITS_PAGE
    assert all(session == page for _, _, session in on_page)
    assert (
        "Runtime.evaluate",
        {"expression": screencast._PAGE_META_JS, "returnByValue": True},
        page,
    ) in run.mux.calls
    assert run.mux.params_for("Page.startScreencast")[-1] == {
        "format": "jpeg",
        "quality": 72,
        "maxWidth": BROWSER_VIEWPORT_WIDTH,
        "maxHeight": BROWSER_VIEWPORT_HEIGHT,
    }


async def test_a_view_that_closes_logs_which_session_it_watched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded = MagicMock()
    monkeypatch.setattr(log, "set", recorded)
    for pages, ends in ((["t1"], "leave"), ([], "nothing to show")):
        recorded.reset_mock()
        run = _Run(pages=pages)
        if ends == "leave":
            await run.start()
            run.viewer.leave()
            await run.finish()
        else:
            await screencast.run_live_view(cast(Any, run.host), run.session, cast(Any, run.viewer))

        recorded.assert_called_with(
            browser={"session_id": run.session.session_id, "operation": "live_view_closed"}
        )


async def test_a_viewer_whose_socket_closed_under_a_read_ends_the_view_cleanly() -> None:
    run = _Run()
    run.viewer.closed_under_read = True
    await run.start()

    run.viewer.leave()

    await run.finish()


async def test_a_page_that_never_answers_its_attach_fails_the_view_inside_the_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(screencast, "BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS", 0.01)
    run = _Run()
    run.mux.hang_on = "Target.attachToTarget"

    with pytest.raises(CDPTimeoutError):
        await screencast.run_live_view(cast(Any, run.host), run.session, cast(Any, run.viewer))


@pytest.mark.parametrize("hangs", ["Page.stopScreencast", "Target.detachFromTarget"])
async def test_a_page_that_never_lets_go_is_left_inside_the_budget(
    monkeypatch: pytest.MonkeyPatch, hangs: str
) -> None:
    warning = MagicMock()
    monkeypatch.setattr(log, "warning", warning)
    run = _Run()
    await run.start()
    monkeypatch.setattr(screencast, "BROWSER_HOST_LIVENESS_TIMEOUT_SECONDS", 0.01)
    run.mux.hang_on = hangs

    run.viewer.leave()
    await run.finish()

    assert "left its page attached" in warning.call_args.args[0]
    assert warning.call_args.kwargs == {"error_type": "CDPTimeoutError"}


async def test_a_viewer_is_let_go_though_its_page_never_took_its_size_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Left attached, the page went on streaming to a viewer who had gone."""
    run = _Run()
    await run.session.fit.give_to_user()
    await run.start()
    run.viewer.say(type="viewport", width=390, height=700, scale=1)
    await _settle()
    assert run.session.fit.applied("t1") is not None
    monkeypatch.setattr(run.session.fit, "leave", AsyncMock(side_effect=CDPTimeoutError(_UNFIT)))

    run.viewer.leave()
    await run.finish()

    assert run.mux.methods[-2:] == ["Page.stopScreencast", "Target.detachFromTarget"]
    # Its size went with its session: nothing of it is left to undo.
    assert run.session.fit.applied("t1") is None


async def test_a_finished_side_task_leaves_the_views_set() -> None:
    background: set[asyncio.Task[Any]] = set()

    async def _done() -> None:
        return None

    screencast._spawn(background, _done())
    assert len(background) == 1
    await _settle()

    assert background == set()


async def test_the_view_shows_where_the_agent_points_and_clicks() -> None:
    run = _Run()
    await run.start()

    await _settle()
    run.session.move_pointer(120, 340, pressed=False)
    run.session.move_pointer(121, 341, pressed=True)
    await _settle()

    cursors = [message for message in run.viewer.sent if message["type"] == "cursor"]
    assert cursors[-1] == {"type": "cursor", "x": 121, "y": 341, "clicks": 1, "pressed": True}
    run.viewer.leave()
    await run.finish()


@pytest.mark.regression
@pytest.mark.parametrize("on_a_phone", [False, True])
async def test_only_a_laptops_mouse_is_sent_the_shape_it_takes_where_it_is(
    on_a_phone: bool,
) -> None:
    run = _Run()
    over_a_link = f"{pointer_shape._SHAPE_SCRIPT}(2.0, 3.0)"
    run.mux.evaluations[over_a_link] = {"result": {"value": "pointer"}}
    await run.start()
    if on_a_phone:
        run.viewer.say(type="viewport", width=390, height=700)

    run.viewer.say(type="mouse", event="mouseMoved", x=2, y=3)
    await _settle()

    shapes = [m["shape"] for m in run.viewer.sent if m["type"] == "pointer"]
    assert shapes == ([] if on_a_phone else ["pointer"])
    run.viewer.leave()
    await run.finish()


async def test_a_move_to_the_same_point_is_sent_again_so_the_idle_cursor_returns() -> None:
    run = _Run()
    await run.start()

    await _settle()
    run.session.move_pointer(120, 340, pressed=False)
    await _settle()
    run.session.move_pointer(120, 340, pressed=False)
    await _settle()

    cursors = [message for message in run.viewer.sent if message["type"] == "cursor"]
    assert len(cursors) == 2
    run.viewer.leave()
    await run.finish()


async def test_a_viewer_joining_late_is_not_shown_a_stale_pointer() -> None:
    run = _Run()
    run.session.move_pointer(5, 6, pressed=True)
    await run.start()
    await _settle()

    assert [message for message in run.viewer.sent if message["type"] == "cursor"] == []
    run.viewer.leave()
    await run.finish()


async def test_a_press_the_viewer_joined_after_is_not_sent_as_a_new_one() -> None:
    run = _Run()
    for _ in range(5):
        run.session.move_pointer(5, 6, pressed=True)
    await run.start()
    await _settle()

    run.session.move_pointer(7, 8, pressed=False)
    await _settle()
    run.session.move_pointer(9, 10, pressed=True)
    await _settle()

    cursors = [message for message in run.viewer.sent if message["type"] == "cursor"]
    assert [(c["clicks"], c["pressed"]) for c in cursors] == [(5, False), (6, True)]
    run.viewer.leave()
    await run.finish()


async def test_a_move_made_while_the_view_connects_is_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    run = _Run()
    opened = screencast._open_stream

    async def _open_after_a_move(*args: Any, **kwargs: Any) -> Any:
        run.session.move_pointer(30, 40, pressed=False)
        return await opened(*args, **kwargs)

    monkeypatch.setattr(screencast, "_open_stream", _open_after_a_move)
    await run.start()
    await _settle()

    cursors = [message for message in run.viewer.sent if message["type"] == "cursor"]
    assert [(c["x"], c["y"]) for c in cursors] == [(30, 40)]
    run.viewer.leave()
    await run.finish()


@pytest.mark.regression
async def test_a_tab_change_does_not_send_a_delivered_press_again() -> None:
    run = _Run(pages=["t1", "t2"])
    await run.start()
    await _settle()
    run.session.move_pointer(10, 20, pressed=True)
    await _settle()

    run.host.move_focus("t2")
    await run.attached(2)
    await _settle()

    cursors = [message for message in run.viewer.sent if message["type"] == "cursor"]
    assert [(c["x"], c["y"], c["pressed"]) for c in cursors] == [(10, 20, True)]
    run.viewer.leave()
    await run.finish()


_PHONE = {"width": 390, "height": 700, "deviceScaleFactor": 1, "mobile": False}
_FIT = "Emulation.setDeviceMetricsOverride"
_UNFIT = "Emulation.clearDeviceMetricsOverride"
_EMAIL = {
    "x": 20,
    "y": 100,
    "width": 300,
    "height": 40,
    "type": "email",
    "inputmode": "",
    "autocomplete": "username",
}


async def test_a_phones_size_is_applied_only_once_the_user_holds_the_browser() -> None:
    run = _Run()
    await run.start()
    run.viewer.say(type="viewport", width=390, height=700)
    await _settle()
    assert _FIT not in run.mux.methods

    await run.session.fit.give_to_user()

    assert (_FIT, _PHONE, run.page_session) in run.mux.calls
    run.viewer.leave()
    await run.finish()


async def test_gaia_taking_the_browser_back_undoes_the_phones_size_while_the_phone_still_watches() -> (
    None
):
    run = _Run()
    await run.session.fit.give_to_user()
    await run.start()
    run.viewer.say(type="viewport", width=390, height=700)
    await _settle()

    await run.session.fit.give_to_agent()
    assert run.mux.calls[-2:] == [
        (_UNFIT, None, run.page_session),
        ("Emulation.setScrollbarsHidden", {"hidden": False}, run.page_session),
    ]

    # The phone turning on its side must not resize the page GAIA is now clicking on.
    run.viewer.say(type="viewport", width=700, height=390)
    await _settle()
    assert run.mux.methods.count(_FIT) == 1
    run.viewer.leave()
    await run.finish()


async def test_a_phone_leaving_undoes_its_size_before_letting_go_of_the_page() -> None:
    run = _Run()
    await run.session.fit.give_to_user()
    await run.start()
    run.viewer.say(type="viewport", width=390, height=700)
    await _settle()

    run.viewer.leave()
    await run.finish()

    assert run.mux.methods[-1] == "Target.detachFromTarget"
    steps = [m for m in run.mux.methods if m in (_UNFIT, "Page.stopScreencast")]
    assert steps[-2:] == [_UNFIT, "Page.stopScreencast"]


async def test_the_page_the_phone_follows_to_takes_its_size_too() -> None:
    run = _Run(pages=["t1", "t2"])
    await run.session.fit.give_to_user()
    await run.start()
    run.viewer.say(type="viewport", width=390, height=700)
    await _settle()

    run.host.move_focus("t2")
    await run.attached(2)
    await _settle()

    assert (_FIT, _PHONE, run.page_session) in run.mux.calls
    run.viewer.leave()
    await run.finish()


async def test_a_phone_is_told_where_the_page_takes_typing_and_a_desktop_is_not() -> None:
    run = _Run()
    run.mux.evaluations[typing_fields._TYPING_FIELDS_SCRIPT] = {"result": {"value": [_EMAIL]}}
    await run.start()
    run.frame("<jpeg>")
    await _settle()
    assert [m for m in run.viewer.sent if m["type"] == "fields"] == []

    run.viewer.say(type="viewport", width=390, height=700)
    await _settle()

    assert [m for m in run.viewer.sent if m["type"] == "fields"] == [
        {"type": "fields", "fields": [_EMAIL]}
    ]
    run.viewer.leave()
    await run.finish()


async def test_text_that_replaces_selects_what_the_field_held_first() -> None:
    run = _Run()
    await run.start()
    run.viewer.say(type="text", text="me@example.com", replace=True)
    run.viewer.leave()
    await run.finish()

    typed = [c[:2] for c in run.mux.calls if c[0].startswith("Input.")]
    assert typed == [
        ("Input.dispatchKeyEvent", {"type": "rawKeyDown", "commands": ["selectAll"]}),
        ("Input.dispatchKeyEvent", {"type": "keyUp"}),
        ("Input.insertText", {"text": "me@example.com"}),
    ]


async def test_a_screen_no_page_can_be_laid_out_at_is_held_to_the_hosts_bounds() -> None:
    run = _Run()
    await run.session.fit.give_to_user()
    await run.start()
    run.viewer.say(type="viewport", width=1, height=99999)
    await _settle()

    fitted = run.mux.params_for(_FIT)[-1]
    assert fitted is not None
    assert (fitted["width"], fitted["height"]) == (BROWSER_FIT_MIN_PX, BROWSER_FIT_MAX_PX)
    run.viewer.leave()
    await run.finish()


async def test_a_page_whose_script_breaks_the_field_read_offers_no_fields() -> None:
    mux = _mux()
    mux.evaluations[typing_fields._TYPING_FIELDS_SCRIPT] = {
        "result": {},
        "exceptionDetails": {"text": "Uncaught"},
    }

    assert await typing_fields.read_typing_fields(cast(Any, mux), "s1") == []


def _frames(run: _Run) -> list[str]:
    return [message["data"] for message in run.viewer.sent if message["type"] == "frame"]


@pytest.mark.regression
async def test_a_viewer_that_fell_behind_is_sent_the_newest_picture_next(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _Run()
    caught_up = asyncio.Event()
    send = run.viewer.send_text

    async def _slow(raw: str) -> None:
        await caught_up.wait()
        await send(raw)

    monkeypatch.setattr(run.viewer, "send_text", _slow)
    await run.start()
    run.viewer.say(type="drawn", seq=0)
    await _settle()
    for index in range(10):
        run.frame(f"f{index}")
        await _settle()

    caught_up.set()
    await _settle()

    assert _frames(run) == ["f0", "f9"]
    run.viewer.leave()
    await run.finish()


async def test_a_pacing_viewer_has_only_so_many_undrawn_pictures_on_their_way() -> None:
    run = _Run()
    await run.start()
    run.viewer.say(type="drawn", seq=0)
    await _settle()
    for index in range(6):
        run.frame(f"f{index}")
        await _settle()
    in_flight = live_pace._FEWEST_ON_THE_WAY
    assert _frames(run) == [f"f{index}" for index in range(in_flight)]

    run.viewer.say(type="drawn", seq=run.viewer.sent[-1]["seq"])
    await _settle()

    assert _frames(run)[in_flight:] == ["f5"]
    run.viewer.leave()
    await run.finish()


@pytest.mark.regression
async def test_the_first_pictures_wait_for_the_viewer_to_say_it_drew_them() -> None:
    """A far viewer's first word takes a round trip; a dozen pictures sent before it held a slow link for seconds."""
    run = _Run()
    await run.start()

    for index in range(6):
        run.frame(f"f{index}")
        await _settle()
    assert _frames(run) == ["f0"]
    run.viewer.say(type="drawn", seq=run.viewer.sent[-1]["seq"])
    await _settle()

    assert _frames(run)[-1] == "f5"
    run.viewer.leave()
    await run.finish()


async def test_a_web_page_that_never_says_what_it_drew_is_soon_streamed_every_picture(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = LoopClock(monkeypatch)
    run = _Run()
    await run.start()
    run.frame("early")
    await _settle()

    clock.move(live_pace._FIRST_WORD_SECONDS)
    for index in range(6):
        run.frame(f"f{index}")
        await _settle()

    assert _frames(run)[1:] == [f"f{index}" for index in range(6)]
    run.viewer.leave()
    await run.finish()


async def test_what_a_viewer_drew_still_counts_after_the_view_moves_to_another_tab() -> None:
    run = _Run(pages=["t1", "t2"])
    await run.start()
    run.viewer.say(type="drawn", seq=0)
    await _settle()
    for index in range(live_pace._FEWEST_ON_THE_WAY):
        run.frame(f"old{index}")
        await _settle()

    run.host.move_focus("t2")
    await run.attached(2)
    await _settle()
    run.frame("new")
    await _settle()
    assert "new" not in _frames(run)
    run.viewer.say(type="drawn", seq=run.viewer.sent[-1]["seq"])
    await _settle()

    assert _frames(run)[-1] == "new"
    run.viewer.leave()
    await run.finish()


@pytest.mark.regression
async def test_a_drag_over_a_busy_page_reaches_it_as_one_scroll_of_the_same_length(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _Run()
    page_free = asyncio.Event()
    answer = run.mux.send_raw

    async def _busy(method: str, params: Any = None, session_id: Any = None) -> dict[str, Any]:
        reply = await answer(method, params, session_id)
        if method == "Input.dispatchMouseEvent":
            await page_free.wait()
        return reply

    monkeypatch.setattr(run.mux, "send_raw", _busy)
    await run.start()
    for _ in range(20):
        run.viewer.say(type="mouse", event="mouseWheel", x=5, y=6, deltaX=1, deltaY=10)
        await _settle()
    run.viewer.say(type="mouse", event="mousePressed", x=5, y=6, button="left")
    await _settle()

    page_free.set()
    await _settle()

    steps = run.mux.params_for("Input.dispatchMouseEvent")
    assert [step["type"] for step in steps if step] == ["mouseWheel", "mouseWheel", "mousePressed"]
    assert sum(step["deltaY"] for step in steps[:2] if step) == 200
    run.viewer.leave()
    await run.finish()


async def test_a_picture_is_paced_even_while_the_page_is_slow_to_take_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _Run()
    page_free = asyncio.Event()
    answer = run.mux.send_raw

    async def _busy(method: str, params: Any = None, session_id: Any = None) -> dict[str, Any]:
        if method == "Input.dispatchMouseEvent":
            await page_free.wait()
        return await answer(method, params, session_id)

    monkeypatch.setattr(run.mux, "send_raw", _busy)
    await run.start()
    run.viewer.say(type="drawn", seq=0)
    run.viewer.say(type="mouse", event="mousePressed", x=5, y=6)
    await _settle()
    for index in range(4):
        run.frame(f"f{index}")
        await _settle()
        run.viewer.say(type="drawn", seq=run.viewer.sent[-1]["seq"])
        await _settle()

    assert _frames(run) == ["f0", "f1", "f2", "f3"]
    page_free.set()
    run.viewer.leave()
    await run.finish()


@pytest.mark.regression
async def test_a_new_screen_size_stops_the_running_screencast_before_starting_one() -> None:
    """Chrome 159 refuses to start a screencast that is running, which ended every phone's view."""
    run = _Run()
    await run.start()

    run.viewer.say(type="viewport", width=390, height=700)
    await _settle()

    casts = [m for m in run.mux.methods if m in ("Page.startScreencast", "Page.stopScreencast")]
    assert casts == ["Page.startScreencast", "Page.stopScreencast", "Page.startScreencast"]
    run.viewer.leave()
    await run.finish()


@pytest.mark.regression
async def test_the_scrollbar_is_gone_before_the_page_is_laid_out_to_the_phone() -> None:
    """Hidden after it, Chrome laid the page out narrower and at times streamed no picture of the new size."""
    run = _Run()
    await run.session.fit.give_to_user()
    await run.start()
    run.viewer.say(type="viewport", width=390, height=700)
    await _settle()

    emulated = [method for method in run.mux.methods if method.startswith("Emulation.")]
    assert emulated == ["Emulation.setScrollbarsHidden", _FIT]
    run.viewer.leave()
    await run.finish()


@pytest.mark.regression
async def test_the_stream_starts_over_after_the_page_took_its_new_size_never_before() -> None:
    """A size changed right after a start lost its picture in over half of real Chrome's runs."""
    run = _Run()
    await run.session.fit.give_to_user()
    await run.start()
    run.viewer.say(type="viewport", width=390, height=700)
    await _settle()

    steps = (_FIT, "Page.stopScreencast", "Page.startScreencast")
    sized = run.mux.methods[run.mux.methods.index(_FIT) :]
    assert [method for method in sized if method in steps] == list(steps)
    run.viewer.leave()
    await run.finish()


async def _phone_on_a_form() -> _Run:
    run = _Run()
    run.mux.evaluations[typing_fields._TYPING_FIELDS_SCRIPT] = {"result": {"value": [_EMAIL]}}
    await run.start()
    run.viewer.say(type="viewport", width=390, height=700)
    await _settle()
    return run


def _field_messages(run: _Run) -> list[dict[str, Any]]:
    return [message for message in run.viewer.sent if message["type"] == "fields"]


async def test_a_phone_is_told_of_the_fields_again_only_once_they_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(viewer_notices, "_PLACES_READ_INTERVAL_SECONDS", 0)
    run = await _phone_on_a_form()

    for index in range(3):
        run.frame(f"f{index}")
        await _settle()

    assert len(_field_messages(run)) == 1
    run.viewer.leave()
    await run.finish()


async def test_a_field_read_the_page_refused_is_tried_again_at_its_next_frame(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(viewer_notices, "_PLACES_READ_INTERVAL_SECONDS", 0)
    read = viewer_notices.read_typing_fields
    refusals = iter([CdpCommandError({"message": "Execution context was destroyed."})])

    async def _refuses_once(*args: Any) -> list[typing_fields.TypingField]:
        for refusal in refusals:
            raise refusal
        return await read(*args)

    monkeypatch.setattr(viewer_notices, "read_typing_fields", _refuses_once)
    run = await _phone_on_a_form()
    assert _field_messages(run) == []

    run.frame("<loaded>")
    await _settle()

    assert len(_field_messages(run)) == 1
    run.viewer.leave()
    await run.finish()


async def test_a_page_that_closed_under_a_phone_is_no_longer_held_at_its_size() -> None:
    run = _Run()
    await run.session.fit.give_to_user()
    await run.start()
    run.viewer.say(type="viewport", width=390, height=700)
    await _settle()
    closed = run.page_session
    assert run.session.fit.applied("t1") is not None

    run.host.pages_open.clear()
    run.mux.emit({"method": "Target.detachedFromTarget", "params": {"sessionId": closed}})
    await run.finish()

    assert run.session.fit.applied("t1") is None


async def test_a_page_given_back_to_gaia_is_no_longer_held_and_shows_its_scrollbar() -> None:
    run = _Run()
    await run.session.fit.give_to_user()
    await run.start()
    run.viewer.say(type="viewport", width=390, height=700)
    await _settle()
    assert run.mux.params_for("Emulation.setScrollbarsHidden") == [{"hidden": True}]

    await run.session.fit.give_to_agent()

    assert run.session.fit.applied("t1") is None
    assert run.mux.params_for("Emulation.setScrollbarsHidden")[-1] == {"hidden": False}
    run.viewer.leave()
    await run.finish()


@pytest.mark.parametrize("taken_back", [True, False])
async def test_input_a_viewer_left_queued_is_dropped_only_once_gaia_has_the_browser_back(
    monkeypatch: pytest.MonkeyPatch, taken_back: bool
) -> None:
    """A busy page's backlog could land on the page after the hand-off settled and GAIA resumed."""
    run = _Run()
    page_free = asyncio.Event()
    answer = run.mux.send_raw

    async def _busy(method: str, params: Any = None, session_id: Any = None) -> dict[str, Any]:
        reply = await answer(method, params, session_id)
        if method == "Input.dispatchMouseEvent":
            await page_free.wait()
        return reply

    monkeypatch.setattr(run.mux, "send_raw", _busy)
    await run.session.fit.give_to_user()
    await run.start()
    run.viewer.say(type="mouse", event="mousePressed", x=5, y=6)
    run.viewer.say(type="text", text="late")
    await _settle()

    run.viewer.leave()
    await _settle()
    if taken_back:
        await run.session.fit.give_to_agent()
    page_free.set()
    await run.finish()

    assert ("Input.insertText" in run.mux.methods) is not taken_back


async def test_input_left_by_a_viewer_who_never_held_the_browser_still_lands() -> None:
    run = _Run()
    stream = live_stream.Stream(target_id="t1", page_session="s1")
    pending = PendingInput()
    pending.add(TextMessage(type="text", text="kept"))
    pending.leave()

    await screencast._apply_input(run.session, stream, live_stream.Viewer(None), pending)

    assert ("Input.insertText", {"text": "kept"}, "s1") in run.mux.calls


async def test_a_viewer_cannot_paste_the_clipboard_every_user_shares() -> None:
    run = _Run()
    await run.start()
    run.viewer.say(type="key", event="keyDown", key="v", windowsVirtualKeyCode=86, modifiers=2)
    run.viewer.say(type="key", event="keyDown", key="c", windowsVirtualKeyCode=67, modifiers=2)
    run.viewer.leave()
    await run.finish()

    keys = [params["key"] for params in run.mux.params_for("Input.dispatchKeyEvent") if params]
    assert keys == ["c"]


_LIST = {
    "id": 1,
    "kind": "select",
    "x": 20,
    "y": 20,
    "width": 200,
    "height": 40,
    "label": "Country",
    "value": "",
    "selected": 0,
    "min": "",
    "max": "",
    "step": "",
    "options": [{"label": "India", "group": "", "disabled": False, "hidden": False}],
}


def _told(run: _Run, kind: str) -> list[dict[str, Any]]:
    return [m for m in run.viewer.sent if m["type"] == kind]


async def test_a_desktop_is_told_of_dropdowns_only_while_the_user_holds_the_browser(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(viewer_notices, "_PLACES_READ_INTERVAL_SECONDS", 0)
    run = _Run()
    run.mux.evaluations[native_controls._READ_SCRIPT] = {"result": {"value": [_LIST]}}
    await run.start()
    run.frame("<jpeg>")
    await _settle()
    assert _told(run, "controls") == []

    await run.session.fit.give_to_user()
    await _settle()
    assert _told(run, "controls") == [{"type": "controls", "controls": [_LIST]}]

    await run.session.fit.give_to_agent()
    await _settle()
    assert _told(run, "controls")[-1] == {"type": "controls", "controls": []}
    run.viewer.leave()
    await run.finish()


@pytest.mark.parametrize("held", [True, False])
async def test_a_pick_reaches_the_page_only_while_the_user_holds_the_browser(held: bool) -> None:
    run = _Run()
    if held:
        await run.session.fit.give_to_user()
    await run.start()
    run.viewer.say(type="pick", id=4, choice=2)
    run.viewer.leave()
    await run.finish()

    ran = [p["expression"] for p in run.mux.params_for("Runtime.evaluate") if p]
    assert any(expression.endswith("(4, 2)") for expression in ran) is held
    worlds = [p["frameId"] for p in run.mux.params_for("Page.createIsolatedWorld") if p]
    assert set(worlds) == ({"t1"} if held else set())


def _asks(run: _Run, target_id: str = "t1") -> dict[str, Any]:
    keeper = run.session.questions._watching[target_id]
    dialog = {"type": "prompt", "message": "Name?", "url": "https://a.test/x", "defaultPrompt": "S"}
    return {"method": "Page.javascriptDialogOpening", "sessionId": keeper, "params": dialog}


async def test_a_question_is_put_to_the_user_and_input_behind_it_goes_nowhere() -> None:
    run = _Run()
    await run.session.fit.give_to_user()
    await run.start()
    run.mux.emit(_asks(run))
    run.viewer.say(type="text", text="behind")
    await _settle()

    question = {"number": 1, "kind": "prompt", "message": "Name?", "answer": "S", "site": "a.test"}
    assert _told(run, "question") == [{"type": "question", "question": question}]
    run.viewer.say(type="answer", number=1, accept=True, text="Ada")
    await _settle()

    answer = {"accept": True, "promptText": "Ada"}
    assert run.mux.params_for("Page.handleJavaScriptDialog") == [answer]
    assert "Input.insertText" not in run.mux.methods
    await run.mux.close()
    await run.finish()


async def test_gaias_own_question_is_neither_shown_nor_answered_by_a_watcher() -> None:
    run = _Run()
    await run.start()
    run.mux.emit(_asks(run))
    run.viewer.say(type="answer", number=1, accept=True)
    await _settle()

    assert _told(run, "question") == []
    assert "Page.handleJavaScriptDialog" not in run.mux.methods
    await run.mux.close()
    await run.finish()


async def test_an_input_the_page_answers_with_a_question_does_not_hold_the_next_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = _Run()
    send = run.mux.send_raw

    async def _held(method: str, params: Any = None, session_id: Any = None) -> dict[str, Any]:
        reply = await send(method, params, session_id)
        if method == "Input.dispatchMouseEvent":
            run.mux.emit(_asks(run))
            await asyncio.Event().wait()
        return reply

    monkeypatch.setattr(run.mux, "send_raw", _held)
    await run.session.fit.give_to_user()
    await run.start()
    run.viewer.say(type="mouse", event="mouseReleased", x=1, y=1)
    await _settle()
    keeper = run.session.questions._watching["t1"]
    run.mux.emit({"method": "Page.javascriptDialogClosed", "sessionId": keeper, "params": {}})
    run.viewer.say(type="text", text="after")
    await _settle()

    assert ("Input.insertText", {"text": "after"}, run.page_session) in run.mux.calls
    assert _told(run, "question")[-1] == {"type": "question", "question": None}
    run.viewer.leave()
    await run.finish()


async def test_a_page_the_users_click_opens_is_followed_and_one_gaia_opens_is_not() -> None:
    run = _Run()
    await run.start()
    opening = {"method": "Page.windowOpen", "params": {"url": "https://b.test/"}}

    run.mux.emit({**opening, "sessionId": run.page_session})
    await _settle()
    assert run.host.followed == []
    await run.session.fit.give_to_user()
    run.mux.emit({**opening, "sessionId": run.page_session})
    await _settle()

    assert run.host.followed == [("t1", {"t1"})]
    run.viewer.leave()
    await run.finish()


def _answered(run: _Run, target_id: str = "t1") -> dict[str, Any]:
    keeper = run.session.questions._watching[target_id]
    return {"method": "Page.javascriptDialogClosed", "sessionId": keeper, "params": {}}


async def _opened_on_a_question() -> _Run:
    """Open a view on a page that already waits on its user's answer."""
    run = _Run()
    await run.session.questions.watch("t1")
    await run.session.fit.give_to_user()
    run.mux.emit(_asks(run))
    run.task = asyncio.create_task(
        screencast.run_live_view(cast(Any, run.host), run.session, cast(Any, run.viewer))
    )
    await _settle()
    return run


async def test_a_view_opened_on_a_waiting_page_asks_first_and_shows_it_once_answered() -> None:
    run = await _opened_on_a_question()
    assert [q["question"]["number"] for q in _told(run, "question")] == [1]
    assert run.streams == []

    # What every viewer says first, before there is any picture.
    run.viewer.say(type="drawn", seq=0)
    run.viewer.say(type="viewport", width=390, height=700)
    run.viewer.say(type="text", text="unseen")
    run.viewer.say(type="answer", number=1, accept=True, text="Ada")
    await _settle()
    answer = {"accept": True, "promptText": "Ada"}
    assert run.mux.params_for("Page.handleJavaScriptDialog") == [answer]
    run.mux.emit(_answered(run))
    await run.attached(1)
    await _settle()

    # The screen's size given meanwhile counts; what was typed at a page not yet seen does not.
    assert (_FIT, _PHONE, run.page_session) in run.mux.calls
    assert "Input.insertText" not in run.mux.methods
    assert _told(run, "question")[-1] == {"type": "question", "question": None}
    run.viewer.leave()
    await run.finish()


async def test_a_viewer_who_leaves_a_question_unanswered_ends_the_view(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded = MagicMock()
    monkeypatch.setattr(log, "set", recorded)
    run = await _opened_on_a_question()

    run.viewer.leave()
    await run.finish()

    assert run.streams == []
    recorded.assert_called_with(
        browser={"session_id": run.session.session_id, "operation": "live_view_closed"}
    )


async def _left_with_a_question_open() -> tuple[_Run, str]:
    """Have a phone leave a page it had sized while that page waits on an answer."""
    run = _Run()
    await run.session.fit.give_to_user()
    await run.start()
    run.viewer.say(type="viewport", width=390, height=700)
    await _settle()
    page = run.page_session
    run.mux.emit(_asks(run))
    await _settle()
    run.mux.calls.clear()
    run.viewer.leave()
    await run.finish()
    await _settle()
    return run, page


async def test_a_page_left_waiting_on_an_answer_is_let_go_of_only_once_it_has_one() -> None:
    run, page = await _left_with_a_question_open()
    # It takes nothing until then, its own size included.
    assert run.mux.calls == []

    run.mux.emit(_answered(run))
    await _settle()

    assert (_UNFIT, None, page) in run.mux.calls
    assert ("Page.stopScreencast", None, page) in run.mux.calls
    assert run.mux.detached == [page]


async def test_a_page_left_waiting_is_forgotten_when_its_session_ends() -> None:
    run, page = await _left_with_a_question_open()

    await run.mux.close()
    await _settle()

    assert run.session.fit.applied(page) is None
    assert run.mux.calls == []


async def test_only_the_screens_size_waits_behind_a_question_and_input_after_it_lands() -> None:
    run = _Run()
    await run.session.fit.give_to_user()
    await run.start()
    run.mux.emit(_asks(run))
    run.viewer.say(type="text", text="behind")
    run.viewer.say(type="viewport", width=390, height=700)
    run.viewer.say(type="text", text="after")
    await _settle()
    assert _FIT not in run.mux.methods

    run.mux.emit(_answered(run))
    await _settle()

    assert (_FIT, _PHONE, run.page_session) in run.mux.calls
    typed = [p["text"] for p in run.mux.params_for("Input.insertText") if p]
    assert typed == ["after"]
    run.viewer.leave()
    await run.finish()


async def test_a_phone_turned_behind_a_question_does_not_hold_the_page_from_its_other_viewer() -> (
    None
):
    """What the other viewer then did behind the question waited, and landed on the page once it was answered."""
    run = _Run()
    await run.session.fit.give_to_user()
    await run.start()
    run.mux.emit(_asks(run))
    await _settle()

    run.viewer.say(type="viewport", width=390, height=700)
    await _settle()

    assert not run.session.live_pages["t1"].free.locked()
    run.mux.emit(_answered(run))
    await _settle()
    assert (_FIT, _PHONE, run.page_session) in run.mux.calls
    run.viewer.leave()
    await run.finish()


async def test_a_size_given_as_a_question_opens_still_counts_once_it_is_answered() -> None:
    run = _Run()
    await run.session.fit.give_to_user()
    await run.start()
    page = run.session.live_pages["t1"]
    async with page.free:
        run.viewer.say(type="viewport", width=390, height=700)
        await _settle()
        run.mux.emit(_asks(run))
        await _settle()
    await _settle()
    assert _FIT not in run.mux.methods

    run.mux.emit(_answered(run))
    await _settle()

    assert (_FIT, _PHONE, run.page_session) in run.mux.calls
    run.viewer.leave()
    await run.finish()


@pytest.mark.parametrize(
    ("said", "offered"),
    [
        ({"text": "4", "paste": True}, True),
        ({"text": "42"}, True),
        ({"text": "4"}, False),
    ],
    ids=["pasted-character", "whole-text", "typed-character"],
)
@pytest.mark.parametrize("page_takes_it", [True, False])
async def test_text_given_whole_is_offered_to_the_page_before_it_is_typed(
    monkeypatch: pytest.MonkeyPatch, said: dict[str, Any], offered: bool, page_takes_it: bool
) -> None:
    offer = AsyncMock(return_value=page_takes_it)
    monkeypatch.setattr(screencast, "taken_by_page", offer)
    run = _Run()
    await run.start()
    run.viewer.say(type="text", **said)
    run.viewer.leave()
    await run.finish()

    pasted = bool(said.get("paste"))
    expected = [call(run.mux, run.page_session, said["text"], pasted=pasted)] if offered else []
    assert offer.await_args_list == expected
    assert ("Input.insertText" in run.mux.methods) is not (offered and page_takes_it)


async def test_a_question_gaia_met_is_put_to_the_user_once_they_hold_the_browser() -> None:
    run = _Run()
    await run.start()
    run.mux.emit(_asks(run))
    await _settle()
    assert _told(run, "question") == []

    await run.session.fit.give_to_user()
    await _settle()

    assert [q["question"]["number"] for q in _told(run, "question")] == [1]
    await run.mux.close()
    await run.finish()


async def test_a_session_that_ends_while_its_page_waits_ends_the_view() -> None:
    run = await _opened_on_a_question()

    await run.mux.close()

    await run.finish()
    assert run.streams == []


async def test_a_socket_that_closes_under_a_question_ends_the_view_cleanly() -> None:
    run = await _opened_on_a_question()
    run.viewer.closed_under_read = True

    run.viewer.leave()

    await run.finish()
    assert run.streams == []
