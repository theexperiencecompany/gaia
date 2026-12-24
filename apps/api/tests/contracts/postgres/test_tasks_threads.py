"""A mail thread has one task: made once, found again while open, and opened again with its history when it is back."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeIntegration, MakeUser
from tests.helpers import connect_postgres_app

from app.constants.task_work import THREAD_QUIET_DAYS, WaitingOn
from app.constants.tasks import Priority, TaskDelivery, TaskFlag, TriggerKind
from app.constants.triggers import GMAIL_EMAIL_SENT_TRIGGER_NAME, GMAIL_NEW_MESSAGE_TRIGGER_NAME
from app.db.repositories.task_triggers import task_trigger_repository
from app.db.repositories.tasks import task_repository
from app.models.external_ref_models import ExternalRef, ExternalRefSource
from app.models.task_models import NextStep, TaskDocument, TaskExtras
from app.schemas.tasks import TaskCreateRequest, TaskUpdateRequest
from app.services.tasks import writing
from app.services.tasks.threads import OpenedThread, open_thread

ME = "6812f0b3c9a14e2b7d5a9b01"
KOLKATA = "Asia/Kolkata"
DAY, MINUTE = timedelta(days=1), timedelta(minutes=1)
REF = ExternalRef(source=ExternalRefSource.GMAIL_THREAD, id="t-1")


@pytest.fixture(autouse=True)
async def _me(
    pg_engine: AsyncEngine, make_user: MakeUser, make_integration: MakeIntegration
) -> None:
    await make_user(ME)
    await make_integration("gmail")
    await connect_postgres_app(pg_engine, ME, "gmail")


async def _open(at: datetime, *flags: TaskFlag, **asked: object) -> OpenedThread:
    """Open the thread's task with a look planned for at."""
    request = {"title": "Rahul, quote", "assignee": "gaia", "body": "Get his price", **asked}
    return await open_thread(
        ME,
        REF,
        TaskCreateRequest.model_validate(request),
        KOLKATA,
        TaskExtras(flags=list(flags)),
        NextStep(waiting_on=WaitingOn.EVENT, waiting_for="Rahul to answer", check_at=at),
    )


async def _looks(task: TaskDocument) -> list[datetime | None]:
    stored = await task_trigger_repository.for_tasks(ME, [task.id])
    return [each.run_at for each in stored[task.id] if each.kind is TriggerKind.AT]


async def test_two_runs_that_open_one_thread_at_once_make_one_task() -> None:
    at = datetime.now(UTC) + DAY
    first, second = await asyncio.gather(_open(at), _open(at))
    third = await _open(at)

    assert first.task.id == second.task.id == third.task.id
    assert sorted([first.was_open, second.was_open]) == [False, True]
    assert (third.was_open, third.came_back) == (True, False)
    assert (third.task.waiting_on, third.task.waiting_for) == (WaitingOn.EVENT, "Rahul to answer")
    last_day = third.task.expires_at
    assert last_day is not None
    assert abs(last_day - (datetime.now(UTC) + timedelta(days=THREAD_QUIET_DAYS))) < MINUTE
    stored = await task_trigger_repository.for_tasks(ME, [third.task.id])
    heard = {each.trigger_name for each in stored[third.task.id] if each.trigger_name}
    assert heard == {GMAIL_NEW_MESSAGE_TRIGGER_NAME, GMAIL_EMAIL_SENT_TRIGGER_NAME}
    assert await _looks(third.task) == [at]


@pytest.mark.parametrize("body", ["He wants a call first", None], ids=["new words", "no words"])
async def test_a_thread_that_is_back_opens_its_task_as_asked_and_keeps_the_rest(
    body: str | None,
) -> None:
    now = datetime.now(UTC)
    first = (await _open(now + DAY)).task
    trip = await writing.create_task(
        ME, TaskCreateRequest.model_validate({"title": "Trip", "assignee": "gaia"}), KOLKATA
    )
    await writing.update_task(ME, first.id, TaskUpdateRequest(is_done=True), KOLKATA)

    opened = await _open(
        now + 3 * DAY,
        TaskFlag.NEEDS_REPLY,
        title="Rahul, call",
        body=body,
        priority="high",
        due={"on": "2027-03-01"},
        delivery="silent",
        reads_only_from_apps=True,
        parent_id=trip.id,
    )

    assert (opened.task.id, opened.was_open, opened.came_back) == (first.id, False, True)
    back = await task_repository.get(first.id, user_id=ME)
    assert back is not None
    assert back == opened.task
    assert (back.completed_at, back.title, back.body) == (
        None,
        "Rahul, call",
        body or "Get his price",
    )
    assert (back.priority, back.due_on, back.due_timezone) == (
        Priority.HIGH,
        date(2027, 3, 1),
        KOLKATA,
    )
    assert (back.delivery, back.reads_only_from_apps) == (TaskDelivery.SILENT, True)
    assert (back.parent_id, back.flags) == (trip.id, [TaskFlag.NEEDS_REPLY])
    assert (back.waiting_on, back.waiting_for) == (WaitingOn.EVENT, "Rahul to answer")
    # The look it had is the one that moves; it never has two.
    assert await _looks(back) == [now + 3 * DAY]
