"""Constants for the device bridge — the outbound tunnel from a user's machine.

A paired device (the gaia bridge CLI daemon) holds one outbound WebSocket to
/ws/device and relays MCP JSON-RPC over it. These constants govern pairing,
device connect-token lifetime, and the Redis routing channels that let any worker
reach the pod that owns a device's socket.
"""

from dataclasses import dataclass
from typing import Final, Literal

# The kind of thing a `server_key` resolves to on the device — the daemon's
# ServerConfig.type. The cloud stores it for display/agent context only; it never
# learns the underlying command or URL.
DeviceServerKind = Literal["stdio", "url", "filesystem"]

# Platform value sent by the Android bridge app at pairing. Desktop and CLI
# send Node's `process.platform` ("darwin", "linux", "win32"), so platform is
# open-ended and anything else falls back to the desktop liveness profile.
ANDROID_PLATFORM: Final[str] = "android"
# MCP server key the Android app exposes its tools under. Must match
# SERVER_KEY in libs/shared/py/device/capabilities.py (the capability catalog).
ANDROID_SERVER_KEY: Final[str] = "android"


@dataclass(frozen=True)
class DeviceLiveness:
    """Heartbeat cadence and Redis presence TTL for one device platform."""

    heartbeat_interval: float
    heartbeat_timeout: float
    presence_ttl: int


# Desktop / CLI daemon: 30s ping, two missed pongs -> drop, 90s Redis presence.
DESKTOP_LIVENESS: Final[DeviceLiveness] = DeviceLiveness(
    heartbeat_interval=30.0,
    heartbeat_timeout=75.0,
    presence_ttl=90,
)
# Android foreground-service tunnel: 240s ping avoids waking the radio every 30s,
# while keeping timeout < TTL and > 2x interval.
ANDROID_LIVENESS: Final[DeviceLiveness] = DeviceLiveness(
    heartbeat_interval=240.0,
    heartbeat_timeout=540.0,
    presence_ttl=600,
)


def liveness_for(platform: str | None) -> DeviceLiveness:
    """Return the heartbeat and presence TTL profile for the device's platform."""
    if platform == ANDROID_PLATFORM:
        return ANDROID_LIVENESS
    return DESKTOP_LIVENESS


# --- Device connect token (short-lived JWT the daemon presents on the WS upgrade) ---
# Distinct audience so a device token can never be replayed against the voice worker's
# agent-token paths or a WorkOS session — the WS handler checks aud explicitly.
DEVICE_TOKEN_AUDIENCE: Final[str] = "device-bridge"
DEVICE_TOKEN_EXPIRY_MINUTES: Final[int] = 15

# --- Pairing (RFC 8628 device authorization grant) ---
# The device_code is the daemon's secret (never shown); the user_code is the
# short human-typed/clicked code shown in the browser approval page.
DEVICE_CODE_BYTES: Final[int] = 32  # 256-bit opaque device_code
USER_CODE_LENGTH: Final[int] = 8  # e.g. "GAIA-7F3K" without the prefix/dash
# Unambiguous alphabet (no 0/O, 1/I) for a code a human reads off a terminal.
USER_CODE_ALPHABET: Final[str] = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
PAIRING_TTL_SECONDS: Final[int] = 15 * 60  # user has 15 min to approve
PAIRING_POLL_INTERVAL_SECONDS: Final[int] = 5  # RFC 8628 poll cadence hint

# Upper bound on ACTIVE devices one user may hold at once — bounds credential
# sprawl and self-pair abuse. Enforced in the shared device-creation path, so
# both browser-approval and desktop self-pair reject creation past it.
MAX_ACTIVE_DEVICES_PER_USER: Final[int] = 20

# --- Device refresh credential (long-lived, rotates on every token exchange) ---
REFRESH_TOKEN_BYTES: Final[int] = 32  # 256-bit opaque refresh token
# Lost-response grace: after rotation, the just-consumed credential can be
# re-exchanged within this window for the SAME replacement (idempotent retry)
# instead of tripping reuse detection. A replay after this window still revokes.
REFRESH_TOKEN_RETRY_GRACE_SECONDS: Final[int] = 60
# Redis key holding a just-issued token so an in-grace retry can be replayed it.
DEVICE_REFRESH_RETRY_PREFIX: Final[str] = "device:refreshretry:"

