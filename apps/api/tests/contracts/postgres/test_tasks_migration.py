"""The move to tasks on real Postgres: awkward todos, workflows and reminders, the task each becomes, and the way back."""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from datetime import UTC, date, datetime, time, timedelta
from importlib import import_module
from urllib.parse import urlsplit, urlunsplit

from alembic import command
import asyncpg
import pytest
from sqlalchemy import Connection, column, insert, inspect, table as lightweight_table, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from tests.helpers import create_test_engine, worker_database_url

from app.db.schema_migrations import CONNECTION_ATTRIBUTE, alembic_config
from app.db.tables.rollback_log import LOG_CHANGE, MONGO_DOCUMENT_ID

fill = import_module("app.db.migrations.versions.0042_fill_tasks")

BEFORE = "0040_llm_call_profile"
LA = "6812f0b3c9a14e2b7d5a9b01"
CALL_1 = "6812f0b3c9a14e2b7d5a9c01"
CALL_2 = "6812f0b3c9a14e2b7d5a9c02"
#: A reminder that rang once, as the old tables kept it.
RANG = f"{99:024x}"
INDIA = "6812f0b3c9a14e2b7d5a9b02"
MARS = "6812f0b3c9a14e2b7d5a9b03"
MADE = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)
GATE = {
    "kind": "authored",
    "condition": "It has an invoice",
    "author": "user",
    "enabled": True,
}


def _oid(number: int) -> str:
    return f"{number:024x}"


def _to(connection: Connection, revision: str) -> None:
    """Take the database up or down to a revision, whichever way it lies."""
    config = alembic_config()
    config.attributes[CONNECTION_ATTRIBUTE] = connection
    is_back = revision == BEFORE and "task_runs" in _tables(connection)
    (command.downgrade if is_back else command.upgrade)(config, revision)


