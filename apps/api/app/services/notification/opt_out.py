"""Turning off one sort of GAIA's email, or all of it, from a link or a mail app's button."""

from collections.abc import Mapping

from app.constants.briefing import BriefChannel
from app.constants.email import EmailTopic
from app.constants.notifications import NotificationChannel
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.outbox import outbox_repository
from app.db.repositories.users import user_repository
from app.db.unit_of_work import unit_of_work
from app.models.outbox_models import MarketingContactRemoval, Owed
from app.services.analytics_service import capture
from app.services.briefing.schedule import set_briefing_schedule
from shared.py.analytics import UserId
from shared.py.analytics.catalog.notifications import NotificationUnsubscribed


async def stop_email(user_id: str, topic: EmailTopic | None) -> None:
    """Stop one topic of a user's email; None stops all of it."""
    if topic is None:
        await _stop_all(user_id)
    elif topic is EmailTopic.BRIEFS:
        await _stop_brief_emails(user_id)
    else:
        await set_email_topics(user_id, {topic: False})


@unit_of_work
async def set_email_topics(user_id: str, topics: Mapping[EmailTopic, bool]) -> None:
    """Turn sorts of email on or off; turning news off also owes the removal from the marketing list."""
    await user_repository.set_email_topics(user_id, topics)
    if topics.get(EmailTopic.NEWS) is False and await user_repository.get(user_id) is not None:
        await _owe_marketing_removal(user_id)


@unit_of_work
async def _stop_all(user_id: str) -> None:
    """Turn the email channel off and owe the removal from the marketing list, which never asks it."""
    if await user_repository.get(user_id) is None:
        return
    await user_repository.set_channel_preferences(user_id, {NotificationChannel.EMAIL.value: False})
    await _owe_marketing_removal(user_id)


async def _owe_marketing_removal(user_id: str) -> None:
    await outbox_repository.add(
        [Owed(payload=MarketingContactRemoval(user_id=user_id), key=user_id)], user_id=user_id
    )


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
