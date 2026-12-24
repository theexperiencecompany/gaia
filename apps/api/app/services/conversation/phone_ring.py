"""Ring the user's phone for news in a chat of GAIA's own apps, unless they read it first, and count what is unread.

The chat is where the news is, so a phone rings only for what is still unread a few seconds
later: someone looking at the chat on any device has read it by then.
"""

from redis.exceptions import RedisError

from app.constants.log_tags import LogTag
from app.constants.notifications import (
    PHONE_RING_DELAY,
    PUSH_BADGE_TASK,
    RING_FOR_APPROVAL_TASK,
    RING_FOR_REPLY_TASK,
)
from app.models.conversation_log_models import ReplySettled
from app.models.push_models import ApprovalRing, ReplyRing
from app.models.tell_models import Tell
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from shared.py.conversation_wire import ReplyOutcome
from shared.py.wide_events import log


async def ring_for_reply(
    conversation_id: str, user_id: str, settled: ReplySettled, *, answers_phone: bool
) -> None:
    """Schedule the ring for a reply just committed; a queue that is away costs the ring, never the reply."""
    ring = ReplyRing(
        conversation_id=conversation_id,
        user_id=user_id,
        reply_id=settled.reply_id,
        answers_phone=answers_phone,
        failed=settled.outcome is ReplyOutcome.FAILED,
    )
    try:
        await _schedule(RING_FOR_REPLY_TASK, ring)
    except (RedisError, OSError) as error:
        log.error(
            f"{LogTag.NOTIFICATION} a reply rings no phone",
            conversation_id=conversation_id,
            error=str(error),
        )


async def ring_for_approval(conversation_id: str, approval_id: str, tell: Tell) -> None:
    """Schedule the message that asks for an approval."""
    await _schedule(
        RING_FOR_APPROVAL_TASK,
        ApprovalRing(approval_id=approval_id, conversation_id=conversation_id, tell=tell),
    )


async def refresh_badge(user_id: str) -> None:
    """Queue the app icon's new count; a queue that is away leaves an old count, never an unread chat."""
    try:
        await enqueue_worker_job(await RedisPoolManager.get_pool(), PUSH_BADGE_TASK, user_id)
    except (RedisError, OSError) as error:
        log.error(
            f"{LogTag.NOTIFICATION} the app icon keeps an old count",
            user_id=user_id,
            error=str(error),
        )


async def _schedule(task: str, ring: ReplyRing | ApprovalRing) -> None:
    await enqueue_worker_job(
        await RedisPoolManager.get_pool(), task, ring, _defer_by=PHONE_RING_DELAY
    )
