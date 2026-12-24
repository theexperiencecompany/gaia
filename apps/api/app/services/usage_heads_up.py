"""Usage-allowance notices, each sent at most once per user per allowance window."""

from datetime import datetime

from app.constants.cache import COST_BUDGET_NEAR_NOTIFIED_KEY
from app.constants.llm import MONTHLY_BUDGET_TTL_SECONDS
from app.constants.log_tags import LogTag
from app.constants.notifications import NotificationKind
from app.db.redis import redis_cache
from app.models.notification.details_models import AllowanceNotification
from app.models.notification.notification_models import NotificationSourceEnum, notification_id
from app.models.tell_models import AllowanceNotice, AllowanceState, Tell
from app.services.conversation.tell_queue import tell_user
from app.services.cost_budget import format_reset_date, monthly_allowance_window
from app.utils.timezone import Timezone
from shared.py.wide_events import log

_TODOS_PAUSED_KIND = "todos_paused"


async def notify_monthly_heads_up_once(user_id: str) -> None:
    """In-app heads-up the first time a month enters the heads-up band (Redis SET NX gate)."""
    try:
        client = redis_cache.redis
        if client is None:
            return
        window, reset_at = await monthly_allowance_window(user_id)
        key = COST_BUDGET_NEAR_NOTIFIED_KEY.format(user_id=user_id, window=window)
        if not await client.set(key, "1", nx=True, ex=MONTHLY_BUDGET_TTL_SECONDS):
            return
        reset = format_reset_date(reset_at)
        await tell_user(
            Tell(
                id=notification_id(user_id, "usage_heads_up", "monthly", window),
                user_id=user_id,
                facts=(AllowanceNotice(state=AllowanceState.NEARLY_USED, resets_on=reset),),
                source=NotificationSourceEnum.USAGE_LIMIT,
                details=AllowanceNotification(kind=NotificationKind.ALLOWANCE_LOW),
            )
        )
    except Exception as e:
        log.warning(
            f"{LogTag.AGENT} Monthly heads-up notice failed",
            error=str(e),
            error_type=type(e).__name__,
        )


async def notify_tracked_todos_paused(user_id: str, reset_at: datetime, user_tz: Timezone) -> None:
    """Tell the user their tracked todos wait for the reset; keyed on the reset, so once per window."""
    reset = format_reset_date(reset_at.astimezone(user_tz.tzinfo))
    await tell_user(
        Tell(
            id=notification_id(user_id, _TODOS_PAUSED_KIND, str(int(reset_at.timestamp()))),
            user_id=user_id,
            facts=(
                AllowanceNotice(
                    state=AllowanceState.TODOS_PAUSED, resets_on=reset, pauses=("tracked todos",)
                ),
            ),
            source=NotificationSourceEnum.USAGE_LIMIT,
            details=AllowanceNotification(kind=NotificationKind.TODOS_PAUSED),
        )
    )
