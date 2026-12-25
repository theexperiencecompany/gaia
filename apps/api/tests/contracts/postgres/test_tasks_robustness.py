"""What must stay true of tasks when things are deleted, repeated, crash or happen at the same moment."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Self
from unittest.mock import patch

import pytest
from sqlalchemy import func, insert, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.tasks import TaskState
from app.db.tables import metadata
from app.db.tables.tasks import TaskRow
from app.schemas.tasks import (
    AtTriggerInput,
    ChecklistItemUpdateRequest,
    TaskCreateRequest,
    TaskDetailResponse,
    TaskUpdateRequest,
)
from app.services.tasks import reading, writing

ME = "6812f0b3c9a14e2b7d5a9b01"
KOLKATA = "Asia/Kolkata"


@pytest.fixture
async def db(pg_engine: AsyncEngine, make_user: MakeUser) -> AsyncEngine:
    await make_user(ME)
    return pg_engine


async def _make(**fields: object) -> TaskDetailResponse:
    request = TaskCreateRequest.model_validate({"title": "Task", **fields})
    task = await writing.create_task(ME, request, KOLKATA)
    return await reading.get_task(ME, task.id)


async def _state_after(task_id: str, wait: timedelta) -> TaskState:
    """Read a task's state as it will be once wait has passed."""
    later = datetime.now(UTC) + wait

    class _Later(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> Self:
            return cls.fromtimestamp(later.timestamp(), tz)

    with patch.object(reading, "datetime", _Later):
        return (await reading.get_task(ME, task_id)).state


async def test_rent_paid_on_the_first_stays_paid_until_the_next_first(db: AsyncEngine) -> None:
    rent = await _make(title="Pay rent", triggers=[{"kind": "schedule", "cron": "0 9 1 * *"}])
    await writing.update_task(ME, rent.id, TaskUpdateRequest(is_done=True), KOLKATA)
    due = rent.triggers[0].next_fire_at
    assert due is not None
    until_due = due - datetime.now(UTC)
    assert await _state_after(rent.id, until_due - timedelta(minutes=1)) is TaskState.DONE
    assert await _state_after(rent.id, until_due + timedelta(minutes=1)) is TaskState.OPEN


async def test_a_task_says_so_when_the_one_it_waits_for_is_deleted(db: AsyncEngine) -> None:
    first = await _make(assignee="gaia")
    second = await _make(assignee="gaia", triggers=[{"kind": "task", "after_task_id": first.id}])
    await writing.delete_task(ME, first.id)
    left = await reading.get_task(ME, second.id)
    assert [trigger.kind.value for trigger in left.triggers] == ["task"]
    assert left.needs is not None


async def test_someone_with_six_hundred_open_tasks_can_reach_them_all(db: AsyncEngine) -> None:
    async with db.begin() as connection:
        await connection.execute(
            insert(TaskRow),
            [
                {"id": f"t{n}", "user_id": ME, "assignee": "user", "title": f"t{n}"}
                for n in range(600)
            ],
        )
        await connection.execute(text("UPDATE tasks SET created_at = now()"))
    page = await reading.list_tasks(ME, KOLKATA)
    assert len(page.tasks) == 600


async def _sql(connection: AsyncConnection, *statements: str) -> None:
    for statement in statements:
        params = {"me": ME} if ":me" in statement else {}
        await connection.execute(text(statement), params)


async def test_edits_of_one_checklist_at_the_same_moment_all_land(db: AsyncEngine) -> None:
    task = await _make(checklist=["one", "two", "three"])
    one, two, three = task.checklist
    await asyncio.gather(
        *(writing.add_checklist_item(ME, task.id, f"new {n}") for n in range(8)),
        writing.edit_checklist_item(
            ME, task.id, one.id, ChecklistItemUpdateRequest(completed=True)
        ),
        writing.edit_checklist_item(ME, task.id, two.id, ChecklistItemUpdateRequest(title="2")),
        writing.edit_checklist_item(ME, task.id, three.id, ChecklistItemUpdateRequest(position=0)),
    )
    left = (await reading.get_task(ME, task.id)).checklist
    assert left[0].id == three.id
    assert len(left) == 11
    by_id = {item.id: item for item in left}
    assert (by_id[one.id].completed, by_id[two.id].title) == (True, "2")


async def test_a_line_moved_past_the_end_goes_last(db: AsyncEngine) -> None:
    task = await _make(checklist=["a", "b", "c"])
    await writing.edit_checklist_item(
        ME, task.id, task.checklist[0].id, ChecklistItemUpdateRequest(position=99)
    )
    await writing.remove_checklist_item(ME, task.id, task.checklist[1].id)
    await writing.add_checklist_item(ME, task.id, "d")
    left = (await reading.get_task(ME, task.id)).checklist
    assert [item.title for item in left] == ["c", "a", "d"]


async def test_switching_off_while_a_time_is_being_added_leaves_nothing_scheduled(
    db: AsyncEngine,
) -> None:
    for _ in range(10):
        task = await _make(assignee="gaia")
        await asyncio.gather(
            writing.update_task(ME, task.id, TaskUpdateRequest(is_paused=True), KOLKATA),
            writing.add_trigger(
                ME, task.id, AtTriggerInput(run_at=datetime(2027, 6, 1, tzinfo=UTC)), KOLKATA
            ),
        )
        left = await reading.get_task(ME, task.id)
        assert (left.state, len(left.triggers)) == (TaskState.PAUSED, 1)
        assert left.triggers[0].next_fire_at is None


@pytest.fixture
async def two_tasks(db: AsyncEngine) -> AsyncEngine:
    """Return a database where tasks a and b each have a schedule, an email trigger and a run."""
    async with db.begin() as connection:
        await _sql(
            connection,
            "INSERT INTO tasks (id, user_id, assignee, title) VALUES ('a', :me, 'gaia', 'a')",
            "INSERT INTO task_triggers (id, task_id, user_id, kind, set_by, cron, next_fire_at)"
            " VALUES ('clock-a', 'a', :me, 'schedule', 'user', '0 9 * * *', now())",
            "INSERT INTO task_triggers (id, task_id, user_id, kind, set_by, trigger_name, integration_id)"
            " VALUES ('mail-a', 'a', :me, 'event', 'user', 'gmail_new_message', 'gmail')",
            "INSERT INTO task_runs (id, task_id, user_id, cause, status, end_reason, started_at,"
            " completed_at) VALUES ('run-a', 'a', :me, 'manual', 'failed',"
            " 'agent_error', now(), now())",
            "INSERT INTO tasks (id, user_id, assignee, title) VALUES ('b', :me, 'gaia', 'b')",
            "INSERT INTO task_triggers (id, task_id, user_id, kind, set_by, cron, next_fire_at)"
            " VALUES ('clock-b', 'b', :me, 'schedule', 'user', '0 9 * * *', now())",
            "INSERT INTO task_triggers (id, task_id, user_id, kind, set_by, trigger_name, integration_id)"
            " VALUES ('mail-b', 'b', :me, 'event', 'user', 'gmail_new_message', 'gmail')",
            "INSERT INTO task_runs (id, task_id, user_id, cause, status, end_reason, started_at,"
            " completed_at) VALUES ('run-b', 'b', :me, 'manual', 'failed',"
            " 'agent_error', now(), now())",
        )
        await _sql(
            connection,
            "INSERT INTO user_integrations (user_id, integration_id, status) VALUES (:me, 'googlecalendar', 'connected')",
            "INSERT INTO user_integration_accounts (user_id, integration_id, id, connected_account_id, label, connected_at, position)"
            " VALUES (:me, 'googlecalendar', 'acct-cal', 'ca_1', 'Work', now(), 0)",
        )
    return db


@pytest.mark.parametrize(
    ("statement", "constraint"),
    [
        pytest.param(
            "INSERT INTO task_runs (id, task_id, user_id, cause, status, started_at, completed_at, trigger_id) VALUES ('x', 'a', :me, 'schedule', 'success', now(), now(), 'clock-b')",
            "task_runs_trigger_id_task_id_user_id_fkey",
            id="a run started by another task's trigger",
        ),
        pytest.param(
            "INSERT INTO task_runs (id, task_id, user_id, cause, status, started_at, completed_at, retry_of_id, attempt) VALUES ('x', 'a', :me, 'schedule', 'success', now(), now(), 'run-b', 2)",
            "task_runs_retry_of_id_task_id_user_id_fkey",
            id="a retry of another task's run",
        ),
        pytest.param(
            "UPDATE task_runs SET retry_at = now() WHERE id = 'run-a'",
            "task_runs_only_a_harmless_failure_is_retried_check",
            id="a second try of a run that may have sent something",
        ),
        pytest.param(
            "UPDATE tasks SET seen_run_id = 'run-b' WHERE id = 'a'",
            "tasks_seen_run_id_id_user_id_fkey",
            id="another task's run marked as seen",
        ),
        pytest.param(
            "UPDATE task_triggers SET account_id = 'acct-cal' WHERE id = 'mail-a'",
            "task_triggers_user_id_integration_id_account_id_fkey",
            id="a calendar account on an email trigger",
        ),
        pytest.param(
            "UPDATE tasks SET paused_at = now() WHERE id = 'a'",
            "only_live_tasks_are_scheduled",
            id="switched off with a time still scheduled",
        ),
        pytest.param(
            "UPDATE tasks SET completed_at = now() WHERE id = 'a'",
            "only_live_tasks_are_scheduled",
            id="finished with a time still scheduled",
        ),
        pytest.param(
            "INSERT INTO task_runs (id, task_id, user_id, cause, status, started_at) VALUES ('x', 'a', :me, 'manual', 'running', now())",
            "task_runs_only_live_runs_are_leased_check",
            id="a live run no one is keeping alive",
        ),
        pytest.param(
            "INSERT INTO task_events (id, trigger_id, task_id, user_id, event_key, payload)"
            " VALUES ('e', 'mail-b', 'a', :me, 'k', '{}')",
            "task_events_trigger_id_task_id_user_id_fkey",
            id="an event filed under the wrong task",
        ),
        pytest.param(
            "INSERT INTO task_events (id, trigger_id, task_id, user_id, event_key, payload, handled_at)"
            " VALUES ('e', 'mail-a', 'a', :me, 'k', '{}', now())",
            "task_events_payload_until_handled_check",
            id="a handled event that still keeps the email",
        ),
        pytest.param(
            "INSERT INTO task_triggers (id, task_id, user_id, kind, set_by, run_at) VALUES"
            " ('g1', 'a', :me, 'at', 'gaia', now()), ('g2', 'a', :me, 'at', 'gaia', now())",
            "uq_task_triggers_one_gaia_check",
            id="two checks piled up on one task",
        ),
        pytest.param(
            "INSERT INTO task_runs (id, task_id, user_id, cause, status, started_at, completed_at, trigger_id, scheduled_for) VALUES"
            " ('x', 'a', :me, 'schedule', 'success', now(), now(), 'clock-a', '2027-01-01'),"
            " ('y', 'a', :me, 'schedule', 'success', now(), now(), 'clock-a', '2027-01-01')",
            "uq_task_runs_one_per_occurrence",
            id="the same morning's run twice",
        ),
    ],
)
async def test_the_database_refuses_rows_that_do_not_belong_together(
    two_tasks: AsyncEngine, statement: str, constraint: str
) -> None:
    with pytest.raises(IntegrityError, match=constraint):
        async with two_tasks.begin() as connection:
            await _sql(connection, statement)


async def test_a_failed_run_gives_its_emails_back_and_a_repeat_delivery_is_turned_away(
    two_tasks: AsyncEngine,
) -> None:
    arrive = (
        "INSERT INTO task_events (id, trigger_id, task_id, user_id, event_key, payload) VALUES"
        " ('{id}', 'mail-a', 'a', :me, '{key}', '{{}}') ON CONFLICT (trigger_id, event_key) DO NOTHING"
    )
    async with two_tasks.begin() as connection:
        await _sql(
            connection,
            arrive.format(id="1", key="mail-1"),
            arrive.format(id="2", key="mail-2"),
            arrive.format(id="3", key="mail-1"),
            "UPDATE task_events SET run_id = 'run-a'",
            "DELETE FROM task_runs WHERE id = 'run-a'",
        )
        waiting = await connection.execute(
            text("SELECT id, task_id FROM task_events WHERE run_id IS NULL ORDER BY id")
        )
        assert [tuple(row) for row in waiting] == [("1", "a"), ("2", "a")]


async def test_deleting_a_person_leaves_nothing_of_theirs_behind(two_tasks: AsyncEngine) -> None:
    async with two_tasks.begin() as connection:
        await _sql(
            connection,
            "UPDATE tasks SET seen_run_id = 'run-a' WHERE id = 'a'",
            "INSERT INTO tasks (id, user_id, assignee, title, parent_id) VALUES ('c', :me, 'user', 'c', 'a')",
            "INSERT INTO task_triggers (id, task_id, user_id, kind, set_by, after_task_id)"
            " VALUES ('follow', 'b', :me, 'task', 'user', 'a')",
            "INSERT INTO task_links (task_id, related_task_id, user_id, position) VALUES ('a', 'b', :me, 0)",
            "INSERT INTO task_triggers (id, task_id, user_id, kind, set_by, next_fire_at) VALUES ('w', 'a', :me, 'watch', 'user', now())",
            "INSERT INTO task_watches (trigger_id, sentence, template, source, condition, every_minutes)"
            " VALUES ('w', 's', 'new_items', '{}', '{}', 60)",
            "INSERT INTO task_watch_items (trigger_id, item_key) VALUES ('w', 'post-1')",
            "INSERT INTO task_asks (task_id, user_id, happened, question) VALUES ('a', :me, 'It is done.', 'Read it?')",
            "INSERT INTO task_events (id, trigger_id, task_id, user_id, event_key, payload, run_id)"
            " VALUES ('e', 'mail-a', 'a', :me, 'k', '{}', 'run-a')",
            "DELETE FROM users WHERE id = :me",
        )
    async with two_tasks.connect() as connection:
        tables = [table for table in metadata.sorted_tables if table.name.startswith("task")]
        left = {
            table.name: await connection.scalar(select(func.count()).select_from(table))
            for table in tables
        }
    assert len(left) == 20
    assert not any(left.values()), left
