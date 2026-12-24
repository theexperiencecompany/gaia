"""Unit tests for the device tunnel WebSocket connect ordering.

The online handler must hold the down-channel subscription before enqueueing
warmup: Redis drops pub/sub frames with no subscriber, which surfaces as a
warmup open-timeout and leaves the server's tools undiscoverable until the
next reconnect.
"""

import asyncio
import contextlib
import json
import time
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import WebSocketDisconnect
from fastapi.exceptions import WebSocketException
import pytest

from app.api.v1.endpoints import device_ws as ws_module
from app.constants import device_bridge
from app.constants.device_bridge import (
    DEVICE_TOKEN_AUDIENCE,
    FRAME_EXEC_EXIT,
    FRAME_EXEC_OPEN,
    FRAME_EXEC_STDERR,
    FRAME_EXEC_STDOUT,
    FRAME_MCP_CLOSE,
    FRAME_MCP_ERROR,
    FRAME_MCP_MSG,
    FRAME_MCP_OPEN,
    FRAME_MCP_OPENED,
)
from app.constants.log_tags import LogTag
from app.services.device import device_auth
from tests.helpers import (
    JOSE_AGENT_DEVICE_SECRET,
    JOSE_MINTED_DEVICE_TOKEN,
    captured_wide_event,
    hostile_jwts,
    last_await,
    present,
)

_MODULE = "app.api.v1.endpoints.device_ws"
_DEVICE_TEST_SECRET = "device-ws-test-secret-" + "x" * 24  # pragma: allowlist secret


def _device_claims() -> dict[str, object]:
    return {
        "sub": "u1",
        "device_id": "d1",
        "aud": DEVICE_TOKEN_AUDIENCE,
        "role": "device",
        "exp": int(time.time()) + 600,
    }


def _socket() -> MagicMock:
    ws = MagicMock()
    ws.headers = {"authorization": "Bearer device-token"}
    ws.accept = AsyncMock()
    ws.close = AsyncMock()
    ws.send_text = AsyncMock()
    return ws


def _manager() -> MagicMock:
    manager = MagicMock()
    manager.owns = MagicMock(return_value=False)
    return manager


async def _run_handler(ws, relay, enqueue, receive=None, **replaced):
    """Serve ws with its collaborators stubbed; replaced names module functions to stub another way."""
    if receive is None:
        receive = AsyncMock(side_effect=WebSocketDisconnect())
    with (
        patch.object(
            ws_module, "verify_device_token", return_value={"device_id": "d1", "user_id": "u1"}
        ),
        patch.object(ws_module, "get_active_device", AsyncMock(return_value=object())),
        # The connect-time paywall is covered by its own tests; these pin ordering for a Pro user.
        patch.object(ws_module, "is_paid", AsyncMock(return_value=True)),
        patch.object(ws_module, "mark_offline", AsyncMock()),
        patch.object(ws_module, "device_connection_manager", _manager()),
        patch.object(ws_module, "enqueue_device_server_warmup", enqueue),
        patch.object(ws_module, "_down_relay", relay),
        patch.object(ws_module, "_receive_loop", receive),
        # create: the regression tests here replay on a tree that has no close_revoked.
        patch.multiple(
            ws_module,
            create=True,
            **{
                "_heartbeat": AsyncMock(),
                "mark_online": AsyncMock(),
                "close_revoked": AsyncMock(return_value=[]),
                **replaced,
            },
        ),
    ):
        await ws_module.device_ws(ws)
    return receive


@pytest.mark.asyncio
async def test_warmup_enqueued_only_after_relay_subscribes():
    """The relay task starts first and the enqueue waits for its subscribe-ready signal — reversing the order drops the open frame."""
    order: list[str] = []
    seen: dict[str, object] = {}
    ws = _socket()

    async def fake_relay(websocket, device_id, sessions, ready=None):
        order.append("relay-start")
        seen["relay"] = (websocket, device_id, ready)
        await asyncio.sleep(0)
        present(ready).set()
        order.append("relay-subscribed")

    async def fake_enqueue(device_id, *args, **kwargs):
        order.append("enqueue")
        seen["enqueue"] = (device_id, args, kwargs)

    receive = await _run_handler(ws, fake_relay, fake_enqueue)

    assert order.index("relay-subscribed") < order.index("enqueue")
    # relay/warmup/reader must all get the same socket, device id, and
    # readiness event — a blanked or swapped arg here would silently
    # misroute the connection without failing any assertion by itself.
    relay = seen["relay"]
    assert isinstance(relay, tuple)
    relay_ws, relay_device, relay_ready = relay
    assert relay_ws is ws
    assert relay_device == "d1"
    assert isinstance(relay_ready, asyncio.Event) and relay_ready.is_set()
    assert seen["enqueue"] == ("d1", (), {})
    assert last_await(receive).args[:3] == (ws, "d1", "u1")
    state = last_await(receive).args[3]
    assert set(state) == {"last_recv"} and isinstance(state["last_recv"], float)


