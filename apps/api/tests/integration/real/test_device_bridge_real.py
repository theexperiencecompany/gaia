"""Service tests: call real device-bridge modules against real Redis.

The conftest's real_redis fixture patches redis_cache.redis to a real
connection; every function under test runs unmodified. A "fake daemon" task
plays the *other* end of the tunnel (subscribing to the down-channel and
replying on the up-channel exactly like gaia bridge would) so
DeviceConnector is exercised end-to-end without spawning Node.

Each test targets a specific bug this bridge has actually shipped with:
presence flapping across pods, a session's replies leaking to another
session, a revoke closing the wrong socket, and cancellation leaking out of
disconnect().
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
import json
import re
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from mcp.shared.exceptions import McpError
import pytest
from redis.asyncio import ConnectionPool

from app.constants.device_bridge import DEVICE_REVOKE_CHANNEL
from app.constants.log_tags import LogTag
from app.db.redis import redis_cache
import app.services.device.bridge as bridge_module
from app.services.device.connection_manager import device_connection_manager
from app.services.device.revoke_listener import device_revoke_listener
import app.services.device.up_listener as up_listener_module
from app.services.mcp.device_connector import DeviceConnector
from tests._harness.worker_redis import WorkerRedis
from tests.helpers import captured_wide_event

FAKE_SERVER_KEY = "fake-server"
ACTIVE_DEVICES = "app.services.device.revoke_listener.active_device_ids"
LOCAL_EXIT = f"Local server '{FAKE_SERVER_KEY}' exited"


async def _wait_until(predicate, timeout: float = 3.0, interval: float = 0.05) -> None:
    """Poll predicate until it's truthy or raise on timeout (for pub/sub-driven state)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() >= deadline:
            raise AssertionError(f"condition not met within {timeout}s")
        await asyncio.sleep(interval)


async def _both_ends_listen(real_redis: WorkerRedis, device_id: str) -> None:
    """Return once connect()'s frames have both ends to reach: the daemon's and this pod's."""
    await real_redis.wait_for_listener(bridge_module.down_channel(device_id))
    await real_redis.wait_for_listener(bridge_module.up_pod_channel(up_listener_module.POD_ID))


async def _fake_daemon(device_id: str, real_redis, *, exit_on_call: bool = False) -> None:
    """Stand in for the gaia bridge daemon, relaying down-channel frames to a canned MCP initialize response on the up-channel.

    The pod id only rides the mcp.open frame; every later down-frame omits
    it, exactly like the real daemon's tunnel.ts — it caches the pod id once
    at open time and echoes it on every reply for the session's lifetime.
    """
    session_pods: dict[str, str] = {}
    pubsub = real_redis.pubsub()
    await pubsub.subscribe(bridge_module.down_channel(device_id))
    try:
        while True:
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
            if message is None or message.get("type") != "message":
                continue
            frame = json.loads(message["data"])
            sid = frame.get("sid")
            if frame["t"] == "mcp.open":
                session_pods[sid] = frame["pod"]
                pod = session_pods[sid]
                await bridge_module.publish_up_to_pod(
                    pod, json.dumps({"t": "mcp.opened", "sid": sid, "pod": pod})
                )
            elif frame["t"] == "mcp.msg":
                pod = session_pods[sid]
                rpc = json.loads(frame["data"])
                if exit_on_call and rpc.get("method") == "tools/call":
                    # What the real daemon sends when the local server dies mid-call.
                    await bridge_module.publish_up_to_pod(
                        pod,
                        json.dumps({"t": "mcp.error", "sid": sid, "pod": pod, "error": LOCAL_EXIT}),
                    )
                    continue
                if rpc.get("method") != "initialize":
                    continue
                response = {
                    "jsonrpc": "2.0",
                    "id": rpc["id"],
                    "result": {
                        "protocolVersion": rpc["params"]["protocolVersion"],
                        "capabilities": {},
                        "serverInfo": {"name": "fake-daemon-server", "version": "0.0.1"},
                    },
                }
                await bridge_module.publish_up_to_pod(
                    pod,
                    json.dumps(
                        {"t": "mcp.msg", "sid": sid, "pod": pod, "data": json.dumps(response)}
                    ),
                )
            elif frame["t"] == "mcp.close":
                return
    finally:
        with suppress(Exception):
            await pubsub.unsubscribe(bridge_module.down_channel(device_id))
            await pubsub.aclose()


