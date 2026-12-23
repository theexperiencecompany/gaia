"""One shared per-pod subscription for device up-frames (MCP replies from devices).

A worker running an MCP session over a paired device used to hold one Redis
pub/sub subscription per session — one dedicated Redis connection per concurrent
session, the axis that scales with agent activity and hits Redis maxclients
first. Instead, each pod subscribes ONCE to its own up-channel
(device:up:pod:<POD_ID>). The device's owning pod addresses each reply frame
to the consumer pod (the daemon echoes the pod id it received on mcp.open),
and this listener dispatches by sid to the waiting connector's in-memory inbox.

Per-session ordering and isolation are preserved by giving each session its own
inbox queue, drained by its own task: a slow or wedged session backs up only its
own queue and never stalls the shared listener or other sessions.
"""

import asyncio
import json
from typing import cast

from app.constants.log_tags import LogTag
from app.core.channel_listener import ChannelListener
from app.services.device.bridge import POD_ID, BridgeFrame, up_pod_channel
from shared.py.wide_events import log, log_context

# session_id -> that session's inbox. The owning connector creates and drains it.
_inboxes: dict[str, asyncio.Queue[BridgeFrame]] = {}


def register_up_session(session_id: str) -> asyncio.Queue[BridgeFrame]:
    """Create and register an inbox for a session; the connector drains it."""
    queue: asyncio.Queue[BridgeFrame] = asyncio.Queue()
    _inboxes[session_id] = queue
    return queue


def unregister_up_session(session_id: str) -> None:
    """Drop a session's inbox; frames for it are then dropped as unknown."""
    _inboxes.pop(session_id, None)


async def _dispatch(raw: str) -> None:
    """Route one up-frame to its session inbox, as its own wide event.

    Every drop here is an MCP call that will hang until it times out, so each
    frame gets a boundary and each drop reason is recorded on it — a dropped
    reply used to be indistinguishable from one that was never sent.
    """
    async with log_context("device_up_frame"):
        try:
            frame: BridgeFrame = cast("BridgeFrame", json.loads(raw))
        except json.JSONDecodeError as e:
            log.warning(
                f"{LogTag.API} Dropped malformed device up-frame",
                reason="json_decode",
                error=str(e),
                error_type=type(e).__name__,
                raw_length=len(raw),
            )
            return
        session_id = frame.get("sid")
        if not isinstance(session_id, str):
            log.warning(
                f"{LogTag.API} Dropped device up-frame without a session id", reason="no_sid"
            )
            return
        log.set(device={"session_id": session_id})
        queue = _inboxes.get(session_id)
        if queue is None:
            log.warning(
                f"{LogTag.API} Dropped device up-frame for an unknown session",
                reason="unknown_session",
                session_id=session_id,
            )
            return
        queue.put_nowait(frame)


device_up_listener = ChannelListener("device_up_subscription", up_pod_channel(POD_ID), _dispatch)
