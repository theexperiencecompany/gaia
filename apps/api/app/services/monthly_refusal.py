"""GAIA's own words for a message the used-up monthly allowance refused, written once per window."""

from datetime import UTC, datetime

from app.constants.cache import MONTHLY_REFUSAL_KEY
from app.db.redis import redis_cache
from app.models.notification.notification_models import NotificationSourceEnum, notification_id
from app.models.tell_models import AllowanceNotice, AllowanceState, Tell, WrittenTell
from app.services.conversation.tell_writer import report_tell_failed, write_tell
from app.services.cost_budget import format_reset_date


async def monthly_refusal(user_id: str, window: str, reset_at: datetime) -> str:
    """Return why the message was refused, as GAIA wrote it; cached until the reset, so one call a window.

    Raises what the writer raised, after alerting: the user gets no code-written stand-in.
    """
    key = MONTHLY_REFUSAL_KEY.format(user_id=user_id, window=window)
    cached = await redis_cache.get(key, WrittenTell)
    if cached is not None:
        return cached.message
    tell = Tell(
        id=notification_id(user_id, "monthly_refusal", window),
        user_id=user_id,
        facts=(
            AllowanceNotice(state=AllowanceState.USED_UP, resets_on=format_reset_date(reset_at)),
        ),
        source=NotificationSourceEnum.USAGE_LIMIT,
    )
    try:
        written = await write_tell(tell)
    except Exception as e:
        report_tell_failed(tell, e)
        raise
    until_reset = int((reset_at - datetime.now(UTC)).total_seconds())
    await redis_cache.set(key, written, ttl=until_reset)
    return written.message