# --- Redis keys / channels ---
# Pending pairing request, keyed by the opaque device_code.
DEVICE_PAIRING_PREFIX: Final[str] = "device:pairing:"
# Reverse lookup so the browser approval page can resolve a typed user_code.
DEVICE_USER_CODE_PREFIX: Final[str] = "device:usercode:"
# Presence: which pod currently holds the device's socket (heartbeat TTL).
DEVICE_PRESENCE_PREFIX: Final[str] = "device:presence:"
# Downstream (any worker -> owning pod -> device socket): one channel per device.
DEVICE_DOWN_CHANNEL_PREFIX: Final[str] = "device:down:"
# Upstream (device socket -> owning pod -> waiting worker): ONE channel per
# consumer pod, not per session — up-frames carry the pod id so the owning pod
# addresses the reply directly; a single shared per-pod listener dispatches by `sid`.
DEVICE_UP_POD_CHANNEL_PREFIX: Final[str] = "device:up:pod:"
# Revocation fan-out: publish a device_id here to force any owning pod to drop it.
# One shared per-pod listener watches this channel (not one per connection).
DEVICE_REVOKE_CHANNEL: Final[str] = "device:revoke"
# Shared per-pod listeners (revoke, up-frames) wait this long before re-subscribing
# after a dropped Redis connection.
DEVICE_LISTENER_RESUBSCRIBE_SECONDS: Final[float] = 5.0

# --- MCP-over-bridge session ---
# How long a worker waits for the device to open a proxied MCP session before
# giving up (the local server may be slow to spawn / the device offline).
MCP_SESSION_OPEN_TIMEOUT_SECONDS: Final[float] = 30.0

# --- Device server warmup coalescing ---
# Repeat warmups for identical work inside this window collapse instead of racing on status writes.
# A failed warmup suppresses retry for at most this long; the next connect re-drives it.
DEVICE_WARMUP_COALESCE_SECONDS: Final[int] = 60
DEVICE_WARMUP_COALESCE_PREFIX: Final[str] = "device:warmup:"
# How long the online WS handler waits for the down-relay subscription before
# enqueueing warmup anyway. Subscribe is one Redis RTT; the socket must never
# fail if it stalls, but an unsubscribed relay drops the worker's open frame.
DEVICE_RELAY_READY_TIMEOUT_SECONDS: Final[float] = 5.0
# Per JSON-RPC round trip through the tunnel (tool call, list_tools, initialize).
MCP_SESSION_CALL_TIMEOUT_SECONDS: Final[float] = 120.0

# --- Recovery wake (FCM) ---
# An offline Android device gets a high-priority FCM data message, then this long
# to reconnect before the call fails; a force-stopped phone cannot be woken.
DEVICE_WAKE_TIMEOUT_SECONDS: Final[float] = 30.0
# How often the wake wait re-checks presence while waiting for the reconnect.
DEVICE_WAKE_POLL_SECONDS: Final[float] = 0.5
# FCM data-message TTL: waking a phone after 30s is pointless, the caller has
# already failed and reported it unreachable.
DEVICE_WAKE_MESSAGE_TTL_SECONDS: Final[int] = 30
# Provider slug stored on `device_wake_tokens`; only FCM exists today.
WAKE_PROVIDER_FCM: Final[str] = "fcm"
# Data message the app receives; its `t` value matches the tunnel's wake intent.
FRAME_WAKE: Final[str] = "wake"

# --- exec-over-bridge session (run_on_device) ---
# Hard ceiling before the daemon kills the process. Kept below the 120s
# TOOL_EXECUTION_TIMEOUT_SECONDS (constants/llm.py) so the collector's partial-output result returns first.
DEVICE_EXEC_TIMEOUT_SECONDS: Final[float] = 90.0
# Total captured output (stdout+stderr) per exec before the daemon truncates and
# stops streaming — bounds a runaway command from flooding the tunnel.
DEVICE_EXEC_MAX_OUTPUT_BYTES: Final[int] = 1_000_000

# --- Bridge frame types (WS envelope ``t`` field) ---
# cloud -> device
FRAME_PING: Final[str] = "ping"
FRAME_MCP_OPEN: Final[str] = "mcp.open"
FRAME_MCP_CLOSE: Final[str] = "mcp.close"
FRAME_MCP_MSG: Final[str] = "mcp.msg"
FRAME_REVOKE: Final[str] = "revoke"
FRAME_SERVER_REMOVE: Final[str] = "server.remove"  # drop one server from the daemon's local config
FRAME_EVENTS_SUBSCRIBE: Final[str] = "events.subscribe"  # tell the phone which event types to emit
FRAME_EVENT_ACK: Final[str] = "event.ack"  # the server has durably consumed an event
# device -> cloud
FRAME_PONG: Final[str] = "pong"
FRAME_HELLO: Final[str] = "hello"  # daemon announces its exposed servers on connect
FRAME_EVENT: Final[str] = "event"  # one phone-side event ({id, type, occurred_at, data})
FRAME_MCP_OPENED: Final[str] = "mcp.opened"
FRAME_MCP_ERROR: Final[str] = "mcp.error"
# exec-over-bridge (run_on_device): cloud -> device open, device -> cloud stream.
FRAME_EXEC_OPEN: Final[str] = "exec.open"
FRAME_EXEC_STARTED: Final[str] = "exec.started"
FRAME_EXEC_STDOUT: Final[str] = "exec.stdout"
FRAME_EXEC_STDERR: Final[str] = "exec.stderr"
FRAME_EXEC_EXIT: Final[str] = "exec.exit"
# owning pod -> consumer pod only (never on the socket): the session's device socket closed.
FRAME_TUNNEL_CLOSED: Final[str] = "tunnel.closed"