def _tables(connection: Connection) -> set[str]:
    found = connection.execute(text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'"))
    return set(found.scalars())


async def _upgrade(engine: AsyncEngine, revision: str = "head") -> None:
    async with engine.begin() as connection:
        await connection.run_sync(_to, revision)


async def _run_each(engine: AsyncEngine, statements: tuple[str, ...]) -> None:
    async with engine.begin() as connection:
        for statement in statements:
            await connection.execute(text(statement))


async def _put(connection: AsyncConnection, table: str, values: Mapping[str, object]) -> None:
    """Insert one row of a table as it was before tasks, whose class is gone."""
    columns = await connection.run_sync(lambda sync: inspect(sync).get_columns(table))
    old = lightweight_table(table, *(column(c["name"], c["type"]) for c in columns))
    await connection.execute(insert(old).values(dict(values)))


async def _rows(engine: AsyncEngine, statement: str) -> list[tuple[object, ...]]:
    async with engine.connect() as connection:
        return [tuple(row) for row in await connection.execute(text(statement))]


async def _task(engine: AsyncEngine, task_id: str) -> dict[str, object] | None:
    async with engine.connect() as connection:
        found = await connection.execute(
            text("SELECT * FROM tasks WHERE id = :id"), {"id": task_id}
        )
        row = found.mappings().first()
        return None if row is None else dict(row)


async def _triggers(engine: AsyncEngine, task_id: str) -> list[dict[str, object]]:
    async with engine.connect() as connection:
        found = await connection.execute(
            text("SELECT * FROM task_triggers WHERE task_id = :id ORDER BY kind, id"),
            {"id": task_id},
        )
        return [dict(row) for row in found.mappings()]


async def _todo(connection: AsyncConnection, number: int, **columns: object) -> str:
    values = {
        "id": _oid(number),
        "user_id": LA,
        "title": f"todo {number}",
        "created_at": MADE,
        "updated_at": MADE,
        **columns,
    }
    await _put(connection, "todos", values)
    return _oid(number)


async def _workflow(connection: AsyncConnection, workflow_id: str, **columns: object) -> str:
    values = {
        "id": workflow_id,
        "user_id": LA,
        "title": workflow_id,
        "prompt": "Do it",
        "trigger_type": "manual",
        "delivery": "now",
        "created_at": MADE,
        "updated_at": MADE,
        **columns,
    }
    await _put(connection, "workflows", values)
    return workflow_id


async def _run(
    connection: AsyncConnection, run_id: str, workflow_id: str, **columns: object
) -> None:
    values = {
        "execution_id": run_id,
        "workflow_id": workflow_id,
        "user_id": LA,
        "status": "success",
        "started_at": MADE,
        "completed_at": MADE,
        **columns,
    }
    await _put(connection, "workflow_executions", values)


async def _admin(url: str, *statements: str) -> None:
    connection = await asyncpg.connect(urlunsplit(urlsplit(url)._replace(path="/postgres")))
    try:
        for statement in statements:
            await connection.execute(statement)
    finally:
        await connection.close()


@pytest.fixture(scope="module")
def made_templates() -> set[str]:
    """Hold the databases this module has migrated to BEFORE, so each is made once."""
    return set()


@pytest.fixture
async def db(made_templates: set[str]) -> AsyncIterator[AsyncEngine]:
    """Return a database as it stood before tasks, with three users and the apps they use."""
    template, copy = worker_database_url("before_tasks"), worker_database_url("to_tasks")
    source, target = (urlsplit(url).path.lstrip("/") for url in (template, copy))
    if template not in made_templates:
        await _admin(
            template,
            f'DROP DATABASE IF EXISTS "{source}" WITH (FORCE)',
            f'CREATE DATABASE "{source}"',
        )
        engine = create_test_engine(template, pooled=False)
        await _upgrade(engine, BEFORE)
        zones = {LA: "America/Los_Angeles", INDIA: "Asia/Kolkata", MARS: "Mars/Olympus_Mons"}
        async with engine.begin() as connection:
            for user, zone in zones.items():
                await _put(
                    connection,
                    "users",
                    {"id": user, "email": f"{user}@example.com", "name": user, "timezone": zone},
                )
            for app in ("gmail", "googlecalendar"):
                await _put(
                    connection,
                    "integrations",
                    {
                        "integration_id": app,
                        "name": app,
                        "description": "",
                        "category": "test",
                        "source": "platform",
                        "managed_by": "composio",
                    },
                )
        await engine.dispose()
        made_templates.add(template)
    await _admin(
        template,
        f'DROP DATABASE IF EXISTS "{target}" WITH (FORCE)',
        f'CREATE DATABASE "{target}" TEMPLATE "{source}"',
    )
    engine = create_test_engine(copy, pooled=False)
    yield engine
    await engine.dispose()
    await _admin(template, f'DROP DATABASE "{target}" WITH (FORCE)')


@pytest.mark.parametrize(
    ("owner", "stored", "zone", "due_on", "due_time"),
    [
        pytest.param(
            LA,
            datetime(2026, 12, 25, 8, 0, tzinfo=UTC),
            "America/Los_Angeles",
            date(2026, 12, 25),
            None,
            id="local midnight is the day alone",
        ),
        pytest.param(
            LA,
            datetime(2026, 12, 25, 0, 0, tzinfo=UTC),
            None,
            date(2026, 12, 25),
            None,
            id="a zoneless UTC midnight stays its own day west of Greenwich",
        ),
        pytest.param(
            LA,
            datetime(2026, 12, 26, 7, 59, 59, 999000, tzinfo=UTC),
            "America/Los_Angeles",
            date(2026, 12, 25),
            None,
            id="the last second of a day is the day alone",
        ),
        pytest.param(
            INDIA,
            datetime(2026, 12, 25, 11, 30, tzinfo=UTC),
            None,
            date(2026, 12, 25),
            time(17, 0),
            id="a zoneless time is read on its user's clock",
        ),
        pytest.param(
            MARS,
            datetime(2026, 12, 25, 11, 30, tzinfo=UTC),
            None,
            date(2026, 12, 25),
            time(11, 30),
            id="a zone Postgres does not know falls back to UTC",
        ),
    ],
)
async def test_a_due_date_becomes_the_day_and_time_the_user_meant(
    db: AsyncEngine,
    owner: str,
    stored: datetime,
    zone: str | None,
    due_on: date,
    due_time: time | None,
) -> None:
    async with db.begin() as connection:
        todo = await _todo(connection, 1, user_id=owner, due_date=stored, due_date_timezone=zone)
    await _upgrade(db)
    task = await _task(db, todo)
    assert task is not None
    assert (task["due_on"], task["due_time"]) == (due_on, due_time)
    if due_time is not None:
        assert task["due_at"] == stored


async def test_your_todo_keeps_everything_you_wrote_and_rings_no_one(db: AsyncEngine) -> None:
    async with db.begin() as connection:
        todo = await _todo(
            connection,
            1,
            description="Bring the old one",
            priority="high",
            labels=["home", "onboarding"],
            due_date=datetime(2026, 1, 5, 17, 0, tzinfo=UTC),
        )
        for position, title in ((0, "first"), (4, "second"), (9, "third")):
            await _put(
                connection,
                "todo_subtasks",
                dict(
                    todo_id=todo, id=title, position=position, title=title, completed=position == 4
                ),
            )
    await _upgrade(db)
    task = await _task(db, todo)
    assert task is not None
    assert (task["assignee"], task["body"], task["priority"]) == (
        "user",
        "Bring the old one",
        "high",
    )
    # An old due date must not go off the moment reminders move to tasks.
    assert task["delivery"] == "brief"
    async with db.connect() as connection:
        items = await connection.execute(
            text("SELECT id, position, completed FROM task_checklist ORDER BY position")
        )
        assert [tuple(row) for row in items] == [
            ("first", 0, False),
            ("second", 1, True),
            ("third", 2, False),
        ]


@pytest.mark.parametrize(
    ("recurrence", "cron"),
    [
        ("daily", "15 22 * * *"),
        ("weekly", "15 22 * * 2"),
        ("every_4h", "15 2-23/4 * * *"),
        ("every_1h", "15 * * * *"),
        ("0 8 * * 1-5", "0 8 * * 1-5"),
    ],
)
async def test_a_repeat_becomes_the_cron_it_meant(
    db: AsyncEngine, recurrence: str, cron: str
) -> None:
    # 22:15 on Tuesday 2026-12-22 in Kolkata.
    due = datetime(2026, 12, 22, 16, 45, tzinfo=UTC)
    async with db.begin() as connection:
        todo = await _todo(
            connection,
            1,
            user_id=INDIA,
            labels=["gaia-tracked"],
            recurrence=recurrence,
            scheduled_at=due,
        )
    await _upgrade(db)
    (trigger,) = await _triggers(db, todo)
    assert (trigger["kind"], trigger["cron"], trigger["set_by"]) == ("schedule", cron, "user")
    assert trigger["next_fire_at"] == due
    assert trigger["timezone"] is None


async def test_gaias_own_check_is_told_apart_from_a_start_you_chose(db: AsyncEngine) -> None:
    due = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
    async with db.begin() as connection:
        waiting = await _todo(
            connection, 1, labels=["gaia-tracked"], scheduled_at=due, waiting_on="time"
        )
        chosen = await _todo(connection, 2, labels=["gaia-tracked"], scheduled_at=due)
        paused = await _todo(
            connection,
            3,
            labels=["gaia-tracked"],
            scheduled_at=due,
            pause_reason="subscription_lapsed",
        )
    await _upgrade(db)
    assert [t["set_by"] for t in await _triggers(db, waiting)] == ["gaia"]
    assert [t["set_by"] for t in await _triggers(db, chosen)] == ["user"]
    (held,) = await _triggers(db, paused)
    assert (held["run_at"], held["next_fire_at"]) == (due, None)
    task = await _task(db, paused)
    assert task is not None
    assert task["paused_at"] == MADE


async def test_a_mail_thread_keeps_its_watches_until_it_is_done(db: AsyncEngine) -> None:
    async with db.begin() as connection:
        desk = await _todo(connection, 1, labels=["gaia-tracked"])
        for number, done in ((2, False), (3, True)):
            todo = await _todo(
                connection,
                number,
                labels=["gaia-tracked", "needs-reply", "waiting-for-reply"],
                parent_todo_id=desk,
                external_ref_source="gmail_thread",
                external_ref_id="thread-1",
                completed=done,
                completed_at=MADE if done else None,
            )
            for name in ("gmail_new_message", "gmail_email_sent", "integration_connected"):
                await _put(
                    connection,
                    "todo_trigger_subscriptions",
                    dict(
                        todo_id=todo,
                        id=f"{number}-{name}",
                        trigger_name=name,
                        action="execute",
                        resolution="account",
                        conditions=[
                            {"field_name": "thread_id", "operator": "equals", "value": "thread-1"}
                        ],
                    ),
                )
    await _upgrade(db)
    task = await _task(db, _oid(2))
    assert task is not None
    assert (task["parent_id"], task["flags"]) == (desk, ["needs_reply", "waiting_for_reply"])
    watches = await _triggers(db, _oid(2))
    assert [w["id"] for w in watches] == [
        "2-gmail_email_sent",
        "2-gmail_new_message",
        "2-integration_connected",
    ]
    assert [w["integration_id"] for w in watches] == ["gmail", "gmail", None]
    assert watches[0]["conditions"] == [
        {"field_name": "thread_id", "operator": "equals", "value": "thread-1"}
    ]
    assert await _triggers(db, _oid(3)) == []


async def test_a_workflow_keeps_its_switch_its_schedule_and_its_limit(db: AsyncEngine) -> None:
    due = datetime(2026, 12, 23, 16, 0, tzinfo=UTC)
    async with db.begin() as connection:
        await _workflow(
            connection,
            "wf_on",
            trigger_type="schedule",
            trigger_cron_expression="0 8 * * 1-5",
            trigger_timezone="America/Los_Angeles",
            trigger_next_run=due,
            max_occurrences=10,
            occurrence_count=3,
            icon="AlarmClockIcon",
            icon_color="#EEBE0C",
            integration_ids=["gmail", "gone_app", "googlecalendar", "gmail"],
        )
        await _workflow(
            connection,
            "wf_off",
            trigger_type="integration",
            trigger_name="gmail_new_message",
            trigger_data={"trigger_name": "gmail_new_message"},
            gate=GATE,
            activated=False,
            deactivated_reason="user_dormant",
        )
        await _workflow(connection, "wf_manual", activated=False)
    await _upgrade(db)
    (schedule,) = await _triggers(db, "wf_on")
    assert (schedule["cron"], schedule["timezone"], schedule["next_fire_at"]) == (
        "0 8 * * 1-5",
        "America/Los_Angeles",
        due,
    )
    assert (schedule["max_fires"], schedule["fire_count"]) == (10, 3)
    task = await _task(db, "wf_on")
    assert task is not None
    assert (task["icon_color"], task["body"], task["paused_at"]) == ("#eebe0c", "Do it", None)
    async with db.connect() as connection:
        apps = await connection.execute(
            text("SELECT integration_id FROM task_apps WHERE task_id = 'wf_on' ORDER BY position")
        )
        assert list(apps.scalars()) == ["gmail", "googlecalendar"]
    (event,) = await _triggers(db, "wf_off")
    assert (event["kind"], event["gate"]) == ("event", GATE)
    off = await _task(db, "wf_off")
    assert off is not None
    assert (off["paused_at"], off["pause_reason"]) == (MADE, "user_dormant")
    assert await _triggers(db, "wf_manual") == []


async def test_a_reopened_todo_forgets_who_had_finished_it(db: AsyncEngine) -> None:
    async with db.begin() as connection:
        todo = await _todo(connection, 1, completed=False, completed_by="user")
    await _upgrade(db)
    task = await _task(db, todo)
    assert task is not None
    assert (task["completed_at"], task["completed_by"]) == (None, None)


async def test_a_todos_generated_workflow_moves_only_if_it_ran_and_under_a_real_parent(
    db: AsyncEngine,
) -> None:
    async with db.begin() as connection:
        parent = await _todo(connection, 1)
        child = await _todo(connection, 2, parent_todo_id=parent)
        for name, source in (("wf_ran", child), ("wf_never", parent)):
            await _workflow(
                connection,
                name,
                source_todo_id=source,
                created_via="todo_requested",
                activated=False,
            )
        await _run(connection, "run-1", "wf_ran")
    await _upgrade(db)
    ran = await _task(db, "wf_ran")
    assert ran is not None
    # A subtask holds none, so the copy made from one goes beside it.
    assert ran["parent_id"] == parent
    assert await _task(db, "wf_never") is None


async def test_runs_move_and_only_the_newest_may_still_be_running(db: AsyncEngine) -> None:
    later = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
    async with db.begin() as connection:
        await _workflow(connection, "wf_1")
        live: dict[str, object] = {"status": "running", "completed_at": None}
        await _run(connection, "dead", "wf_1", **live)
        await _run(connection, "live", "wf_1", **live, started_at=later)
        await _run(connection, "early", "wf_1", trigger_type="todo_trigger")
    await _upgrade(db)
    async with db.connect() as connection:
        runs = await connection.execute(
            text("SELECT id, status, end_reason, cause FROM task_runs ORDER BY id")
        )
        assert [tuple(row) for row in runs] == [
            ("dead", "failed", "interrupted", "manual"),
            ("early", "success", None, "event"),
            ("live", "running", None, "manual"),
        ]
    task = await _task(db, "wf_1")
    assert task is not None
    assert task["seen_run_id"] == "live"


async def test_published_and_gaias_own_workflows_become_templates(db: AsyncEngine) -> None:
    async with db.begin() as connection:
        await _workflow(
            connection,
            "wf_explore",
            user_id=None,
            is_explore=True,
            activated=False,
            description="Your week, planned",
            trigger_type="schedule",
            trigger_cron_expression="0 18 * * 0",
            use_case_categories=["productivity"],
            integration_ids=["googlecalendar"],
        )
        await _workflow(connection, "wf_shared", is_public=True, slug="weekly-plan")
    await _upgrade(db)
    assert await _task(db, "wf_explore") is None
    assert await _task(db, "wf_shared") is not None
    async with db.connect() as connection:
        rows = await connection.execute(
            text("SELECT id, user_id, slug, is_featured, trigger FROM task_templates ORDER BY id")
        )
        assert [tuple(row) for row in rows] == [
            ("wf_explore", None, None, True, {"kind": "schedule", "cron": "0 18 * * 0"}),
            ("wf_shared", LA, "weekly-plan", False, None),
        ]


async def test_a_reminder_becomes_your_todo_with_a_bell(db: AsyncEngine) -> None:
    due = datetime(2026, 12, 25, 3, 30, tzinfo=UTC)
    said = {"title": "Take vitamin D", "body": "With food"}
    async with db.begin() as connection:
        for number, columns in (
            (1, {"scheduled_at": due}),
            (2, {"scheduled_at": due, "repeat": "0 9 * * *", "status": "scheduled"}),
            (3, {"repeat": "0 9 * * *", "status": "paused", "pause_reason": "invalid_schedule"}),
            (4, {"scheduled_at": MADE, "status": "completed"}),
            (5, {"scheduled_at": due, "status": "cancelled"}),
            # The end nobody asked for, worked out as the row was made, and one the user chose.
            (6, {"repeat": "0 9 * * *", "stop_after": MADE + timedelta(days=180, microseconds=7)}),
            (7, {"repeat": "0 9 * * *", "stop_after": MADE + timedelta(days=180)}),
        ):
            await _put(
                connection,
                "reminders",
                {
                    "id": _oid(number),
                    "user_id": INDIA,
                    "payload": said,
                    "created_at": MADE,
                    "updated_at": MADE,
                    **columns,
                },
            )
    await _upgrade(db)
    once = await _task(db, _oid(1))
    assert once is not None
    assert (once["title"], once["body"], once["is_reminder"]) == (
        "Take vitamin D",
        "With food",
        True,
    )
    assert (once["due_on"], once["due_time"], once["due_at"]) == (
        date(2026, 12, 25),
        time(9, 0),
        due,
    )
    (daily,) = await _triggers(db, _oid(2))
    assert (daily["cron"], daily["next_fire_at"]) == ("0 9 * * *", due)
    (off,) = await _triggers(db, _oid(3))
    assert off["next_fire_at"] is None
    done = await _task(db, _oid(4))
    assert done is not None
    assert (done["completed_at"], done["reminded_at"]) == (MADE, MADE)
    assert await _task(db, _oid(5)) is None
    (never_ends,) = await _triggers(db, _oid(6))
    (ends,) = await _triggers(db, _oid(7))
    assert (never_ends["expires_at"], ends["expires_at"]) == (None, MADE + timedelta(days=180))


async def test_whose_words_a_workflow_stood_on_go_with_it(db: AsyncEngine) -> None:
    """One GAIA only renamed stands on the description they wrote; one whose writer is unknown on nothing."""
    async with db.begin() as connection:
        await _workflow(connection, "wf_theirs", worded_through_seq=None)
        for workflow_id, said in (("wf_renamed", " Mail me the news "), ("wf_bare", " ")):
            await _workflow(
                connection,
                workflow_id,
                worded_through_seq=None,
                titled_by_gaia=True,
                description=said,
            )
        await _workflow(
            connection, "wf_gaias", worded_through_seq=4, titled_by_gaia=True, description="GAIA's"
        )
    await _upgrade(db)
    stands_on = {}
    for workflow_id in ("wf_theirs", "wf_renamed", "wf_bare", "wf_gaias"):
        task = await _task(db, workflow_id)
        assert task is not None
        stands_on[workflow_id] = (task["worded_through_seq"], task["title_they_wrote"])
    assert stands_on == {
        "wf_theirs": (None, None),
        "wf_renamed": (0, "Mail me the news"),
        "wf_bare": (0, None),
        "wf_gaias": (4, None),
    }


async def test_a_title_too_long_for_a_row_is_kept_whole_in_the_body(db: AsyncEngine) -> None:
    title = "word " * 60
    async with db.begin() as connection:
        await _workflow(connection, "wf_long", title=title)
    await _upgrade(db)
    task = await _task(db, "wf_long")
    assert task is not None
    assert task["title"] == title[:200]
    assert task["body"] == f"{title}\n\nDo it"


async def test_a_move_that_loses_anything_changes_nothing(db: AsyncEngine) -> None:
    async with db.begin() as connection:
        todo = await _todo(connection, 1)
        await _workflow(connection, "wf_1")
    without_workflows = tuple(s for s in fill._FILL if s != fill._WORKFLOWS)
    await _upgrade(db, "0041_tasks")
    with pytest.raises(DBAPIError, match="workflows not moved: 1"):
        await _run_each(db, without_workflows)
    assert await _task(db, todo) is None


async def test_each_task_goes_on_in_the_chat_it_already_had(db: AsyncEngine) -> None:
    chat = (
        "INSERT INTO conversations (conversation_id, user_id, source, system_purpose, todo_id,"
        " workflow_id, activity_at) SELECT :id, user_id, :source, :purpose, :todo, :workflow, :at"
        " FROM workflows LIMIT 1"
    )
    old, new = datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 12, 1, tzinfo=UTC)
    async with db.begin() as connection:
        await _workflow(connection, "wf_1")
        todo = await _todo(connection, 1, labels=["gaia-tracked"])
        for values in (
            {"id": "old", "workflow": "wf_1", "todo": None, "at": old},
            {"id": "new", "workflow": "wf_1", "todo": None, "at": new},
            {"id": "own", "workflow": None, "todo": todo, "at": old},
        ):
            is_workflows = values["todo"] is None
            await connection.execute(
                text(chat),
                {
                    **values,
                    "source": "workflow_system" if is_workflows else "background",
                    "purpose": "workflow_execution" if is_workflows else None,
                },
            )
    await _upgrade(db)
    async with db.connect() as connection:
        chats = await connection.execute(
            text("SELECT conversation_id, task_id FROM conversations ORDER BY conversation_id")
        )
        assert [tuple(row) for row in chats] == [("new", "wf_1"), ("old", None), ("own", todo)]


