"""The bot conversations a restarted bot must follow again: those still answering, working or not yet delivered."""

from datetime import UTC, datetime

from app.constants.conversation import ACTIVE_BOT_CONVERSATIONS_LIMIT, OWED_REACTION_MAX_AGE
from app.db.repositories.bot_sessions import bot_session_repository
from app.db.repositories.conversation_sweep import SweepHead, conversation_sweep_repository
from app.db.unit_of_work import unit_of_work
from app.models.bot_models import BotDelivery, BotSessionDocument
from app.models.conversation_log_models import ReplySettled
from app.models.conversation_send_models import ActiveBotConversation, BotDeliveryReport
from app.services.conversation.runtime import runtime_ports
from app.services.timeline.chat import record_delivered
from shared.py.wide_events import log


async def followed_session(conversation_id: str) -> BotSessionDocument | None:
    """Return the bot session that follows a conversation; None when no chat app follows it.

    A bot conversation outlives its session after a /new, a merged DM, an unlink or the
    session's expiry: nothing renders that conversation in a chat app any more.
    """
    return await bot_session_repository.get_by_conversation_id(conversation_id)


@unit_of_work
async def record_bot_delivery(conversation_id: str, report: BotDeliveryReport) -> bool:
    """Move the bot's cursor to what it put on the platform, and tell the timeline; False for a cursor behind."""
    recorded = await bot_session_repository.record_delivered(
        conversation_id,
        platform=report.platform.value,
        delivered_seq=report.delivered_seq,
        partial_reply=report.partial_reply,
        placed_reactions=report.placed_reactions,
    )
    if recorded:
        await record_delivered(conversation_id, report.delivered_seq)
    return recorded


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