@pytest.mark.service
class TestPresenceOwnership:
    """mark_offline is a compare-and-delete keyed on POD_ID — a stale pod's.

    teardown must never evict a presence claim a live reconnect already made
    on another pod.
    """

    async def test_mark_offline_evicts_when_this_pod_still_owns_it(self, real_redis, monkeypatch):
        device_id = "dev-presence-owned"
        monkeypatch.setattr(bridge_module, "POD_ID", "pod-a")

        await bridge_module.mark_online(device_id)
        assert await bridge_module.is_online(device_id)

        await bridge_module.mark_offline(device_id)
        assert not await bridge_module.is_online(device_id)

    async def test_mark_offline_is_a_noop_once_another_pod_has_claimed_presence(
        self, real_redis, monkeypatch
    ):
        device_id = "dev-presence-reclaimed"

        monkeypatch.setattr(bridge_module, "POD_ID", "pod-a")
        await bridge_module.mark_online(device_id)

        # The device reconnected and pod B now owns it.
        monkeypatch.setattr(bridge_module, "POD_ID", "pod-b")
        await bridge_module.mark_online(device_id)

        # Pod A's stale connection is only now getting around to tearing down.
        monkeypatch.setattr(bridge_module, "POD_ID", "pod-a")
        await bridge_module.mark_offline(device_id)

        assert await bridge_module.is_online(device_id)


@pytest.mark.service
class TestSendDown:
    async def test_send_down_delivers_the_frame_verbatim(self, real_redis):
        device_id = "dev-down-1"
        pubsub = real_redis.pubsub()
        await pubsub.subscribe(bridge_module.down_channel(device_id))
        try:
            await bridge_module.send_down(device_id, {"t": "mcp.open", "sid": "s1"})

            message = None
            for _ in range(20):
                message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.5)
                if message is not None:
                    break
            assert message is not None
            assert json.loads(message["data"]) == {"t": "mcp.open", "sid": "s1"}
        finally:
            await pubsub.unsubscribe(bridge_module.down_channel(device_id))
            await pubsub.aclose()


@pytest.mark.service
class TestUpListenerDispatch:
    async def test_dispatch_routes_frames_by_session_id(self, real_redis):
        up_listener_module.device_up_listener.start()
        try:
            await real_redis.wait_for_listener(
                bridge_module.up_pod_channel(up_listener_module.POD_ID)
            )
            inbox_a = up_listener_module.register_up_session("session-a")
            inbox_b = up_listener_module.register_up_session("session-b")
            try:
                await bridge_module.publish_up_to_pod(
                    up_listener_module.POD_ID,
                    json.dumps({"t": "mcp.msg", "sid": "session-a", "data": "for-a"}),
                )
                await bridge_module.publish_up_to_pod(
                    up_listener_module.POD_ID,
                    json.dumps({"t": "mcp.msg", "sid": "session-b", "data": "for-b"}),
                )

                frame_a = await asyncio.wait_for(inbox_a.get(), timeout=2)
                frame_b = await asyncio.wait_for(inbox_b.get(), timeout=2)

                assert frame_a["data"] == "for-a"
                assert frame_b["data"] == "for-b"
                # Neither session ever saw the other's frame.
                assert inbox_a.empty()
                assert inbox_b.empty()
            finally:
                up_listener_module.unregister_up_session("session-a")
                up_listener_module.unregister_up_session("session-b")
        finally:
            await up_listener_module.device_up_listener.stop()

    async def test_dispatch_ignores_a_frame_for_an_unregistered_session(self, real_redis):
        """An unmatched frame must be dropped, not raise — an uncaught exception would kill the shared listener loop for every session on the pod."""
        up_listener_module.device_up_listener.start()
        try:
            await real_redis.wait_for_listener(
                bridge_module.up_pod_channel(up_listener_module.POD_ID)
            )
            await bridge_module.publish_up_to_pod(
                up_listener_module.POD_ID,
                json.dumps({"t": "mcp.msg", "sid": "never-registered", "data": "ghost"}),
            )

            # The listener must still be alive and dispatching afterward.
            inbox = up_listener_module.register_up_session("session-after")
            try:
                await bridge_module.publish_up_to_pod(
                    up_listener_module.POD_ID,
                    json.dumps({"t": "mcp.msg", "sid": "session-after", "data": "still-alive"}),
                )
                frame = await asyncio.wait_for(inbox.get(), timeout=2)
                assert frame["data"] == "still-alive"
            finally:
                up_listener_module.unregister_up_session("session-after")
        finally:
            await up_listener_module.device_up_listener.stop()


