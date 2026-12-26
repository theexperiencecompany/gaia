"""Turning off one sort of GAIA's email, or all of it, from a link or a mail app's button."""

from app.constants.briefing import BriefChannel
from app.constants.email import EmailTopic
from app.constants.notifications import NotificationChannel
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.users import user_repository
from app.services.analytics_service import capture
from app.services.briefing.schedule import set_briefing_schedule
from shared.py.analytics import UserId
from shared.py.analytics.catalog.notifications import NotificationUnsubscribed


async def stop_email(user_id: str, topic: EmailTopic | None) -> None:
    """Stop one topic of a user's email; None stops all of it."""
    if topic is None:
        await user_repository.set_channel_preferences(
            user_id, {NotificationChannel.EMAIL.value: False}
        )
    elif topic is EmailTopic.BRIEFS:
        await _stop_brief_emails(user_id)
    else:
        await user_repository.set_email_topics(user_id, {topic: False})


async def _stop_brief_emails(user_id: str) -> None:
    """Take email off both briefs, which still run and still arrive everywhere else."""
    schedule = (await briefing_state_repository.state_for(user_id)).schedule
    daily, weekly = schedule.daily, schedule.weekly
    without_email = schedule.model_copy(
        update={
            "daily": daily.model_copy(update={"channels": _without_email(daily.channels)}),
            "weekly": weekly.model_copy(update={"channels": _without_email(weekly.channels)}),
        }
    )
    await set_briefing_schedule(user_id, without_email, "unsubscribe")


def _without_email(channels: list[BriefChannel]) -> list[BriefChannel]:
    return [channel for channel in channels if channel is not BriefChannel.EMAIL]


def report_unsubscribed(user_id: str, topic: EmailTopic | None) -> None:
    """Capture that a user stopped a topic, or all email; call once their write has landed."""
    capture(UserId(user_id), NotificationUnsubscribed(topic=topic.value if topic else "all"))
