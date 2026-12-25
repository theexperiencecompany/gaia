"""The tasks page's service on real Postgres: the hard shapes a task can take, and the ones it can't."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from unittest.mock import AsyncMock, call, patch

from pydantic import TypeAdapter
import pytest
from sqlalchemy import func, insert, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import connect_postgres_app
import time_machine

from app.constants.tasks import (
    Priority,
    TaskAssignee,
    TaskDelivery,
    TaskNeed,
    TaskState,
    TriggerKind,
    TriggerSetter,
)
from app.db.repositories.integrations import integration_repository
from app.db.tables.tasks import (
    TaskAppRow,
    TaskChecklistItemRow,
    TaskRow,
    TaskRunRow,
    TaskTriggerRow,
    TaskWatchRow,
    TaskWebhookRow,
)
from app.models.integration_models import Integration
from app.models.mcp_config import MCPConfig
from app.schemas.tasks import (
    TaskCreateRequest,
    TaskDetailResponse,
    TaskResponse,
    TaskUpdateRequest,
    TriggerInput,
)
from app.services.tasks import reading, writing
from app.utils.errors import AppError
from shared.py.analytics.catalog.tasks import TaskUpdated

ME = "6812f0b3c9a14e2b7d5a9b01"
OTHER = "6812f0b3c9a14e2b7d5a9b02"
KOLKATA = "Asia/Kolkata"
_TRIGGER: TypeAdapter[TriggerInput] = TypeAdapter(TriggerInput)


@pytest.fixture
async def db(pg_engine: AsyncEngine, make_user: MakeUser) -> AsyncEngine:
    for user in (ME, OTHER):
        await make_user(user)
    return pg_engine


async def _make(user: str = ME, **fields: object) -> TaskDetailResponse:
    request = TaskCreateRequest.model_validate({"title": "Task", **fields})
    task = await writing.create_task(user, request, KOLKATA)
    return await reading.get_task(user, task.id)


async def _edit(task_id: str, **fields: object) -> TaskDetailResponse:
    await writing.update_task(ME, task_id, TaskUpdateRequest.model_validate(fields), KOLKATA)
    return await reading.get_task(ME, task_id)


async def _listed(**options: Any) -> dict[str, TaskResponse]:
    page = await reading.list_tasks(ME, KOLKATA, **options)
    return {task.title: task for task in page.tasks}


async def _raw_trigger(
    engine: AsyncEngine, trigger_id: str, task_id: str, **columns: object
) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            insert(TaskTriggerRow).values(
                {
                    "id": trigger_id,
                    "task_id": task_id,
                    "user_id": ME,
                    "set_by": "user",
                    **columns,
                }
            )
        )


async def test_one_task_can_start_in_every_way_at_once(db: AsyncEngine) -> None:
    first = await _make(title="Close the books", assignee="gaia")
    task = await _make(
        title="Send the board pack",
        assignee="gaia",
        due={"on": "2027-01-31", "time": "18:00"},
        triggers=[
            {"kind": "schedule", "cron": "0 8 * * 1-5"},
            {"kind": "schedule", "cron": "0 10 * * 0,6", "timezone": "America/New_York"},
            {"kind": "at", "run_at": "2027-01-15T04:30:00Z"},
            {"kind": "task", "after_task_id": first.id, "max_fires": 1},
        ],
        app_ids=["gmail", "googlecalendar"],
        checklist=["Collect", "Write", "Check"],
    )
    await _raw_trigger(
        db,
        "event-1",
        task.id,
        kind="event",
        trigger_name="gmail_new_message",
        resolution="account",
        config={"label_ids": ["INBOX"]},
        cooldown_seconds=60,
        gate={
            "kind": "authored",
            "condition": "It is from the CFO",
            "author": "user",
            "enabled": True,
        },
    )
    await _raw_trigger(db, "watch-1", task.id, kind="watch", next_fire_at=datetime.now(UTC))
    await _raw_trigger(db, "hook-1", task.id, kind="webhook")
    async with db.begin() as connection:
        await connection.execute(
            insert(TaskWatchRow).values(
                trigger_id="watch-1",
                sentence="Tell me when the filing is out",
                template="new_items",
                source={"rung": "feed", "site": "sec.gov", "label": "The filing"},
                condition={"items": "Each filing"},
                every_minutes=60,
                last_value="None yet",
            )
        )
        await connection.execute(
            insert(TaskWebhookRow).values(
                trigger_id="hook-1", path_token="t" * 24, signing="stripe", secret_encrypted="x"
            )
        )
    opened = await reading.get_task(ME, task.id)
    assert {trigger.kind for trigger in opened.triggers} == set(TriggerKind)
    assert [trigger.kind.value for trigger in opened.triggers[:4]] == [
        "schedule",
        "schedule",
        "at",
        "task",
    ]
    assert opened.state is TaskState.STANDING
    assert opened.due_at == datetime(2027, 1, 31, 12, 30, tzinfo=UTC)
    by_id = {trigger.id: trigger for trigger in opened.triggers}
    event = by_id["event-1"]
    assert (event.only_if, event.config) == ("It is from the CFO", {"label_ids": ["INBOX"]})
    assert event.cooldown_seconds == 60
    watch, webhook = by_id["watch-1"].watch, by_id["hook-1"].webhook
    assert watch is not None and watch.last_value == "None yet"
    assert webhook is not None and "secret" not in webhook.model_dump_json()
    assert opened.progress.total == 3


@pytest.mark.parametrize(
    ("due", "delivery", "heard"),
    [
        (None, "now", None),
        ({"on": "2027-01-05"}, "now", TaskDelivery.BRIEF),
        ({"on": "2027-01-05", "time": "17:00"}, "now", TaskDelivery.NOW),
        ({"on": "2027-01-05"}, "silent", TaskDelivery.SILENT),
    ],
)
async def test_a_reminder_never_disagrees_with_its_date(
    db: AsyncEngine, due: object, delivery: str, heard: TaskDelivery | None
) -> None:
    task = await _make(due=due, delivery=delivery)
    assert task.delivery is heard


async def test_a_date_keeps_its_wall_clock_across_a_clock_change(db: AsyncEngine) -> None:
    winter, summer = [
        await _make(due={"on": day, "time": "09:00", "timezone": "America/New_York"})
        for day in ("2027-01-15", "2027-07-15")
    ]
    assert winter.due_at == datetime(2027, 1, 15, 14, 0, tzinfo=UTC)
    assert summer.due_at == datetime(2027, 7, 15, 13, 0, tzinfo=UTC)
    assert (winter.due_time, summer.due_time) == (time(9, 0), time(9, 0))


async def test_ticking_a_repeating_todo_is_for_today_only(db: AsyncEngine) -> None:
    task = await _make(
        title="Water", is_reminder=True, triggers=[{"kind": "schedule", "cron": "0 9 * * *"}]
    )
    before = task.triggers[0].next_fire_at
    ticked = await _edit(task.id, is_done=True)
    assert (ticked.state, ticked.completed_at) == (TaskState.DONE, None)
    assert ticked.triggers[0].next_fire_at == before
    async with db.begin() as connection:
        await connection.execute(
            text(
                "UPDATE tasks SET last_done_at = last_done_at - interval '2 days', done_until = now() WHERE id = :id"
            ),
            {"id": task.id},
        )
    assert (await reading.get_task(ME, task.id)).state is TaskState.OPEN


async def test_ticking_a_repeating_todo_starts_what_waits_for_it_each_day(db: AsyncEngine) -> None:
    daily = await _make(title="Water", triggers=[{"kind": "schedule", "cron": "0 9 * * *"}])
    follower = await _make(assignee="gaia", triggers=[{"kind": "task", "after_task_id": daily.id}])
    ticked_at = [datetime(2027, 1, day, 12, tzinfo=UTC) for day in (4, 5)]
    for moment in ticked_at:
        with time_machine.travel(moment, tick=False):
            await _edit(daily.id, is_done=True)
    async with db.connect() as connection:
        heard = await connection.execute(
            text(
                "SELECT task_id, payload, received_at FROM task_events WHERE event_key IS NOT NULL"
                " ORDER BY received_at"
            )
        )
        assert [tuple(row) for row in heard] == [
            (follower.id, {"task_id": daily.id}, moment) for moment in ticked_at
        ]


async def test_switching_off_stops_the_clock_and_on_skips_what_was_missed(db: AsyncEngine) -> None:
    task = await _make(assignee="gaia", triggers=[{"kind": "schedule", "cron": "0 8 * * *"}])
    off = await _edit(task.id, is_paused=True)
    assert (off.state, off.triggers[0].next_fire_at) == (TaskState.PAUSED, None)
    back = await _edit(task.id, is_paused=False)
    assert back.state is TaskState.STANDING
    due = back.triggers[0].next_fire_at
    assert due is not None and datetime.now(UTC) < due <= datetime.now(UTC) + timedelta(days=1)


async def test_a_finished_task_reopens_where_it_was(db: AsyncEngine) -> None:
    task = await _make(assignee="gaia", triggers=[{"kind": "at", "run_at": "2027-06-01T00:00:00Z"}])
    done = await _edit(task.id, is_done=True)
    assert (done.state, done.triggers[0].next_fire_at) == (TaskState.DONE, None)
    again = await _edit(task.id, is_done=False)
    assert again.state is TaskState.SCHEDULED
    assert again.triggers[0].next_fire_at == datetime(2027, 6, 1, tzinfo=UTC)


async def test_handing_a_todo_to_gaia_and_back_leaves_no_trace_of_the_other_owner(
    db: AsyncEngine,
) -> None:
    task = await _make(is_reminder=True, due={"on": "2027-01-05", "time": "09:00"})
    theirs = await _edit(task.id, assignee="gaia", icon="AlarmClockIcon", icon_color="#EEBE0C")
    assert (theirs.is_reminder, theirs.icon_color) == (False, "#eebe0c")
    await _raw_trigger(
        db,
        "check",
        task.id,
        set_by="gaia",
        kind="at",
        run_at=datetime(2027, 1, 2, tzinfo=UTC),
    )
    async with db.begin() as connection:
        await connection.execute(
            text("UPDATE tasks SET waiting_on = 'time', waiting_for = 'the bank' WHERE id = :id"),
            {"id": task.id},
        )
    mine = await _edit(task.id, assignee="user")
    assert (mine.waiting_for, mine.icon, mine.triggers) == (None, None, [])
    assert mine.state is TaskState.OPEN


@pytest.mark.parametrize(
    ("status", "needs"),
    [("expired", TaskNeed.RECONNECT), ("connected", None), (None, TaskNeed.CONNECT)],
)
async def test_a_missing_app_is_named_until_it_is_connected(
    db: AsyncEngine, status: str | None, needs: TaskNeed | None
) -> None:
    if status is not None:
        await connect_postgres_app(db, ME, "gmail", status)
    task = await _make(assignee="gaia", app_ids=["gmail"])
    assert (task.needs, task.apps[0].name) == (needs, "Gmail")
    off = await _edit(task.id, is_paused=True)
    assert off.needs is None


async def test_an_edit_names_only_apps_this_user_may_use(db: AsyncEngine) -> None:
    for owner in (ME, OTHER):
        await integration_repository.create(
            Integration(
                integration_id=f"tool-{owner}",
                name="Tool",
                description="",
                category="custom",
                managed_by="mcp",
                source="custom",
                created_by=owner,
                mcp_config=MCPConfig(server_url="https://mcp.example.com", requires_auth=False),
            )
        )
    task = await _make(assignee="gaia", app_ids=["gmail"])
    with pytest.raises(AppError, match=f"No app called tool-{OTHER}"):
        await _edit(task.id, app_ids=[f"tool-{OTHER}"])
    assert [app.integration_id for app in (await _edit(task.id)).apps] == ["gmail"]
    own = await _edit(task.id, app_ids=[f"tool-{ME}"])
    assert [app.integration_id for app in own.apps] == [f"tool-{ME}"]
    assert (await _edit(task.id, app_ids=None)).apps == []


@pytest.mark.parametrize(
    ("edit", "is_searched_anew", "counted"),
    [
        ({"title": "New"}, True, [["title"]]),
        ({"body": "New"}, True, [["body"]]),
        ({"priority": "low", "is_paused": True}, False, [["is_paused", "priority"]]),
        ({"is_done": False}, False, []),
        ({"seen_run_id": "failed"}, False, []),
    ],
    ids=["its title", "its details", "neither", "a tick", "a look at a failure"],
)
async def test_an_edit_is_counted_by_its_fields_and_new_words_are_searched(
    db: AsyncEngine, edit: dict[str, object], is_searched_anew: bool, counted: list[list[str]]
) -> None:
    task = await _make(assignee="gaia")
    async with db.begin() as connection:
        await connection.execute(
            insert(TaskRunRow).values(
                id="failed",
                user_id=ME,
                task_id=task.id,
                cause="manual",
                status="failed",
                end_reason="agent_error",
                started_at=datetime.now(UTC),
                completed_at=datetime.now(UTC),
            )
        )
    with (
        patch.object(writing, "words_changed") as words,
        patch.object(writing, "state_changed") as state,
        patch.object(writing, "count") as count,
    ):
        await _edit(task.id, **edit)
    assert words.call_args_list == ([call(ME, task.id)] if is_searched_anew else [])
    assert state.call_args_list == ([] if is_searched_anew else [call(ME)])
    assert count.call_args_list == [call(ME, TaskUpdated(fields=fields)) for fields in counted]


async def test_what_a_task_held_for_the_brief_is_told_once_it_tells_at_once(
    db: AsyncEngine,
) -> None:
    task = await _make(assignee="gaia", delivery="silent")
    with patch.object(writing, "told_at_once", AsyncMock()) as told:
        await _edit(task.id, delivery="silent")
        told.assert_not_awaited()
        for _ in range(2):
            await _edit(task.id, delivery="now")
    told.assert_awaited_once_with(ME, task.id)


async def test_an_edit_clears_what_is_null_and_leaves_what_is_missing(db: AsyncEngine) -> None:
    task = await _make(body="Note", priority="high", due={"on": "2027-01-05", "time": "09:00"})
    cleared = await _edit(task.id, due=None)
    assert (cleared.due_on, cleared.due_at) == (None, None)
    assert (cleared.body, cleared.priority) == ("Note", Priority.HIGH)
    assert (await _edit(task.id, body="")).body is None


async def test_the_list_holds_a_heavy_page_and_finds_by_checklist(db: AsyncEngine) -> None:
    parent = await _make(title="Move flat", checklist=[f"Box {n}" for n in range(100)])
    await _make(title="Book the van", parent_id=parent.id, assignee="gaia")
    old = await _make(title="Old one")
    await _edit(old.id, is_done=True)
    async with db.begin() as connection:
        await connection.execute(
            text("UPDATE tasks SET completed_at = completed_at - interval '3 days' WHERE id = :id"),
            {"id": old.id},
        )
    listed = await _listed()
    assert set(listed) == {"Move flat", "Book the van"}
    assert listed["Book the van"].parent_title == "Move flat"
    assert listed["Move flat"].progress.total == 101
    assert set(await _listed(include_done=True)) == {"Move flat", "Book the van", "Old one"}
    assert set(await _listed(search="BOX 42")) == {"Move flat"}
    assert set(await _listed(search="old")) == {"Old one"}


async def test_runs_page_back_and_a_failure_is_flagged_until_it_is_seen(db: AsyncEngine) -> None:
    task = await _make(assignee="gaia")
    start = datetime(2026, 12, 1, tzinfo=UTC)
    async with db.begin() as connection:
        await connection.execute(
            insert(TaskRunRow),
            [
                {
                    "id": f"run-{n:02d}",
                    "task_id": task.id,
                    "user_id": ME,
                    "cause": "manual",
                    "status": "failed" if n == 24 else "success",
                    "end_reason": "agent_error" if n == 24 else None,
                    "started_at": start + timedelta(hours=n),
                    "completed_at": start + timedelta(hours=n, minutes=1),
                    "trace": [
                        {
                            "tool_name": "GMAIL_SEND",
                            "tool_category": "gmail",
                            "result_digest": "Sent",
                        }
                    ],
                }
                for n in range(25)
            ],
        )
    first = await reading.list_runs(ME, task.id)
    rest = await reading.list_runs(ME, task.id, before=first.next_before)
    assert [run.id for run in first.runs + rest.runs] == [
        f"run-{n:02d}" for n in reversed(range(25))
    ]
    assert rest.next_before is None
    assert first.runs[0].calls[0].model_dump() == {
        "app": "gmail",
        "label": "Send",
        "failed": False,
    }
    opened = await reading.get_task(ME, task.id)
    assert opened.latest_run is not None
    assert (opened.run_count, opened.latest_run.is_unseen_failure) == (25, True)
    seen = await _edit(task.id, seen_run_id="run-24")
    assert seen.latest_run is not None
    assert not seen.latest_run.is_unseen_failure


# ---- what a task can't be ----


async def test_tasks_never_wait_for_each_other_in_a_circle(db: AsyncEngine) -> None:
    a = await _make(title="a", assignee="gaia")
    b = await _make(title="b", assignee="gaia", triggers=[{"kind": "task", "after_task_id": a.id}])
    c = await _make(title="c", assignee="gaia", triggers=[{"kind": "task", "after_task_id": b.id}])
    for after in (a.id, b.id, c.id):
        follow = _TRIGGER.validate_python({"kind": "task", "after_task_id": after})
        with pytest.raises(AppError, match="wait for each other"):
            await writing.add_trigger(ME, a.id, follow, KOLKATA)
    assert (await reading.get_task(ME, a.id)).triggers == []


@pytest.mark.parametrize(
    ("fields", "said"),
    [
        ({"is_reminder": True}, "A reminder needs a time"),
        ({"is_reminder": True, "assignee": "gaia", "due": {"on": "2027-01-01"}}, "reminder"),
        ({"triggers": [{"kind": "at", "run_at": "2027-01-01T00:00:00Z"}]}, "needs GAIA"),
        (
            {"assignee": "gaia", "triggers": [{"kind": "at", "run_at": "2020-01-01T00:00:00Z"}]},
            "passed",
        ),
        ({"assignee": "gaia", "app_ids": ["not_an_app"]}, "No app called not_an_app"),
    ],
)
async def test_a_task_that_makes_no_sense_is_refused_whole(
    db: AsyncEngine, fields: dict[str, object], said: str
) -> None:
    with pytest.raises(AppError, match=said) as refused:
        await _make(ME, **fields)
    assert refused.value.status_code == 422
    assert await _listed() == {}


async def test_a_chat_app_chosen_for_a_task_told_in_the_brief_is_let_go(db: AsyncEngine) -> None:
    """Regression: the form keeps the app while you switch to the brief, and saving it failed."""
    task = await _make(assignee="gaia", delivery="brief", delivery_channel="telegram")
    assert (task.delivery, task.delivery_channel) == (TaskDelivery.BRIEF, None)


async def test_nobody_reaches_another_persons_task(db: AsyncEngine) -> None:
    theirs = await _make(OTHER, title="Private", assignee="gaia")
    follow = _TRIGGER.validate_python({"kind": "task", "after_task_id": theirs.id})
    mine = await _make(assignee="gaia")
    for attempt in (
        reading.get_task(ME, theirs.id),
        reading.list_runs(ME, theirs.id),
        writing.delete_task(ME, theirs.id),
        writing.update_task(ME, theirs.id, TaskUpdateRequest(title="Mine"), KOLKATA),
        writing.create_task(ME, TaskCreateRequest(title="x", parent_id=theirs.id), KOLKATA),
        writing.add_trigger(ME, mine.id, follow, KOLKATA),
    ):
        with pytest.raises(AppError) as refused:
            await attempt
        assert refused.value.status_code == 404


async def test_deleting_a_task_takes_everything_under_it(db: AsyncEngine) -> None:
    parent = await _make(
        assignee="gaia",
        checklist=["x"],
        app_ids=["gmail"],
        triggers=[{"kind": "schedule", "cron": "0 8 * * *"}],
    )
    await _make(parent_id=parent.id)
    await writing.delete_task(ME, parent.id)
    async with db.connect() as connection:
        for row in (TaskRow, TaskTriggerRow, TaskChecklistItemRow, TaskAppRow):
            assert await connection.scalar(select(func.count()).select_from(row)) == 0


def _task_row(task_id: str, **columns: object) -> dict[str, object]:
    return {"id": task_id, "user_id": ME, "assignee": "gaia", "title": task_id, **columns}


@pytest.mark.parametrize(
    ("columns", "constraint"),
    [
        ({"parent_id": "child"}, "tasks_parent_id_user_id_parent_level_fkey"),
        ({"due_time": time(9, 0)}, "tasks_due_whole_check"),
        ({"pause_reason": "user_dormant"}, "tasks_pause_reason_only_while_paused_check"),
        ({"is_reminder": True}, "tasks_user_only_columns_check"),
        ({"assignee": "user", "waiting_on": "time"}, "tasks_gaia_only_columns_check"),
        (
            {"completed_at": datetime.now(UTC), "waiting_on": "time"},
            "tasks_done_waits_on_nothing_check",
        ),
        (
            {"delivery": "brief", "delivery_channel": "slack"},
            "tasks_delivery_channel_only_now_check",
        ),
        ({"title": "x" * 201}, "tasks_title_length_check"),
    ],
)
async def test_the_database_itself_refuses_a_broken_task(
    db: AsyncEngine, columns: dict[str, object], constraint: str
) -> None:
    async with db.begin() as connection:
        await connection.execute(insert(TaskRow).values(_task_row("root")))
        await connection.execute(insert(TaskRow).values(_task_row("child", parent_id="root")))
    with pytest.raises(IntegrityError, match=constraint):
        async with db.begin() as connection:
            await connection.execute(insert(TaskRow).values(_task_row("bad", **columns)))


@pytest.mark.parametrize(
    ("columns", "constraint"),
    [
        ({"kind": "schedule"}, "task_triggers_cron_kind_check"),
        (
            {"kind": "at", "run_at": datetime.now(UTC), "cron": "0 9 * * *"},
            "task_triggers_cron_kind_check",
        ),
        (
            {"kind": "schedule", "cron": "0 9 * * *", "gate": {}},
            "task_triggers_filters_need_a_payload_check",
        ),
        ({"kind": "task", "after_task_id": "root"}, "task_triggers_not_after_itself_check"),
    ],
)
async def test_the_database_itself_refuses_a_broken_trigger(
    db: AsyncEngine, columns: dict[str, object], constraint: str
) -> None:
    async with db.begin() as connection:
        await connection.execute(insert(TaskRow).values(_task_row("root")))
    with pytest.raises(IntegrityError, match=constraint):
        await _raw_trigger(db, "bad", "root", **columns)


async def test_two_triggers_firing_together_start_one_run(db: AsyncEngine) -> None:
    task = await _make(assignee="gaia")
    live = {
        "task_id": task.id,
        "user_id": ME,
        "cause": "schedule",
        "started_at": datetime.now(UTC),
        "lease_expires_at": datetime.now(UTC),
    }
    async with db.begin() as connection:
        await connection.execute(insert(TaskRunRow).values(id="one", **live))
    assert (await reading.get_task(ME, task.id)).state is TaskState.RUNNING
    with pytest.raises(IntegrityError, match="uq_task_runs_one_live"):
        async with db.begin() as connection:
            await connection.execute(insert(TaskRunRow).values(id="two", **live))


async def test_a_watch_that_cannot_see_asks_for_help(db: AsyncEngine) -> None:
    task = await _make(assignee="gaia")
    await _raw_trigger(db, "w", task.id, kind="watch")
    async with db.begin() as connection:
        await connection.execute(
            insert(TaskWatchRow).values(
                trigger_id="w",
                sentence="Tell me when it merges",
                template="state",
                source={"rung": "connector", "integration_id": "github", "label": "PR #482"},
                condition={},
                every_minutes=15,
                blind_reason="signed_out",
                blind_since=datetime.now(UTC) - timedelta(hours=2),
            )
        )
    opened = await reading.get_task(ME, task.id)
    assert (opened.state, opened.needs) == (TaskState.WAITING, TaskNeed.BLIND)
    assert opened.triggers[0].set_by is TriggerSetter.USER
    assert opened.assignee is TaskAssignee.GAIA
    assert opened.created_at.date() >= date(2026, 1, 1)
