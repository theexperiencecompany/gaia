"""The per-pod revoke subscription closes the socket of a revoked device."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.device_bridge import FRAME_REVOKE
from app.services.device import revoke_listener
from app.services.device.connection_manager import device_connection_manager

MODULE = "app.services.device.revoke_listener"


async def test_a_published_revoke_closes_that_devices_socket() -> None:
    pubsub = MagicMock(subscribe=AsyncMock(), unsubscribe=AsyncMock(), aclose=AsyncMock())
    pubsub.get_message = AsyncMock(
        side_effect=[None, {"type": "message", "data": b"dev-revoked"}, asyncio.CancelledError]
    )
    client = MagicMock(pubsub=MagicMock(return_value=pubsub))
    socket = AsyncMock()
    device_connection_manager.add("dev-revoked", socket)
    try:
        with (
            patch(f"{MODULE}.redis_cache", SimpleNamespace(redis=client)),
            pytest.raises(asyncio.CancelledError),
        ):
            await revoke_listener._consume()
    finally:
        device_connection_manager.remove("dev-revoked", socket)

    socket.send_text.assert_awaited_once_with(json.dumps({"t": FRAME_REVOKE}))
    socket.close.assert_awaited_once_with(code=1008)
    # A zero timeout would spin the loop; a missing one would never yield to cancellation.
    pubsub.get_message.assert_awaited_with(ignore_subscribe_messages=True, timeout=1.0)
