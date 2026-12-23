"""A revoked device's socket is closed by the pod that holds it, even when the revoke itself was missed."""

from collections.abc import Iterator
import json
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.device_bridge import DEVICE_REVOKE_CHANNEL, FRAME_REVOKE
from app.services.device import revoke_listener
from app.services.device.connection_manager import device_connection_manager
from tests.helpers import DroppingPubSub, subscriptions

MODULE = "app.services.device.revoke_listener"


@pytest.fixture
def sockets() -> Iterator[dict[str, AsyncMock]]:
    held = {"dev-revoked": AsyncMock(), "dev-active": AsyncMock()}
    for device_id, socket in held.items():
        device_connection_manager.add(device_id, socket)
    yield held
    for device_id, socket in held.items():
        device_connection_manager.remove(device_id, socket)


async def _listen_once(messages: list[object], active: set[str]) -> DroppingPubSub:
    pubsub = DroppingPubSub(messages)
    with (
        subscriptions(pubsub),
        patch(f"{MODULE}.active_device_ids", AsyncMock(return_value=active)) as read,
        pytest.raises(ConnectionError),
    ):
        await revoke_listener.device_revoke_listener._listen()
    read.assert_awaited_once_with(device_connection_manager.device_ids())
    return pubsub


def _assert_only_the_revoked_one_closed(sockets: dict[str, AsyncMock]) -> None:
    sockets["dev-revoked"].send_text.assert_awaited_once_with(json.dumps({"t": FRAME_REVOKE}))
    sockets["dev-revoked"].close.assert_awaited_once_with(code=1008)
    sockets["dev-active"].close.assert_not_awaited()


async def test_a_published_revoke_closes_that_devices_socket(sockets: dict[str, AsyncMock]) -> None:
    pubsub = await _listen_once(
        [{"type": "message", "data": b"dev-revoked"}], active={"dev-revoked", "dev-active"}
    )

    assert pubsub.subscribed == [DEVICE_REVOKE_CHANNEL]
    _assert_only_the_revoked_one_closed(sockets)


async def test_a_revoke_nobody_heard_closes_the_socket_on_the_next_subscribe(
    sockets: dict[str, AsyncMock],
) -> None:
    await _listen_once([], active={"dev-active"})

    _assert_only_the_revoked_one_closed(sockets)


async def test_the_check_says_which_devices_it_closed(sockets: dict[str, AsyncMock]) -> None:
    with patch(f"{MODULE}.active_device_ids", AsyncMock(return_value={"dev-active"})):
        assert await revoke_listener.close_revoked(["dev-active", "dev-revoked"]) == ["dev-revoked"]

    _assert_only_the_revoked_one_closed(sockets)
