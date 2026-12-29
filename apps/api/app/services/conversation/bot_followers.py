"""The conversations a platform's bot must follow: those still answering, working or not yet delivered.

What a bot owes a chat is kept on its session in Postgres. The Redis channel only says it changed,
so a wake nobody heard loses nothing: a bot that connects is first given everything it owes.
"""

from collections.abc import AsyncGenerator
from datetime import UTC, datetime
from uuid import uuid4

from pydantic import BaseModel
from redis.exceptions import RedisError

from app.constants.conversation import (
    ACTIVE_BOT_CONVERSATIONS_LIMIT,
    BOT_STREAM_KEY,
    BOT_WAKE_CHANNEL,
    BOT_WAKE_KEEPALIVE_SECONDS,
    OWED_REACTION_MAX_AGE,
)
from app.db.redis import redis_cache
from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.conversation_sweep import SweepHead, conversation_sweep_repository
from app.models.bot_models import BotDelivery, BotSessionDocument
from app.models.conversation_log_models import ReplySettled
from app.models.conversation_send_models import ActiveBotConversation, BotToFollow
from app.services.conversation.runtime import runtime_ports
from shared.py.wide_events import log


async def followed_session(conversation_id: str) -> BotSessionDocument | None:
    """Return the bot session that follows a conversation; None when no chat app follows it.

    A bot conversation outlives its session after a /new, a merged DM, an unlink or the
    session's expiry: nothing renders that conversation in a chat app any more.
    """
    return await bot_session_repository.get_by_conversation_id(conversation_id)


class _Published(BaseModel):
    """What the client reads off the wake channel once it is subscribed."""

    data: str


async def wake_bot(session: BotSessionDocument) -> None:
    """Tell the session's bot to follow its conversation from its delivered-through cursor.

    Never raises: what the bot owes is already stored, and it reads that when it next connects.
    """
    if session.delivery is None:
        raise ValueError("a wake follows the session's delivery cursor, and it has none")
    follow = ActiveBotConversation.of(session, session.delivery)
    try:
        await redis_cache.client.publish(
            BOT_WAKE_CHANNEL.format(platform=session.platform), follow.model_dump_json()
        )
    except RedisError as e:
        log.warning(
            "bot not woken; it delivers this when it reconnects",
            platform=session.platform,
            conversation_id=session.conversation_id,
            error=str(e),
            error_type=type(e).__name__,
        )


async def conversations_to_follow(platform: str) -> AsyncGenerator[BotToFollow | None]:
    """Yield everything the platform's bot has to follow, then each conversation woken; None is a keepalive.

    A deploy starts the new bot before it stops the old one, so the stream that connected last
    is the only one served: an older one is told it was replaced, and ends.
    """
    stream_key = BOT_STREAM_KEY.format(platform=platform)
    stream_id = uuid4().hex
    await redis_cache.client.set(stream_key, stream_id)
    pubsub = redis_cache.client.pubsub()
    try:
        await pubsub.subscribe(BOT_WAKE_CHANNEL.format(platform=platform))
        # The acknowledgement: anything owed after the list below is read is heard here.
        await pubsub.get_message(timeout=None)
        yield BotToFollow(conversations=await list_active_bot_conversations(platform))
        while True:
            raw = await pubsub.get_message(timeout=BOT_WAKE_KEEPALIVE_SECONDS)
            if await redis_cache.client.get(stream_key) != stream_id:
                yield BotToFollow(conversations=None)
                return
            if raw is None:
                yield None
                continue
            woken = ActiveBotConversation.model_validate_json(_Published.model_validate(raw).data)
            yield BotToFollow(conversations=[woken])
    finally:
        await pubsub.aclose()


async def list_active_bot_conversations(platform: str) -> list[ActiveBotConversation]:
    """Return the platform's session conversations with live work, unanswered inputs, or entries not yet delivered."""
    await _drop_stale_reactions(platform)
    active: dict[str, ActiveBotConversation] = {}
    for session in await bot_session_repository.list_owed(platform, ACTIVE_BOT_CONVERSATIONS_LIMIT):
        if session.delivery is not None:
            active[session.conversation_id] = ActiveBotConversation.of(session, session.delivery)
    heads = await conversation_sweep_repository.list_live_heads(
        platform, ACTIVE_BOT_CONVERSATIONS_LIMIT
    )
    for head in heads:
        if head.conversation_id in active:
            continue
        session = await followed_session(head.conversation_id)
        if session is None or session.platform != platform:
            continue
        active[head.conversation_id] = ActiveBotConversation.of(
            session, session.delivery or await _undelivered_from(head)
        )
    return list(active.values())


async def _drop_stale_reactions(platform: str) -> None:
    """Drop reactions owed past OWED_REACTION_MAX_AGE, so one no follow can place is not retried on every boot."""
    before = datetime.now(UTC) - OWED_REACTION_MAX_AGE
    dropped = await bot_session_repository.drop_owed_reactions_before(platform, before)
    if dropped:
        log.warning(
            "owed bot reactions dropped after a day unplaced",
            platform=platform,
            sessions=dropped,
            max_age_hours=OWED_REACTION_MAX_AGE.total_seconds() / 3600,
        )


async def _undelivered_from(head: SweepHead) -> BotDelivery:
    """Return the cursor of a session nothing was owed on yet: through the newest settled reply, which the bot sent."""
    since = head.state.settled_through
    entries = await runtime_ports().log.read_after(head.conversation_id, head.user_id, since)
    settled = [logged.seq for logged in entries if isinstance(logged.entry, ReplySettled)]
    return BotDelivery(delivered_seq=max(settled, default=since))


async def follow_start(conversation_id: str, seq: int) -> BotDelivery:
    """Return where a follow of message seq starts: the session's cursor while it owes anything, else just before seq."""
    session = await followed_session(conversation_id)
    delivery = None if session is None else session.delivery
    if delivery is not None and delivery.owes:
        return delivery
    return BotDelivery(delivered_seq=seq - 1)