async def _chat(connection: AsyncConnection, chat_id: str, **columns: object) -> str:
    await _put(
        connection,
        "conversations",
        {"conversation_id": chat_id, "user_id": LA, "source": "background", **columns},
    )
    return chat_id


async def _everything_that_names_one(connection: AsyncConnection) -> tuple[str, str]:
    """Store a to-do and a workflow, a copy that never ran, and a row of each kind that names them."""
    todo = await _todo(connection, 1, labels=["gaia-tracked"], canvas_content="# Rent")
    await _workflow(connection, "wf_1")
    await _workflow(
        connection, "wf_copy", source_todo_id=todo, created_via="todo_requested", activated=False
    )
    await _run(connection, "run-1", "wf_1")
    await _chat(connection, "chat-todo", todo_id=todo)
    await _chat(connection, "chat-wf", workflow_id="wf_1", system_purpose="workflow_execution")
    for call, names in (
        (CALL_1, {"workflow_id": "wf_1", "workflow_execution_id": "run-1", "job": "workflow"}),
        (CALL_2, {"workflow_id": "wf_copy", "job": "chat"}),
    ):
        await _put(
            connection,
            "llm_calls",
            {
                "id": call,
                "user_id": LA,
                "agent_name": "executor",
                "background": False,
                "charge_to_budget": True,
                "model_requested": "m",
                "cost_source": "provider",
                "created_at": MADE,
                **names,
            },
        )
    await _put(
        connection,
        "reminders",
        {
            "id": RANG,
            "user_id": LA,
            "payload": {"title": "Call mum", "body": ""},
            "scheduled_at": MADE,
            "status": "completed",
            "created_at": MADE,
            "updated_at": MADE,
        },
    )
    for number, kind, names in (
        (1, "todo", {"request_todo_id": todo}),
        (2, "workflow_failed", {"request_workflow_id": "wf_1"}),
        (3, "dormant_todos", {}),
        (4, "integration_expired", {}),
        (5, "reminder", {"request_reminder_id": RANG}),
        (6, "todos_paused", {}),
    ):
        await _put(
            connection,
            "notifications",
            {
                "notification_id": f"n-{number}",
                "user_id": LA,
                "request_source": "background_job",
                "request_content": {"title": kind, "body": ""},
                "request_details": {"kind": kind},
                **names,
            },
        )
    for number, source, names in (
        (1, "todo", {"todo_id": todo}),
        (2, "workflow", {"workflow_id": "wf_1"}),
        (3, "workflow", {"workflow_id": "wf_copy"}),
    ):
        await _put(
            connection,
            "pending_brief_items",
            {
                "id": _oid(number),
                "user_id": LA,
                "source": source,
                "source_title": source,
                "conversation_id": "chat-todo",
                "text": "Done",
                "created_at": MADE,
                **names,
            },
        )
    for number, waiter, names in (
        (1, "todo", {"waiter_todo_id": todo}),
        (2, "workflow", {"waiter_workflow_id": "wf_1"}),
        (3, "chat", {"waiter_conversation_id": "chat-todo"}),
    ):
        await _put(
            connection,
            "waits",
            {
                "id": _oid(number),
                "user_id": LA,
                "condition": "integration_connected",
                "subject_integration_id": "gmail",
                "subject_name": "Gmail",
                "waiter": waiter,
                "created_at": MADE,
                **names,
            },
        )
    await _put(
        connection,
        "canvas_embeddings",
        {
            "todo_id": todo,
            "user_id": LA,
            "model": "m",
            "snippet": "Rent",
            "embedding": [0.5, 0.5],
        },
    )
    for approval, tool in (("ap_1", "create_drafted_workflow"), ("ap_2", "GMAIL_SEND_EMAIL")):
        await _put(
            connection,
            "approval_ledger",
            {
                "approval_id": approval,
                "conversation_id": "chat-todo",
                "user_id": LA,
                "fingerprint": approval,
                "tool_name": tool,
                "owner_run_type": "todo",
                "owner_id": todo,
            },
        )
    return todo, "wf_1"


