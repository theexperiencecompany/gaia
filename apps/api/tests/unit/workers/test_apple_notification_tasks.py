"""The daily catch-up asks for what was missed up to now, and says how much it replayed."""

from collections import Counter
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

import time_machine

from app.models.webhook_models import WebhookProcessingStatus
from app.workers.tasks.apple_notification_tasks import replay_missed_apple_notifications
from shared.py.wide_events import log

NOW = datetime(2026, 12, 24, 5, 25, tzinfo=UTC)


async def test_it_replays_what_was_missed_until_now_and_reports_each_ending() -> None:
    log.reset()
    outcomes = Counter({WebhookProcessingStatus.PROCESSED: 2, WebhookProcessingStatus.IGNORED: 1})
    with (
        time_machine.travel(NOW, tick=False),
        patch(
            "app.workers.tasks.apple_notification_tasks.replay_missed_notifications",
            AsyncMock(return_value=outcomes),
        ) as replay,
    ):
        assert await replay_missed_apple_notifications({}) == "replayed=3"

    replay.assert_awaited_once_with(NOW)
    assert log.get()["apple_missed_notifications"] == {"processed": 2, "ignored": 1}
