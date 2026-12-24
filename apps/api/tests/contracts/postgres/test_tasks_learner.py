"""What the task that learns a newly connected app is made of, and whom it is made for."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.contracts.postgres.task_world import ME
from tests.helpers import captured_wide_event, last_await

from app.agents.prompts.app_learner_prompts import APP_LEARNER_DESCRIPTION
from app.constants.task_work import APP_LEARNER_TITLE
from app.constants.tasks import TaskAssignee, TaskDelivery, TaskDocumentKind, TaskOrigin
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.models.integration_event_models import IntegrationConnectedPayload
from app.models.task_models import TaskDocument
from app.services.canvas_markdown import starting_canvas
from app.services.tasks import learner, writing
from app.services.tasks.learner import APP_LEARNER_REF, provision_app_learner
from shared.py.analytics import UserId
from shared.py.analytics.catalog.tasks import TaskAppLearnerProvisioned

GITHUB = IntegrationConnectedPayload(
    integration_id="github", integration_name="GitHub", gaia_account_id="acc_1", reconnected=False
)


@pytest.fixture(autouse=True)
async def _me(pg_engine: AsyncEngine, make_user: MakeUser) -> None:
    await make_user(ME)


@pytest.fixture(autouse=True)
def captured() -> Iterator[MagicMock]:
    """Let only this user be a paying one, and record what is counted."""
    paying = AsyncMock(side_effect=lambda user_id: user_id == ME)
    with (
        patch.object(learner, "is_paid", paying),
        patch.object(learner, "capture") as capture,
    ):
        yield capture


async def _learner() -> TaskDocument:
    found = await task_repository.latest_about(ME, APP_LEARNER_REF)
    assert found is not None
    return found


async def test_the_first_connect_makes_one_that_only_reads_and_reports_in_the_brief(
    captured: MagicMock,
) -> None:
    async with captured_wide_event() as event:
        await provision_app_learner(ME, GITHUB)

    made = await _learner()
    assert (made.title, made.body) == (APP_LEARNER_TITLE, APP_LEARNER_DESCRIPTION)
    assert (made.assignee, made.origin) == (TaskAssignee.GAIA, TaskOrigin.SYSTEM)
    assert (made.delivery, made.reads_only_from_apps) == (TaskDelivery.BRIEF, True)
    notes = await task_repository.notes_of([made.id], TaskDocumentKind.CANVAS)
    assert notes == {made.id: starting_canvas(APP_LEARNER_TITLE)}
    captured.assert_called_once_with(UserId(ME), TaskAppLearnerProvisioned())
    assert (event["app_learner"]["outcome"], event["app_learner"]["fired"]) == ("listening", True)


async def test_the_next_connect_makes_no_other(captured: MagicMock) -> None:
    await provision_app_learner(ME, GITHUB)
    await provision_app_learner(ME, GITHUB.model_copy(update={"gaia_account_id": "acc_2"}))

    captured.assert_called_once()
    assert len(await task_repository.list_open(ME, limit=5)) == 1


async def test_the_connect_is_offered_as_this_users_own_and_not_the_accounts_again() -> None:
    with patch.object(learner, "offer", AsyncMock(return_value=False)) as offered:
        await provision_app_learner(ME, GITHUB)

    event = last_await(offered).args[1]
    assert (event.user_id, event.payload) == (ME, GITHUB.model_dump())


async def test_one_whose_event_the_user_took_away_is_left_as_they_made_it() -> None:
    await provision_app_learner(ME, GITHUB)
    made = await _learner()
    [trigger] = (await task_trigger_repository.for_tasks(ME, [made.id]))[made.id]
    await writing.remove_trigger(ME, made.id, trigger.id)

    async with captured_wide_event() as event:
        await provision_app_learner(ME, GITHUB)

    assert (event["app_learner"]["outcome"], event["app_learner"]["fired"]) == ("listening", False)


async def test_a_learner_the_user_deleted_the_moment_it_was_made_is_not_brought_back() -> None:
    with (
        patch.object(task_repository, "latest_about", AsyncMock(return_value=None)),
        patch.object(learner, "make_task", AsyncMock()),
    ):
        async with captured_wide_event() as event:
            await provision_app_learner(ME, GITHUB)

    assert event["app_learner"]["outcome"] == "stopped_by_user"
