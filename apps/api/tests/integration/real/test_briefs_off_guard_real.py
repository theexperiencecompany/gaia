"""Turning briefs off while tasks still deliver to the brief, against REAL Postgres.

The real router, schedule service and repositories run; only the analytics
capture is replaced, and every assertion reads the stored rows and documents back.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from unittest.mock import MagicMock, patch

from httpx import AsyncClient
import pytest

from app.constants.error_codes import BRIEF_DELIVERY_TASKS_EXIST
from app.constants.tasks import TaskAssignee, TaskDelivery
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.tasks import task_repository
from app.db.repositories.users import user_repository
from app.models.brief_settings_models import BriefingSchedule
from app.models.briefing_state_models import BriefingStateUpdate
from app.models.user_models import UserDocument
from app.schemas.tasks import ScheduleTriggerInput, TaskCreateRequest
from app.services.tasks.making import make_task
from shared.py.analytics import UserId
from shared.py.analytics.catalog.settings import (
    SettingsBriefsOffBlocked,
    SettingsBriefsOffResolved,
)
from tests.conftest import FAKE_USER
from tests.helpers import present

pytestmark = pytest.mark.service

SCHEDULE_URL = "/api/v1/briefings/schedule"
OTHER_USER_ID = "507f1f77bcf86cd799439099"


def _schedule(*, daily: bool = True, weekly: bool = True) -> dict[str, object]:
    """Return the schedule document with the daily and weekly briefs on or off, daily at 9."""
    return {
        "daily": {"enabled": daily, "days": "every_day", "hour": 9, "channels": ["email", "chat"]},
        "weekly": {"enabled": weekly, "channels": ["email"]},
    }


DAILY = _schedule()
OFF = _schedule(daily=False, weekly=False)
WEEKLY_ONLY = _schedule(daily=False)


@pytest.fixture(autouse=True)
async def _user() -> AsyncIterator[None]:
    """Create both users; deleting them takes their tasks with them."""
    for user_id in (FAKE_USER.user_id, OTHER_USER_ID):
        await user_repository.delete(user_id)
    await user_repository.create(
        UserDocument(
            id=FAKE_USER.user_id,
            email=present(FAKE_USER.email),
            name=FAKE_USER.name,
            timezone="UTC",
        )
    )
    await user_repository.create(
        UserDocument(id=OTHER_USER_ID, email="other@example.com", name="Other", timezone="UTC")
    )
    await briefing_state_repository.upsert(
        FAKE_USER.user_id, BriefingStateUpdate(schedule=BriefingSchedule.model_validate(DAILY))
    )
    yield
    for user_id in (FAKE_USER.user_id, OTHER_USER_ID):
        await user_repository.delete(user_id)


@pytest.fixture
def captured() -> Iterator[MagicMock]:
    with patch("app.services.briefing.schedule.capture") as capture:
        yield capture


async def _seed(title: str, delivery: TaskDelivery, user_id: str = FAKE_USER.user_id) -> str:
    """Make a task of GAIA's that repeats, so it needs a brief to report to."""
    task = await make_task(
        user_id,
        TaskCreateRequest(
            title=title,
            assignee=TaskAssignee.GAIA,
            delivery=delivery,
            triggers=[ScheduleTriggerInput(cron="0 9 * * *")],
        ),
        "UTC",
    )
    return task.id


async def _stored_schedule() -> dict[str, object]:
    state = await briefing_state_repository.state_for(FAKE_USER.user_id)
    return state.schedule.model_dump(mode="json")


async def _delivery(task_id: str, user_id: str = FAKE_USER.user_id) -> str:
    task = await task_repository.get(task_id, user_id=user_id)
    assert task is not None
    return task.delivery


