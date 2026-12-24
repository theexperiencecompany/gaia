"""The one way to change a user's timezone: store it, then move what runs on their clock."""

from datetime import UTC, datetime

from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.models.user_models import UserDocument, UserUpdate
from app.services.briefing.schedule import resync_briefing_schedules
from app.services.tasks.clocks import follow_the_user
from app.services.user_service import user_not_found


@unit_of_work
async def set_user_timezone(user_id: str, timezone: str) -> UserDocument:
    """Store the user's timezone and move everything that repeats on their clock.

    Raises user_not_found's 404 for an unknown user.
    """
    user = await user_repository.update(user_id, UserUpdate(timezone=timezone))
    if user is None:
        raise user_not_found(user_id)
    # pragma: no mutate start — a missing now, or one with no zone, is read as now as well
    await follow_the_user(user_id, timezone, datetime.now(UTC))
    # pragma: no mutate end
    await resync_briefing_schedules(user, has_moved=True)
    return user