# --- Android capabilities and events (grants keys) ---
# The two capabilities that are grants but not MCP tools: `shell` unlocks
# run_on_device (exec.* frames), `sms.otp` disables OTP redaction for the device.
CAPABILITY_SHELL: Final[str] = "shell"
CAPABILITY_SMS_OTP: Final[str] = "sms.otp"
# Desktop and CLI devices grant their MCP server tool names, which the Android
# catalog does not know, so a grant request is only shape-checked against this.
DEVICE_CAPABILITY_PATTERN: Final[str] = r"^[A-Za-z0-9_.:-]{1,128}$"
RUN_ON_DEVICE_TOOL: Final[str] = "run_on_device"
# Event grants are stored as `events.<type>`, the same string the phone emits.
EVENT_GRANT_PREFIX: Final[str] = "events."
# Error code a tool call fails with when its backend is not ready; the message
# names the setup step (the catalog's setup_hint).
CAPABILITY_UNAVAILABLE_ERROR: Final[str] = "capability_unavailable"
# Event ingest dedupes a phone-generated event UUID for 24h (Redis SET NX).
DEVICE_EVENT_DEDUPE_PREFIX: Final[str] = "device:event:dedupe:"
DEVICE_EVENT_DEDUPE_TTL_SECONDS: Final[int] = 86_400
# A phone event id is a UUID; anything longer is not one and is not worth a Redis key.
DEVICE_EVENT_ID_MAX_LENGTH: Final[int] = 128
DEVICE_EVENT_OCCURRED_AT_MAX_LENGTH: Final[int] = 64
# Payload key carrying the phone's own timestamp of the event into condition matching.
DEVICE_EVENT_OCCURRED_AT_KEY: Final[str] = "occurred_at"
# Bounds on what a hello may store on the device row (Device.platform is String(60)).
DEVICE_PLATFORM_MAX_LENGTH: Final[int] = 60
DEVICE_CAPABILITY_STATUS_MAX_ENTRIES: Final[int] = 128
DEVICE_CAPABILITY_STATUS_MAX_LENGTH: Final[int] = 256

# What a call in flight on a dropped device socket fails with.
DEVICE_DISCONNECTED_MESSAGE: Final[str] = (
    "Your device disconnected before it replied. Run `gaia bridge up` on that machine and try again."
)
ANDROID_DISCONNECTED_MESSAGE: Final[str] = (
    "Your phone disconnected before it replied. Open GAIA Bridge on your phone and check that the connection is enabled."
)
DEVICE_OFFLINE_MESSAGE: Final[str] = (
    "Your device is offline. Run `gaia bridge up` on that machine and try again."
)
ANDROID_OFFLINE_MESSAGE: Final[str] = (
    "Your phone is offline. Open GAIA Bridge on your phone and check that the connection is enabled."
)


def device_disconnected_message(platform: str | None) -> str:
    """Return the disconnect error message appropriate for the device's platform."""
    if platform == ANDROID_PLATFORM:
        return ANDROID_DISCONNECTED_MESSAGE
    return DEVICE_DISCONNECTED_MESSAGE


def device_offline_message(platform: str | None) -> str:
    """Return the offline error message appropriate for the device's platform."""
    if platform == ANDROID_PLATFORM:
        return ANDROID_OFFLINE_MESSAGE
    return DEVICE_OFFLINE_MESSAGE


# --- Chat-driven onboarding copy (surfaced by the add_device tool's card) ---
# Global install commands for the `@heygaia/cli` package. MUST match
# CLI_INSTALL_COMMANDS in libs/shared/ts/src/cli/command-manifest.ts.
CLI_NPM_INSTALL_COMMAND: Final[str] = "npm install -g @heygaia/cli"
CLI_INSTALL_COMMANDS: Final[dict[str, str]] = {
    "npm": CLI_NPM_INSTALL_COMMAND,
    "pnpm": "pnpm add -g @heygaia/cli",
    "bun": "bun add -g @heygaia/cli",
}
# The commands the user runs after installing.
DEVICE_PAIR_COMMAND: Final[str] = "gaia bridge login"
DEVICE_UP_COMMAND: Final[str] = "gaia bridge up"
# Public setup guide (Mintlify) GAIA links to and can fetch to troubleshoot.
DEVICE_BRIDGE_DOCS_URL: Final[str] = "https://docs.heygaia.io/cli/device-bridge"

# Integration category for device-tunnel MCP servers. They keep managed_by="mcp"
# (they ARE MCP servers, just reached over the tunnel); the transport marker below
# is the real discriminator. Category keeps them out of the public marketplace UI.
DEVICE_CATEGORY: Final[str] = "device"
# Transport marker stored on the integration's mcp_config so _do_connect routes
# through the device bridge instead of an outbound URL.
DEVICE_TRANSPORT: Final[str] = "device"
