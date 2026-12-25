"""The shared Redis channel listener: it survives a dropped connection and catches up on what it missed."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from typing import cast
from unittest.mock import patch

import fakeredis.aioredis
import pytest

from app.core import channel_listener as module
from app.core.channel_listener import ChannelListener
from app.db.redis import AsyncRedisCommands, redis_cache
from tests.helpers import DroppingPubSub, WideEventRecorder, subscriptions

CHANNEL = "test:changes"


@pytest.fixture
def no_wait() -> Iterator[None]:
    with patch.object(module, "RESUBSCRIBE_SECONDS", 0):
        yield


@pytest.fixture
async def fake_redis() -> AsyncIterator[fakeredis.aioredis.FakeRedis]:
    client = fakeredis.aioredis.FakeRedis(decode_responses=True)
    with patch.object(redis_cache, "redis", cast(AsyncRedisCommands, client)):
        yield client
    await client.aclose()


async def _until(done: asyncio.Event) -> None:
    async with asyncio.timeout(5):
        await done.wait()


async def test_a_change_missed_while_the_connection_was_down_is_caught_up(no_wait: None) -> None:
    stored, applied = "old", ""
    caught_up = asyncio.Event()

    async def catch_up() -> None:
        nonlocal applied, stored
        applied = stored
        if stored == "new":
            caught_up.set()
        # Saved after the first subscription's read; its message is never delivered.
        stored = "new"

    async def unheard(_message: str) -> None:
        raise AssertionError("the message was lost")

    first, second = DroppingPubSub([]), DroppingPubSub([], hang=True)
    listener = ChannelListener("test_subscription", CHANNEL, unheard, catch_up=catch_up)
    with subscriptions(first, second):
        listener.start()
        await _until(caught_up)
        await listener.stop()

    assert applied == "new"
    assert (first.subscribed, second.subscribed) == ([CHANNEL], [CHANNEL])
    assert first.closed and second.closed


async def test_a_reconnect_the_client_made_by_itself_also_catches_up() -> None:
    """redis-py can subscribe again without raising; all that shows it is a second acknowledgement."""
    reads = 0
    twice = asyncio.Event()

    async def catch_up() -> None:
        nonlocal reads
        reads += 1
        if reads == 2:
            twice.set()

    async def ignore(_message: str) -> None:
        return None

    listener = ChannelListener("test_subscription", CHANNEL, ignore, catch_up=catch_up)
    with subscriptions(DroppingPubSub([None, {"type": "subscribe", "data": 1}], hang=True)):
        listener.start()
        await _until(twice)
        await listener.stop()

    assert reads == 2


async def test_a_catch_up_that_fails_is_tried_again_and_says_why(no_wait: None) -> None:
    attempts = 0
    recovered = asyncio.Event()

    async def catch_up() -> None:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("database away")
        recovered.set()

    async def ignore(_message: str) -> None:
        return None

    recorder = WideEventRecorder()
    listener = ChannelListener("test_subscription", CHANNEL, ignore, catch_up=catch_up)
    with (
        subscriptions(DroppingPubSub([]), DroppingPubSub([], hang=True)),
        patch("shared.py.wide_events._loguru", recorder),
    ):
        listener.start()
        await _until(recovered)
        await listener.stop()

    dropped = next(e for e in recorder.events if e.get("task") == "test_subscription")
    assert dropped["warnings"] == [
        {
            "msg": "Channel listener dropped, resubscribing",
            "channel": CHANNEL,
            "error": "database away",
            "error_type": "RuntimeError",
        }
    ]


async def test_messages_reach_the_handler_as_text_in_order_without_a_catch_up() -> None:
    heard: list[str] = []
    both = asyncio.Event()

    async def hear(message: str) -> None:
        heard.append(message)
        if len(heard) == 2:
            both.set()

    messages: list[object] = [
        {"type": "message", "data": "one"},
        {"type": "message", "data": b"two"},
    ]
    listener = ChannelListener("test_subscription", CHANNEL, hear)
    with subscriptions(DroppingPubSub(messages, hang=True)):
        listener.start()
        await _until(both)
        await listener.stop()

    assert heard == ["one", "two"]


async def test_it_waits_five_seconds_before_subscribing_again() -> None:
    async def ignore(_message: str) -> None:
        return None

    waits: list[float] = []

    async def stop_here(seconds: float) -> None:
        waits.append(seconds)
        raise asyncio.CancelledError

    listener = ChannelListener("test_subscription", CHANNEL, ignore)
    with (
        subscriptions(DroppingPubSub([])),
        patch.object(module.asyncio, "sleep", stop_here),
        pytest.raises(asyncio.CancelledError),
    ):
        await listener.run()

    assert waits == [5.0]


async def test_a_second_start_keeps_the_one_subscription_and_stop_ends_it(
    fake_redis: fakeredis.aioredis.FakeRedis,
) -> None:
    ready, spoken = asyncio.Event(), asyncio.Event()
    heard: list[str] = []

    async def catch_up() -> None:
        ready.set()

    async def hear(message: str) -> None:
        heard.append(message)
        spoken.set()

    listener = ChannelListener("test_subscription", CHANNEL, hear, catch_up=catch_up)
    listener.start()
    await _until(ready)
    listener.start()
    assert await fake_redis.publish(CHANNEL, "once") == 1
    await _until(spoken)
    await listener.stop()
    await fake_redis.publish(CHANNEL, "after the stop")

    ready.clear()
    spoken.clear()
    listener.start()
    await _until(ready)
    await fake_redis.publish(CHANNEL, "again")
    await _until(spoken)
    await listener.stop()
    assert heard == ["once", "again"]


async def test_stop_without_start_does_nothing() -> None:
    async def ignore(_message: str) -> None:
        return None

    await ChannelListener("test_subscription", CHANNEL, ignore).stop()


async def test_without_redis_it_says_so_and_ends() -> None:
    async def ignore(_message: str) -> None:
        return None

    recorder = WideEventRecorder()
    with (
        patch.object(redis_cache, "redis", None),
        patch("shared.py.wide_events._loguru", recorder),
    ):
        async with asyncio.timeout(1):
            await ChannelListener("test_subscription", CHANNEL, ignore).run()

    assert recorder.event("test_subscription")["errors"] == [
        {"msg": "Channel listener disabled (no Redis)", "channel": CHANNEL}
    ]
