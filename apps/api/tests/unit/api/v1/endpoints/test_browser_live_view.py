"""The live view, recap and step frames, opened only by the authority each was handed out with.

Runs the real live codes, takeover tokens and session registry against a
per-test Redis; only the viewer's socket and the host's stream are stand-ins.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
import time
from types import SimpleNamespace
from typing import Any, Self, cast

import fakeredis.aioredis
from fastapi import FastAPI, Request, Response, WebSocket, status
from httpx import ASGITransport, AsyncClient
import pytest
from starlette.websockets import WebSocketDisconnect, WebSocketState
from tests.helpers import JOSE_MINTED_TAKEOVER_TOKEN, captured_wide_event, hostile_jwts
from websockets.exceptions import ConnectionClosedError
from websockets.frames import Close

from app.api.v1.endpoints import browser_live_view as blv
from app.config.settings import settings
from app.constants.browser import BrowserEngine, HandoffMode, LiveViewCloseCode, SensitiveCategory
from app.constants.http import API_V1_PREFIX
from app.schemas.browser import BrowserTaskFrame
from app.services.browser import takeover_token
from app.services.browser.live_code import mint_live_code, revoke_handoff_live_code
from app.services.browser.paused import PausedBrowser, save_paused
from app.services.browser.replay import create_replay_link
from app.services.browser.session import BrowserHostSession
from app.services.browser.shot_store import store_step_screenshot
from app.services.browser.store import BrowserRecord, PendingHandoff, save_record, take_record
from app.services.browser.takeover_token import create_takeover_token


async def _register(session_id: str, user_id: str, *, live_ws: str | None) -> None:
    """Open a live browser on session_id for user_id: its record carries the registry entry the live view reads."""
    host = BrowserHostSession(
        session_id=session_id,
        cdp_url=f"ws://host/cdp/{session_id}",
        host_url="http://host",
        engine=BrowserEngine.CHROMIUM,
        live_ws=live_ws,
        start_domain=None,
    )
    browser = BrowserRecord(user_id=user_id, host=host, task="Look", source=None, opened_at=0.0)
    await save_record(f"c-{session_id}", browser)


pytestmark = pytest.mark.unit

_BASE = "https://browser.test"
_HOST_STREAM = "ws://host/live/sess-1"


@pytest.fixture(autouse=True)
def _live_view_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "BROWSER_TAKEOVER_TOKEN_SECRET", "s" * 40, raising=False)
    monkeypatch.setattr("app.services.browser.links.settings.HOST", _BASE)


@pytest.fixture
def events() -> list[dict[str, Any]]:
    """Each request's wide event, in order."""
    return []


