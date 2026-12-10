"""Bring the target's native tables to prod's in the cutover window: mise db:catchup-native.

Prod and the mirror (prod's pre-copy dump, never migrated) are compared by each row's key and
checksum. A table no migration owns (LangGraph's) takes prod's changed rows as they are. Every
other kept table's changed rows, with the rows they reference, are copied into a scratch
database made from the dump's schema, which our migrations convert; the converted rows replace
their keys in the target, and rows a conversion grew (a day's journal lines) replace the
target's under the same parent. Rows naming a parent the target lacks are settled as their key's
ON DELETE says before they land. Deleted keys are deleted, cascading as each key says. Then
0001's memory unfork runs again over the result, and the NOT VALID keys are validated.
"""

import argparse
import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator, Collection, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from graphlib import TopologicalSorter
import os
from urllib.parse import urlsplit, urlunsplit

from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from psycopg import AsyncConnection, IsolationLevel, sql
from scripts.migrate_schema import migrate_schema
from sqlalchemy import Column, Connection as SyncConnection, Index, MetaData, Table
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncConnection as TargetConnection, create_async_engine
from sqlalchemy.pool import NullPool
from sqlalchemy.schema import ForeignKeyConstraint

from app.config.settings import settings
from app.db.postgresql import Base
from app.db.schema_migrations import alembic_config, validate_constraints
from app.db.tables.touch import TOUCH_UPDATED_AT
from gaia_db_migration import load
from gaia_db_migration.native_tables import (
    Connection,
    Diff,
    ForeignKey,
    Key,
    Shape,
    checksums,
    copy_rows,
    delete_keys,
    diff,
    foreign_keys_of,
    key_arrays,
    keyed,
    names,
    present_keys,
    rows_with_keys,
    shape_of,
    tables_of,
)
from gaia_db_migration.transfer import alembic_head

__all__ = ["Diff", "catch_up", "diff"]

SOURCE_URL_ENV = "MIGRATION_SOURCE_POSTGRES_URL"
MIRROR_URL_ENV = "MIGRATION_MIRROR_POSTGRES_URL"
SCRATCH_TEMPLATE_URL_ENV = "MIGRATION_SCRATCH_TEMPLATE_URL"
#: The revision whose cross-row repair runs again over the caught-up memories.
BASELINE_REVISION = "0001_baseline"
UNIQUE_PARENT_INDEX = "uq_memories_parent"
HAS_TOUCH_TRIGGER = sql.SQL("SELECT 1 FROM pg_trigger WHERE tgrelid = %s::regclass AND tgname = %s")


class ShapeMismatchError(RuntimeError):
    """A table the catch-up copies as it is, or keys by its old key, has another shape in the target."""


class ScratchTemplateError(RuntimeError):
    """The scratch template is not the pre-copy dump's schema."""


class GrownTableError(RuntimeError):
    """A table a conversion filled does not hang under exactly one converted table."""


@dataclass(frozen=True)
class Plan:
    """The mirror's shape of each native table the target keeps, and what changed in it."""

    shapes: dict[str, Shape]
    diffs: dict[str, Diff]

    @property
    def converted(self) -> list[str]:
        """Return the tables our migrations own, which reach the target through the scratch."""
        return sorted(t for t in self.diffs if t in Base.metadata.tables)

    @property
    def as_is(self) -> list[str]:
        return sorted(t for t in self.diffs if t not in Base.metadata.tables)


@asynccontextmanager
async def snapshot(url: str) -> AsyncIterator[Connection]:
    """Open url read-only, every read in one snapshot: prod is read whole under the freeze."""
    async with await AsyncConnection.connect(url) as connection:
        await connection.set_isolation_level(IsolationLevel.REPEATABLE_READ)
        await connection.set_read_only(True)
        yield connection


async def plan(mirror: Connection, source: Connection, target: Connection) -> Plan:
    native = await tables_of(mirror)
    shapes = {t: await shape_of(mirror, t) for t in sorted(native)}
    kept = native & await tables_of(target)
    diffs = {
        t: diff(await checksums(source, shapes[t]), await checksums(mirror, shapes[t]))
        for t in sorted(kept)
    }
    return Plan(shapes, diffs)


async def fresh_scratch(template_url: str) -> str:
    """Create the scratch database from the template again, so a re-run starts empty."""
    parts = urlsplit(template_url)
    template = parts.path.lstrip("/")
    scratch = f"{template}_scratch"
    admin_url = urlunsplit(parts._replace(path="/postgres"))
    async with await AsyncConnection.connect(admin_url, autocommit=True) as admin:
        await admin.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(scratch))
        )
        await admin.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
                sql.Identifier(scratch), sql.Identifier(template)
            )
        )
    return urlunsplit(parts._replace(path=f"/{scratch}"))


