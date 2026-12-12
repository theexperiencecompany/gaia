"""A pending approval wakes its user: a push keyed by the approval, plus their chat app when no bot follows the chat."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from uuid import NAMESPACE_URL, uuid5

import time_machine

from app.constants.chat import ConversationSource
from app.constants.notifications import (
    QUESTION_CHAT_LINK_LABEL,
    NotificationChannel,
    NotificationKind,
)
from app.constants.waits import WaitCondition, WaiterKind
from app.models.notification.details_models import ApprovalNotification
from app.models.notification.notification_models import (
    ChannelConfig,
    NotificationContent,
    NotificationRequest,
    NotificationSourceEnum,
)
from app.models.wait_models import WaitDocument
from app.services.delivery.chat_channel import ChatChannel, InApp, ProactiveTarget
from app.services.hil.notify import notify_approval_pending, notify_question_pending
from app.services.hil.utils import GatedApproval, GatedCall
from app.utils.artifact_utils import FILE_LINKS
from tests.factories import stable_object_id

from .conftest import CONVERSATION_ID, USER_ID

MODULE = "app.services.hil.notify"
UNWATCHED = "app.services.delivery.unwatched"
QUESTION_ID = stable_object_id("q1")

APPROVAL = GatedApproval(
    approval_id="ap_1",
    stream_id="stream-1",
    user_id=USER_ID,
    conversation_id=CONVERSATION_ID,
    tool_call=GatedCall(name="GMAIL_SEND_EMAIL", id="call-1", args={"to": "bob@x.com"}),
    summary="Send the deck to Bob",
    question="OK to send the deck to Bob?",
    integration_name="Gmail",
)


def _request(channels: list[ChannelConfig]) -> NotificationRequest:
    return NotificationRequest(
        id=str(uuid5(NAMESPACE_URL, f"gaia-notification:{USER_ID}:approval:ap_1:")),
        user_id=USER_ID,
        source=NotificationSourceEnum.APPROVAL,
        channels=channels,
        content=NotificationContent(title="GAIA needs your approval", body="Send the deck to Bob"),
        details=ApprovalNotification(
            kind=NotificationKind.APPROVAL, conversation_id=CONVERSATION_ID, approval_id="ap_1"
        ),
        message=(
            "**OK to send the deck to Bob?**\n\n"
            f"[Approve or decline it in GAIA]({FILE_LINKS.conversation_page(CONVERSATION_ID)})"
        ),
    )


@contextmanager
def _user_whose_chat_app_is_telegram(
    source: ConversationSource, *, followed: bool = True
) -> Iterator[AsyncMock]:
    """Only USER_ID's own conversation has a source, and only USER_ID reaches Telegram; followed says whether a bot session follows it."""

    async def get_source(conversation_id: str, *, user_id: str) -> ConversationSource | None:
        return source if (conversation_id, user_id) == (CONVERSATION_ID, USER_ID) else None

    async def resolve_proactive_target(user_id: str) -> ProactiveTarget:
        if user_id == USER_ID:
            return ChatChannel(
                source=ConversationSource.TELEGRAM, platform_user_id="tg-1", basis="priority"
            )
        return InApp(reason="no_chat_app")

    with (
        patch(f"{UNWATCHED}.conversation_repository.get_source", new=get_source),
        patch(f"{UNWATCHED}.resolve_proactive_target", new=resolve_proactive_target),
        patch(
            f"{UNWATCHED}.followed_session",
            new=AsyncMock(return_value=MagicMock() if followed else None),
        ),
        patch(f"{MODULE}.notification_service.notify", new=AsyncMock()) as notify,
    ):
        yield notify


@time_machine.travel(datetime(2026, 11, 14, 12, 0, tzinfo=UTC), tick=False)
async def test_an_approval_in_a_bot_followed_chat_is_only_pushed() -> None:
    with _user_whose_chat_app_is_telegram(ConversationSource.TELEGRAM) as notify:
        await notify_approval_pending(APPROVAL)

    notify.assert_awaited_once_with(_request([ChannelConfig(channel_type="push")]))


@time_machine.travel(datetime(2026, 11, 14, 12, 0, tzinfo=UTC), tick=False)
async def test_an_approval_in_a_bot_chat_no_session_follows_also_goes_to_the_users_chat_app() -> (
    None
):
    """After /new, a merged DM or an unlink, nothing renders the old chat: only the push reached the user."""
    with _user_whose_chat_app_is_telegram(ConversationSource.TELEGRAM, followed=False) as notify:
        await notify_approval_pending(APPROVAL)

    notify.assert_awaited_once_with(
        _request(
            [
                ChannelConfig(channel_type="push"),
                ChannelConfig(channel_type=NotificationChannel.TELEGRAM),
            ]
        )
    )


@time_machine.travel(datetime(2026, 11, 14, 12, 0, tzinfo=UTC), tick=False)
async def test_an_approval_in_background_work_also_goes_to_the_users_chat_app() -> None:
    with _user_whose_chat_app_is_telegram(ConversationSource.BACKGROUND) as notify:
        await notify_approval_pending(APPROVAL)

    notify.assert_awaited_once_with(
        _request(
            [
                ChannelConfig(channel_type="push"),
                ChannelConfig(channel_type=NotificationChannel.TELEGRAM),
            ]
        )
    )


@time_machine.travel(datetime(2026, 11, 14, 12, 0, tzinfo=UTC), tick=False)
async def test_a_question_sent_to_the_chat_app_is_answered_by_any_reply_there() -> None:
    """No number and no reply grammar: a reply in that chat is read as its open item."""
    asked = WaitDocument(
        id=QUESTION_ID,
        user_id=USER_ID,
        condition=WaitCondition.QUESTION_ANSWERED,
        subject_id=CONVERSATION_ID,
        subject_name="Which calendar?",
        waiter=WaiterKind.TODO,
        waiter_id="todo-1",
        created_at=datetime(2026, 11, 14, 11, 0, tzinfo=UTC),
    )
    with (
        _user_whose_chat_app_is_telegram(ConversationSource.BACKGROUND) as notify,
        patch(f"{MODULE}.wait_repository.address", new=AsyncMock()) as address,
    ):
        await notify_question_pending(asked, "todo-1")

    address.assert_awaited_once_with(QUESTION_ID, reply_to=f"telegram:{USER_ID}")
    request = notify.await_args.args[0]
    assert request.message == (
        "**Which calendar?**\n\n"
        f"[{QUESTION_CHAT_LINK_LABEL}]({FILE_LINKS.conversation_page(CONVERSATION_ID)})"
    )
