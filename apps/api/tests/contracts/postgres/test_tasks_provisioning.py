"""The tasks GAIA sets up for a user: what is made, what is said about it, and how one is put back."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.brief_schedule_helpers import WEEKDAYS
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.contracts.postgres.task_world import ME
from tests.helpers import last_await, present

from app.constants.briefing import DAILY_BRIEFING_TASK_KEY
from app.constants.notifications import LinkPurpose, NotificationKind
from app.constants.tasks import TaskAssignee, TaskDelivery, TaskOrigin
from app.db.repositories.briefing_state import briefing_state_repository
from app.db.repositories.errors import AlreadyExistsError
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.models.briefing_state_models import BriefingStateDocument
from app.models.notification.details_models import SystemWorkflowsProvisionedNotification
from app.models.notification.notification_models import (
    NotificationSourceEnum,
    NotificationType,
    notification_id,
)
from app.models.scheduler_models import DeactivationReason
from app.models.task_models import TaskDocument
from app.models.tell_models import TasksSetUp, Tell, TellLink
from app.schemas.tasks import ScheduleTriggerInput, TaskCreateRequest, TaskUpdateRequest
from app.services.briefing import schedule
from app.services.system_workflows import provisioner
from app.services.system_workflows.definitions.calendar import CALENDAR_SYSTEM_TASKS
from app.services.system_workflows.provisioner import (
    provision_briefing_tasks,
    provision_built_in_tasks,
    reset_to_default,
)
from app.services.tasks import listeners, writing
from app.services.workflow.trigger_service import TriggerService
from app.utils.errors import AppError
from app.workers.brief_slots import slot_minute

PREP, REMINDER = CALENDAR_SYSTEM_TASKS
CALENDAR = "googlecalendar"
PARIS = "Europe/Paris"


@dataclass
class Seams:
    tell: AsyncMock
    asked: AsyncMock
    paying: bool = True


@pytest.fixture(autouse=True)
async def _me(
    pg_engine: AsyncEngine, make_user: MakeUser, make_integration: MakeIntegration
) -> None:
    await make_user(ME)
    async with pg_engine.begin() as connection:
        await connection.execute(text("UPDATE users SET timezone = :zone"), {"zone": PARIS})
    await make_integration(CALENDAR)


@pytest.fixture(autouse=True)
def told() -> Iterator[Seams]:
    """Let only this user's plan be read, the calendar say yes, and what is said be recorded."""
    seams = Seams(AsyncMock(), AsyncMock(return_value=["ti_1"]))
    is_paid = AsyncMock(side_effect=lambda user_id: seams.paying and user_id == ME)
    with (
        patch.object(provisioner, "is_paid", is_paid),
        patch.object(schedule, "is_paid", is_paid),
        patch.object(provisioner, "tell_user", seams.tell),
        patch.object(TriggerService, "register_triggers", seams.asked),
        patch.object(listeners, "confirm_disconnected", AsyncMock(return_value=[])),
    ):
        yield seams


async def _made() -> dict[str | None, TaskDocument]:
    return {task.system_key: task for task in await task_repository.system_tasks(ME)}


async def test_connecting_a_calendar_sets_up_its_tasks_and_says_so_once(told: Seams) -> None:
    await provision_built_in_tasks(ME, CALENDAR, "Google Calendar")
    await provision_built_in_tasks(ME, CALENDAR, "Google Calendar")

    made = await _made()
    assert set(made) == {PREP.key, REMINDER.key}
    # The second time the calendar is not even asked for events nobody will store.
    assert told.asked.await_count == 2
    assert {task.origin for task in made.values()} == {TaskOrigin.SYSTEM}
    assert {task.paused_at for task in made.values()} == {None}
    titles = "Meeting Briefing,Meeting Reminder"
    told.tell.assert_awaited_once_with(
        Tell(
            id=notification_id(ME, "system_workflows_provisioned", "Google Calendar", titles),
            user_id=ME,
            facts=(
                TasksSetUp(
                    integration="Google Calendar", tasks=("Meeting Briefing", "Meeting Reminder")
                ),
            ),
            links=(TellLink(purpose=LinkPurpose.OPEN_TASKS, url="/tasks"),),
            source=NotificationSourceEnum.SYSTEM_WORKFLOWS_PROVISIONED,
            type=NotificationType.SUCCESS,
            priority=2,
            details=SystemWorkflowsProvisionedNotification(
                kind=NotificationKind.SYSTEM_WORKFLOWS_PROVISIONED,
                integration_display_name="Google Calendar",
            ),
        )
    )


