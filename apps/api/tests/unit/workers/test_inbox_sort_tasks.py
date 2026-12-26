"""Mail that comes during the day is sorted once an hour, and only for whoever keeps an inbox desk."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.constants.triggers import GMAIL_EMAIL_SENT_TRIGGER_NAME, GMAIL_NEW_MESSAGE_TRIGGER_NAME
from app.models.app_event_models import AppEvent
from app.workers.tasks import inbox_sort_tasks, task_run_tasks

pytestmark = pytest.mark.unit

USER = "6812f0b3c9a14e2b7d5a9b01"
TEN = datetime(2027, 1, 6, 10, 0, tzinfo=UTC)
HOUR = timedelta(hours=1)


async def _queued(*arrivals: datetime) -> list[tuple[str, datetime]]:
    queue = AsyncMock()
    with (
        patch.object(inbox_sort_tasks, "enqueue_worker_job", queue),
        patch.object(inbox_sort_tasks.RedisPoolManager, "get_pool", AsyncMock()),
    ):
        for at in arrivals:
            await inbox_sort_tasks.sort_next_hour(USER, at)
    return [(call.kwargs["_job_id"], call.kwargs["_defer_until"]) for call in queue.mock_calls]


async def test_everything_that_comes_within_an_hour_is_one_sort_after_it() -> None:
    first, last, later = await _queued(TEN, TEN + HOUR - timedelta(seconds=1), TEN + HOUR)
    assert first == last
    assert later[0] != first[0]
    assert TEN + HOUR <= first[1] < TEN + 2 * HOUR
    assert later[1] - first[1] == HOUR


@pytest.mark.parametrize(
    ("desk", "sorts"),
    [
        (SimpleNamespace(is_live=True), True),
        (SimpleNamespace(is_live=False), False),
        (None, False),
    ],
    ids=["a desk", "a desk switched off", "no desk"],
)
async def test_only_a_desk_that_is_on_has_its_mail_sorted(
    desk: SimpleNamespace | None, sorts: bool
) -> None:
    sort = AsyncMock()
    with (
        patch.object(
            inbox_sort_tasks.task_repository, "latest_about", AsyncMock(return_value=desk)
        ),
        patch.object(inbox_sort_tasks, "sort_inbox", sort),
    ):
        await inbox_sort_tasks.sort_inbox_task({}, USER)
    assert [call.args for call in sort.mock_calls] == ([(USER,)] if sorts else [])


@pytest.mark.parametrize(
    ("name", "user_id", "sorts"),
    [
        (GMAIL_NEW_MESSAGE_TRIGGER_NAME, USER, True),
        (GMAIL_EMAIL_SENT_TRIGGER_NAME, USER, False),
        (GMAIL_NEW_MESSAGE_TRIGGER_NAME, None, False),
    ],
    ids=["mail comes", "they send mail", "nobody's mail"],
)
async def test_only_mail_that_comes_to_somebody_asks_for_a_sort(
    name: str, user_id: str | None, sorts: bool
) -> None:
    ask = AsyncMock()
    with (
        patch.object(task_run_tasks, "sort_next_hour", ask),
        patch.object(task_run_tasks, "hear", AsyncMock(return_value=0)),
    ):
        await task_run_tasks.hear_app_event(
            {}, AppEvent(trigger_name=name, payload={}, key="m1", user_id=user_id)
        )
    assert (ask.await_count == 1) is sorts
