"""The one-a-day notice that a brief could not be written: who gets it, and when it stays quiet."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from tests.helpers import last_await

from app.constants.briefing import BRIEF_FAILED_NOTICE, BriefingKind
from app.constants.chat import ConversationSource
from app.models.user_models import UserDocument
from app.services.briefing import delivery
from app.services.delivery.chat_channel import ChatChannel, InApp
from app.services.outbound_delivery import OutboundResult

USER = UserDocument(id="5f9d88b9e5a1c3d4e6f70812", email="a@b.c", timezone="Asia/Kolkata")
CHAT = ChatChannel(source=ConversationSource.TELEGRAM, platform_user_id="tg-1")
_MOD = "app.services.briefing.delivery"


@pytest.fixture
def seams():
    with (
        patch(f"{_MOD}.already_delivered", AsyncMock(return_value=False)) as delivered,
        patch(f"{_MOD}.resolve_proactive_target", AsyncMock(return_value=CHAT)) as target,
        patch(
            f"{_MOD}.post_to_platform_chat", AsyncMock(return_value=OutboundResult.PUBLISHED)
        ) as post,
        patch(f"{_MOD}.build_user_context", return_value={"user_id": USER.id}) as context,
    ):
        yield SimpleNamespace(delivered=delivered, target=target, post=post, context=context)


async def test_the_chat_app_is_told_once_a_day_that_the_brief_failed(seams) -> None:
    assert await delivery.tell_brief_failed(USER, BriefingKind.DAILY) is True

    post = seams.post
    message = last_await(post).kwargs["message"]
    assert message.text == BRIEF_FAILED_NOTICE
    assert message.origin == "daily brief"
    assert last_await(post).kwargs["channel"] == CHAT
    assert last_await(post).kwargs["user"] == {"user_id": USER.id}
    seams.context.assert_called_once_with(USER, auth_provider=None)
    seams.target.assert_awaited_once_with(USER.id)
    user_id, clock, kind = last_await(seams.delivered).args
    assert (user_id, kind) == (USER.id, BriefingKind.DAILY)
    assert clock.now_local.utcoffset() == timedelta(hours=5, minutes=30)
    today = clock.today.isoformat()
    assert message.notice_id == f"brief-failed:{USER.id}:{BriefingKind.DAILY}:{today}"


async def test_a_brief_that_already_went_out_is_never_followed_by_the_failure_notice(
    seams,
) -> None:
    seams.delivered.return_value = True

    assert await delivery.tell_brief_failed(USER, BriefingKind.DAILY) is False

    seams.target.assert_not_awaited()
    seams.post.assert_not_awaited()


async def test_a_user_with_no_chat_app_is_told_nothing(seams) -> None:
    seams.target.return_value = InApp()

    assert await delivery.tell_brief_failed(USER, BriefingKind.DAILY) is False

    seams.post.assert_not_awaited()


async def test_a_notice_the_platform_did_not_publish_reports_false(seams) -> None:
    seams.post.return_value = OutboundResult.SKIPPED

    assert await delivery.tell_brief_failed(USER, BriefingKind.WEEKLY) is False
