"""Reproduce the model's trace on the real notify: an attempt that dies after its claim is never finished by the retry.

Run from the repo root:
  uv run --frozen --package gaia --group verification python verification/python-protocols/awaiting_founder/notification_claim_kept/repro.py
Real: NotificationOrchestrator.notify, _claim, _record_outcomes, @unit_of_work. Stubbed at seams:
the repository (an in-memory copy of its first-claim-wins rule), the chat adapter, the websocket.
Attempt 1 is cancelled inside the chat send (a worker shut down mid-send); attempt 2 is the retry.
"""

import asyncio
from datetime import UTC, datetime
from pathlib import Path
import sys
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "apps" / "api"))
import tests.offline_env  # noqa: F401 -- hermetic settings before any app import

from app.constants.notifications import NotificationChannel, NotificationKind
from app.models.notification.details_models import TaskNotification
from app.models.notification.notification_models import (
    ChannelConfig,
    ChannelDeliveryStatus,
    NotificationContent,
    NotificationRecord,
    NotificationRequest,
    NotificationSourceEnum,
    NotificationStatus,
    NotificationType,
)
from app.services.notification.orchestrator import NotificationOrchestrator

MODULE = "app.services.notification.orchestrator"
INAPP, CHAT = NotificationChannel.INAPP, NotificationChannel.TELEGRAM
request = NotificationRequest(
    id="reminder-1",
    user_id="6812f0b3c9a14e2b7d5a91cc",
    source=NotificationSourceEnum.AI_TODO_ADDED,
    type=NotificationType.INFO,
    priority=2,
    channels=[ChannelConfig(channel_type=INAPP), ChannelConfig(channel_type=CHAT)],
    content=NotificationContent(title="Reminder", body="Stand up"),
    details=TaskNotification(kind=NotificationKind.TASK, task_id="task-1"),
)
rows: dict[str, ChannelDeliveryStatus] = {}
sends: list[str] = []
announced: list[str] = []


async def claim_channel(_: str, channel: str) -> bool:
    if channel in rows:
        return False
    rows[channel] = ChannelDeliveryStatus(channel_type=channel, status=NotificationStatus.PENDING)
    return True


async def record_channel(_: str, outcome: ChannelDeliveryStatus) -> None:
    rows[outcome.channel_type] = outcome


async def get_notification(*_: object) -> NotificationRecord:
    return NotificationRecord(
        id=request.id,
        user_id=request.user_id,
        created_at=request.created_at,
        original_request=request,
        channels=list(rows.values()),
    )


async def main() -> None:
    attempt = {"n": 0}

    async def deliver(*_: object) -> ChannelDeliveryStatus:
        sends.append(f"attempt {attempt['n']}")
        if attempt["n"] == 1:
            raise asyncio.CancelledError
        return ChannelDeliveryStatus(
            channel_type=CHAT, status=NotificationStatus.DELIVERED, delivered_at=datetime.now(UTC)
        )

    storage = MagicMock()
    storage.get_notification = get_notification
    storage.update_notification = AsyncMock()
    orchestrator = NotificationOrchestrator(email_renderers={}, storage=storage)
    adapter = MagicMock()
    adapter.channel_type = CHAT
    adapter.can_handle.return_value = True
    adapter.transform = AsyncMock(return_value={})
    adapter.deliver = deliver
    orchestrator.channel_adapters = {CHAT: adapter}

    async def broadcast(_: str, message: dict[str, object]) -> None:
        announced.append(str(message["type"]))

    with (
        patch(f"{MODULE}.notification_repository.insert_if_absent", AsyncMock(return_value=True)),
        patch(f"{MODULE}.notification_repository.claim_channel", claim_channel),
        patch(f"{MODULE}.notification_repository.record_channel", record_channel),
        patch(f"{MODULE}.websocket_manager.broadcast_to_user", broadcast),
    ):
        for n in (1, 2):
            attempt["n"] = n
            try:
                await orchestrator.notify(request)
            except asyncio.CancelledError:
                print(f"attempt {n}: cancelled inside the chat send")
    print(f"chat sends: {sends}")
    print(f"in-app announcements: {announced}")
    print(f"channel rows after the retry: { {c: r.status.value for c, r in rows.items()} }")


asyncio.run(main())
