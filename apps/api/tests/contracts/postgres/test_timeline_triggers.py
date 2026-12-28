"""The timeline trigger on real Postgres: every declared table, whatever it declares, writes what it promised.

Each table is tried on an empty copy of itself carrying its own trigger, so a table added later is
covered the moment it is declared. The tests at the end use the real tables, where owners, names
and cascades come from other rows.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from datetime import UTC, datetime
from enum import Enum
import json

from pydantic import BaseModel, Field
import pytest
from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Integer,
    Numeric,
    Table,
    Uuid,
    column as column_named,
    delete,
    insert,
    literal_column,
    table as table_named,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine
from sqlalchemy.pool import NullPool
from sqlalchemy.types import TypeDecorator, TypeEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.timeline import TIMELINE_SETTING, Kind, Result, Who, Why
import app.db.postgresql as postgresql_module
from app.db.repositories.reminders import reminder_repository
from app.db.repositories.timeline_entries import timeline_entries_repository
from app.db.repositories.todos import TodosRepository
from app.db.tables import Base
from app.db.tables.touch import SUSPEND_ROW_TRIGGERS
from app.db.timeline_context import caused_by
from app.db.timeline_rules import ANY_VALUE, Records, RecordsWork, Via, timeline_ddl
from app.db.unit_of_work import current_unit, unit_of_work
from app.models.reminder_models import ReminderDocument, ReminderUpdate, StaticReminderPayload
from app.models.timeline_models import Attempt, failed
from app.models.todo_models import TodoDocument
from shared.py.analytics.catalog.attribution import Actor, Attribution, EntrySurface, Trigger
from shared.py.analytics.context import AnalyticsContext, analytics_context

OWNER = "6812f0b3c9a14e2b7d5a9e01"
SCRATCH = "timeline_scratch"

Entry = Mapping[str, object]


class _Details(BaseModel):
    """What a change stores: each column before and after."""

    values: dict[str, dict[str, object]] = Field(default_factory=dict)


def _declared(form: type[Records | RecordsWork]) -> list[tuple[Table, Records | RecordsWork]]:
    declared: list[tuple[Table, Records | RecordsWork]] = []
    for mapper in Base.registry.mappers:
        table, rule = mapper.local_table, mapper.class_.timeline
        if isinstance(rule, form) and isinstance(table, Table) and isinstance(rule.owner, str):
            declared.append((table, rule))
    return sorted(declared, key=lambda pair: pair[0].name)


def _ids(value: object) -> str | None:
    return value.name if isinstance(value, Table) else ""


def _sql_type(kind: TypeEngine[object]) -> TypeEngine[object]:
    return kind.impl_instance if isinstance(kind, TypeDecorator) else kind


def _literal(table: Table, column: str, which: int) -> str:
    """Return the which-th SQL literal of the column's type; two of them always differ."""
    kind = _sql_type(table.columns[column].type)
    match kind:
        case JSONB():
            return f"""'{{"n": {which}}}'::jsonb"""
        case ARRAY():
            return f"ARRAY['{which}']::text[]"
        case Boolean():
            return "true" if which % 2 else "false"
        case Integer() | BigInteger() | Numeric():
            return str(which)
        case Date():
            return f"'2026-01-0{which}'::date"
        case Uuid():
            return f"'00000000-0000-4000-8000-00000000000{which}'::uuid"
        case DateTime():
            return f"'2026-01-0{which} 00:00+00'::timestamptz"
    return f"'v{which}'"


@pytest.fixture
async def bare(pg_engine: AsyncEngine, make_user: MakeUser) -> AsyncIterator[AsyncConnection]:
    """Return a connection outside the plan recorder, with OWNER in place; nothing on it is kept."""
    await make_user(OWNER)
    engine = postgresql_module.create_postgres_engine(
        pg_engine.url.render_as_string(hide_password=False), poolclass=NullPool
    )
    async with engine.connect() as connection:
        await connection.execute(text("DELETE FROM timeline_entries"))
        yield connection
        await connection.rollback()
    await engine.dispose()


