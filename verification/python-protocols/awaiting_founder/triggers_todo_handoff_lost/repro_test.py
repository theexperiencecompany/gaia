"""Repro: a trigger event whose todo fan-out cannot be enqueued is reported handled and lost.

Rule triggers.todo_handoff_failure_retried (base.py:476-510). Real CalendarTriggerHandler.process_event;
the one injected fault: the ARQ pool the todo hand-off enqueues on is down. The event matches no workflow
here, so nothing else carries it: no todo watching for it ever sees it, and nothing schedules a retry.
Run: copy into apps/api/tests/e2e/ and run under test-services.sh exec.
"""

from unittest.mock import AsyncMock, patch

import pytest

from app.services.triggers import base
from app.services.triggers.handlers.calendar import CalendarTriggerHandler

pytestmark = pytest.mark.e2e


async def test_todo_fan_out_that_cannot_be_enqueued_is_not_lost_behind_a_success() -> None:
    handler = CalendarTriggerHandler()
    with (
        patch.object(handler, "find_workflows", AsyncMock(return_value=[])),
        patch.object(
            base.RedisPoolManager,
            "get_pool",
            AsyncMock(side_effect=ConnectionError("arq pool down")),
        ),
    ):
        result = await handler.process_event(
            "GOOGLECALENDAR_GOOGLE_CALENDAR_EVENT_CREATED_TRIGGER",
            "trig-1",
            "6812f0b3c9a14e2b7d5a91cc",
            {},
        )
    print(
        f"\nprocess_event -> status={result['status']!r} message={result['message']!r}; nothing schedules a retry"
    )
    assert result["status"] != "success", (
        "the event reached no watching todo and is reported handled"
    )
