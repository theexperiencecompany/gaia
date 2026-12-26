"""Each worker's stores are its own: what every other real-services test relies on to run beside others."""

import asyncio
import json

import pytest
from redis.asyncio.client import PubSub
from redis.exceptions import ConnectionError as RedisConnectionError

from app.config.settings import settings
from app.constants.websocket import WEBSOCKET_BROADCAST_CHANNEL
from app.core.websocket_manager import websocket_manager
from tests._harness.worker_redis import WorkerRedis
from tests.helpers import worker_name, worker_redis_url


async def _next(heard: PubSub) -> dict[str, str]:
    """Return the next message published to the subscription."""
    async with asyncio.timeout(10):
        while True:
            if message := await heard.get_message(ignore_subscribe_messages=True, timeout=1):
                return message


async def test_a_broadcast_reaches_this_worker_and_no_other(
    real_redis: WorkerRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression for #2722: a socket test read the push another worker made on the shared channel."""
    async with real_redis.pubsub() as heard:
        await heard.subscribe(WEBSOCKET_BROADCAST_CHANNEL)
        with monkeypatch.context() as elsewhere:
            elsewhere.setenv("PYTEST_XDIST_WORKER", f"{worker_name()}0")
            await websocket_manager.broadcast_to_user("theirs", {"type": "probe"})
        await websocket_manager.broadcast_to_user("ours", {"type": "probe"})

        message = await _next(heard)

    assert message["channel"] == WEBSOCKET_BROADCAST_CHANNEL
    assert json.loads(message["data"])["user_id"] == "ours"


async def test_a_subscription_redis_dropped_listens_to_the_same_channel_again(
    real_redis: WorkerRedis,
) -> None:
    async with real_redis.pubsub() as heard:
        await heard.subscribe("probe")
        assert (await heard.get_message(timeout=10))["type"] == "subscribe"
        ours = str(real_redis.connection_pool.connection_kwargs["db"])
        subscribers = await real_redis.client_list(_type="pubsub")
        [listening] = [client for client in subscribers if client["db"] == ours]
        await real_redis.client_kill_filter(_id=listening["id"])
        with pytest.raises(RedisConnectionError):
            await heard.get_message(timeout=1)
        await heard.connect()
        await real_redis.wait_for_listener("probe")
        await real_redis.publish("probe", "again")
        message = await _next(heard)

    assert (message["channel"], message["data"]) == ("probe", "again")


async def test_the_app_dials_this_workers_redis() -> None:
    assert worker_redis_url() == settings.REDIS_URL
