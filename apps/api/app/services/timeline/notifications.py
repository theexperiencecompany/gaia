"""News that was not sent because the same notification went out before, so silence has an explanation."""

from app.constants.timeline import Kind, Why
from app.db.timeline_context import current_cause, who_started
from app.models.timeline_models import Attempt, nothing
from app.services.timeline.writer import tell
from shared.py.ids import new_object_id


async def record_repeat(user_id: str, notification_id: str) -> None:
    """Tell the timeline a notification was asked for again and every channel already had it."""
    await tell(
        user_id,
        Attempt(
            what=Kind.NOTIFICATION_SENT,
            key=f"{Kind.NOTIFICATION_SENT}:{notification_id}:{new_object_id()}",
            who=who_started(),
            on_id=notification_id,
            cause=current_cause(),
        ),
        nothing(Why.DUPLICATE),
    )