async def test_what_named_a_todo_or_workflow_names_the_task_it_became(db: AsyncEngine) -> None:
    async with db.begin() as connection:
        todo, workflow = await _everything_that_names_one(connection)
    await _upgrade(db)
    assert await _rows(db, "SELECT id, task_id, task_run_id, job FROM llm_calls ORDER BY id") == [
        (CALL_1, workflow, "run-1", "task"),
        (CALL_2, None, None, "chat"),
    ]
    assert await _rows(
        db,
        "SELECT notification_id, request_task_id, request_details ->> 'kind' FROM notifications"
        " ORDER BY 1",
    ) == [
        ("n-1", todo, "task"),
        ("n-2", workflow, "task"),
        ("n-3", None, None),
        ("n-4", None, "integration_expired"),
        ("n-5", RANG, "reminder"),
        ("n-6", None, "tasks_paused"),
    ]
    assert await _rows(db, "SELECT source, task_id FROM pending_brief_items ORDER BY id") == [
        ("task", todo),
        ("task", workflow),
        ("task", None),
    ]
    assert await _rows(
        db, "SELECT waiter, waiter_task_id, waiter_conversation_id FROM waits ORDER BY id"
    ) == [("task", todo, None), ("task", workflow, None), ("chat", None, "chat-todo")]
    assert await _rows(db, "SELECT task_id, model, snippet FROM task_embeddings") == [
        (todo, "m", "Rent")
    ]
    # Nothing can carry out a workflow draft any more, so its question is taken back.
    assert await _rows(db, "SELECT approval_id, outcome FROM approval_ledger ORDER BY 1") == [
        ("ap_1", "withdrawn"),
        ("ap_2", None),
    ]


