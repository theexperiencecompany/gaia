"""Turning off one sort of email changes that sort and nothing else."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.briefing import BriefChannel
from app.constants.email import EmailTopic
from app.models.briefing_state_models import BriefingStateDocument
from app.services.notification.opt_out import stop_email
from tests.brief_schedule_helpers import make_schedule
from tests.helpers import last_await

OPT_OUT = "app.services.notification.opt_out"
USER_ID = "507f1f77bcf86cd799439011"


@pytest.fixture
def users() -> Iterator[AsyncMock]:
    with patch(f"{OPT_OUT}.user_repository") as repository:
        repository.set_channel_preferences = AsyncMock()
        repository.set_email_topics = AsyncMock()
        repository.get = AsyncMock(side_effect={USER_ID: object()}.get)
        yield repository


@pytest.fixture(autouse=True)
def outbox() -> Iterator[AsyncMock]:
    """Fake the outbox stopping everything owes the marketing list removal to."""
    with patch(f"{OPT_OUT}.outbox_repository") as repository:
        repository.add = AsyncMock()
        yield repository


@pytest.fixture
def set_schedule() -> Iterator[AsyncMock]:
    with patch(f"{OPT_OUT}.set_briefing_schedule", new_callable=AsyncMock) as change:
        yield change


async def test_stopping_everything_turns_the_email_channel_off(
    users: AsyncMock, set_schedule: AsyncMock
) -> None:
    await stop_email(USER_ID, None)

    users.set_channel_preferences.assert_awaited_once_with(USER_ID, {"email": False})
    users.set_email_topics.assert_not_awaited()
    set_schedule.assert_not_awaited()


@pytest.mark.parametrize("topic", [EmailTopic.UPDATES, EmailTopic.TIPS, EmailTopic.NEWS])
async def test_stopping_one_sort_leaves_email_on_and_only_news_leaves_the_marketing_list(
    users: AsyncMock, outbox: AsyncMock, set_schedule: AsyncMock, topic: EmailTopic
) -> None:
    await stop_email(USER_ID, topic)

    users.set_email_topics.assert_awaited_once_with(USER_ID, {topic: False})
    assert outbox.add.await_count == int(topic is EmailTopic.NEWS)
    users.set_channel_preferences.assert_not_awaited()
    set_schedule.assert_not_awaited()


async def test_stopping_brief_emails_keeps_the_briefs_and_their_chat(
    users: AsyncMock, set_schedule: AsyncMock
) -> None:
    before = make_schedule()
    assert before.daily.channels == [BriefChannel.EMAIL, BriefChannel.CHAT]
    assert before.weekly.channels == [BriefChannel.EMAIL]
    state = BriefingStateDocument(user_id=USER_ID, schedule=before)

    with patch(
        f"{OPT_OUT}.briefing_state_repository.state_for", new=AsyncMock(return_value=state)
    ) as read:
        await stop_email(USER_ID, EmailTopic.BRIEFS)

    read.assert_awaited_once_with(USER_ID)
    user_id, after, via = last_await(set_schedule).args
    assert (user_id, via) == (USER_ID, "unsubscribe")
    assert after.daily.channels == [BriefChannel.CHAT]
    assert after.weekly.channels == []
    assert after.daily.model_copy(update={"channels": before.daily.channels}) == before.daily
    assert after.weekly.enabled == before.weekly.enabled
    users.set_email_topics.assert_not_awaited()
