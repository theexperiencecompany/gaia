"""Print the device-bridge protocol constants shared with the Android bridge.

`mise android:protocol` writes them to
`apps/android-bridge/core/src/main/resources/device-protocol.generated.json`;
CI's `device-protocol` check fails when the generated file drifts from
`apps/api/app/constants/device_bridge.py`.
"""

import json
from typing import TypedDict

from tests import offline_env  # noqa: F401 -- must run before any app import

from app.constants.device_bridge import (
    ANDROID_LIVENESS,
    ANDROID_PLATFORM,
    DEVICE_EXEC_MAX_OUTPUT_BYTES,
    DEVICE_EXEC_TIMEOUT_SECONDS,
    FRAME_EVENT,
    FRAME_EVENT_ACK,
    FRAME_EVENTS_SUBSCRIBE,
    FRAME_EXEC_EXIT,
    FRAME_EXEC_OPEN,
    FRAME_EXEC_STARTED,
    FRAME_EXEC_STDERR,
    FRAME_EXEC_STDOUT,
    FRAME_HELLO,
    FRAME_MCP_CLOSE,
    FRAME_MCP_ERROR,
    FRAME_MCP_MSG,
    FRAME_MCP_OPEN,
    FRAME_MCP_OPENED,
    FRAME_PING,
    FRAME_PONG,
    FRAME_REVOKE,
    FRAME_SERVER_REMOVE,
    FRAME_TUNNEL_CLOSED,
    FRAME_WAKE,
    PAIRING_POLL_INTERVAL_SECONDS,
    PAIRING_TTL_SECONDS,
    USER_CODE_ALPHABET,
    USER_CODE_LENGTH,
)


class LivenessConstants(TypedDict):
    """Heartbeat cadence and Redis presence TTL constants."""

    heartbeatIntervalSeconds: float
    heartbeatTimeoutSeconds: float
    presenceTtlSeconds: int


class PairingConstants(TypedDict):
    """RFC 8628 device pairing parameters."""

    userCodeLength: int
    userCodeAlphabet: str
    ttlSeconds: int
    pollIntervalSeconds: int


class ExecConstants(TypedDict):
    """Limits for `exec.*` commands run over the bridge."""

    timeoutSeconds: float
    maxOutputBytes: int


class FrameConstants(TypedDict):
    """All WebSocket frame envelope `t` discriminators."""

    ping: str
    pong: str
    hello: str
    eventsSubscribe: str
    event: str
    eventAck: str
    mcpOpen: str
    mcpOpened: str
    mcpClose: str
    mcpMsg: str
    mcpError: str
    revoke: str
    serverRemove: str
    execOpen: str
    execStarted: str
    execStdout: str
    execStderr: str
    execExit: str
    tunnelClosed: str
    wake: str


class DeviceProtocolConstants(TypedDict):
    """Device-bridge protocol contract exported for non-Python clients."""

    androidPlatform: str
    androidLiveness: LivenessConstants
    pairing: PairingConstants
    exec: ExecConstants
    frames: FrameConstants


def device_protocol_constants() -> DeviceProtocolConstants:
    """Build the JSON-serializable protocol constants dictionary."""
    return {
        "androidPlatform": ANDROID_PLATFORM,
        "androidLiveness": {
            "heartbeatIntervalSeconds": ANDROID_LIVENESS.heartbeat_interval,
            "heartbeatTimeoutSeconds": ANDROID_LIVENESS.heartbeat_timeout,
            "presenceTtlSeconds": ANDROID_LIVENESS.presence_ttl,
        },
        "pairing": {
            "userCodeLength": USER_CODE_LENGTH,
            "userCodeAlphabet": USER_CODE_ALPHABET,
            "ttlSeconds": PAIRING_TTL_SECONDS,
            "pollIntervalSeconds": PAIRING_POLL_INTERVAL_SECONDS,
        },
        "exec": {
            "timeoutSeconds": DEVICE_EXEC_TIMEOUT_SECONDS,
            "maxOutputBytes": DEVICE_EXEC_MAX_OUTPUT_BYTES,
        },
        "frames": {
            "ping": FRAME_PING,
            "pong": FRAME_PONG,
            "hello": FRAME_HELLO,
            "eventsSubscribe": FRAME_EVENTS_SUBSCRIBE,
            "event": FRAME_EVENT,
            "eventAck": FRAME_EVENT_ACK,
            "mcpOpen": FRAME_MCP_OPEN,
            "mcpOpened": FRAME_MCP_OPENED,
            "mcpClose": FRAME_MCP_CLOSE,
            "mcpMsg": FRAME_MCP_MSG,
            "mcpError": FRAME_MCP_ERROR,
            "revoke": FRAME_REVOKE,
            "serverRemove": FRAME_SERVER_REMOVE,
            "execOpen": FRAME_EXEC_OPEN,
            "execStarted": FRAME_EXEC_STARTED,
            "execStdout": FRAME_EXEC_STDOUT,
            "execStderr": FRAME_EXEC_STDERR,
            "execExit": FRAME_EXEC_EXIT,
            "tunnelClosed": FRAME_TUNNEL_CLOSED,
            "wake": FRAME_WAKE,
        },
    }


if __name__ == "__main__":
    print(json.dumps(device_protocol_constants(), indent=2))