async def _entries(connection: AsyncConnection) -> list[Entry]:
    rows = await connection.execute(text("SELECT * FROM timeline_entries ORDER BY id"))
    return [dict(row) for row in rows.mappings()]


async def _copy(connection: AsyncConnection, table: Table, rule: Records | RecordsWork) -> None:
    ddl = timeline_ddl(SCRATCH, rule)
    assert ddl is not None
    await connection.execute(text(f'CREATE TABLE {SCRATCH} AS TABLE "{table.name}" WITH NO DATA'))
    await connection.exec_driver_sql(ddl)


async def _insert(connection: AsyncConnection, values: Mapping[str, str]) -> None:
    literals = {name: literal_column(value) for name, value in values.items()}
    copy = table_named(SCRATCH, *(column_named(name) for name in values))
    await connection.execute(insert(copy).values(literals))


async def _set(connection: AsyncConnection, column: str, literal: str) -> None:
    copy = table_named(SCRATCH, column_named(column))
    await connection.execute(update(copy).values({column: literal_column(literal)}))


async def _empty(connection: AsyncConnection) -> None:
    await connection.execute(delete(table_named(SCRATCH)))


@pytest.mark.parametrize(("table", "rule"), _declared(Records), ids=_ids)
async def test_a_thing_is_told_when_it_is_made_changed_and_deleted(
    bare: AsyncConnection, table: Table, rule: Records
) -> None:
    await _copy(bare, table, rule)
    owner = str(rule.owner)
    watched = [*rule.changes, *rule.schedule]
    first = {
        name: _literal(table, name, 1)
        for name in dict.fromkeys([rule.id, *watched, *rule.mentions])
    }
    await _insert(bare, {**first, owner: f"'{OWNER}'"})
    created = (await _entries(bare))[-1]
    assert (created["what"], created["user_id"]) == (f"{rule.noun}.created", OWNER)
    assert (created["result"], created["who"]) == (Result.DONE, Who.SYSTEM)
    assert set(_values(created)) == set(watched)

    await bare.execute(
        text("SELECT set_config(:name, :value, true)"),
        {"name": TIMELINE_SETTING, "value": json.dumps({"who": "user", "cause": "message.sent:7"})},
    )
    for column in watched:
        await _set(bare, column, _literal(table, column, 2))
        changed = (await _entries(bare))[-1]
        assert changed["what"] == f"{rule.noun}.changed", column
        assert set(_values(changed)[column]) == {"from", "to"}
        assert (changed["who"], changed["cause"]) == (Who.USER, "message.sent:7")
    for column in rule.mentions:
        await _set(bare, column, _literal(table, column, 2))
        told = (await _entries(bare))[-1]["details"]
        assert told == {"changed": [column]}, "a mentioned column is named, never copied"

    before = len(await _entries(bare))
    for column in [*watched, *rule.mentions]:
        await _set(bare, column, f'"{column}"')
    assert len(await _entries(bare)) == before, "writing the same value again is no news"

    await _empty(bare)
    assert (await _entries(bare))[-1]["what"] == f"{rule.noun}.deleted"


def _values(entry: Entry) -> dict[str, dict[str, object]]:
    return _Details.model_validate(entry["details"]).values


def _plain(value: object) -> str:
    return str(value.value if isinstance(value, Enum) else value)


