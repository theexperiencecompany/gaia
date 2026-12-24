"""Turning briefs off while workflows still deliver to the brief, against REAL Postgres.

The real router, schedule service and repositories run; only the analytics
capture is replaced, and every assertion reads the stored rows and documents back.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from unittest.mock import MagicMock, patch

from httpx import AsyncClient
import pytest

from app.constants.error_codes import BRIEF_DELIVERY_WORKFLOWS_EXIST
from app.constants.workflows import WorkflowDelivery
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.users import user_repository
from app.db.repositories.workflows import workflow_repository
from app.models.brief_settings_models import BriefingSchedule
from app.models.briefing_state_models import BriefingStateUpdate
from app.models.user_models import UserDocument
from app.models.workflow_models import TriggerConfig, TriggerType, WorkflowDocument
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
    """Create both users; deleting them takes their workflows with them."""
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


async def _seed(title: str, delivery: WorkflowDelivery, user_id: str = FAKE_USER.user_id) -> str:
    workflow = WorkflowDocument(
        user_id=user_id,
        title=title,
        prompt="Summarise the day",
        steps=[],
        delivery=delivery,
        trigger_config=TriggerConfig(type=TriggerType.MANUAL),
    )
    return (await workflow_repository.create(workflow)).id


async def _stored_schedule() -> dict[str, object]:
    state = await briefing_state_repository.state_for(FAKE_USER.user_id)
    return state.schedule.model_dump(mode="json")


async def _delivery(workflow_id: str, user_id: str = FAKE_USER.user_id) -> str:
    workflow = await workflow_repository.get_for_user(workflow_id, user_id)
    assert workflow is not None
    return workflow.delivery


class TestBriefsOffGuard:
    async def test_off_is_a_409_naming_every_workflow_still_on_the_brief(
        self, client: AsyncClient, captured: MagicMock
    ) -> None:
        news = await _seed("Morning news", WorkflowDelivery.BRIEF)
        prs = await _seed("Open PRs", WorkflowDelivery.BRIEF)
        await _seed("Pinged now", WorkflowDelivery.NOW)

        response = await client.put(SCHEDULE_URL, json=OFF)

        assert response.status_code == 409
        body = response.json()
        assert body["code"] == BRIEF_DELIVERY_WORKFLOWS_EXIST
        assert body["message"] == "2 workflows send their results to your brief"
        assert sorted(body["workflows"], key=lambda w: w["title"]) == [
            {"id": news, "title": "Morning news"},
            {"id": prs, "title": "Open PRs"},
        ]
        assert await _stored_schedule() == DAILY
        captured.assert_called_once_with(
            UserId(FAKE_USER.user_id), SettingsBriefsOffBlocked(workflow_count=2, via="settings")
        )

    async def test_off_is_refused_while_one_brief_workflow_has_no_new_delivery(
        self, client: AsyncClient, captured: MagicMock
    ) -> None:
        chosen = await _seed("Morning news", WorkflowDelivery.BRIEF)
        left = await _seed("Open PRs", WorkflowDelivery.BRIEF)

        response = await client.put(
            SCHEDULE_URL,
            json={**OFF, "workflow_deliveries": {chosen: "now"}},
        )

        assert response.status_code == 409
        assert response.json()["workflows"] == [{"id": left, "title": "Open PRs"}]
        assert await _delivery(chosen) == "brief"
        assert await _stored_schedule() == DAILY

    async def test_off_is_stored_when_no_workflow_delivers_to_the_brief(
        self, client: AsyncClient, captured: MagicMock
    ) -> None:
        await _seed("Pinged now", WorkflowDelivery.NOW)
        await _seed("Someone else's", WorkflowDelivery.BRIEF, user_id=OTHER_USER_ID)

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

    async def test_off_moves_each_brief_workflow_to_its_chosen_delivery(
        self, client: AsyncClient, captured: MagicMock
    ) -> None:
        news = await _seed("Morning news", WorkflowDelivery.BRIEF)
        prs = await _seed("Open PRs", WorkflowDelivery.BRIEF)
        digest = await _seed("Digest", WorkflowDelivery.BRIEF)

        response = await client.put(
            SCHEDULE_URL,
            json={**OFF, "workflow_deliveries": {news: "now", prs: "now", digest: "silent"}},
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

    async def test_daily_off_with_weekly_on_moves_brief_workflows_to_tell_me_now(
        self, client: AsyncClient, captured: MagicMock
    ) -> None:
        """With no daily brief to hold them, their results go out at once, so the setting says so."""
        news = await _seed("Morning news", WorkflowDelivery.BRIEF)
        quiet = await _seed("Quiet log", WorkflowDelivery.SILENT)
        theirs = await _seed("Someone else's", WorkflowDelivery.BRIEF, OTHER_USER_ID)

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
        news = await _seed("Morning news", WorkflowDelivery.BRIEF)
        schedule = OFF if delivery == "brief" else DAILY

        response = await client.put(
            SCHEDULE_URL,
            json={**schedule, "workflow_deliveries": {news: delivery}},
        )

        assert response.status_code == 422
        assert await _delivery(news) == "brief"
        assert await _stored_schedule() == DAILY