@pytest.mark.service
class TestRevokeListener:
    async def test_closes_only_the_targeted_devices_socket(self, real_redis):
        device_a, device_b = "dev-revoke-a", "dev-revoke-b"
        socket_a, socket_b = AsyncMock(), AsyncMock()
        device_connection_manager.add(device_a, socket_a)
        device_connection_manager.add(device_b, socket_b)
        try:
            with patch(ACTIVE_DEVICES, AsyncMock(return_value={device_a, device_b})):
                device_revoke_listener.start()
                await real_redis.wait_for_listener(DEVICE_REVOKE_CHANNEL)
                await bridge_module.request_revoke(device_a)

                await _wait_until(lambda: socket_a.close.await_count > 0)

            socket_a.close.assert_awaited_once_with(code=1008)
            socket_b.close.assert_not_awaited()
        finally:
            device_connection_manager.remove(device_a, socket_a)
            device_connection_manager.remove(device_b, socket_b)
            await device_revoke_listener.stop()

    async def test_a_revoke_sent_while_redis_had_dropped_the_listener_still_closes_the_socket(
        self, real_redis
    ):
        socket = AsyncMock()
        device_connection_manager.add("dev-missed", socket)
        active = AsyncMock(return_value={"dev-missed"})
        # A client with a name, so only its connection is dropped: CI's workers share this Redis.
        name = f"revoke-listener-{uuid4().hex}"
        pool = ConnectionPool(**real_redis.connection_pool.connection_kwargs)
        pool.connection_kwargs["client_name"] = name
        own = WorkerRedis(connection_pool=pool)
        try:
            with (
                patch.object(redis_cache, "redis", own),
                patch(ACTIVE_DEVICES, active),
                patch("app.core.channel_listener.RESUBSCRIBE_SECONDS", 0.5),
            ):
                device_revoke_listener.start()
                await _wait_until(lambda: active.await_count == 1)
                [listening] = [c for c in await real_redis.client_list() if c["name"] == name]
                active.return_value = set()
                await real_redis.client_kill_filter(_id=listening["id"])
                await real_redis.publish(DEVICE_REVOKE_CHANNEL, "dev-missed")

                await _wait_until(lambda: socket.close.await_count > 0)
        finally:
            device_connection_manager.remove("dev-missed", socket)
            await device_revoke_listener.stop()
            await own.aclose()


@pytest.mark.service
class TestDeviceConnectorRoundTrip:
    async def test_connect_initialize_and_clean_disconnect(self, real_redis):
        device_id = "dev-connector-1"
        await bridge_module.mark_online(device_id)
        up_listener_module.device_up_listener.start()
        daemon_task = asyncio.create_task(_fake_daemon(device_id, real_redis))
        await _both_ends_listen(real_redis, device_id)
        connector = DeviceConnector(device_id, FAKE_SERVER_KEY)
        try:
            await connector.connect()
            session = connector.client_session
            assert session is not None

            result = await session.initialize()
            assert result.serverInfo.name == "fake-daemon-server"

            # disconnect() cancels its own reader/writer tasks; the CancelledError
            # that produces must be absorbed here, not leaked to the caller.
            await connector.disconnect()
        finally:
            daemon_task.cancel()
            with suppress(asyncio.CancelledError):
                await daemon_task
            await up_listener_module.device_up_listener.stop()

    async def test_connect_raises_when_device_is_offline(self, real_redis):
        connector = DeviceConnector("dev-never-online", FAKE_SERVER_KEY)
        with pytest.raises(Exception, match="offline"):
            await connector.connect()

    @pytest.mark.regression
    async def test_a_local_server_exiting_mid_call_fails_the_call_with_its_reason(self, real_redis):
        """The daemon's mcp.error reached the session but the in-flight call still waited 120s."""
        device_id = "dev-connector-exit"
        await bridge_module.mark_online(device_id)
        up_listener_module.device_up_listener.start()
        daemon_task = asyncio.create_task(_fake_daemon(device_id, real_redis, exit_on_call=True))
        await _both_ends_listen(real_redis, device_id)
        connector = DeviceConnector(device_id, FAKE_SERVER_KEY)
        try:
            async with captured_wide_event() as event:
                await connector.connect()
                session = connector.client_session
                assert session is not None
                await session.initialize()

                with pytest.raises(McpError, match=re.escape(LOCAL_EXIT)):
                    await asyncio.wait_for(session.call_tool("anything", {}), timeout=5.0)

            assert event["warnings"] == [
                {
                    "msg": f"{LogTag.MCP} Device session lost",
                    "reason": LOCAL_EXIT,
                    "unanswered_calls": 1,
                }
            ]
        finally:
            await connector.disconnect()
            daemon_task.cancel()
            with suppress(asyncio.CancelledError):
                await daemon_task
            await up_listener_module.device_up_listener.stop()
