"""Opening the Inbox desk: for whom, what it is made of, and how it keeps its hour."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.contracts.postgres.task_world import DAY, HOUR, ME, World
from tests.helpers import captured_wide_event, present

from app.agents.prompts.inbox_desk_prompts import INBOX_DESK_DELIVERY_RULE, INBOX_DESK_DESCRIPTION
from app.constants.task_work import INBOX_DESK_TITLE
from app.constants.tasks import TaskAssignee, TaskDelivery, TaskDocumentKind, TaskOrigin
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.models.task_models import TaskDocument, TaskTriggerDocument
from app.services.canvas_markdown import starting_canvas
from app.services.tasks import desk, writing
from app.services.tasks.desk import INBOX_DESK_REF, follow_the_brief, provision_inbox_desk
from shared.py.analytics import UserId
from shared.py.analytics.catalog.tasks import TaskInboxDeskProvisioned

KOLKATA = "Asia/Kolkata"
#: The desk's own hour: half an hour ahead of a brief at eight.
AT_ITS_HOUR = "30 7 * * *"


@dataclass
class Seams:
    capture: MagicMock
    apps: set[str]
    paying: bool = True


@pytest.fixture(autouse=True)
def seams() -> Iterator[Seams]:
    """Let only this user pay and have Gmail."""
    seams = Seams(MagicMock(), {"gmail"})
    with (
        patch.object(
            desk, "is_paid", AsyncMock(side_effect=lambda user_id: seams.paying and user_id == ME)
        ),
        patch.object(
            desk,
            "get_connected_integration_ids",
            AsyncMock(side_effect=lambda user_id: seams.apps if user_id == ME else set()),
        ),
        patch.object(desk, "capture", seams.capture),
    ):
        yield seams


@pytest.fixture
async def world(
    pg_engine: AsyncEngine, make_user: MakeUser, make_integration: MakeIntegration
) -> World:
    await make_user(ME)
    await make_integration("gmail")
    here = World(pg_engine, datetime.now(UTC))
    await here.move_to(KOLKATA)
    return here


async def _outcome() -> object:
    async with captured_wide_event() as event:
        await provision_inbox_desk(ME)
    return event["inbox_desk"]["outcome"]


async def _desk() -> TaskDocument:
    return present(await task_repository.latest_about(ME, INBOX_DESK_REF))


async def _times(task: TaskDocument) -> list[TaskTriggerDocument]:
    return (await task_trigger_repository.for_tasks(ME, [task.id])).get(task.id, [])


async def test_the_first_time_it_is_opened_to_report_in_the_brief(
    world: World, seams: Seams
) -> None:
    assert await _outcome() == "opened"

    opened = await _desk()
    assert (opened.title, opened.body) == (INBOX_DESK_TITLE, INBOX_DESK_DESCRIPTION)
    assert (opened.assignee, opened.origin) == (TaskAssignee.GAIA, TaskOrigin.SYSTEM)
    assert opened.delivery is TaskDelivery.BRIEF
    apps = (await task_repository.apps(ME, [opened.id]))[opened.id]
    assert [app.integration_id for app in apps] == ["gmail"]
    canvas = await task_repository.notes_of([opened.id], TaskDocumentKind.CANVAS)
    assert canvas == {opened.id: starting_canvas(INBOX_DESK_TITLE, [INBOX_DESK_DELIVERY_RULE])}
    seams.capture.assert_called_once_with(UserId(ME), TaskInboxDeskProvisioned())


@pytest.mark.parametrize("zone", [KOLKATA, None])
async def test_it_comes_ahead_of_the_brief_on_the_users_clock(
    world: World, zone: str | None
) -> None:
    async with world.db.begin() as connection:
        await connection.execute(text("UPDATE users SET timezone = :zone"), {"zone": zone})
    await provision_inbox_desk(ME)

    [morning] = await _times(await _desk())

    due = present(morning.next_fire_at)
    assert due.astimezone(ZoneInfo(zone or "UTC")).strftime("%H:%M") == _clock(
        present(morning.cron)
    )
    assert due <= datetime.now(UTC) + DAY


def _clock(cron: str) -> str:
    minute, hour, *_ = cron.split()
    return f"{int(hour):02}:{int(minute):02}"


async def test_without_a_plan_or_gmail_there_is_none(world: World, seams: Seams) -> None:
    seams.paying = False
    unpaid = await _outcome()
    seams.paying, seams.apps = True, {"slack"}

    assert (unpaid, await _outcome()) == ("skipped_unpaid", "skipped_no_gmail")
    assert await task_repository.latest_about(ME, INBOX_DESK_REF) is None


async def test_nobody_gets_one_without_an_account(world: World) -> None:
    with (
        patch.object(desk.user_repository, "get", AsyncMock(return_value=None)),
        pytest.raises(LookupError, match=f"^Cannot open an Inbox desk for unknown user {ME}$"),
    ):
        await provision_inbox_desk(ME)


async def test_one_that_is_open_is_left_alone_and_one_they_stopped_is_not_revived(
    world: World,
) -> None:
    await provision_inbox_desk(ME)
    before = await _times(await _desk())
    armed = await _outcome()
    after = await _times(await _desk())
    await world.change((await _desk()).id, is_done=True)

    assert (armed, await _outcome()) == ("armed", "stopped_by_user")
    assert after == before


@pytest.mark.parametrize("still_hears", [False, True], ids=["nothing", "something else"])
async def test_one_that_lost_its_morning_is_given_it_back(world: World, still_hears: bool) -> None:
    await provision_inbox_desk(ME)
    opened = await _desk()
    [morning] = await _times(opened)
    await writing.remove_trigger(ME, opened.id, morning.id)
    if still_hears:
        await world.listen(opened.id)

    await provision_inbox_desk(ME)

    [again] = [trigger for trigger in await _times(opened) if trigger.cron is not None]
    due = present(again.next_fire_at)
    assert again.cron == morning.cron
    assert due.astimezone(ZoneInfo(KOLKATA)).strftime("%H:%M") == _clock(present(again.cron))


async def test_it_moves_with_the_brief_only_from_the_hour_the_brief_had(world: World) -> None:
    await provision_inbox_desk(ME)
    [morning] = await _times(await _desk())

    await follow_the_brief(ME, "0 3 * * *", "0 5 * * *")
    [still] = await _times(await _desk())
    await follow_the_brief(ME, present(morning.cron), "0 5 * * *")
    [moved] = await _times(await _desk())

    assert (still.cron, moved.cron) == (morning.cron, "0 5 * * *")
    assert present(moved.next_fire_at).astimezone(ZoneInfo(KOLKATA)).hour == 5
    assert present(moved.next_fire_at) - datetime.now(UTC) <= 24 * HOUR


async def test_with_no_desk_or_a_finished_one_there_is_nothing_to_move(world: World) -> None:
    await follow_the_brief(ME, AT_ITS_HOUR, "0 5 * * *")
    await provision_inbox_desk(ME)
    opened = await _desk()
    [morning] = await _times(opened)
    await world.change(opened.id, is_done=True)

    await follow_the_brief(ME, present(morning.cron), "0 5 * * *")

    assert [trigger.cron for trigger in await _times(opened)] == [morning.cron]


async def test_a_desk_whose_user_is_gone_fails_by_both_ids(world: World) -> None:
    await provision_inbox_desk(ME)
    opened = await _desk()

    with (
        patch.object(desk.user_repository, "get", AsyncMock(return_value=None)),
        pytest.raises(LookupError, match=f"^Inbox desk {opened.id} belongs to no user {ME}$"),
    ):
        await follow_the_brief(ME, AT_ITS_HOUR, "0 5 * * *")


async def test_a_desk_without_a_time_of_its_own_has_nothing_to_move(world: World) -> None:
    await provision_inbox_desk(ME)
    opened = await _desk()
    [morning] = await _times(opened)
    await writing.remove_trigger(ME, opened.id, morning.id)

    await follow_the_brief(ME, present(morning.cron), "0 5 * * *")

    assert await _times(opened) == []
