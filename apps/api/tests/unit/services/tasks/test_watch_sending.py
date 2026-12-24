"""What a watch says reaches the user the way the task tells: now, with the brief, or on the task alone."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.constants.outbox import OutboxEffect
from app.constants.tasks import TaskDelivery
from app.models.notification.notification_models import NotificationRequest
from app.services.outbox.effects import EFFECTS
from app.services.tasks.watching import sending
from tests.helpers import last_await

NEWS = {
    "user_id": "507f1f77bcf86cd799439011",
    "task_id": "t1",
    "id": "n1",
    "title": "Desk",
    "message": "Desk: $95 (was $120)",
    "url": "https://shop.example/desk",
}


class Ways:
    """The ways a message can go, each keeping what went there."""

    def __init__(self) -> None:
        self.task: SimpleNamespace | None = None
        self.notify = AsyncMock(
            return_value=SimpleNamespace(
                record=SimpleNamespace(channels=[]), chat_app=None, target=None
            )
        )
        self.hold = AsyncMock()
        self.has_brief_today = True

    def delivers(self, how: TaskDelivery) -> None:
        self.task = SimpleNamespace(
            id="t1", title="Desk", delivery=how, delivery_channel=None, source_conversation_id=None
        )


@pytest.fixture
def ways() -> Iterator[Ways]:
    ways = Ways()
    with (
        patch.object(
            sending.task_repository, "get", AsyncMock(side_effect=lambda *_, **__: ways.task)
        ),
        patch.object(sending.notification_service, "notify", ways.notify),
        patch.object(sending, "hold_for_brief", ways.hold),
        patch.object(
            sending, "brief_carries_today", AsyncMock(side_effect=lambda _: ways.has_brief_today)
        ),
        patch.object(sending, "get_or_create_task_conversation", AsyncMock(return_value="c1")),
        patch.object(sending, "proactive_destination", MagicMock(return_value={})),
        patch.object(sending, "capture"),
    ):
        yield ways


async def _send(**more: str | None) -> None:
    await EFFECTS[OutboxEffect.WATCH_NEWS]({**NEWS, **more})


async def test_it_is_told_now_with_a_way_to_the_page_and_once_however_often_it_is_sent(
    ways: Ways,
) -> None:
    ways.delivers(TaskDelivery.NOW)
    await _send()
    request = last_await(ways.notify).args[0]
    assert isinstance(request, NotificationRequest)
    assert (request.id, request.message) == ("n1", "Desk: $95 (was $120)")
    [button] = request.content.actions or []
    assert "https://shop.example/desk" in button.model_dump_json()
    await _send(url=None)
    [button] = last_await(ways.notify).args[0].content.actions
    assert "/t1" in button.model_dump_json()


async def test_it_waits_for_todays_brief_only_when_one_is_still_to_come(ways: Ways) -> None:
    ways.delivers(TaskDelivery.BRIEF)
    await _send()
    assert last_await(ways.hold).args[2] == ["Desk: $95 (was $120)"]
    ways.notify.assert_not_awaited()
    ways.has_brief_today = False
    await _send()
    ways.notify.assert_awaited_once()
    ways.hold.assert_awaited_once()


async def test_a_task_that_tells_nothing_and_one_that_is_gone_send_nothing(ways: Ways) -> None:
    await _send()
    ways.delivers(TaskDelivery.SILENT)
    await _send()
    ways.notify.assert_not_awaited()
    ways.hold.assert_not_awaited()


async def test_a_message_that_did_not_go_out_is_tried_again(ways: Ways) -> None:
    ways.delivers(TaskDelivery.NOW)
    ways.notify.side_effect = RuntimeError("down")
    with pytest.raises(RuntimeError, match="down"):
        await _send()
