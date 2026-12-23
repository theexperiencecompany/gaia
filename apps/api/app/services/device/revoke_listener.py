"""One shared per-pod subscription to the device-revoke channel.

Revocation is rare and fans out on a single global channel, so a subscription
per connected device (each holding its own Redis connection to watch the same
channel) is pure overhead — N connections and O(N) delivery to enforce one
event. This listener subscribes once per pod and closes the locally-held socket
when its device is revoked; pods that don't own the device simply ignore it.

Because it is now the sole enforcement point for the whole pod, the listener
re-subscribes on a dropped connection instead of dying silently.
"""

import contextlib
import json

from app.constants.device_bridge import (
    DEVICE_REVOKE_CHANNEL,
    FRAME_REVOKE,
)
from app.constants.log_tags import LogTag
from app.core.channel_listener import ChannelListener
from app.services.device.connection_manager import device_connection_manager
from app.services.device.device_service import active_device_ids
from shared.py.wide_events import log, log_context


async def _dispatch_revoke(device_id: str) -> None:
    """Close this device's socket if the revoke lands on the pod that owns it.

    Sends the revoke frame first so the daemon exits cleanly via FRAME_REVOKE
    instead of reconnect-looping against a dead credential. Own boundary per
    revoke since this runs outside any request as the pod's sole enforcement point.
    """
    async with log_context("device_revoke", device={"device_id": device_id}):
        websocket = device_connection_manager.get(device_id)
        log.set_ns("device", socket_owned=websocket is not None)
        if websocket is None:
            return
        log.info(f"{LogTag.API} Closing revoked device socket", device_id=device_id)
        with contextlib.suppress(Exception):
            await websocket.send_text(json.dumps({"t": FRAME_REVOKE}))
        with contextlib.suppress(Exception):
            await websocket.close(code=1008)


async def close_revoked(device_ids: list[str]) -> list[str]:
    """Close this pod's socket of each device in device_ids that is no longer active; return those."""
    active = await active_device_ids(device_ids)
    revoked = [device_id for device_id in device_ids if device_id not in active]
    for device_id in revoked:
        await _dispatch_revoke(device_id)
    return revoked


async def _close_revokes_missed() -> None:
    """Close the sockets of devices revoked while nobody was listening."""
    await close_revoked(device_connection_manager.device_ids())


device_revoke_listener = ChannelListener(
    "device_revoke_subscription",
    DEVICE_REVOKE_CHANNEL,
    _dispatch_revoke,
    catch_up=_close_revokes_missed,
)
