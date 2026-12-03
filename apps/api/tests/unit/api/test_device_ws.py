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
from app.services.device import device_auth
from app.services.device.event_ingest import EventIngestResult
from tests.helpers import (
    JOSE_AGENT_DEVICE_SECRET,
    JOSE_MINTED_DEVICE_TOKEN,
    captured_wide_event,
    hostile_jwts,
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


async def _run_handler(ws, relay, enqueue, receive=None):
    if receive is None:
        receive = AsyncMock(side_effect=WebSocketDisconnect())
    with (
        patch.object(
            ws_module, "verify_device_token", return_value={"device_id": "d1", "user_id": "u1"}
        ),
        patch.object(ws_module, "get_active_device", AsyncMock(return_value=object())),
        # The connect-time paywall is covered by its own tests; these pin ordering for a Pro user.
        patch.object(ws_module, "is_paid", AsyncMock(return_value=True)),
        patch.object(ws_module, "mark_online", AsyncMock()),
        patch.object(ws_module, "mark_offline", AsyncMock()),
        patch.object(ws_module, "device_connection_manager", _manager()),
        patch.object(ws_module, "enqueue_device_server_warmup", enqueue),
        patch.object(ws_module, "_down_relay", relay),
        patch.object(ws_module, "_heartbeat", AsyncMock()),
        patch.object(ws_module, "_receive_loop", receive),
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
        ready.set()
        order.append("relay-subscribed")

    async def fake_enqueue(device_id, *args, **kwargs):
        order.append("enqueue")
        seen["enqueue"] = (device_id, args, kwargs)

    receive = await _run_handler(ws, fake_relay, fake_enqueue)

    assert order.index("relay-subscribed") < order.index("enqueue")
    # relay/warmup/reader must all get the same socket, device id, and
    # readiness event — a blanked or swapped arg here would silently
    # misroute the connection without failing any assertion by itself.
    relay_ws, relay_device, relay_ready = seen["relay"]
    assert relay_ws is ws
    assert relay_device == "d1"
    assert isinstance(relay_ready, asyncio.Event) and relay_ready.is_set()
    assert seen["enqueue"] == ("d1", (), {})
    assert receive.await_args.args[:3] == (ws, "d1", "u1")
    state = receive.await_args.args[3]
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
        ready.set()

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
        ready.set()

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


@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        ("android", device_bridge.ANDROID_LIVENESS),
        ("darwin", device_bridge.DESKTOP_LIVENESS),
        ("linux", device_bridge.DESKTOP_LIVENESS),
        (None, device_bridge.DESKTOP_LIVENESS),
    ],
)
def test_liveness_for_returns_platform_profile(platform, expected):
    assert device_bridge.liveness_for(platform) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("platform", "expected"),
    [
        ("android", device_bridge.ANDROID_LIVENESS),
        ("darwin", device_bridge.DESKTOP_LIVENESS),
    ],
)
async def test_device_ws_selects_platform_liveness_for_presence_and_heartbeat(platform, expected):
    """Android sockets keep longer heartbeat/TTL cadence than desktop/CLI sockets."""
    device = MagicMock()
    device.platform = platform
    mark_online_mock = AsyncMock()
    heartbeat_mock = AsyncMock()

    async def ready_relay(websocket, device_id, sessions, ready=None):
        if ready is not None:
            ready.set()

    with (
        patch.object(
            ws_module, "verify_device_token", return_value={"device_id": "d1", "user_id": "u1"}
        ),
        patch.object(ws_module, "get_active_device", AsyncMock(return_value=device)),
        patch.object(ws_module, "is_paid", AsyncMock(return_value=True)),
        patch.object(ws_module, "mark_online", mark_online_mock),
        patch.object(ws_module, "mark_offline", AsyncMock()),
        patch.object(ws_module, "device_connection_manager", _manager()),
        patch.object(ws_module, "enqueue_device_server_warmup", AsyncMock()),
        patch.object(ws_module, "_down_relay", ready_relay),
        patch.object(ws_module, "_heartbeat", heartbeat_mock),
        patch.object(ws_module, "_receive_loop", AsyncMock(side_effect=WebSocketDisconnect())),
    ):
        await ws_module.device_ws(_socket())

    mark_online_mock.assert_awaited_once_with("d1", ttl=expected.presence_ttl)
    assert heartbeat_mock.await_args.args[3] == expected