@pytest.fixture
async def client(
    fake_redis: fakeredis.aioredis.FakeRedis, events: list[dict[str, Any]]
) -> AsyncIterator[AsyncClient]:
    app = FastAPI()
    app.include_router(blv.router, prefix=API_V1_PREFIX)

    @app.middleware("http")
    async def _wide_event(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        async with captured_wide_event() as event:
            events.append(event)
            return await call_next(request)

    async with AsyncClient(transport=ASGITransport(app=app), base_url=_BASE) as http:
        yield http


class _Observed:
    """A fake socket end a test can wait on: every change it records wakes the waiters."""

    def __init__(self) -> None:
        self._changed = asyncio.Condition()

    async def _record(self) -> None:
        async with self._changed:
            self._changed.notify_all()

    async def until(self, holds: Callable[[], bool]) -> None:
        """Return once holds() is true, as of the last change this end recorded."""
        async with asyncio.timeout(2), self._changed:
            await self._changed.wait_for(holds)


class _Viewer(_Observed):
    """The viewer's end of a live-view socket: what it was sent, and how it was closed."""

    def __init__(
        self, says: list[str] | None = None, *, gone: bool = False, leaves: bool = False
    ) -> None:
        super().__init__()
        #: The viewer has left: a send fails the way Starlette fails one on a closed socket.
        self._gone = gone
        #: The viewer closes its end once it has said everything.
        self._leaves = leaves
        self.application_state = WebSocketState.CONNECTED
        self.client_state = WebSocketState.CONNECTED
        self.accepted = False
        self.close_code: int | None = None
        self.received: list[bytes | str] = []
        self._says = list(says or [])

    async def accept(self) -> None:
        self.accepted = True
        await self._record()

    async def close(self, code: int = status.WS_1000_NORMAL_CLOSURE) -> None:
        if self.client_state is WebSocketState.DISCONNECTED:
            # What uvicorn raises for a close sent on a connection the client already closed.
            raise RuntimeError(
                "Unexpected ASGI message 'websocket.close', after sending 'websocket.close' "
                "or response already completed."
            )
        self.close_code = code
        self.application_state = WebSocketState.DISCONNECTED
        await self._record()

    async def send_bytes(self, data: bytes) -> None:
        if self._gone:
            self.client_state = WebSocketState.DISCONNECTED
            raise RuntimeError('Cannot call "send" once a close message has been sent.')
        self.received.append(data)
        await self._record()

    async def send_text(self, data: str) -> None:
        self.received.append(data)
        await self._record()

    async def receive_text(self) -> str:
        if self._says:
            return self._says.pop(0)
        if self._leaves:
            self.client_state = WebSocketState.DISCONNECTED
            await self._record()
            raise WebSocketDisconnect
        await asyncio.Event().wait()
        raise WebSocketDisconnect


class _HostStream(_Observed):
    """The host's live stream: sends its frames, records input, and stays open until closed."""

    def __init__(self, frames: list[bytes | str] | None = None) -> None:
        super().__init__()
        self.opened = False
        #: The code the host closed with, once it has; set by end().
        self.close_code: int | None = None
        self._frames = list(frames or [])
        self._closed = asyncio.Event()
        self.input: list[str] = []
        self.dialed: list[tuple[str, int | None]] = []

    def connect(self, url: str, max_size: int | None = 2**20) -> _HostStream:
        self.dialed.append((url, max_size))
        return self

    async def __aenter__(self) -> Self:
        self.opened = True
        await self._record()
        return self

    async def __aexit__(self, *_exc: object) -> None:
        self._closed.set()

    def __aiter__(self) -> _HostStream:
        return self

    async def __anext__(self) -> bytes | str:
        if self._frames:
            return self._frames.pop(0)
        if self.close_code is not None:
            # What websockets raises once the host closes with an application code.
            frame = Close(self.close_code, "")
            raise ConnectionClosedError(frame, frame, rcvd_then_sent=True)
        await self._closed.wait()
        raise StopAsyncIteration

    def end(self, code: int) -> None:
        """Close from the host's side with code once its frames are sent."""
        self.close_code = code

    async def send(self, message: str) -> None:
        self.input.append(message)
        await self._record()


@pytest.fixture
def host(monkeypatch: pytest.MonkeyPatch) -> _HostStream:
    stream = _HostStream()
    monkeypatch.setattr("app.api.v1.endpoints.browser_live_view.websockets.connect", stream.connect)
    return stream


def _watch(viewer: _Viewer, code: str, token: str | None = None) -> asyncio.Task[None]:
    return asyncio.create_task(blv.live_view_ws(cast(WebSocket, viewer), code, t=token))


# --- step frames and the recap --------------------------------------------------


async def test_a_frame_the_worker_stored_is_served_by_the_url_it_returned(
    client: AsyncClient, events: list[dict[str, Any]]
) -> None:
    url = await store_step_screenshot(b"\xff\xd8jpeg-payload", "sess-1", 2)
    assert url is not None

    resp = await client.get(url.removeprefix(_BASE))

    assert (resp.status_code, resp.content) == (200, b"\xff\xd8jpeg-payload")
    assert resp.headers["content-type"] == "image/jpeg"
    for missing in (
        url.removeprefix(_BASE).replace("/2.jpg", "/3.jpg"),
        "/api/v1/browser/shots/never/2.jpg",
    ):
        resp = await client.get(missing)
        assert (resp.status_code, resp.json()["detail"]) == (404, "Screenshot not found or expired")
    assert [event["browser"]["operation"] for event in events] == ["step_screenshot"] * 3


@pytest.mark.parametrize("index", ["..", "%2e%2e", "-", "1.jpg", "step_1"])
async def test_a_non_integer_frame_index_is_refused_by_the_route_itself(
    client: AsyncClient, index: str
) -> None:
    url = await store_step_screenshot(b"jpeg", "sess-1", 1)
    assert url is not None
    code = url.split("/shots/")[1].split("/")[0]

    assert (await client.get(f"/api/v1/browser/shots/{code}/{index}.jpg")).status_code == 422


async def test_a_recap_code_opens_its_frames_and_an_unknown_one_does_not(
    client: AsyncClient, events: list[dict[str, Any]]
) -> None:
    frame = BrowserTaskFrame(url="https://cdn/1.jpg", caption="Opened your AWS case")
    link = await create_replay_link("sess-1", [frame])
    assert link is not None
    code = link.rsplit("/recap/", 1)[1]

    recap = await client.get(f"/api/v1/browser/replays/{code}")
    missing = await client.get("/api/v1/browser/replays/never-minted")

    assert recap.status_code == 200
    assert recap.json() == {
        "frames": [{"url": "https://cdn/1.jpg", "caption": "Opened your AWS case"}]
    }
    assert (missing.status_code, missing.json()["detail"]) == (404, "Recap not found or expired")
    assert [event["browser"] for event in events] == [
        {"operation": "replay_frames", "session_id": "sess-1"},
        {"operation": "replay_frames"},
    ]


# --- the live socket ------------------------------------------------------------


async def test_a_socket_relays_frames_out_and_input_in(
    fake_redis: fakeredis.aioredis.FakeRedis, host: _HostStream
) -> None:
    await _register("sess-1", "u1", live_ws=_HOST_STREAM)
    host._frames = [b"\xff\xd8frame", '{"type":"meta"}']
    viewer = _Viewer(says=['{"type":"click"}'])

    async with captured_wide_event() as event:
        watching = _watch(viewer, "sess-1", create_takeover_token("sess-1", "u1"))
        await viewer.until(lambda: len(viewer.received) == 2)
        await host.until(lambda: bool(host.input))

    assert viewer.accepted
    assert event["browser"] == {"operation": "live_view_ws", "session_id": "sess-1"}
    # Unbounded: a full-page frame is larger than websockets' 1 MiB default.
    assert host.dialed == [(_HOST_STREAM, None)]
    assert viewer.received == [b"\xff\xd8frame", '{"type":"meta"}']
    assert host.input == ['{"type":"click"}']
    watching.cancel()
    await asyncio.gather(watching, return_exceptions=True)


@pytest.mark.parametrize(
    ("target", "token", "why"),
    [
        ("sess-1", "not-a-token", "Invalid or expired link"),
        ("sess-2", ("sess-1", "u1"), "Link does not match this session"),
        ("sess-1", ("sess-1", "intruder"), "Not authorized for this session"),
    ],
)
async def test_anything_else_is_closed_as_a_policy_violation_unopened_saying_why(
    fake_redis: fakeredis.aioredis.FakeRedis,
    host: _HostStream,
    target: str,
    token: tuple[str, str] | str,
    why: str,
) -> None:
    await _register("sess-1", "u1", live_ws=_HOST_STREAM)
    await _register("sess-2", "u2", live_ws=_HOST_STREAM)
    sent = create_takeover_token(*token) if isinstance(token, tuple) else token
    viewer = _Viewer()

    async with captured_wide_event() as event:
        await _watch(viewer, target, sent)

    assert (viewer.accepted, viewer.close_code) == (False, status.WS_1008_POLICY_VIOLATION)
    assert host.dialed == []
    (refusal,) = event["warnings"]
    assert "refused" in refusal["msg"]
    assert refusal["reason"] == why


@pytest.mark.parametrize(
    ("target", "token", "why"),
    [
        # Also what a raw session id without a token gets: there is no cookie path.
        ("a-spent-code", None, "Live view not found or expired"),
        ("sess-over", ("sess-over", "u1"), "Not authorized for this session"),
    ],
)
async def test_a_link_with_nothing_left_to_open_says_so_in_a_way_a_browser_can_read(
    fake_redis: fakeredis.aioredis.FakeRedis,
    host: _HostStream,
    target: str,
    token: tuple[str, str] | None,
    why: str,
) -> None:
    """A browser learns a close code only from a socket that opened; without one it redials."""
    viewer = _Viewer()

    async with captured_wide_event() as event:
        await _watch(viewer, target, create_takeover_token(*token) if token else None)

    assert (viewer.accepted, viewer.close_code) == (True, 4404)
    assert host.dialed == []
    assert event["warnings"][-1]["reason"] == why


async def _handoff_waits(session_id: str, handoff_id: str) -> str:
    """Hand a step of session_id over to u1 and return its link's code."""
    host = BrowserHostSession(
        session_id=session_id,
        cdp_url=f"ws://host/cdp/{session_id}",
        host_url="http://host",
        engine=BrowserEngine.CHROMIUM,
        live_ws=_HOST_STREAM,
        start_domain=None,
    )
    browser = BrowserRecord(user_id="u1", host=host, task="Look", source=None, opened_at=0.0)
    browser.handoff = PendingHandoff(
        handoff_id=handoff_id,
        category=SensitiveCategory.CREDENTIALS,
        mode=HandoffMode.TAKE_OVER,
        url="https://shop.test/login",
    )
    await save_record(f"c-{session_id}", browser)
    return await mint_live_code(session_id, "u1", handoff_id, f"c-{session_id}")


async def _pause_on(conversation_id: str, handoff_id: str | None) -> None:
    """Release the conversation's browser and keep what reopens it, as a pause does."""
    await take_record(conversation_id)
    await save_paused(
        conversation_id,
        PausedBrowser(
            user_id="u1", task="Look", source=None, url="https://shop.test/", handoff_id=handoff_id
        ),
    )
    await revoke_handoff_live_code("h1")


@pytest.mark.regression
async def test_a_link_opened_hours_later_says_its_step_still_waits_not_that_it_ended(
    fake_redis: fakeredis.aioredis.FakeRedis, host: _HostStream
) -> None:
    """A user back after hours read "Session ended" on a browser GAIA had only paused."""
    code = await _handoff_waits("sess-1", "h1")
    await _pause_on("c-sess-1", "h1")
    viewer = _Viewer()

    async with captured_wide_event() as event:
        await _watch(viewer, code)

    # Accepted first: a refusal before that reaches the page as a 403 with no code.
    assert (viewer.accepted, viewer.close_code) == (True, 4410)
    assert host.dialed == []
    assert event["warnings"][0]["reason"] == "Live view not found or expired"


async def test_a_page_left_open_until_its_browser_is_paused_is_told_the_step_still_waits(
    fake_redis: fakeredis.aioredis.FakeRedis, host: _HostStream
) -> None:
    code = await _handoff_waits("sess-1", "h1")
    viewer = _Viewer()
    watching = _watch(viewer, code)
    await host.until(lambda: host.opened)

    await _pause_on("c-sess-1", "h1")

    await asyncio.wait_for(watching, timeout=2)
    assert viewer.close_code == LiveViewCloseCode.LINK_LAPSED


async def test_a_link_that_lapses_before_its_browser_is_paused_still_waits(
    fake_redis: fakeredis.aioredis.FakeRedis, host: _HostStream
) -> None:
    code = await _handoff_waits("sess-1", "h1")
    await fake_redis.delete(f"browser:livecode:{code}")
    viewer = _Viewer()

    await _watch(viewer, code)

    assert viewer.close_code == LiveViewCloseCode.LINK_LAPSED


async def test_a_link_still_good_whose_browser_was_paused_early_waits_too(
    fake_redis: fakeredis.aioredis.FakeRedis, host: _HostStream
) -> None:
    """The cap on open browsers pauses one before its link runs out."""
    code = await _handoff_waits("sess-1", "h1")
    await take_record("c-sess-1")
    await save_paused(
        "c-sess-1",
        PausedBrowser(
            user_id="u1", task="Look", source=None, url="https://shop.test/", handoff_id="h1"
        ),
    )
    viewer = _Viewer()

    await _watch(viewer, code)

    assert viewer.close_code == LiveViewCloseCode.LINK_LAPSED


@pytest.mark.parametrize("paused_on", ["h2", None])
async def test_a_link_whose_own_step_is_over_is_gone_though_another_waits(
    fake_redis: fakeredis.aioredis.FakeRedis, host: _HostStream, paused_on: str | None
) -> None:
    code = await _handoff_waits("sess-1", "h1")
    await _pause_on("c-sess-1", paused_on)
    viewer = _Viewer()

    await _watch(viewer, code)

    assert (viewer.accepted, viewer.close_code) == (True, LiveViewCloseCode.SESSION_GONE)


async def test_a_code_never_handed_out_or_for_anothers_session_opens_nothing(
    fake_redis: fakeredis.aioredis.FakeRedis, host: _HostStream
) -> None:
    """A raw session id with no token is no authority: there is no cookie path."""
    await _register("sess-1", "someone-else", live_ws=_HOST_STREAM)
    code = await mint_live_code("sess-1", "u1", "h1", "c-sess-1")

    for target, why in (
        ("sess-1", "Live view not found or expired"),
        (code, "Not authorized for this session"),
    ):
        viewer = _Viewer()
        async with captured_wide_event() as event:
            await _watch(viewer, target)
        assert viewer.close_code == LiveViewCloseCode.SESSION_GONE
        assert event["warnings"][0]["reason"] == why
    assert host.dialed == []


@pytest.mark.parametrize("kind", sorted(hostile_jwts({}, "s")))
async def test_a_hostile_takeover_token_is_refused_unopened(
    fake_redis: fakeredis.aioredis.FakeRedis, host: _HostStream, kind: str
) -> None:
    await _register("sess-1", "u1", live_ws=_HOST_STREAM)
    claims = {"sub": "u1", "session_id": "sess-1", "role": "browser_takeover"}
    token = hostile_jwts({**claims, "exp": int(time.time()) + 600}, "s" * 40)[kind]
    viewer = _Viewer()

    async with captured_wide_event() as event:
        await _watch(viewer, "sess-1", token)

    assert (viewer.accepted, viewer.close_code) == (False, status.WS_1008_POLICY_VIOLATION)
    assert host.dialed == []
    assert event["warnings"][-1]["reason"] == "Invalid or expired link"


async def test_a_takeover_token_minted_by_python_jose_opens_its_session(
    fake_redis: fakeredis.aioredis.FakeRedis, host: _HostStream, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "BROWSER_TAKEOVER_TOKEN_SECRET", "x" * 40, raising=False)
    await _register("sess-jose", "u-jose", live_ws=_HOST_STREAM)
    viewer = _Viewer()

    watching = _watch(viewer, "sess-jose", JOSE_MINTED_TAKEOVER_TOKEN)
    await host.until(lambda: bool(host.dialed))

    assert viewer.accepted
    assert host.dialed == [(_HOST_STREAM, None)]
    watching.cancel()
    await asyncio.gather(watching, return_exceptions=True)


async def test_a_session_with_no_host_stream_closes_as_gone(
    fake_redis: fakeredis.aioredis.FakeRedis, host: _HostStream
) -> None:
    await _register("sess-1", "u1", live_ws=None)
    viewer = _Viewer()

    async with captured_wide_event() as event:
        await _watch(viewer, "sess-1", create_takeover_token("sess-1", "u1"))

    assert (viewer.accepted, viewer.close_code) == (True, 4404)
    assert event["browser"] == {"operation": "live_view_ws", "session_id": "sess-1"}
    (gone,) = event["warnings"]
    assert gone["msg"].endswith("browser live view has no host stream")
    assert gone["reason"] == "no_host_stream"


async def test_a_bot_link_socket_closes_the_moment_its_handoff_settles(
    fake_redis: fakeredis.aioredis.FakeRedis, host: _HostStream
) -> None:
    """Settled, nobody is to watch or drive that browser any more, an open socket included."""
    await _register("sess-1", "u1", live_ws=_HOST_STREAM)
    code = await mint_live_code("sess-1", "u1", "h1", "c1")
    viewer = _Viewer()
    watching = _watch(viewer, code)
    await host.until(lambda: host.opened)
    # Open for as long as the handoff waits.
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(asyncio.shield(watching), 0.05)

    await revoke_handoff_live_code("h1")

    await asyncio.wait_for(watching, timeout=2)
    # Not a drop: redialled, the link would only be refused.
    assert viewer.close_code == LiveViewCloseCode.SESSION_GONE


async def test_a_web_socket_ends_when_its_token_lapses(
    fake_redis: fakeredis.aioredis.FakeRedis, host: _HostStream, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _register("sess-1", "u1", live_ws=_HOST_STREAM)
    token = create_takeover_token("sess-1", "u1")
    expiry = takeover_token.verify_takeover_token(token).exp
    # The token is read as a few milliseconds from lapsing.
    monkeypatch.setattr(takeover_token, "time", SimpleNamespace(time=lambda: expiry - 0.01))
    viewer = _Viewer()

    # Inside the token's last moments, not some floor of its own.
    await asyncio.wait_for(_watch(viewer, "sess-1", token), timeout=0.5)

    # A drop: the web card redials with the token it renews.
    assert (viewer.accepted, viewer.close_code) == (True, status.WS_1000_NORMAL_CLOSURE)


@pytest.mark.parametrize(
    ("host_code", "viewer_code"),
    [
        (LiveViewCloseCode.SESSION_GONE, LiveViewCloseCode.SESSION_GONE),
        # Any other close is a drop the viewer redials.
        (status.WS_1011_INTERNAL_ERROR, status.WS_1000_NORMAL_CLOSURE),
    ],
)
async def test_a_session_that_ends_tells_the_viewer_it_is_gone_rather_than_dropped(
    fake_redis: fakeredis.aioredis.FakeRedis,
    host: _HostStream,
    host_code: int,
    viewer_code: int,
) -> None:
    await _register("sess-1", "u1", live_ws=_HOST_STREAM)
    host._frames = [b"\xff\xd8last-frame"]
    host.end(host_code)
    viewer = _Viewer()

    async with captured_wide_event() as event:
        await asyncio.wait_for(
            _watch(viewer, "sess-1", create_takeover_token("sess-1", "u1")), timeout=2
        )

    assert viewer.received == [b"\xff\xd8last-frame"]
    assert viewer.close_code == viewer_code
    assert "warnings" not in event


async def test_an_unreachable_host_closes_the_viewer(
    fake_redis: fakeredis.aioredis.FakeRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _refused(url: str, max_size: int | None = None) -> object:
        raise OSError("connection refused")

    monkeypatch.setattr("app.api.v1.endpoints.browser_live_view.websockets.connect", _refused)
    await _register("sess-1", "u1", live_ws=_HOST_STREAM)
    viewer = _Viewer()

    async with captured_wide_event() as event:
        await asyncio.wait_for(
            _watch(viewer, "sess-1", create_takeover_token("sess-1", "u1")), timeout=2
        )

    assert viewer.accepted and viewer.close_code is not None
    (unreachable,) = event["warnings"]
    assert "unreachable" in unreachable["msg"]
    assert unreachable["error_type"] == "OSError"


async def test_a_viewer_gone_mid_frame_ends_the_proxy_without_an_error(
    fake_redis: fakeredis.aioredis.FakeRedis, host: _HostStream
) -> None:
    """Starlette answers a send on a closed socket with a bare RuntimeError: a disconnect, not a fault."""
    await _register("sess-1", "u1", live_ws=_HOST_STREAM)
    host._frames = [b"frame"]
    viewer = _Viewer(gone=True)

    await asyncio.wait_for(_watch(viewer, "sess-1", create_takeover_token("sess-1", "u1")), 2)

    assert viewer.close_code is None


@pytest.mark.regression
async def test_a_viewer_that_leaves_ends_the_proxy_without_closing_its_socket_again(
    fake_redis: fakeredis.aioredis.FakeRedis, host: _HostStream
) -> None:
    await _register("sess-1", "u1", live_ws=_HOST_STREAM)
    viewer = _Viewer(leaves=True)

    await asyncio.wait_for(_watch(viewer, "sess-1", create_takeover_token("sess-1", "u1")), 2)

    assert viewer.accepted and viewer.close_code is None
