"""When the crons take work for dead or missed, and what of it we hear."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import time_machine

from app.constants.timeline import Kind, Result, Who, Why
from app.db.timeline_context import caused_by
from app.models.timeline_models import Attempt, TimelineEntry, nothing
from app.services.timeline import notifications, sweep
from tests.helpers import captured_wide_event
from tests.unit.services.timeline.doors import calls_to_writer

USER = "507f1f77bcf86cd799439011"
NOW = datetime(2026, 12, 28, 10, tzinfo=UTC)
DEAD = TimelineEntry(
    id=1,
    user_id=USER,
    at=NOW,
    what="work.ran",
    who=Who.GAIA,
    result=Result.DIED,
    why=Why.LOST,
    key="log:work:t1",
    tries=2,
)


async def test_the_sweep_waits_out_its_grace_and_says_what_it_found() -> None:
    dead, missed = AsyncMock(return_value=[DEAD]), AsyncMock(return_value=3)
    with (
        patch.multiple(sweep.timeline_entries_repository, end_overdue=dead, note_missed=missed),
        time_machine.travel(NOW, tick=False),
    ):
        async with captured_wide_event() as event:
            assert await sweep.sweep_timeline() == (1, 3)
    dead.assert_awaited_once_with(NOW - timedelta(minutes=5), 500)
    missed.assert_awaited_once_with(NOW - timedelta(minutes=15), NOW)
    assert event["warnings"] == [
        {"msg": "timeline: work never ended", "what": "work.ran", "key": "log:work:t1", "tries": 2}
    ]
    assert event["timeline"] == {"died": 1, "missed": 3}


async def test_events_that_set_nothing_off_are_folded_after_two_days() -> None:
    fold = AsyncMock(return_value=9)
    with (
        patch.object(sweep.timeline_entries_repository, "fold_unmatched", fold),
        time_machine.travel(NOW, tick=False),
    ):
        assert await sweep.fold_unmatched_events() == 9
    fold.assert_awaited_once_with(NOW - timedelta(days=2))


async def test_news_that_went_out_before_says_it_was_a_repeat() -> None:
    with (
        calls_to_writer(notifications) as calls,
        caused_by("log:m1"),
        patch.object(notifications, "who_started", return_value=Who.APP),
        patch.object(notifications, "new_object_id", return_value="id1"),
    ):
        await notifications.record_repeat(USER, "n1")
    repeat = Attempt(
        what=Kind.NOTIFICATION_SENT,
        key="notification.sent:n1:id1",
        who=Who.APP,
        on_id="n1",
        cause="log:m1",
    )
    assert calls == [("tell", (USER, repeat, nothing(Why.DUPLICATE)))]