async def parent_keys(
    source: Connection, key: ForeignKey, shapes: Mapping[str, Shape], child_keys: Collection[Key]
) -> set[Key]:
    """Return the keys of the parent rows the given child rows name through key."""
    child, parent = shapes[key.table], shapes[key.parent]
    joined = sql.SQL(" AND ").join(
        sql.SQL("{} = {}").format(sql.Identifier("p", p), sql.Identifier("c", c))
        for c, p in zip(key.columns, key.parent_columns, strict=True)
    )
    query = sql.SQL("SELECT DISTINCT {} FROM {} AS p JOIN {} AS c ON {} WHERE {}").format(
        names(parent.key, "p"),
        sql.Identifier(parent.table),
        sql.Identifier(child.table),
        joined,
        keyed(child, "c"),
    )
    rows = await (await source.execute(query, key_arrays(child, child_keys))).fetchall()
    return {tuple(row) for row in rows}


async def with_parents(
    source: Connection,
    keys: Collection[ForeignKey],
    shapes: Mapping[str, Shape],
    changed: Mapping[str, Collection[Key]],
) -> dict[str, set[Key]]:
    """Return the changed keys and, closed over, every row they reference: the old shape's keys hold in the scratch."""
    wanted: dict[str, set[Key]] = {t: set(k) for t, k in changed.items()}
    pending = {t: k for t, k in wanted.items() if k}
    while pending:
        found: dict[str, set[Key]] = defaultdict(set)
        for key in keys:
            if pending.get(key.table):
                found[key.parent] |= await parent_keys(source, key, shapes, pending[key.table])
        pending = {t: k - wanted.get(t, set()) for t, k in found.items()}
        pending = {t: k for t, k in pending.items() if k}
        for t, k in pending.items():
            wanted.setdefault(t, set()).update(k)
    return wanted


async def fill_scratch(source: Connection, scratch_url: str, the_plan: Plan) -> None:
    """Copy the converted tables' changed rows, with what they reference, into the scratch in the old shape."""
    async with await AsyncConnection.connect(scratch_url) as scratch:
        if await tables_of(scratch) != set(the_plan.shapes):
            raise ScratchTemplateError("the scratch template's tables are not the mirror's")
        keys = await foreign_keys_of(scratch)
        changed = {t: the_plan.diffs[t].changed for t in the_plan.converted}
        wanted = await with_parents(source, keys, the_plan.shapes, changed)
        order = TopologicalSorter(
            {t: {k.parent for k in keys if k.table == t and k.parent != t} for t in wanted}
        )
        for t in order.static_order():
            shape = the_plan.shapes[t]
            if wanted.get(t):
                query = rows_with_keys(shape, shape.columns)
                params = key_arrays(shape, wanted[t])
                await copy_rows(source, query, params, scratch, t, shape.columns)
        await scratch.commit()


async def _psycopg(connection: TargetConnection) -> Connection:
    raw = await connection.get_raw_connection()
    driver = raw.driver_connection
    if not isinstance(driver, AsyncConnection):
        raise TypeError(f"the target engine runs on {type(driver).__name__}, not psycopg")
    return driver


def _staged(name: str, staging: str) -> Table:
    target = load.table(name)
    return Table(staging, MetaData(), *(Column(c.name, c.type) for c in target.columns))


async def stage(
    target: TargetConnection,
    scratch: Connection,
    name: str,
    query: sql.Composable,
    params: list[list[object]],
) -> Table:
    """Copy query's scratch rows into a temporary copy of name, settled against the target's keys."""
    raw = await _psycopg(target)
    staging = f"catchup_{name}"
    await raw.execute(
        sql.SQL("CREATE TEMP TABLE {} (LIKE {}) ON COMMIT DROP").format(
            sql.Identifier(staging), sql.Identifier(name)
        )
    )
    shape = await shape_of(raw, name)
    await copy_rows(scratch, query, params, raw, staging, shape.columns)
    staged = _staged(name, staging)
    for key in sorted(load.table(name).foreign_key_constraints, key=lambda k: str(k.name)):
        await target.execute(load.settling(key, staged))
    return staged


async def _touched(raw: Connection, name: str) -> bool:
    found = await (await raw.execute(HAS_TOUCH_TRIGGER, (name, TOUCH_UPDATED_AT))).fetchone()
    return found is not None


