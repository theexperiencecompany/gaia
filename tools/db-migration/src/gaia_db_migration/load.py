"""Write rows into the target Postgres: clear, COPY, link, settle, validate, and reset sequences.

The target must already be at the Alembic head this build ships; the tool never migrates it.
Rows go in with COPY, one transaction per collection (its table and its child tables), so a
failed collection leaves nothing half-loaded. Foreign keys stay enforced throughout: a row that
names a missing row fails its COPY, which is the backstop behind the reference rules.
"""

from collections.abc import AsyncGenerator, Collection, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from enum import Enum
from typing import cast as type_cast

import asyncpg
from sqlalchemy import (
    Column,
    ForeignKeyConstraint,
    MetaData,
    Table,
    and_,
    any_,
    bindparam,
    cast,
    delete,
    exists,
    func,
    literal,
    select,
    text,
    update,
    values,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, REGCLASS, insert
from sqlalchemy.ext.asyncio import AsyncConnection
from sqlalchemy.sql.dml import Delete, Update
from sqlalchemy.sql.elements import Null
from sqlalchemy.types import Text

from app.db.postgresql import Base, postgres_json
from app.db.tables.columns import AwareDateTime
from app.db.tables.touch import SUSPEND_ROW_TRIGGERS
from gaia_db_migration.spec import Row

#: Every foreign key in the target, as (referencing table, referenced table).
FOREIGN_KEYS = text(
    "SELECT DISTINCT conrelid::regclass::text, confrelid::regclass::text "
    "FROM pg_constraint WHERE contype = 'f'"
)
OWNED_SEQUENCES = text(
    "SELECT c.relname, a.attname, pg_get_serial_sequence(c.relname, a.attname) "
    "FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
    "WHERE c.relname = ANY(:tables) AND a.attnum > 0 AND NOT a.attisdropped "
    "AND pg_get_serial_sequence(c.relname, a.attname) IS NOT NULL"
)
ALEMBIC_VERSION = text("SELECT version_num FROM alembic_version")


class TargetNotAtHeadError(RuntimeError):
    """The target's schema is not the revision this build's code reads."""


class UnownedRowsError(RuntimeError):
    """Rows the source no longer has, in a table whose rows other, unowned tables hang under."""


class Absent(Enum):
    """What settle_absent does with target rows whose key the source does not hold."""

    #: A first copy: the target holds rows the source lacks, so the copy refuses.
    REFUSE = "refuse"
    #: A catch-up: the source deleted them since the pre-copy, so they go, with their ON DELETE.
    DELETE = "delete"
    #: A catch-up of only the changed documents: every other row stays as it is.
    KEEP = "keep"


def table(name: str) -> Table:
    found = Base.metadata.tables[name]
    if not isinstance(found, Table):
        raise TypeError(f"{name} is not a table")
    return found


def row_key(target: Table) -> Column[object]:
    """Return the one column a table's rows are keyed by: its primary key, when it has one column."""
    (column,) = target.primary_key.columns
    return type_cast("Column[object]", column)


#: The key of the Mongo document a parent row was moved from, one value per document_key column.
DocumentKey = tuple[str, ...]


def document_key(target: Table) -> tuple[str, ...]:
    """Return the columns a parent row names its Mongo document by: the _id it kept, else its own key.

    A key that includes the owner lists user_id first, as row_changes records it.
    """
    if "id" in target.c:
        return ("id",)
    columns = [c.name for c in target.primary_key.columns]
    return tuple(sorted(columns, key=lambda name: name != "user_id"))


def loaded_columns(name: str) -> list[str]:
    """Return the columns a COPY may write: every column the database does not compute."""
    return [c.name for c in table(name).columns if c.computed is None]


def encode(value: object, is_json: bool) -> object:
    """Return a row value as asyncpg's COPY takes it for its column."""
    if isinstance(value, Null):
        return None
    if is_json:
        return None if value is None else postgres_json(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime) and value.tzinfo is None:
        # Mongo stores UTC; a naive datetime read from it is UTC.
        return value.replace(tzinfo=UTC)
    if isinstance(value, tuple):
        return list(value)
    return value


def row_problems(name: str, row: Row) -> list[str]:
    """Name each column a row would fail its COPY on: a NOT NULL it leaves null, a timestamp it holds as text.

    The checks the database makes on every row anyway, made first so one bad document is
    quarantined by name instead of failing the whole collection's COPY.
    """
    problems: list[str] = []
    for column in table(name).columns:
        if column.computed is not None:
            continue
        value = row.get(column.name)
        is_null = value is None or isinstance(value, Null)
        if column.name not in row:
            if not column.nullable and column.server_default is None:
                problems.append(f"{name}.{column.name}: NOT NULL, not set")
        elif is_null and not column.nullable:
            problems.append(f"{name}.{column.name}: NOT NULL, null")
        elif (
            not is_null
            and isinstance(column.type, AwareDateTime)
            and not isinstance(value, datetime)
        ):
            problems.append(f"{name}.{column.name}: a timestamp held as {type(value).__name__}")
    return problems


#: One COPY's column list and the records it carries.
CopyGroup = tuple[list[str], list[tuple[object, ...]]]


def record_groups(name: str, rows: Sequence[Row]) -> list[CopyGroup]:
    """Return the COPY column lists and records for rows, one group per set of defaults they leave.

    A column some rows leave out is NULL in those rows: the repository's mapping sets an
    optional group's columns only when the group is there. A column with a server default is
    named only in the COPY of the rows that set it, so Postgres fills the default in the rest.
    """
    named = {column for row in rows for column in row}
    unknown = named - set(loaded_columns(name))
    if unknown:
        raise ValueError(f"{name}: rows set columns the table does not have: {sorted(unknown)}")
    target = table(name)
    defaulted = {c for c in named if target.c[c].server_default is not None}
    json_columns = {c.name for c in target.columns if isinstance(c.type, JSONB)}
    by_defaults: dict[frozenset[str], list[Row]] = {}
    for row in rows:
        by_defaults.setdefault(frozenset(defaulted & row.keys()), []).append(row)
    groups: list[CopyGroup] = []
    for set_defaults, members in by_defaults.items():
        columns = sorted((named - defaulted) | set_defaults)
        out = [tuple(encode(row.get(c), c in json_columns) for c in columns) for row in members]
        groups.append((columns, out))
    return groups


async def head_of(connection: AsyncConnection) -> str | None:
    found = (await connection.execute(ALEMBIC_VERSION)).scalar()
    return None if found is None else str(found)


async def require_head(connection: AsyncConnection, head: str) -> None:
    found = await head_of(connection)
    if found != head:
        raise TargetNotAtHeadError(f"target is at {found!r}; this build needs {head!r}")


def kept_tables(
    references: Sequence[tuple[str, str]], owned: Collection[str], derived: Collection[str]
) -> set[str]:
    """Return the owned tables to upsert rather than truncate.

    One a table the transfer neither owns nor derives references, and, closed over, every owned
    table a kept one references: Postgres refuses to truncate a table a surviving table names.
    """
    kept = {
        referenced
        for referencing, referenced in references
        if referenced in owned and referencing not in owned and referencing not in derived
    }
    grown = True
    while grown:
        named = {b for a, b in references if a in kept and b in owned and b not in kept}
        grown = bool(named)
        kept.update(named)
    return kept


async def kept_in_target(
    connection: AsyncConnection, owned: Collection[str], derived: Collection[str]
) -> set[str]:
    """Return kept_tables over the target's own foreign keys."""
    rows = await connection.execute(FOREIGN_KEYS)
    return kept_tables([(str(a), str(b)) for a, b in rows], owned, derived)


async def truncate(connection: AsyncConnection, tables: Sequence[str]) -> None:
    if tables:
        await connection.execute(text(f"TRUNCATE {', '.join(table(t).name for t in tables)}"))


async def _driver(connection: AsyncConnection) -> asyncpg.Connection:
    raw = await connection.get_raw_connection()
    driver = raw.driver_connection
    if not isinstance(driver, asyncpg.Connection):
        raise TypeError(f"the target engine runs on {type(driver).__name__}, not asyncpg")
    return driver


async def copy(connection: AsyncConnection, name: str, rows: Sequence[Row]) -> None:
    if not rows:
        return
    driver = await _driver(connection)
    async with row_triggers_off(connection):
        for columns, out in record_groups(name, rows):
            await driver.copy_records_to_table(name, records=out, columns=columns)


@asynccontextmanager
async def row_triggers_off(connection: AsyncConnection) -> AsyncGenerator[None]:
    """Suspend every row trigger (the updated_at stamp, the rollback change log) for a load's write.

    A transaction-local setting, not ALTER TABLE, so pending deferred foreign-key checks cannot
    block it. A failed write rolls it back with its savepoint; resetting it in the aborted
    transaction would replace the database's refusal with InFailedSQLTransactionError.
    """
    await connection.execute(select(func.set_config(SUSPEND_ROW_TRIGGERS, "on", True)))
    yield
    await connection.execute(select(func.set_config(SUSPEND_ROW_TRIGGERS, "off", True)))


async def upsert(connection: AsyncConnection, name: str, rows: Sequence[Row]) -> None:
    """Load rows into a table the copy does not truncate, replacing each in place by its key.

    Truncating it would cascade into rows the copy does not own (memories under users). The
    insert goes through asyncpg like the COPY, so a refused row raises asyncpg's own error.
    """
    if not rows:
        return
    target = table(name)
    key = row_key(target).name
    groups = record_groups(name, rows)
    staging_name = f"staging_{name}"
    # One staging table per transaction, emptied per call: a dropped one keeps its locks to the end,
    # and a refused batch retried document by document would hold thousands.
    await connection.execute(
        text(
            f"CREATE TEMP TABLE IF NOT EXISTS {staging_name}"
            f" (LIKE {target.name} INCLUDING DEFAULTS INCLUDING GENERATED) ON COMMIT DROP"
        )
    )
    await connection.execute(text(f"TRUNCATE {staging_name}"))
    driver = await _driver(connection)
    for group_columns, out in groups:
        await driver.copy_records_to_table(staging_name, records=out, columns=group_columns)
    # Every staged row carries every named column: a default the row left out is filled in.
    columns = sorted({c for group_columns, _ in groups for c in group_columns})
    staging = Table(staging_name, MetaData(), *(Column(c.name, c.type) for c in target.columns))
    statement = insert(target).from_select(columns, select(*(staging.c[c] for c in columns)))
    statement = statement.on_conflict_do_update(
        index_elements=[target.c[key]],
        set_={c: statement.excluded[c] for c in columns if c != key},
    )
    async with row_triggers_off(connection):
        await driver.execute(str(statement.compile(dialect=connection.dialect)))


async def settle_absent(
    connection: AsyncConnection,
    name: str,
    present: Collection[str],
    absent: Absent,
    seeded: Collection[str] = (),
) -> None:
    """Refuse or delete the rows of an upserted table whose key the source does not hold.

    Run once per collection, after every batch, against every key its source holds. Rows the
    copy wrote from outside the source (seeded) are never absent.
    """
    if absent is Absent.KEEP:
        return
    target = table(name)
    held = [*present, *seeded]
    missing = ~(row_key(target) == any_(bindparam("held", held, type_=ARRAY(Text))))
    if absent is Absent.REFUSE:
        stale = (
            await connection.execute(select(func.count()).select_from(target).where(missing))
        ).scalar_one()
        if stale:
            raise UnownedRowsError(
                f"{name} holds {stale} rows the source does not; deleting them would cascade "
                "into tables the transfer does not own, so the transfer refuses"
            )
        return
    async with row_triggers_off(connection):
        await connection.execute(delete(target).where(missing))


async def link(
    connection: AsyncConnection, name: str, column: str, by_id: Mapping[str, str]
) -> None:
    """Set a deferred reference column by row id, keeping each row's updated_at."""
    if not by_id:
        return
    target = table(name)
    pairs = values(
        Column("row_id", Text), Column("value", Text), name="deferred", literal_binds=False
    ).data(list(by_id.items()))
    async with row_triggers_off(connection):
        await connection.execute(
            update(target).where(row_key(target) == pairs.c.row_id).values({column: pairs.c.value})
        )


async def reset_sequences(connection: AsyncConnection, tables: Iterable[str]) -> list[str]:
    """Move each owned sequence past its column's largest value; return the sequences reset."""
    reset: list[str] = []
    for name, column, sequence in await connection.execute(
        OWNED_SEQUENCES, {"tables": list(tables)}
    ):
        largest = select(func.coalesce(func.max(table(str(name)).c[str(column)]), 0) + 1)
        await connection.execute(
            select(
                func.setval(
                    cast(literal(str(sequence)), REGCLASS), largest.scalar_subquery(), False
                )
            )
        )
        reset.append(str(sequence))
    return reset


def predating_keys(owned: Collection[str], derived: Collection[str]) -> list[ForeignKeyConstraint]:
    """Return each key from a table the copy keeps as it found it into one the copy moves.

    The kept table's rows predate the copy, so they may name a parent it did not move.
    """
    return [
        key
        for name, kept in sorted(Base.metadata.tables.items())
        if name not in owned and name not in derived
        for key in sorted(kept.foreign_key_constraints, key=lambda key: str(key.name))
        if key.referred_table.name in owned
    ]


def settling(key: ForeignKeyConstraint, staged: Table | None = None) -> Delete | Update:
    """Return the statement doing what key's ON DELETE does to rows naming a parent not there.

    With staged, a copy of key's table rows wait in, settle its rows instead; a row staged
    beside them counts as a parent too.
    """
    referencing = key.table if staged is None else staged
    parents = [key.referred_table.alias("referred")]
    if staged is not None and key.referred_table is key.table:
        parents.append(staged.alias("staged_parent"))
    gone = and_(
        *(referencing.c[column.name].is_not(None) for column in key.columns),
        *(
            ~exists().where(
                and_(
                    *(
                        referencing.c[element.parent.name] == parent.c[element.column.name]
                        for element in key.elements
                    )
                )
            )
            for parent in parents
        ),
    )
    action = key.ondelete or ""
    if action == "CASCADE":
        return delete(referencing).where(gone)
    if action.startswith("SET NULL"):
        named = action.removeprefix("SET NULL").strip(" ()")
        cleared = [part.strip() for part in named.split(",")] if named else list(key.column_keys)
        return update(referencing).where(gone).values(dict.fromkeys(cleared))
    raise ValueError(f"{referencing.name}.{key.name}: a NO ACTION key cannot be settled")


async def settle(
    connection: AsyncConnection, keys: Sequence[ForeignKeyConstraint]
) -> dict[str, int]:
    """Apply each key's ON DELETE to its rows naming a parent the copy did not move.

    Return how many rows each key deleted or cleared.
    """
    settled: dict[str, int] = {}
    for key in keys:
        async with row_triggers_off(connection):
            result = await connection.execute(settling(key))
        settled[f"{key.table.name}.{key.name}"] = result.rowcount
    return settled
