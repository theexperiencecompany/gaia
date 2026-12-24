"""The daily brief and the weekly digest as the tasks every user gets."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.constants.briefing import (
    DAILY_BRIEFING_TASK_KEY,
    WEEKLY_DIGEST_TASK_KEY,
)
from app.constants.tasks import TaskAssignee, TaskDelivery
from app.db.repositories.briefing_state import briefing_state_repository
from app.models.briefing_state_models import BriefingStateDocument
from app.models.user_models import UserDocument
from app.schemas.tasks import ScheduleTriggerInput
from app.services.system_workflows.behaviour import SystemTask
from app.services.system_workflows.definitions.briefing import BRIEFING_BEHAVIOURS
from app.workers.brief_slots import slot_minute
from tests.brief_schedule_helpers import WEEKDAYS
from tests.factories import make_user_id
from tests.helpers import built_again


def _cron(made: SystemTask) -> str:
    [trigger] = made.request.triggers
    assert isinstance(trigger, ScheduleTriggerInput)
    return trigger.cron


@pytest.fixture
def briefs() -> tuple[SystemTask, ...]:
    """Return the briefs' definitions, built by this test."""
    made: tuple[SystemTask, ...] = built_again(
        "app.services.system_workflows.definitions.briefing"
    ).BRIEFING_SYSTEM_TASKS
    return made


@pytest.mark.unit
class TestTheBriefsAsTasks:
    def test_the_daily_brief_is_at_eight_each_day_and_the_digest_on_sunday_at_five(
        self, briefs: tuple[SystemTask, ...]
    ) -> None:
        assert [(made.key, made.request.title, _cron(made)) for made in briefs] == [
            (DAILY_BRIEFING_TASK_KEY, "Daily Briefing", "0 8 * * *"),
            (WEEKLY_DIGEST_TASK_KEY, "Weekly Digest", "0 17 * * 0"),
        ]

    def test_each_is_gaias_and_silent_for_it_delivers_itself(
        self, briefs: tuple[SystemTask, ...]
    ) -> None:
        assert {(made.request.assignee, made.request.delivery) for made in briefs} == {
            (TaskAssignee.GAIA, TaskDelivery.SILENT)
        }

    def test_each_says_what_it_does_the_same_in_the_list_and_on_its_page(
        self, briefs: tuple[SystemTask, ...]
    ) -> None:
        assert [made.request.body for made in briefs] == [made.description for made in briefs]
        assert [made.description.split(":")[0] for made in briefs] == [
            "Your morning brief",
            "Sunday zoom-out",
        ]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("key", "cron"),
    [(DAILY_BRIEFING_TASK_KEY, "8 * * 1-5"), (WEEKLY_DIGEST_TASK_KEY, "17 * * 0")],
)
async def test_a_brief_runs_on_the_cron_its_users_schedule_gives_it(key: str, cron: str) -> None:
    cron_for = BRIEFING_BEHAVIOURS[key].cron_for
    user = UserDocument(email="user@example.com", id=make_user_id())
    stored = BriefingStateDocument(user_id=user.id, schedule=WEEKDAYS)

    assert cron_for is not None
    with patch.object(
        briefing_state_repository, "state_for", AsyncMock(return_value=stored)
    ) as state_for:
        assert await cron_for(user) == f"{slot_minute(user.id)} {cron}"
    state_for.assert_awaited_once_with(user.id)
