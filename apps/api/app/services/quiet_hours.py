"""A user's quiet hours as delivery reads them: theirs or the default, when they end, and URGENT.

Changing them is user_quiet_hours': platform_chat and the trigger gate read this module, and
that setter's brief resync delivers through both, so the two cannot share one module.
"""

from datetime import datetime

from app.constants.notifications import ProactiveMessageClass
from app.db.repositories.users import user_repository
from app.models.quiet_hours_models import DEFAULT_QUIET_HOURS, QuietHours
from app.utils.timezone import Timezone


async def get_quiet_hours(user_id: str) -> QuietHours:
    """Return the user's quiet hours: their own, or 22:00 to 08:00 when they never set any."""
    user = await user_repository.get(user_id)
    return user.effective_quiet_hours if user else DEFAULT_QUIET_HOURS


async def quiet_hours_end(user_id: str, *, or_default: bool = False) -> datetime | None:
    """Return when the user's quiet hours end when their own clock is inside them now, else None.

    or_default also counts the default quiet hours, for what must wait for morning whatever
    the user set: someone who turned theirs off, or ends them at 02:00, still sleeps.
    """
    user = await user_repository.get(user_id)
    local_now = datetime.now(Timezone.parse_strict(user.timezone if user else None).tzinfo)
    held_to = [user.effective_quiet_hours if user else DEFAULT_QUIET_HOURS]
    if or_default:
        held_to.append(DEFAULT_QUIET_HOURS)
    return max(
        (hours.end_after(local_now) for hours in held_to if hours.contains(local_now)),
        default=None,
    )


def message_class(broke_through: bool) -> ProactiveMessageClass:
    """URGENT for a message the trigger gate let through quiet hours, else ROUTINE."""
    return ProactiveMessageClass.URGENT if broke_through else ProactiveMessageClass.ROUTINE
