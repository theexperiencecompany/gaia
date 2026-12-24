"""The push channel: only an approval wakes a phone, and the push is queued once per notification."""

from collections.abc import Iterator
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import time_machine

from app.constants.notifications import NotificationKind
from app.models.notification.details_models import ApprovalNotification
from app.models.notification.notification_models import (
    ChannelDeliveryStatus,
    NotificationContent,
    NotificationRequest,
    NotificationSourceEnum,
    NotificationStatus,
)
from app.models.push_models import PushMessage
from app.services.notification.channels.push import PushChannelAdapter

NOW = datetime(2026, 11, 14, 12, 0, tzinfo=UTC)
MESSAGE = PushMessage(
    notification_id="n1",
    user_id="u1",
    title="GAIA needs your approval",
    body="Send the deck",
    category_id="hil_approval",
    data={
        "notification_id": "n1",
        "type": "hil_approval",
        "conversation_id": "c1",
        "approval_id": "ap_1",
    },
)


def _request(source: NotificationSourceEnum) -> NotificationRequest:
    return NotificationRequest(
        id="n1",
        user_id="u1",
        source=source,
        content=NotificationContent(title="GAIA needs your approval", body="Send the deck"),
        details=ApprovalNotification(
            kind=NotificationKind.APPROVAL, conversation_id="c1", approval_id="ap_1"
        ),
    )


@pytest.fixture
def tokens() -> Iterator[MagicMock]:
    """Serve the user's registered Expo tokens."""
    repository = MagicMock(list_active_tokens=AsyncMock(return_value=[]))
    with patch("app.services.notification.channels.push.device_token_repository", repository):
        yield repository


@pytest.fixture
def queue() -> Iterator[AsyncMock]:
    """Stand in for the job queue, recording what is put on it."""
    pool = MagicMock(enqueue_job=AsyncMock())
    with patch(
        "app.services.notification.channels.push.RedisPoolManager.get_pool",
        AsyncMock(return_value=pool),
    ):
        yield pool.enqueue_job


@pytest.mark.parametrize(
    ("source", "handled"),
    [(NotificationSourceEnum.APPROVAL, True), (NotificationSourceEnum.AI_AGENT, False)],
)
def test_only_an_approval_wakes_the_phone(source: NotificationSourceEnum, handled: bool) -> None:
    assert PushChannelAdapter().can_handle(_request(source)) is handled


async def test_the_message_carries_the_notification_id_and_the_approval() -> None:
    message = await PushChannelAdapter().transform(_request(NotificationSourceEnum.APPROVAL))

    assert message == MESSAGE


async def test_a_push_without_approval_details_fails_loudly() -> None:
    request = _request(NotificationSourceEnum.APPROVAL).model_copy(update={"details": None})

    with pytest.raises(TypeError, match="n1 carries no approval details"):
        await PushChannelAdapter().transform(request)


async def test_a_user_with_no_device_is_skipped(tokens: MagicMock, queue: AsyncMock) -> None:
    status = await PushChannelAdapter().deliver(MESSAGE, "u1")

    assert status == ChannelDeliveryStatus(
        channel_type="push",
        status=NotificationStatus.FAILED,
        skipped=True,
        error_message="push: no registered device",
    )
    tokens.list_active_tokens.assert_awaited_once_with("u1")
    queue.assert_not_awaited()


@time_machine.travel(NOW, tick=False)
async def test_a_user_with_a_phone_has_the_push_queued_under_its_notification(
    tokens: MagicMock, queue: AsyncMock
) -> None:
    tokens.list_active_tokens.return_value = ["ExponentPushToken[a]"]

    status = await PushChannelAdapter().deliver(MESSAGE, "u1")

    assert status == ChannelDeliveryStatus(
        channel_type="push", status=NotificationStatus.DELIVERED, delivered_at=NOW
    )
    queue.assert_awaited_once()
    assert queue.await_args is not None
    assert queue.await_args.args == ("send_push", MESSAGE)
    assert queue.await_args.kwargs["_job_id"] == "push:n1"