async def test_going_back_names_the_todos_and_workflows_again(db: AsyncEngine) -> None:
    async with db.begin() as connection:
        todo, workflow = await _everything_that_names_one(connection)
    await _upgrade(db)
    await _upgrade(db, BEFORE)
    assert await _rows(
        db, "SELECT conversation_id, todo_id, workflow_id FROM conversations ORDER BY 1"
    ) == [("chat-todo", todo, None), ("chat-wf", None, workflow)]
    assert await _rows(
        db, "SELECT id, workflow_id, workflow_execution_id, job FROM llm_calls ORDER BY 1"
    ) == [
        (CALL_1, workflow, "run-1", "todo"),
        (CALL_2, None, None, "chat"),
    ]
    assert await _rows(
        db,
        "SELECT notification_id, coalesce(request_todo_id, request_workflow_id, request_reminder_id),"
        " request_details ->> 'kind' FROM notifications ORDER BY 1",
    ) == [
        ("n-1", todo, "todo"),
        ("n-2", workflow, "workflow_completed"),
        ("n-3", None, None),
        ("n-4", None, "integration_expired"),
        ("n-5", RANG, "reminder"),
        ("n-6", None, "todos_paused"),
    ]
    assert await _rows(db, "SELECT waiter FROM waits ORDER BY id") == [
        ("todo",),
        ("workflow",),
        ("chat",),
    ]
    assert await _rows(db, "SELECT id FROM todos") == [(todo,)]
    assert await _rows(db, "SELECT id FROM workflows ORDER BY 1") == [("wf_1",), ("wf_copy",)]