@pytest.mark.asyncio
async def test_stalled_relay_does_not_block_the_socket():
    """A subscribe that never lands still lets the socket connect: the wait is bounded and the enqueue proceeds."""
    enqueued = asyncio.Event()

    async def stalled_relay(websocket, device_id, sessions, ready=None):
        await asyncio.sleep(60)

    async def fake_enqueue(device_id, server_keys=None):
        enqueued.set()

    with patch.object(ws_module, "DEVICE_RELAY_READY_TIMEOUT_SECONDS", 0.01):
        async with captured_wide_event() as event:
            await asyncio.wait_for(_run_handler(_socket(), stalled_relay, fake_enqueue), 10)

    assert enqueued.is_set()
    # The stall is observable with its device — a silent proceed hides a
    # relay that will drop every subsequent down frame.
    (warning,) = event["warnings"]
    assert "Down relay not subscribed before warmup" in warning["msg"]
    assert warning["device_id"] == "d1"


@pytest.mark.asyncio
async def test_enqueue_failure_is_logged_with_its_cause_and_not_fatal():
    """A Redis outage on the enqueue must not fail the socket, but the failure and its cause must still reach the wide event."""
    enqueued = asyncio.Event()

    async def fake_relay(websocket, device_id, sessions, ready=None):
        present(ready).set()

    async def failing_enqueue(device_id, *args, **kwargs):
        enqueued.set()
        raise ConnectionError("redis down")

    with patch.object(ws_module, "DEVICE_RELAY_READY_TIMEOUT_SECONDS", 0.01):
        async with captured_wide_event() as event:
            # Must not raise: the connect handler keeps the socket alive.
            await asyncio.wait_for(_run_handler(_socket(), fake_relay, failing_enqueue), 10)

    assert enqueued.is_set()
    (warning,) = event["warnings"]
    assert "Failed to enqueue device warmup on connect" in warning["msg"]
    assert warning["device_id"] == "d1"
    assert warning["error"] == "redis down"
    assert warning["error_type"] == "ConnectionError"


@pytest.mark.asyncio
async def test_relay_signals_only_after_subscribe_returns():
    """The readiness signal fires after subscribe() resolves — not before."""
    events: list[str] = []
    pubsub = MagicMock()

    async def fake_get_message(**kwargs):
        # Yield like real Redis I/O: a bare AsyncMock never suspends, and the
        # tight poll loop would starve the event loop (and its timers).
        await asyncio.sleep(0.01)

    pubsub.get_message = AsyncMock(side_effect=fake_get_message)

    async def fake_subscribe(channel):
        events.append("subscribe")

    pubsub.subscribe = AsyncMock(side_effect=fake_subscribe)
    pubsub.unsubscribe = AsyncMock()
    pubsub.aclose = AsyncMock()
    redis = MagicMock()
    redis.pubsub = MagicMock(return_value=pubsub)
    ws = _socket()
    ready = asyncio.Event()

    with patch.object(ws_module.redis_cache, "redis", redis):
        task = asyncio.create_task(ws_module._down_relay(ws, "d1", {}, ready))
        await asyncio.wait_for(ready.wait(), 5)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    assert events == ["subscribe"]
    pubsub.subscribe.assert_awaited_once_with("device:down:d1")