async def replace_converted(
    target: TargetConnection, scratch: Connection, shape: Shape, keys: Collection[Key]
) -> None:
    """Write the scratch's converted rows over their keys in the target, each keeping its own updated_at."""
    staged = await stage(
        target, scratch, shape.table, rows_with_keys(shape, shape.columns), key_arrays(shape, keys)
    )
    raw = await _psycopg(target)
    updated = [c for c in shape.columns if c not in shape.key]
    action = (
        sql.SQL("UPDATE SET {}").format(
            sql.SQL(", ").join(
                sql.SQL("{} = EXCLUDED.{}").format(sql.Identifier(c), sql.Identifier(c))
                for c in updated
            )
        )
        if updated
        else sql.SQL("NOTHING")
    )
    overriding = sql.SQL("OVERRIDING SYSTEM VALUE " if shape.identity else "")
    touched = await _touched(raw, shape.table)
    if touched:
        await load.set_update_stamp(target, shape.table, enable=False)
    await raw.execute(
        sql.SQL("INSERT INTO {} ({}) {}SELECT {} FROM {} ON CONFLICT ({}) DO {}").format(
            sql.Identifier(shape.table),
            names(shape.columns),
            overriding,
            names(shape.columns),
            sql.Identifier(staged.name),
            names(shape.key),
            action,
        )
    )
    if touched:
        await load.set_update_stamp(target, shape.table, enable=True)


def _joined(key: ForeignKeyConstraint, child: str, parent: str) -> sql.Composed:
    return sql.SQL(" AND ").join(
        sql.SQL("{} = {}").format(
            sql.Identifier(child, element.parent.name), sql.Identifier(parent, element.column.name)
        )
        for element in key.elements
    )


def parent_key(name: str, converted: Collection[str]) -> ForeignKeyConstraint:
    """Return the one key by which a table a conversion filled hangs under a converted table."""
    found = [
        key
        for key in load.table(name).foreign_key_constraints
        if key.referred_table.name in converted
    ]
    if len(found) != 1:
        raise GrownTableError(f"{name} hangs under {len(found)} converted tables, not one")
    return found[0]


async def replace_grown(
    target: TargetConnection,
    scratch: Connection,
    shape: Shape,
    key: ForeignKeyConstraint,
    parent: tuple[Shape, Collection[Key]],
) -> None:
    """Replace the rows under each changed parent with the ones the conversion made, in their order."""
    parent_shape, parent_keys_ = parent
    query = sql.SQL("SELECT {} FROM {} AS c JOIN {} AS p ON {} WHERE {} ORDER BY {}").format(
        names(shape.columns, "c"),
        sql.Identifier(shape.table),
        sql.Identifier(parent_shape.table),
        _joined(key, "c", "p"),
        keyed(parent_shape, "p"),
        names(shape.key, "c"),
    )
    params = key_arrays(parent_shape, parent_keys_)
    staged = await stage(target, scratch, shape.table, query, params)
    raw = await _psycopg(target)
    await raw.execute(
        sql.SQL("DELETE FROM {} AS c USING {} AS p WHERE {} AND {}").format(
            sql.Identifier(shape.table),
            sql.Identifier(parent_shape.table),
            _joined(key, "c", "p"),
            keyed(parent_shape, "p"),
        ),
        params,
    )
    written = [c for c in shape.columns if c not in shape.identity]
    await raw.execute(
        sql.SQL("INSERT INTO {} ({}) SELECT {} FROM {} ORDER BY {}").format(
            sql.Identifier(shape.table),
            names(written),
            names(written),
            sql.Identifier(staged.name),
            names(shape.key),
        )
    )


async def grown_tables(scratch: Connection, native: Collection[str]) -> list[str]:
    """Return the app's tables outside the dump that the scratch's conversion put rows in."""
    grown = []
    for name in sorted(Base.metadata.tables):
        if name in native:
            continue
        query = sql.SQL("SELECT EXISTS (SELECT 1 FROM {})").format(sql.Identifier(name))
        found = await (await scratch.execute(query)).fetchone()
        if found is not None and found[0]:
            grown.append(name)
    return grown


def unique_parent_index() -> Index:
    """Return the index the app's memories table declares against a forked chain."""
    (index,) = (i for i in load.table("memories").indexes if i.name == UNIQUE_PARENT_INDEX)
    return index


def repair_memory_chains(connection: SyncConnection) -> None:
    """Run 0001's unfork over the caught-up memories, then build the unique parent index again."""
    baseline = ScriptDirectory.from_config(alembic_config()).get_revision(BASELINE_REVISION)
    if baseline is None:
        raise RuntimeError(f"the app ships no {BASELINE_REVISION} revision")
    with Operations.context(MigrationContext.configure(connection)):
        baseline.module._unfork_memory_chains()
    unique_parent_index().create(connection)


