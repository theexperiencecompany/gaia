"""What the Tasks page offers somebody who gave GAIA nothing yet, on the ready-made tasks GAIA really ships."""

from __future__ import annotations

from collections.abc import Sequence
from itertools import chain
import json
from unittest.mock import AsyncMock, patch

import pytest
from scripts.seed_task_templates import TEMPLATES, seed_all
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import ME

from app.db.repositories.users import user_repository
from app.models.user_models import OnboardingNeed, OnboardingPreferences
from app.schemas.tasks import TaskCreateRequest
from app.services.tasks import ideas, writing
from app.services.tasks.ideas import FOR_ANYONE, FOR_NEED, ideas_for
from app.services.tasks.templates import publish
from shared.py.utils.slugify import slugify


@pytest.fixture(autouse=True)
async def _me(pg_engine: AsyncEngine, make_user: MakeUser) -> None:
    await make_user(ME)


@pytest.fixture
async def gaias_own() -> None:
    await seed_all(apply=True)


async def _said(*needs: OnboardingNeed) -> None:
    await user_repository.update_onboarding_preferences(
        ME, OnboardingPreferences(needs=list(needs))
    )


async def _offered(*connected: str) -> Sequence[str]:
    apps = AsyncMock(return_value=set(connected))
    with patch.object(ideas, "get_connected_integration_ids", apps):
        return [idea.slug for idea in await ideas_for(ME)]


def test_every_need_has_its_ready_made_tasks_and_gaia_ships_each_of_them() -> None:
    shipped = {slugify(template["title"]) for template in json.loads(TEMPLATES.read_text())}

    assert set(FOR_NEED) == set(OnboardingNeed)
    assert all(FOR_NEED.values())
    assert shipped.issuperset(chain(FOR_ANYONE, *FOR_NEED.values()))


@pytest.mark.usefixtures("gaias_own")
async def test_the_best_one_for_each_thing_they_asked_for_comes_first() -> None:
    await _said(OnboardingNeed.CALENDAR, OnboardingNeed.INBOX, OnboardingNeed.FOUNDER_COMPETITORS)

    assert await _offered("gmail", "googlecalendar") == [
        "meeting-prep",
        "follow-up-reminders",
        "competitor-watch",
    ]


@pytest.mark.usefixtures("gaias_own")
async def test_one_thing_asked_for_gets_its_second_best_before_what_suits_anyone() -> None:
    await _said(OnboardingNeed.STUDENT_EXAMS)

    assert await _offered("notion", "gmail") == [
        "exam-revision-pack",
        "lecture-notes-summarizer",
        "follow-up-reminders",
    ]


@pytest.mark.usefixtures("gaias_own")
async def test_none_needs_an_app_that_is_not_connected() -> None:
    await _said(OnboardingNeed.ENGINEERING_PRS, OnboardingNeed.CREATIVE_REVISIONS)

    # Follow-ups after a meeting need the mail as well as the calendar.
    assert await _offered("googlecalendar") == [
        "meeting-notes-summary",
        "meeting-prep",
        "competitor-watch",
    ]


@pytest.mark.usefixtures("gaias_own")
async def test_somebody_who_said_nothing_and_connected_nothing_still_has_a_start() -> None:
    assert await _offered() == ["competitor-watch", "morning-priority-map", "weekly-meal-plan"]


@pytest.mark.usefixtures("gaias_own")
async def test_whoever_gave_gaia_something_before_is_offered_none() -> None:
    request = TaskCreateRequest(title="Book the dentist", assignee="gaia")
    await writing.create_task(ME, request, "Asia/Kolkata")

    assert await _offered("gmail") == []


async def test_what_somebody_published_under_one_of_these_slugs_is_not_offered(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    other = await make_user("6812f0b3c9a14e2b7d5a9b0f")
    request = TaskCreateRequest(title="Competitor watch", body="Buy my course", assignee="gaia")
    task = await writing.create_task(other, request, "Asia/Kolkata")
    published = await publish(other, task.id)
    async with pg_engine.begin() as db:
        # Those published before slugs ended in an id have one as plain as GAIA's own.
        await db.execute(
            text("UPDATE task_templates SET slug = 'competitor-watch' WHERE slug = :slug"),
            {"slug": published.slug},
        )

    assert await _offered() == []