@pytest.mark.parametrize(("table", "rule"), _declared(RecordsWork), ids=_ids)
async def test_every_status_and_reason_of_an_attempt_reads_as_declared(
    bare: AsyncConnection, table: Table, rule: RecordsWork
) -> None:
    await _copy(bare, table, rule)
    base = {str(rule.owner): f"'{OWNER}'"}
    if rule.only is not None:
        base[rule.only[0]] = f"'{_plain(rule.only[1][0])}'"
    if rule.on is not None:
        base[rule.on] = "'thing'"

    for number, (state, result) in enumerate(rule.results.items()):
        await _empty(bare)
        base |= {name: f"'{_plain(state)}-{number}'" for name in rule.key}
        await _insert(bare, base)
        if (value := _plain(state)) == ANY_VALUE:
            await _set(bare, rule.state[0], _literal(table, rule.state[0], 1))
        elif value:
            await _set(bare, _state_column(table, rule, value), f"'{value}'")
        entry = (await _entries(bare))[-1]
        assert (entry["what"], entry["result"]) == (rule.what, result), value
        assert (entry["ended_at"] is None) is (result is Result.OPEN)
        if rule.may_take_seconds is None or result is not Result.OPEN:
            assert entry["ends_by"] is None, "only work that can die has a time to end by"
        else:
            assert entry["ends_by"] is not None

        for reason, why in rule.reasons.items() if result is not Result.OPEN else ():
            await _set(bare, str(rule.reason), f"'{_plain(reason)}'")
            assert (await _entries(bare))[-1]["why"] == why, reason
        if rule.reason is not None:
            await _set(bare, rule.reason, "NULL")

    assert len(await _entries(bare)) == len(rule.results), (
        "one attempt is one entry, however often it moves"
    )


def _state_column(table: Table, rule: RecordsWork, value: str) -> str:
    """Return the state column whose CHECK admits value."""
    for name in rule.state:
        for constraint in table.constraints:
            closed = constraint.info.get("closed_set")
            if closed is not None and closed.column == name and value in closed.values:
                return name
    raise AssertionError(f"no state column of {table.name} admits {value!r}")


def _acting(actor: Actor, trigger: Trigger) -> AnalyticsContext:
    return AnalyticsContext(
        attribution=Attribution(actor=actor, trigger=trigger, surface=EntrySurface.WEB)
    )


async def _told(engine: AsyncEngine, what: str) -> list[Entry]:
    async with engine.connect() as connection:
        rows = await connection.execute(
            text("SELECT * FROM timeline_entries WHERE what = :what ORDER BY id"), {"what": what}
        )
        return [dict(row) for row in rows.mappings()]


def _reminder(user_id: str) -> ReminderDocument:
    return ReminderDocument(
        id="66f000000000000000000001",
        user_id=user_id,
        scheduled_at=datetime(2030, 1, 1, tzinfo=UTC),
        payload=StaticReminderPayload(title="Pay rent", body="It is due"),
    )


@pytest.mark.parametrize(
    ("actor", "trigger", "who"),
    [
        (Actor.USER, Trigger.INTERACTIVE, Who.USER),
        (Actor.STAFF, Trigger.INTERACTIVE, Who.STAFF),
        (Actor.AGENT, Trigger.INTERACTIVE, Who.GAIA),
        (Actor.AGENT, Trigger.SCHEDULE, Who.GAIA),
        (Actor.AGENT, Trigger.WEBHOOK, Who.APP),
        (Actor.AGENT, Trigger.SYSTEM, Who.SYSTEM),
    ],
)
async def test_a_repository_write_says_who_acted_and_what_caused_it(
    pg_engine: AsyncEngine, make_user: MakeUser, actor: Actor, trigger: Trigger, who: Who
) -> None:
    await make_user(OWNER)
    with analytics_context(_acting(actor, trigger)), caused_by("message.answered:m1"):
        await reminder_repository.create(_reminder(OWNER))

    (entry,) = await _told(pg_engine, "reminder.created")
    assert (entry["who"], entry["cause"], entry["on_name"]) == (
        who,
        "message.answered:m1",
        "Pay rent",
    )