_LOGGED = """
SELECT c.relname FROM pg_trigger t
JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_proc p ON p.oid = t.tgfoid
WHERE p.proname = :change ORDER BY 1
"""


async def test_writes_are_logged_for_mongo_only_on_the_side_that_can_go_back_to_it(
    db: AsyncEngine,
) -> None:
    async def logged() -> set[str]:
        async with db.connect() as connection:
            return set(await connection.scalars(text(_LOGGED), {"change": LOG_CHANGE}))

    assert await logged() == set(MONGO_DOCUMENT_ID)
    await _upgrade(db)
    assert await logged() == set()
    await _upgrade(db, BEFORE)
    assert await logged() == set(MONGO_DOCUMENT_ID)
    async with db.begin() as connection:
        todo = await _todo(connection, 1)
    assert (todo, "todos") in await _rows(db, "SELECT id, table_name FROM row_changes")


async def test_a_run_loses_what_it_said_of_its_playbook_and_keeps_what_it_did(
    db: AsyncEngine,
) -> None:
    """0033 there and back: calls that decided on a playbook are no part of how a task is done."""
    did = [{"tool_name": "GMAIL_FETCH_EMAILS"}, {"tool_name": "NOTION_ADD_PAGE"}]
    wrote = {"tool_name": "write_playbook"}
    runs = {
        "r1": ("heal", "heal", [did[0], {"tool_name": "read_playbook"}, did[1], wrote]),
        "r2": ("agent", "no_playbook", [wrote]),
        "r3": ("agent", "heal_attempts_exhausted", did),
    }
    step = {"tool": "GMAIL_FETCH_EMAILS"}
    playbooks = {
        "t1": step,
        "t2": {**step, "when": "$last_run.GMAIL_FETCH_EMAILS.id"},
        "t3": {"id": "who", "pick": {"$ask": "Whom?"}},
    }
    await _upgrade(db, "0048_no_sources_file")
    async with db.begin() as connection:
        for task in playbooks:
            await _put(
                connection, "tasks", {"id": task, "user_id": LA, "title": task, "assignee": "gaia"}
            )
        for run, (mode, reason, trace) in runs.items():
            values = {
                "id": run,
                "user_id": LA,
                "task_id": "t1",
                "cause": "schedule",
                "status": "success",
                "started_at": MADE,
                "completed_at": MADE,
                "run_mode": mode,
                "playbook_reason": reason,
                "trace": trace,
            }
            await _put(connection, "task_runs", values)

    await _upgrade(db)

    after = await _rows(
        db, "SELECT id, run_mode, playbook_reason, trace FROM task_runs ORDER BY id"
    )
    assert after == [
        ("r1", "agent", "playbook_broken", did),
        ("r2", "agent", "no_playbook", []),
        ("r3", "agent", "playbook_broken", did),
    ]
    async with db.begin() as connection:
        for task, body in playbooks.items():
            values = {
                "playbook_id": f"pb_{task}",
                "task_id": task,
                "user_id": LA,
                "task_hash": "h",
                "description": "d",
                "steps": [body],
                "created_at": MADE,
                "updated_at": MADE,
            }
            await _put(connection, "playbooks", values)
        await connection.run_sync(_back, "0048_no_sources_file")
    # What the release before cannot read is gone; its runs keep a reason it knows.
    assert await _rows(db, "SELECT task_id, heal_attempts FROM playbooks") == [("t1", 0)]
    assert await _rows(db, "SELECT DISTINCT playbook_reason FROM task_runs ORDER BY 1") == [
        ("heal",),
        ("no_playbook",),
    ]


def _back(connection: Connection, revision: str) -> None:
    config = alembic_config()
    config.attributes[CONNECTION_ATTRIBUTE] = connection
    command.downgrade(config, revision)
