"""The one-a-day notice that a brief could not be written: who gets it, and when it stays quiet."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.briefing import BRIEF_FAILED_NOTICE, BriefingKind
from app.constants.chat import ConversationSource
from app.models.user_models import UserDocument
from app.services.briefing import delivery
from app.services.delivery.chat_channel import ChatChannel, InApp
from app.services.outbound_delivery import OutboundResult

USER = UserDocument(id="5f9d88b9e5a1c3d4e6f70812", email="a@b.c", timezone="UTC")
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
        patch(f"{_MOD}.build_user_context", return_value={"user_id": USER.id}),
    ):
        yield delivered, target, post


async def test_the_chat_app_is_told_once_a_day_that_the_brief_failed(seams) -> None:
    _, _, post = seams

    assert await delivery.tell_brief_failed(USER, BriefingKind.DAILY) is True

    message = post.await_args.kwargs["message"]
    assert message.text == BRIEF_FAILED_NOTICE
    assert message.origin == "daily brief"
    assert post.await_args.kwargs["channel"] == CHAT
    today = datetime.now(UTC).date().isoformat()
    assert message.notice_id == f"brief-failed:{USER.id}:{BriefingKind.DAILY}:{today}"


async def test_a_brief_that_already_went_out_is_never_followed_by_the_failure_notice(
    seams,
) -> None:
    delivered, target, post = seams
    delivered.return_value = True

    assert await delivery.tell_brief_failed(USER, BriefingKind.DAILY) is False

    target.assert_not_awaited()
    post.assert_not_awaited()


async def test_a_user_with_no_chat_app_is_told_nothing(seams) -> None:
    _, target, post = seams
    target.return_value = InApp()

    assert await delivery.tell_brief_failed(USER, BriefingKind.DAILY) is False

    post.assert_not_awaited()


async def test_a_notice_the_platform_did_not_publish_reports_false(seams) -> None:
    _, _, post = seams
    post.return_value = OutboundResult.SKIPPED

    assert await delivery.tell_brief_failed(USER, BriefingKind.WEEKLY) is False
