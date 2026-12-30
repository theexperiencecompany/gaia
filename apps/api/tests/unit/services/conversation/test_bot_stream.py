"""conversations_to_follow: what a connected bot is told, and that only the newest one is told anything."""

import asyncio
from collections.abc import AsyncGenerator, Iterator
from unittest.mock import AsyncMock, patch

import fakeredis.aioredis
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.constants.platform_links import Platform
from app.db.redis import redis_cache
from app.models.bot_models import BotDelivery, BotSessionDocument
from app.models.conversation_send_models import ActiveBotConversation, BotToFollow
from app.services.conversation.bot_followers import conversations_to_follow, wake_bot

pytestmark = pytest.mark.unit

FOLLOWERS = "app.services.conversation.bot_followers"
#: Ample for in-process Redis; a stream that says nothing fails here instead of hanging.
WAIT_SECONDS = 5


def _session(
    conversation_id: str, platform: Platform = Platform.TELEGRAM, delivered: int = 4
) -> BotSessionDocument:
    return BotSessionDocument(
        session_key=f"{platform}:{conversation_id}",
        conversation_id=conversation_id,
        platform=platform,
        platform_user_id="556677",
        delivery=BotDelivery(delivered_seq=delivered, owed_seq=delivered + 1),
    )


def _follow(conversation_id: str, after: int = 4) -> ActiveBotConversation:
    return ActiveBotConversation(
        conversation_id=conversation_id,
        platform_user_id="556677",
        channel_id=None,
        is_dm=True,
        after_seq=after,
    )


@pytest.fixture
def listed() -> Iterator[AsyncMock]:
    listed = AsyncMock(return_value=[_follow("owed")])
    redis = fakeredis.aioredis.FakeRedis(decode_responses=True)
    with (
        patch.object(redis_cache, "redis", redis),
        patch(f"{FOLLOWERS}.list_active_bot_conversations", listed),
    ):
        yield listed


async def _told(stream: AsyncGenerator[BotToFollow | None]) -> BotToFollow | None:
    async with asyncio.timeout(WAIT_SECONDS):
        return await anext(stream)


async def test_a_bot_is_given_everything_it_owes_then_each_conversation_woken(
    listed: AsyncMock,
) -> None:
    stream = conversations_to_follow("telegram")
    assert await _told(stream) == BotToFollow(conversations=[_follow("owed")])
    listed.assert_awaited_once_with("telegram")

    await wake_bot(_session("other-platform", Platform.DISCORD))
    await wake_bot(_session("woken", delivered=8))

    assert await _told(stream) == BotToFollow(conversations=[_follow("woken", after=8)])
    await stream.aclose()


async def test_a_bot_that_owes_nothing_is_still_told_so(listed: AsyncMock) -> None:
    listed.return_value = []
    stream = conversations_to_follow("telegram")

    assert await _told(stream) == BotToFollow(conversations=[])
    await stream.aclose()


async def test_what_is_logged_while_the_list_is_read_is_heard(listed: AsyncMock) -> None:
    """Subscribing after the read would lose it: too late for the list, too early for the channel."""

    async def logged_meanwhile(_platform: str) -> list[ActiveBotConversation]:
        await wake_bot(_session("meanwhile"))
        return []

    listed.side_effect = logged_meanwhile
    stream = conversations_to_follow("telegram")

    assert await _told(stream) == BotToFollow(conversations=[])
    assert await _told(stream) == BotToFollow(conversations=[_follow("meanwhile")])
    await stream.aclose()


async def test_a_quiet_stream_proves_it_is_alive(listed: AsyncMock) -> None:
    with patch(f"{FOLLOWERS}.BOT_WAKE_KEEPALIVE_SECONDS", 0.01):
        stream = conversations_to_follow("telegram")
        await _told(stream)

        assert await _told(stream) is None
        assert await _told(stream) is None
        await stream.aclose()


async def test_only_the_bot_that_connected_last_is_given_a_conversation(listed: AsyncMock) -> None:
    """A deploy runs the old bot and the new one together: both hearing a wake sent the message twice."""
    old, new = conversations_to_follow("telegram"), conversations_to_follow("telegram")
    discord = conversations_to_follow("discord")
    for stream in (old, new, discord):
        await _told(stream)

    await wake_bot(_session("woken"))

    assert await _told(old) == BotToFollow(conversations=None)
    with pytest.raises(StopAsyncIteration):
        await _told(old)
    assert await _told(new) == BotToFollow(conversations=[_follow("woken")])
    # Another platform's bot replaces nobody.
    await wake_bot(_session("on-discord", Platform.DISCORD))
    assert await _told(discord) == BotToFollow(conversations=[_follow("on-discord")])
    for stream in (new, discord):
        await stream.aclose()


async def test_a_wake_redis_refuses_is_logged_and_never_fails_what_was_logged(
    listed: AsyncMock,
) -> None:
    refused = AsyncMock(side_effect=RedisConnectionError("redis is down"))
    with (
        patch.object(redis_cache.client, "publish", refused),
        patch(f"{FOLLOWERS}.log") as logger,
    ):
        await wake_bot(_session("woken"))

    logger.warning.assert_called_once_with(
        "bot not woken; it delivers this when it reconnects",
        platform="telegram",
        conversation_id="woken",
        error="redis is down",
        error_type="ConnectionError",
    )


async def test_a_session_that_owes_nothing_yet_cannot_be_woken(listed: AsyncMock) -> None:
    session = _session("woken").model_copy(update={"delivery": None})

    with pytest.raises(
        ValueError, match="^a wake follows the session's delivery cursor, and it has none$"
    ):
        await wake_bot(session)