@pytest.mark.asyncio
async def test_relay_without_redis_still_signals_ready():
    """No Redis means no subscription is possible — signal anyway so the handler's bounded wait never stalls."""
    ready = asyncio.Event()
    with patch.object(ws_module.redis_cache, "redis", None):
        await ws_module._down_relay(_socket(), "d1", {}, ready)
    assert ready.is_set()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("token_info", "active_device", "expected_reason"),
    [
        (None, object(), "device token missing or invalid"),
        ({"device_id": "d1", "user_id": "u1"}, None, "device revoked"),
    ],
)
async def test_a_refused_dial_raises_with_the_reason_the_daemon_is_told(
    token_info, active_device, expected_reason
):
    """The close reason is the only clue the daemon's own log gets about why it was cut off."""
    ws = _socket()
    with (
        patch.object(ws_module, "verify_device_token", return_value=token_info),
        patch.object(ws_module, "get_active_device", AsyncMock(return_value=active_device)),
    ):
        with pytest.raises(WebSocketException) as exc:
            await ws_module.device_ws(ws)

    assert exc.value.code == 1008
    assert exc.value.reason == expected_reason
    ws.accept.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", sorted(hostile_jwts({}, "s")))
async def test_a_hostile_device_token_is_refused_at_the_socket(monkeypatch, kind: str) -> None:
    monkeypatch.setattr(device_auth, "_SECRET", _DEVICE_TEST_SECRET)
    ws = _socket()
    token = hostile_jwts(_device_claims(), _DEVICE_TEST_SECRET)[kind]
    ws.headers = {"authorization": f"Bearer {token}"}
    get_active = AsyncMock(return_value=object())
    with patch.object(ws_module, "get_active_device", get_active):
        with pytest.raises(WebSocketException) as exc:
            await ws_module.device_ws(ws)

    assert (exc.value.code, exc.value.reason) == (1008, "device token missing or invalid")
    get_active.assert_not_awaited()
    ws.accept.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_device_token_minted_by_python_jose_gets_past_the_socket_auth(monkeypatch) -> None:
    """The token authenticates, so the dial reaches the revocation lookup for its own device."""
    monkeypatch.setattr(device_auth, "_SECRET", JOSE_AGENT_DEVICE_SECRET)
    ws = _socket()
    ws.headers = {"authorization": f"Bearer {JOSE_MINTED_DEVICE_TOKEN}"}
    get_active = AsyncMock(return_value=None)
    with patch.object(ws_module, "get_active_device", get_active):
        with pytest.raises(WebSocketException) as exc:
            await ws_module.device_ws(ws)

    assert exc.value.reason == "device revoked"
    get_active.assert_awaited_once_with("dev-jose")


@pytest.mark.asyncio
@pytest.mark.regression
async def test_a_closing_socket_fails_each_session_it_still_carries():
    """Regression for #1144: a dropped socket told no one, so each waiting call ran out its timeout."""

    relayed: list[dict[str, str]] = []

    async def relay(websocket, device_id, sessions, ready=None):
        relayed.append(sessions)
        ws_module._track_session(
            sessions, {"t": FRAME_MCP_OPEN, "sid": "s-unanswered", "pod": "pod-c"}
        )
        present(ready).set()

    async def receive(websocket, device_id, user_id, state, sessions):
        await asyncio.sleep(0)
        assert relayed[0] is sessions
        ws_module._track_session(sessions, {"t": FRAME_MCP_OPENED, "sid": "s-mcp", "pod": "pod-a"})
        ws_module._track_session(sessions, {"t": "exec.started", "sid": "s-exec", "pod": "pod-b"})
        ws_module._track_session(sessions, {"t": FRAME_EXEC_EXIT, "sid": "s-exec", "pod": "pod-b"})
        raise WebSocketDisconnect()

    publish = AsyncMock()
    with patch.object(ws_module, "publish_up_to_pod", publish):
        await _run_handler(_socket(), relay, AsyncMock(), receive)

    publish.assert_awaited_once_with(
        "pod-a",
        json.dumps({"t": device_bridge.FRAME_TUNNEL_CLOSED, "sid": "s-mcp", "pod": "pod-a"}),
    )


