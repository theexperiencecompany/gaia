"""One shared per-pod subscription that delivers user WebSocket broadcasts.

Every replica subscribes to WEBSOCKET_BROADCAST_CHANNEL and writes each
message to the sockets it happens to hold; replicas that hold none ignore it.
This is what makes a broadcast raised anywhere — another replica's request
handler, an ARQ worker, a scheduler — reach a user regardless of which replica
the load balancer parked their socket on.

It replaced a durable RabbitMQ queue that carried the same messages. A queue is
competing-consumers: with more than one replica each broadcast went to exactly
one of them, so a user connected to any other replica silently received nothing.
Nothing is lost by dropping the durability, because a broadcast is only ever
meaningful to a socket that is connected *now* — a message held for a replica
that is down would have no socket to land on when it came back.
"""

import json

from pydantic import BaseModel, ValidationError

from app.constants.log_tags import LogTag
from app.constants.websocket import WEBSOCKET_BROADCAST_CHANNEL
from app.core.channel_listener import ChannelListener
from app.core.websocket_manager import websocket_manager
from shared.py.wide_events import log, log_context


class _Broadcast(BaseModel):
    """A broadcast as published: the user it is for and the frame to write to their sockets."""

    user_id: str
    message: dict[str, object]


async def _dispatch(raw: str) -> None:
    """Deliver one broadcast to this pod's sockets, as its own wide event.

    This runs outside any request, so without a boundary a drop here would be a
    silently missing push notification rather than a queryable event naming the
    reason.
    """
    async with log_context("websocket_broadcast"):
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as e:
            log.warning(
                f"{LogTag.STARTUP} Dropped malformed WebSocket broadcast",
                reason="json_decode",
                error=str(e),
                error_type=type(e).__name__,
                raw_length=len(raw),
            )
            return
        try:
            broadcast = _Broadcast.model_validate(payload)
        except ValidationError:
            log.warning(
                f"{LogTag.STARTUP} Dropped WebSocket broadcast missing user_id or message",
                reason="invalid_payload",
            )
            return
        log.set(user={"id": broadcast.user_id})
        # Sockets reached on THIS pod; zero is normal and means the user is
        # connected elsewhere (or not at all), not that delivery failed.
        log.set(
            result_count=await websocket_manager.deliver_local(broadcast.user_id, broadcast.message)
        )


websocket_broadcast_listener = ChannelListener(
    "websocket_broadcast_subscription", WEBSOCKET_BROADCAST_CHANNEL, _dispatch
)
