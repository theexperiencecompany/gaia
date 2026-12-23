"""Read the native tables' shapes and row checksums from the catalog, and copy rows by key between databases.

A key is a row's primary key values as Python reads them; a table keyed by uuid in prod's old
shape and in the target gives equal keys on both sides. Keys reach Postgres as one array per
key column, cast to the column's own type, so the primary key's index serves every lookup.
"""

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import LiteralString, cast

from psycopg import AsyncConnection, sql
from psycopg.rows import TupleRow

#: A row's primary key values, in the key's column order.
Key = tuple[object, ...]
Connection = AsyncConnection[TupleRow]

TABLES = sql.SQL("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
KEY_COLUMNS = sql.SQL(
    "SELECT a.attname, format_type(a.atttypid, a.atttypmod) FROM pg_index i"
    " JOIN pg_attribute a ON a.attrelid = i.indrelid AND a.attnum = ANY(i.indkey)"
    " WHERE i.indrelid = %s::regclass AND i.indisprimary"
    " ORDER BY array_position(i.indkey::int2[], a.attnum)"
)
#: Every column a write may set, with whether the database mints it as an identity.
WRITABLE_COLUMNS = sql.SQL(
    "SELECT attname, attidentity <> '' FROM pg_attribute WHERE attrelid = %s::regclass"
    " AND attnum > 0 AND NOT attisdropped AND attgenerated = '' ORDER BY attnum"
)
FOREIGN_KEYS = sql.SQL(
    "SELECT conrelid::regclass::text, confrelid::regclass::text,"
    " ARRAY(SELECT a.attname FROM unnest(conkey) WITH ORDINALITY AS k(attnum, position)"
    " JOIN pg_attribute a ON a.attrelid = conrelid AND a.attnum = k.attnum ORDER BY position),"
    " ARRAY(SELECT a.attname FROM unnest(confkey) WITH ORDINALITY AS k(attnum, position)"
    " JOIN pg_attribute a ON a.attrelid = confrelid AND a.attnum = k.attnum ORDER BY position)"
    " FROM pg_constraint WHERE contype = 'f' AND connamespace = 'public'::regnamespace"
)


class NoPrimaryKeyError(RuntimeError):
    """A native table has no primary key, so its rows cannot be compared by key."""


@dataclass(frozen=True)
class Shape:
    """One table's primary key and writable columns, as one database has them."""

    table: str
    key: tuple[str, ...]
    #: Type names as format_type prints them, so they are safe to splice into SQL.
    key_types: tuple[LiteralString, ...]
    columns: tuple[str, ...]
    identity: frozenset[str]


@dataclass(frozen=True)
class ForeignKey:
    table: str
    columns: tuple[str, ...]
    parent: str
    parent_columns: tuple[str, ...]


@dataclass(frozen=True)
class Diff:
    """The keys whose row the source added or changed, and the keys it deleted."""

    changed: frozenset[Key]
    deleted: frozenset[Key]


async def tables_of(connection: Connection) -> set[str]:
    return {str(name) for (name,) in await (await connection.execute(TABLES)).fetchall()}


async def shape_of(connection: Connection, table: str) -> Shape:
    keys = await (await connection.execute(KEY_COLUMNS, (table,))).fetchall()
    if not keys:
        raise NoPrimaryKeyError(f"{table} has no primary key")
    columns = await (await connection.execute(WRITABLE_COLUMNS, (table,))).fetchall()
    return Shape(
        table=table,
        key=tuple(str(name) for name, _ in keys),
        key_types=tuple(cast("LiteralString", type_) for _, type_ in keys),
        columns=tuple(str(name) for name, _ in columns),
        identity=frozenset(str(name) for name, is_identity in columns if is_identity),
    )


async def foreign_keys_of(connection: Connection) -> list[ForeignKey]:
    rows = await (await connection.execute(FOREIGN_KEYS)).fetchall()
    return [
        ForeignKey(str(table), tuple(columns), str(parent), tuple(parent_columns))
        for table, parent, columns, parent_columns in rows
    ]


def names(columns: Iterable[str], alias: str | None = None) -> sql.Composed:
    """Return columns as a comma list of quoted names, each qualified by alias when given."""
    return sql.SQL(", ").join(
        sql.Identifier(column) if alias is None else sql.Identifier(alias, column)
        for column in columns
    )


def keyed(shape: Shape, alias: str) -> sql.Composed:
    """Return the condition that alias's row has one of the keys key_arrays passes."""
    arrays = sql.SQL(", ").join(sql.SQL("%s::{}[]").format(sql.SQL(t)) for t in shape.key_types)
    return sql.SQL("({}) IN (SELECT * FROM unnest({}))").format(names(shape.key, alias), arrays)


def key_arrays(shape: Shape, keys: Collection[Key]) -> list[list[object]]:
    """Return keys as one array per key column, the parameters keyed reads."""
    return [[key[position] for key in keys] for position in range(len(shape.key))]


def diff(source: Mapping[Key, str], mirror: Mapping[Key, str]) -> Diff:
    """Compare each key's row checksum in the source with the mirror's."""
    return Diff(
        changed=frozenset(key for key, digest in source.items() if mirror.get(key) != digest),
        deleted=frozenset(mirror.keys() - source.keys()),
    )


async def checksums(connection: Connection, shape: Shape) -> dict[Key, str]:
    """Return every row's key and the md5 of its text, read through a server-side cursor."""
    query = sql.SQL("SELECT {}, md5(t::text) FROM {} AS t").format(
        names(shape.key, "t"), sql.Identifier(shape.table)
    )
    async with connection.cursor(name=f"checksums_{shape.table}") as cursor:
        await cursor.execute(query)
        return {tuple(row[:-1]): str(row[-1]) async for row in cursor}


def rows_with_keys(shape: Shape, columns: Sequence[str]) -> sql.Composed:
    return sql.SQL("SELECT {} FROM {} AS t WHERE {}").format(
        names(columns, "t"), sql.Identifier(shape.table), keyed(shape, "t")
    )


async def copy_rows(
    source: Connection,
    query: sql.Composable,
    params: Sequence[object],
    target: Connection,
    table: str,
    columns: Sequence[str],
) -> None:
    """Stream query's rows from source into table's columns on target with COPY."""
    reading = sql.SQL("COPY ({}) TO STDOUT").format(query)
    writing = sql.SQL("COPY {} ({}) FROM STDIN").format(sql.Identifier(table), names(columns))
    async with source.cursor() as out_cursor, target.cursor() as in_cursor:
        async with out_cursor.copy(reading, params) as out, in_cursor.copy(writing) as into:
            async for chunk in out:
                await into.write(chunk)


async def delete_keys(connection: Connection, shape: Shape, keys: Collection[Key]) -> None:
    if keys:
        await connection.execute(
            sql.SQL("DELETE FROM {} AS t WHERE {}").format(
                sql.Identifier(shape.table), keyed(shape, "t")
            ),
            key_arrays(shape, keys),
        )


async def present_keys(connection: Connection, shape: Shape, keys: Collection[Key]) -> set[Key]:
    """Return which of keys have a row in shape's table."""
    if not keys:
        return set()
    query = sql.SQL("SELECT {} FROM {} AS t WHERE {}").format(
        names(shape.key, "t"), sql.Identifier(shape.table), keyed(shape, "t")
    )
    rows = await (await connection.execute(query, key_arrays(shape, keys))).fetchall()
    return {tuple(row) for row in rows}