async def check_shapes(raw: Connection, the_plan: Plan) -> dict[str, Shape]:
    """Return each kept table's target shape, refusing a key the conversion renamed or an as-is table that changed."""
    shapes = {t: await shape_of(raw, t) for t in the_plan.diffs}
    for t, shape in shapes.items():
        old = the_plan.shapes[t]
        if shape.key != old.key or (t in the_plan.as_is and shape.columns != old.columns):
            raise ShapeMismatchError(f"{t}: the target's shape is not the mirror's")
    return shapes


async def apply(
    target: TargetConnection, scratch: Connection, source: Connection, the_plan: Plan
) -> None:
    """Write the changes into the target, in the caller's one transaction."""
    await load.require_head(target, alembic_head())
    raw = await _psycopg(target)
    shapes = await check_shapes(raw, the_plan)
    converted = the_plan.converted
    present = {
        t: await present_keys(scratch, shapes[t], the_plan.diffs[t].changed) for t in converted
    }
    if "memories" in converted:
        await target.run_sync(unique_parent_index().drop)
    for t, change in the_plan.diffs.items():
        gone = change.changed - present[t] if t in present else change.changed
        await delete_keys(raw, shapes[t], change.deleted | gone)
    grown = await grown_tables(scratch, the_plan.shapes)
    for table in Base.metadata.sorted_tables:
        if table.name in converted:
            await replace_converted(target, scratch, shapes[table.name], present[table.name])
        elif table.name in grown:
            key = parent_key(table.name, converted)
            parent = key.referred_table.name
            grown_shape = await shape_of(raw, table.name)
            await replace_grown(
                target, scratch, grown_shape, key, (shapes[parent], present[parent])
            )
    for t in the_plan.as_is:
        shape = the_plan.shapes[t]
        query = rows_with_keys(shape, shape.columns)
        params = key_arrays(shape, the_plan.diffs[t].changed)
        if the_plan.diffs[t].changed:
            await copy_rows(source, query, params, raw, t, shape.columns)
    if "memories" in converted:
        await target.run_sync(repair_memory_chains)
    await target.run_sync(validate_constraints)
    await load.reset_sequences(target, [*converted, *grown])


async def catch_up(
    mirror_url: str, source_url: str, scratch_template_url: str, target_url: str
) -> dict[str, Diff]:
    """Bring the target's native tables to the source's; return what changed in each."""
    engine = create_async_engine(
        make_url(target_url).set(drivername="postgresql+psycopg"), poolclass=NullPool
    )
    try:
        async with snapshot(mirror_url) as mirror, snapshot(source_url) as source:
            async with engine.connect() as probe:
                the_plan = await plan(mirror, source, await _psycopg(probe))
            scratch_url = await fresh_scratch(scratch_template_url)
            await fill_scratch(source, scratch_url, the_plan)
            await migrate_schema(scratch_url)
            async with (
                await AsyncConnection.connect(scratch_url) as scratch,
                engine.begin() as target,
            ):
                await apply(target, scratch, source, the_plan)
    finally:
        await engine.dispose()
    return the_plan.diffs


def _url(given: str | None, env: str, parser: argparse.ArgumentParser) -> str:
    url = given or os.environ.get(env)
    if not url:
        parser.error(f"pass the URL or set {env}")
    return url


def main() -> None:
    parser = argparse.ArgumentParser(prog="db-catchup-native", description=__doc__)
    parser.add_argument("--mirror-url", help=f"the pre-copy mirror (default: ${MIRROR_URL_ENV})")
    parser.add_argument("--source-url", help=f"prod, read-only (default: ${SOURCE_URL_ENV})")
    parser.add_argument(
        "--scratch-template-url",
        help=f"the dump's schema, no rows (default: ${SCRATCH_TEMPLATE_URL_ENV})",
    )
    parser.add_argument(
        "--target-url",
        default=settings.POSTGRES_MIGRATION_URL or settings.POSTGRES_URL,
        help="the database to catch up (default: the app's migrator URL)",
    )
    args = parser.parse_args()
    if not args.target_url:
        parser.error("no target: pass --target-url or set POSTGRES_MIGRATION_URL")
    diffs = asyncio.run(
        catch_up(
            mirror_url=_url(args.mirror_url, MIRROR_URL_ENV, parser),
            source_url=_url(args.source_url, SOURCE_URL_ENV, parser),
            scratch_template_url=_url(args.scratch_template_url, SCRATCH_TEMPLATE_URL_ENV, parser),
            target_url=args.target_url,
        )
    )
    for t, change in sorted(diffs.items()):
        print(f"  {t}: {len(change.changed)} new or changed, {len(change.deleted)} deleted")
