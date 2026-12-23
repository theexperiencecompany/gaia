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
from app.services.system_workflows.definitions.briefing import (
    BRIEFING_BEHAVIOURS,
    BRIEFING_SYSTEM_TASKS,
)
from app.workers.brief_slots import slot_minute
from tests.brief_schedule_helpers import WEEKDAYS
from tests.factories import make_user_id


@pytest.mark.unit
class TestTheBriefsAsTasks:
    def test_there_are_exactly_the_daily_brief_and_the_weekly_digest(self) -> None:
        assert [(made.key, made.request.title) for made in BRIEFING_SYSTEM_TASKS] == [
            (DAILY_BRIEFING_TASK_KEY, "Daily Briefing"),
            (WEEKLY_DIGEST_TASK_KEY, "Weekly Digest"),
        ]

    @pytest.mark.parametrize("made", BRIEFING_SYSTEM_TASKS, ids=lambda made: made.key)
    def test_each_is_gaias_and_silent_for_it_delivers_itself(self, made: SystemTask) -> None:
        assert made.request.assignee is TaskAssignee.GAIA
        assert made.request.delivery is TaskDelivery.SILENT

    def test_they_default_to_eight_each_day_and_sunday_at_five(self) -> None:
        crons = [
            trigger.cron
            for made in BRIEFING_SYSTEM_TASKS
            for trigger in made.request.triggers
            if isinstance(trigger, ScheduleTriggerInput)
        ]
        assert crons == ["0 8 * * *", "0 17 * * 0"]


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
