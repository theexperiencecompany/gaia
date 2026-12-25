"""Each worker's stores are its own: what every other real-services test relies on to run beside others."""

import asyncio
import json

import pytest

from app.config.settings import settings
from app.constants.websocket import WEBSOCKET_BROADCAST_CHANNEL
from app.core.websocket_manager import websocket_manager
from tests._harness.worker_redis import WorkerRedis
from tests.helpers import worker_name, worker_redis_url

NEXT_WORKER = f"gw{int(worker_name().removeprefix('gw')) + 1}"


async def test_a_broadcast_reaches_this_worker_and_no_other(
    real_redis: WorkerRedis, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression for #2722: a socket test read the push another worker made on the shared channel."""
    async with real_redis.pubsub() as heard:
        await heard.subscribe(WEBSOCKET_BROADCAST_CHANNEL)
        with monkeypatch.context() as elsewhere:
            elsewhere.setenv("PYTEST_XDIST_WORKER", NEXT_WORKER)
            await websocket_manager.broadcast_to_user("theirs", {"type": "probe"})
        await websocket_manager.broadcast_to_user("ours", {"type": "probe"})

        async with asyncio.timeout(10):
            message = None
            while message is None:
                message = await heard.get_message(ignore_subscribe_messages=True, timeout=1)

    assert message["channel"] == WEBSOCKET_BROADCAST_CHANNEL
    assert json.loads(message["data"])["user_id"] == "ours"


async def test_a_subscription_redis_dropped_listens_to_the_same_channel_again(
    real_redis: WorkerRedis,
) -> None:
    async with real_redis.pubsub() as heard:
        await heard.subscribe("probe")
        ours = str(real_redis.connection_pool.connection_kwargs["db"])
        subscribers = await real_redis.client_list(_type="pubsub")
        [listening] = [client for client in subscribers if client["db"] == ours]
        await real_redis.client_kill_filter(_id=listening["id"])
        async with asyncio.timeout(10):
            while await heard.get_message(ignore_subscribe_messages=True, timeout=0.1) is not None:
                pass
            await real_redis.wait_for_listener("probe")
            await real_redis.publish("probe", "again")
            message = None
            while message is None:
                message = await heard.get_message(ignore_subscribe_messages=True, timeout=1)
    assert (message["channel"], message["data"]) == ("probe", "again")


async def test_the_app_dials_this_workers_redis() -> None:
    assert worker_redis_url() == settings.REDIS_URL