async def test_onboarding_shows_them_itself_so_nothing_is_said(told: Seams) -> None:
    await provision_built_in_tasks(ME, CALENDAR, "Google Calendar", notify=False)

    assert len(await _made()) == 2
    told.tell.assert_not_awaited()


async def test_one_the_user_finished_is_not_made_again_and_only_the_new_one_is_named(
    told: Seams,
) -> None:
    await provision_built_in_tasks(ME, CALENDAR, "Google Calendar", notify=False)
    made = await _made()
    await writing.update_task(ME, made[PREP.key].id, TaskUpdateRequest(is_done=True), PARIS)
    await writing.delete_task(ME, made[REMINDER.key].id)

    await provision_built_in_tasks(ME, CALENDAR, "Google Calendar")

    assert (await _made())[PREP.key].completed_at is not None
    assert last_await(told.tell).args[0].facts[0].tasks == ("Meeting Reminder",)


async def test_an_app_that_comes_with_nothing_sets_up_nothing(told: Seams) -> None:
    await provision_built_in_tasks(ME, "notion", "Notion")

    assert await _made() == {}
    told.tell.assert_not_awaited()


async def test_one_another_setup_made_first_is_left_to_it(told: Seams) -> None:
    with patch.object(provisioner, "make_task", AsyncMock(side_effect=AlreadyExistsError("tasks"))):
        await provision_built_in_tasks(ME, CALENDAR, "Google Calendar")

    told.tell.assert_not_awaited()


async def test_on_a_free_plan_they_wait_for_pro(told: Seams) -> None:
    told.paying = False

    await provision_built_in_tasks(ME, CALENDAR, "Google Calendar")

    assert {task.pause_reason for task in (await _made()).values()} == {
        DeactivationReason.SUBSCRIPTION_LAPSED
    }


async def test_nobody_is_set_up_without_an_account() -> None:
    with pytest.raises(LookupError, match="^Cannot set up tasks for unknown user nobody$"):
        await provision_briefing_tasks("nobody")


async def test_a_brief_put_back_comes_at_the_time_the_users_schedule_gives_it() -> None:
    await provision_briefing_tasks(ME)
    brief = (await _made())[DAILY_BRIEFING_TASK_KEY]
    await writing.replace_all_triggers(
        ME, brief.id, [ScheduleTriggerInput(cron="0 3 * * *")], "UTC"
    )
    stored = BriefingStateDocument(user_id=ME, schedule=WEEKDAYS)

    with patch.object(briefing_state_repository, "state_for", AsyncMock(return_value=stored)):
        await reset_to_default(ME, brief.id)

    [back] = (await task_trigger_repository.for_tasks(ME, [brief.id]))[brief.id]
    assert back.cron == f"{slot_minute(ME)} 8 * * 1-5"
    assert present(back.next_fire_at).astimezone(ZoneInfo(PARIS)).hour == 8


async def test_a_task_put_back_says_and_does_what_it_was_made_to_and_stays_off() -> None:
    await provision_built_in_tasks(ME, CALENDAR, "Google Calendar")
    made = (await _made())[PREP.key]
    changed = TaskUpdateRequest(
        title="My prep",
        body="Just the names",
        delivery=TaskDelivery.SILENT,
        app_ids=[],
        is_paused=True,
    )
    await writing.update_task(ME, made.id, changed, PARIS)

    await reset_to_default(ME, made.id)

    back = await task_repository.get(made.id, user_id=ME)
    assert back is not None
    assert (back.title, back.body, back.delivery) == (made.title, made.body, made.delivery)
    apps = (await task_repository.apps(ME, [made.id])).get(made.id, [])
    assert [app.integration_id for app in apps] == [CALENDAR]
    assert back.paused_at is not None


async def test_a_task_of_the_users_own_has_nothing_to_be_put_back_to() -> None:
    request = TaskCreateRequest(title="Watch flights", assignee=TaskAssignee.GAIA)
    task = await writing.create_task(ME, request, PARIS)

    with pytest.raises(AppError) as refused:
        await reset_to_default(ME, task.id)

    assert refused.value.message == "Only a task GAIA set up can be put back to how it was"
