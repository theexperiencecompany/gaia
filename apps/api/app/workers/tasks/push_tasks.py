"""Send a push to the user's phones, retried while Expo is away, then check what became of it."""

from arq import Retry

from app.constants.log_tags import LogTag
from app.constants.notifications import (
    PUSH_FAILED_REASON,
    PUSH_RECEIPTS_DELAY,
    PUSH_RECEIPTS_MAX_TRIES,
    PUSH_RECEIPTS_TASK,
    PUSH_SEND_MAX_TRIES,
    PUSH_SEND_RETRY_DELAY,
)
from app.models.push_models import PushMessage, PushTickets
from app.services.notification.expo_push import (
    ExpoUnavailableError,
    fetch_receipts,
    send_to_phones,
    settle_receipts,
)
from app.services.notification_service import notification_service
from app.utils.redis_utils import RedisPoolManager
from app.workers.queue import enqueue_worker_job
from app.workers.task_envelope import RETRY_BACKOFF_BASE, ArqJobContext
from shared.py.wide_events import log


async def send_push(ctx: ArqJobContext, message: PushMessage) -> str:
    """Send the push and queue the check of its receipts; loud when Expo stays away for every try.

    With no phone left to take it, or no way to reach one, the news goes to the user's next place instead.
    """
    notification_id, user_id = message.data.notification_id, message.data.user_id
    log.set(notification_id=notification_id, user={"id": user_id})
    job_try = ctx["job_try"]
    try:
        tickets = await send_to_phones(message)
    except ExpoUnavailableError as error:
        if job_try < PUSH_SEND_MAX_TRIES:
            raise Retry(
                defer=PUSH_SEND_RETRY_DELAY * RETRY_BACKOFF_BASE ** (job_try - 1)
            ) from error
        log.error(f"{LogTag.NOTIFICATION} push given up on", tries=job_try, error=str(error))
        log.fail(PUSH_FAILED_REASON)
        await notification_service.notify_next_place(notification_id, user_id, skip_phone=True)
        return PUSH_FAILED_REASON
    if not tickets:
        await notification_service.notify_next_place(notification_id, user_id)
    else:
        await enqueue_worker_job(
            await RedisPoolManager.get_pool(),
            PUSH_RECEIPTS_TASK,
            PushTickets(notification_id=notification_id, user_id=user_id, tokens=tickets),
            _defer_by=PUSH_RECEIPTS_DELAY,
        )
    return f"accepted:{len(tickets)}"


async def check_push_receipts(ctx: ArqJobContext, tickets: PushTickets) -> str:
    """Act on the receipts once all are ready, or on what there is at the last try."""
    last_try = ctx["job_try"] >= PUSH_RECEIPTS_MAX_TRIES
    try:
        receipts = await fetch_receipts(tickets.tokens)
    except ExpoUnavailableError as error:
        if last_try:
            log.error(f"{LogTag.NOTIFICATION} push receipts never read", error=str(error))
            log.fail(PUSH_FAILED_REASON)
            return PUSH_FAILED_REASON
        raise Retry(defer=PUSH_RECEIPTS_DELAY) from error
    missing = len(tickets.tokens) - len(receipts)
    if missing and not last_try:
        raise Retry(defer=PUSH_RECEIPTS_DELAY)
    if await settle_receipts(tickets.tokens, receipts):
        await notification_service.notify_next_place(tickets.notification_id, tickets.user_id)
    if missing:
        log.warning(f"{LogTag.NOTIFICATION} push receipts missing", missing=missing)
    return f"read:{len(receipts)}"
