"""Activity status: UserActivityDates.status and status_window, apps/api/app/models/user_activity_models.py.

Rule: the per-user read (status, :40) and the SQL sweep window (status_window, :11) put every
last-seen instant in the same single status: the three windows partition time.
Why: the sweep that sends idle and dormant nudges reads status_window, while the API and the
agent read status(); a gap or overlap nudges an active user or skips a dormant one.
"""

from datetime import UTC, datetime, timedelta

from app.constants.user_activity import ActivityStatus
from app.models.user_activity_models import UserActivityDates, status_window


def _in_window(status: ActivityStatus, last_seen: datetime, now: datetime) -> bool:
    after, until = status_window(status, now)
    return (after is None or last_seen > after) and (until is None or last_seen <= until)


def sweep_and_read_agree(seconds_before_now: int) -> None:
    """Check exactly one sweep window holds a last-seen instant: the status the read returns."""
    assert -86_400 <= seconds_before_now <= 400 * 86_400
    now = datetime(2026, 6, 1, 12, tzinfo=UTC)
    last_seen = now - timedelta(seconds=seconds_before_now)
    holding = [status for status in ActivityStatus if _in_window(status, last_seen, now)]
    assert len(holding) == 1
    assert UserActivityDates.model_construct(last_active_at=last_seen).status(now) == holding[0]