async def test_a_schedule_stepping_on_is_no_news_but_a_person_moving_it_is(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    await make_user(OWNER)
    reminder = await reminder_repository.create(_reminder(OWNER))

    async def move(to: datetime) -> None:
        await reminder_repository.update(reminder.id, ReminderUpdate(scheduled_at=to))

    with analytics_context(_acting(Actor.AGENT, Trigger.SYSTEM)):
        await move(datetime(2030, 1, 2, tzinfo=UTC))
    assert await _told(pg_engine, "reminder.changed") == []

    with analytics_context(_acting(Actor.USER, Trigger.INTERACTIVE)):
        await move(datetime(2030, 1, 3, tzinfo=UTC))
    (moved,) = await _told(pg_engine, "reminder.changed")
    assert "2030-01-03" in str(_values(moved)["scheduled_at"]["to"])


async def test_a_write_that_rolls_back_leaves_no_entry(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    await make_user(OWNER)

    @unit_of_work
    async def undone() -> None:
        await reminder_repository.create(_reminder(OWNER))
        current_unit().discard()

    await undone()
    assert await _told(pg_engine, "reminder.created") == []


async def test_deleting_a_thing_wipes_its_name_and_words_from_all_that_was_told_about_it(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    await make_user(OWNER)
    reminder = await reminder_repository.create(_reminder(OWNER))
    await reminder_repository.update(
        reminder.id, ReminderUpdate(scheduled_at=datetime(2030, 1, 2, tzinfo=UTC))
    )
    ran = Attempt(Kind.REMINDER_SENT, "r1", Who.SCHEDULE, on_id=reminder.id, on_name="Pay rent")
    await timeline_entries_repository.tell(
        OWNER, ran, failed(Why.SERVICE_REJECTED, "Pay rent could not be sent", code="130497")
    )
    async with pg_engine.begin() as connection:
        await connection.execute(text("DELETE FROM reminders"))
        rows = (
            await connection.execute(
                text("SELECT * FROM timeline_entries WHERE on_id = :id"), {"id": reminder.id}
            )
        ).mappings()
        left = [dict(row) for row in rows]

    assert {row["what"] for row in left} >= {
        "reminder.created",
        "reminder.sent",
        "reminder.deleted",
    }
    assert "Pay rent" not in str(left)
    (sent,) = [row for row in left if row["what"] == "reminder.sent"]
    assert (sent["why"], sent["details"]) == (Why.SERVICE_REJECTED, {"code": "130497"})


async def test_a_bulk_move_that_suspends_the_triggers_tells_nobody_anything(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    await make_user(OWNER)
    async with pg_engine.begin() as connection:
        await connection.execute(text(f"SET LOCAL {SUSPEND_ROW_TRIGGERS} = 'on'"))
        await connection.execute(
            text(
                "INSERT INTO notes (id, user_id, content, plaintext)"
                " SELECT lpad(n::text, 24, '0'), :owner, 'x', 'x' FROM generate_series(1, 50) AS n"
            ),
            {"owner": OWNER},
        )
    assert await _told(pg_engine, "note.created") == []


async def test_deleting_a_user_deletes_their_things_and_their_timeline(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    await make_user(OWNER)
    await reminder_repository.create(_reminder(OWNER))
    async with pg_engine.begin() as connection:
        await connection.execute(text("DELETE FROM users WHERE id = :id"), {"id": OWNER})
        left = await connection.scalar(text("SELECT count(*) FROM timeline_entries"))
    assert left == 0


async def test_a_step_is_told_to_the_owner_of_its_todo(
    pg_engine: AsyncEngine, make_user: MakeUser
) -> None:
    await make_user(OWNER)
    todo = await TodosRepository().create(
        TodoDocument(user_id=OWNER, title="Move house", created_at=datetime.now(UTC))
    )
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO todo_subtasks (todo_id, id, position, title, completed)"
                " VALUES (:todo, 's1', 0, 'Book the van', false)"
            ),
            {"todo": todo.id},
        )
    (entry,) = await _told(pg_engine, "todo_step.created")
    assert (entry["user_id"], entry["on_name"]) == (OWNER, "Book the van")


def test_every_borrowed_owner_and_name_reads_a_real_column() -> None:
    tables = Base.metadata.tables
    borrowed = [
        source
        for mapper in Base.registry.mappers
        if isinstance(rule := mapper.class_.timeline, Records | RecordsWork)
        for source in (rule.owner, rule.name)
        if isinstance(source, Via)
    ]
    assert borrowed
    for source in borrowed:
        columns = tables[source.table].columns
        assert source.key in columns
        assert source.take.partition(".")[0] in columns