class TestBriefsOffGuard:
    async def test_off_is_a_409_naming_every_task_still_on_the_brief(
        self, client: AsyncClient, captured: MagicMock
    ) -> None:
        news = await _seed("Morning news", TaskDelivery.BRIEF)
        prs = await _seed("Open PRs", TaskDelivery.BRIEF)
        await _seed("Pinged now", TaskDelivery.NOW)

        response = await client.put(SCHEDULE_URL, json=OFF)

        assert response.status_code == 409
        body = response.json()
        assert body["code"] == BRIEF_DELIVERY_TASKS_EXIST
        assert body["message"] == "2 tasks send their results to your brief"
        assert sorted(body["tasks"], key=lambda w: w["title"]) == [
            {"id": news, "title": "Morning news"},
            {"id": prs, "title": "Open PRs"},
        ]
        assert await _stored_schedule() == DAILY
        captured.assert_called_once_with(
            UserId(FAKE_USER.user_id), SettingsBriefsOffBlocked(workflow_count=2, via="settings")
        )

    async def test_off_is_refused_while_one_brief_task_has_no_new_delivery(
        self, client: AsyncClient, captured: MagicMock
    ) -> None:
        chosen = await _seed("Morning news", TaskDelivery.BRIEF)
        left = await _seed("Open PRs", TaskDelivery.BRIEF)

        response = await client.put(
            SCHEDULE_URL,
            json={**OFF, "task_deliveries": {chosen: "now"}},
        )

        assert response.status_code == 409
        assert response.json()["tasks"] == [{"id": left, "title": "Open PRs"}]
        assert await _delivery(chosen) == "brief"
        assert await _stored_schedule() == DAILY

    async def test_off_is_stored_when_no_task_delivers_to_the_brief(
        self, client: AsyncClient, captured: MagicMock
    ) -> None:
        await _seed("Pinged now", TaskDelivery.NOW)
        await _seed("Someone else's", TaskDelivery.BRIEF, user_id=OTHER_USER_ID)

        response = await client.put(SCHEDULE_URL, json=OFF)

        assert response.status_code == 200
        assert response.json() == {
            **OFF,
            "paused_for_plan": False,
            "next_daily_brief_at": None,
            "has_daily_brief": False,
            "daily_brief_lands_at": None,
        }
        assert await _stored_schedule() == OFF
        assert not any(
            isinstance(call.args[1], SettingsBriefsOffBlocked | SettingsBriefsOffResolved)
            for call in captured.call_args_list
        )

    async def test_off_moves_each_brief_task_to_its_chosen_delivery(
        self, client: AsyncClient, captured: MagicMock
    ) -> None:
        news = await _seed("Morning news", TaskDelivery.BRIEF)
        prs = await _seed("Open PRs", TaskDelivery.BRIEF)
        digest = await _seed("Digest", TaskDelivery.BRIEF)

        response = await client.put(
            SCHEDULE_URL,
            json={**OFF, "task_deliveries": {news: "now", prs: "now", digest: "silent"}},
        )

        assert response.status_code == 200
        assert [await _delivery(w) for w in (news, prs, digest)] == [
            "now",
            "now",
            "silent",
        ]
        assert await _stored_schedule() == OFF
        captured.assert_any_call(
            UserId(FAKE_USER.user_id),
            SettingsBriefsOffResolved(moved_to_now=2, moved_to_silent=1, via="settings"),
        )

    async def test_daily_off_with_weekly_on_moves_brief_tasks_to_tell_me_now(
        self, client: AsyncClient, captured: MagicMock
    ) -> None:
        """With no daily brief to hold them, their results go out at once, so the setting says so."""
        news = await _seed("Morning news", TaskDelivery.BRIEF)
        quiet = await _seed("Quiet log", TaskDelivery.SILENT)
        theirs = await _seed("Someone else's", TaskDelivery.BRIEF, OTHER_USER_ID)

        response = await client.put(SCHEDULE_URL, json=WEEKLY_ONLY)

        assert response.status_code == 200
        assert await _stored_schedule() == WEEKLY_ONLY
        assert [
            await _delivery(news),
            await _delivery(quiet),
            await _delivery(theirs, OTHER_USER_ID),
        ] == [
            "now",
            "silent",
            "brief",
        ]

    @pytest.mark.parametrize("delivery", ["brief", "silent"])
    async def test_new_deliveries_only_come_with_turning_briefs_off(
        self, client: AsyncClient, captured: MagicMock, delivery: str
    ) -> None:
        news = await _seed("Morning news", TaskDelivery.BRIEF)
        schedule = OFF if delivery == "brief" else DAILY

        response = await client.put(
            SCHEDULE_URL,
            json={**schedule, "task_deliveries": {news: delivery}},
        )

        assert response.status_code == 422
        assert await _delivery(news) == "brief"
        assert await _stored_schedule() == DAILY