async def _drive_receive_loop(frames: list[dict[str, object]]) -> MagicMock:
    """Feed frames to the real receive loop until the socket drops; return the socket."""
    ws = _socket()
    ws.receive_text = AsyncMock(
        side_effect=[*(json.dumps(frame) for frame in frames), WebSocketDisconnect()]
    )
    state: ws_module.SocketLiveness = {"last_recv": time.monotonic()}
    with contextlib.suppress(WebSocketDisconnect):
        await ws_module._receive_loop(ws, "d1", "u1", state, {})
    return ws


def _sent(ws: MagicMock) -> list[dict[str, object]]:
    return [json.loads(call.args[0]) for call in ws.send_text.await_args_list]


@pytest.mark.asyncio
async def test_hello_stores_the_metadata_and_subscribes_the_phone_to_its_granted_events():
    hello = {
        "t": "hello",
        "platform": "android",
        "capability_status": {"sms_read": "ready"},
    }
    with (
        patch.object(ws_module, "persist_hello_metadata", AsyncMock()) as persist,
        patch(
            "app.services.device.grants.subscribed_event_types",
            AsyncMock(return_value=["sms.received"]),
        ),
    ):
        ws = await _drive_receive_loop([hello])

    persist.assert_awaited_once_with("d1", "u1", {"sms_read": "ready"}, "android")
    assert _sent(ws) == [{"t": "events.subscribe", "types": ["sms.received"]}]


@pytest.mark.asyncio
async def test_a_hello_with_malformed_metadata_still_subscribes_and_is_logged():
    hello = {"t": "hello", "platform": 5}
    with (
        patch.object(ws_module, "persist_hello_metadata", AsyncMock()) as persist,
        patch("app.services.device.grants.subscribed_event_types", AsyncMock(return_value=[])),
        patch.object(ws_module, "log") as logged,
    ):
        ws = await _drive_receive_loop([hello])

    persist.assert_not_awaited()
    logged.warning.assert_called_once()
    assert _sent(ws) == [{"t": "events.subscribe", "types": []}]


@pytest.mark.asyncio
async def test_an_ingested_event_is_acked_by_id():
    event = {"t": "event", "id": "evt-1", "type": "sms.received", "data": {}}
    ingest = AsyncMock(return_value=EventIngestResult(ack=True, dispatched=1))
    with patch.object(ws_module, "ingest_device_event", ingest):
        ws = await _drive_receive_loop([event])

    assert ingest.await_args.args[:2] == ("d1", "u1")
    assert _sent(ws) == [{"t": "event.ack", "id": "evt-1"}]


@pytest.mark.asyncio
async def test_a_refused_event_is_not_acked():
    event = {"t": "event", "id": "evt-1", "type": "sms.sent", "data": {}}
    ingest = AsyncMock(return_value=EventIngestResult(ack=False))
    with patch.object(ws_module, "ingest_device_event", ingest):
        ws = await _drive_receive_loop([event])

    ws.send_text.assert_not_awaited()


@pytest.mark.asyncio
async def test_an_event_whose_ingest_fails_is_logged_and_not_acked_and_the_socket_lives_on():
    events = [
        {"t": "event", "id": "evt-1", "type": "sms.received", "data": {}},
        {"t": "event", "id": "evt-2", "type": "sms.received", "data": {}},
    ]
    ingest = AsyncMock(side_effect=[RuntimeError("mongo down"), EventIngestResult(ack=True)])
    with (
        patch.object(ws_module, "ingest_device_event", ingest),
        patch.object(ws_module, "log") as logged,
    ):
        ws = await _drive_receive_loop(events)

    logged.error.assert_called_once()
    assert _sent(ws) == [{"t": "event.ack", "id": "evt-2"}]