@pytest.mark.parametrize(
    ("frame", "carried"),
    [
        ({"t": FRAME_MCP_OPENED, "sid": "s1", "pod": "p1"}, {"s0": "p0", "s1": "p1"}),
        ({"t": "exec.started", "sid": "s1", "pod": "p1"}, {"s0": "p0", "s1": "p1"}),
        ({"t": FRAME_EXEC_STDOUT, "sid": "s1", "pod": "p1"}, {"s0": "p0", "s1": "p1"}),
        ({"t": FRAME_EXEC_STDERR, "sid": "s1", "pod": "p1"}, {"s0": "p0", "s1": "p1"}),
        ({"t": FRAME_MCP_OPEN, "sid": "s1", "pod": "p1"}, {"s0": "p0"}),
        ({"t": FRAME_EXEC_OPEN, "sid": "s1", "pod": "p1"}, {"s0": "p0"}),
        ({"t": FRAME_MCP_OPENED, "sid": "s1"}, {"s0": "p0"}),
        ({"t": FRAME_MCP_OPENED, "pod": "p1"}, {"s0": "p0"}),
        ({"t": FRAME_MCP_CLOSE, "sid": "s0"}, {}),
        ({"t": FRAME_MCP_ERROR, "sid": "s0", "pod": "p0"}, {}),
        ({"t": FRAME_EXEC_EXIT, "sid": "s0", "pod": "p0"}, {}),
        ({"t": FRAME_MCP_MSG, "sid": "s0", "pod": "p0"}, {"s0": "p0"}),
        ({"t": FRAME_MCP_CLOSE, "sid": "s-other"}, {"s0": "p0"}),
    ],
    ids=[
        "mcp-opened",
        "exec-started",
        "exec-stdout",
        "exec-stderr",
        "mcp-open-relayed-but-unanswered",
        "exec-open-relayed-but-unanswered",
        "answer-without-pod",
        "answer-without-sid",
        "close",
        "error",
        "exit",
        "msg",
        "close-of-an-untracked-session",
    ],
)
def test_a_socket_carries_a_session_from_the_devices_answer_to_its_end(frame, carried):
    sessions = {"s0": "p0"}

    ws_module._track_session(sessions, frame)

    assert sessions == carried


@pytest.mark.asyncio
async def test_the_down_relay_forgets_a_session_it_closes_and_forwards_the_frame():
    raw = json.dumps({"t": FRAME_MCP_CLOSE, "sid": "s1"})
    delivered = [{"type": "message", "data": raw.encode()}]

    async def get_message(**kwargs):
        await asyncio.sleep(0.01)
        return delivered.pop() if delivered else None

    pubsub = MagicMock()
    pubsub.get_message = AsyncMock(side_effect=get_message)
    pubsub.subscribe = AsyncMock()
    pubsub.unsubscribe = AsyncMock()
    pubsub.aclose = AsyncMock()
    redis = MagicMock()
    redis.pubsub = MagicMock(return_value=pubsub)
    ws = _socket()
    sent = asyncio.Event()
    ws.send_text = AsyncMock(side_effect=lambda _data: sent.set())
    sessions = {"s1": "p1"}

    with patch.object(ws_module.redis_cache, "redis", redis):
        task = asyncio.create_task(ws_module._down_relay(ws, "d1", sessions))
        await asyncio.wait_for(sent.wait(), 5)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    assert sessions == {}
    ws.send_text.assert_awaited_once_with(raw)


@pytest.mark.asyncio
async def test_the_relay_polls_for_real_messages_with_a_one_second_wait() -> None:
    polled = asyncio.Event()

    async def poll(**_kwargs: object) -> None:
        polled.set()
        await asyncio.sleep(0.01)

    pubsub = MagicMock()
    pubsub.get_message = AsyncMock(side_effect=poll)
    pubsub.subscribe = AsyncMock()
    pubsub.unsubscribe = AsyncMock()
    pubsub.aclose = AsyncMock()
    redis = MagicMock()
    redis.pubsub = MagicMock(return_value=pubsub)

    with patch.object(ws_module.redis_cache, "redis", redis):
        task = asyncio.create_task(ws_module._down_relay(_socket(), "d1", {}, asyncio.Event()))
        await asyncio.wait_for(polled.wait(), 5)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    pubsub.get_message.assert_awaited_with(ignore_subscribe_messages=True, timeout=1.0)


async def _healthy_until_cancelled(*_args):
    await asyncio.Event().wait()


def _socket_read_until_closed():
    """Return a socket and a read loop on it that, like the real one, ends when the socket is closed."""
    ws = _socket()
    closed = asyncio.Event()
    ws.close.side_effect = lambda **_: closed.set()

    async def receive(*_args):
        async with asyncio.timeout(2):
            await closed.wait()
        raise WebSocketDisconnect()

    return ws, receive


@pytest.mark.regression
@pytest.mark.parametrize("lost", ["relay", "heartbeat"])
async def test_a_socket_that_lost_its_relay_or_heartbeat_is_closed(lost: str) -> None:
    """The device stayed shown as online while nothing could reach it, until it happened to reconnect."""
    ws, receive = _socket_read_until_closed()

    async def relay(websocket, device_id, sessions, ready=None):
        present(ready).set()
        if lost == "relay":
            raise ConnectionError("Connection closed by server.")
        await asyncio.Event().wait()

    async def heartbeat(*_args):
        if lost == "heartbeat":
            raise ConnectionError("Connection closed by server.")
        await asyncio.Event().wait()

    async with captured_wide_event() as event:
        await _run_handler(ws, relay, AsyncMock(), receive, _heartbeat=heartbeat)

    assert ws.close.await_args_list[0].kwargs == {"code": 1001}
    assert event["warnings"] == [
        {
            "msg": f"{LogTag.API} Device socket lost its relay or heartbeat, closing it",
            "device_id": "d1",
            "error": "Connection closed by server.",
            "error_type": "ConnectionError",
        }
    ]


async def test_a_heartbeat_that_gave_up_closes_the_socket_without_a_warning_of_its_own() -> None:
    ws, receive = _socket_read_until_closed()

    async def relay(websocket, device_id, sessions, ready=None):
        present(ready).set()
        await asyncio.Event().wait()

    async with captured_wide_event() as event:
        await _run_handler(ws, relay, AsyncMock(), receive)

    assert ws.close.await_args_list[0].kwargs == {"code": 1001}
    assert "warnings" not in event


async def test_a_revoke_during_the_dial_is_checked_once_the_socket_is_registered() -> None:
    order: list[object] = []
    ws = _socket()
    ws.accept.side_effect = lambda **_: order.append("accepted")

    async def close_revoked(device_ids):
        order.append(device_ids)
        return []

    async def relay(websocket, device_id, sessions, ready=None):
        order.append("relay")
        present(ready).set()
        await _healthy_until_cancelled()

    await _run_handler(ws, relay, AsyncMock(), close_revoked=close_revoked)

    assert order == ["accepted", ["d1"], "relay"]


async def test_the_heartbeat_and_presence_are_for_this_socket_and_device() -> None:
    ws = _socket()
    mark_online = AsyncMock()
    beats: list[tuple[object, ...]] = []

    async def heartbeat(*args):
        beats.append(args)
        await _healthy_until_cancelled()

    async def relay(websocket, device_id, sessions, ready=None):
        present(ready).set()
        await _healthy_until_cancelled()

    receive = await _run_handler(
        ws, relay, AsyncMock(), _heartbeat=heartbeat, mark_online=mark_online
    )

    mark_online.assert_awaited_once_with("d1")
    state = receive.await_args.args[3]
    assert beats == [(ws, "d1", state)]
    assert beats[0][2] is state


async def test_a_socket_whose_revoke_check_fails_is_closed_and_forgotten() -> None:
    ws = _socket()

    async with captured_wide_event() as event:
        await _run_handler(
            ws, AsyncMock(), AsyncMock(), close_revoked=AsyncMock(side_effect=OSError("db away"))
        )

    assert [w["error"] for w in event["warnings"]] == ["db away"]
    ws.close.assert_awaited_once_with()


async def test_a_device_revoked_during_the_dial_is_not_shown_online_or_warmed_up() -> None:
    ws, mark_online, enqueue, relay = _socket(), AsyncMock(), AsyncMock(), AsyncMock()

    async with captured_wide_event() as event:
        receive = await _run_handler(
            ws,
            relay,
            enqueue,
            close_revoked=AsyncMock(return_value=["d1"]),
            mark_online=mark_online,
        )

    for skipped in (mark_online, enqueue, relay, receive):
        skipped.assert_not_called()
    ws.close.assert_awaited_once_with()
    assert event["disconnect_reason"] == "device_revoked"
