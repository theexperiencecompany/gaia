"""Fail when the migrated schema differs from the table models in anything alembic check skips.

alembic check compares tables, columns and indexes by name, never a CHECK constraint's
expression, a comment or an index's definition. This builds one scratch database from the
models (create_all) and one from the migrations (upgrade head) on POSTGRES_URL's server, and
compares what Postgres itself reports for both. Triggers are left out: only migrations
declare them, and mise db:schema-lint checks every table has its rollback triggers. Usage (from apps/api, hermetic settings):
uv run python scripts/schema_parity.py
"""

import argparse
import asyncio
from collections.abc import Callable
from pathlib import Path
import sys

API_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(API_ROOT))

from sqlalchemy import Connection, make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine
import tests.offline_env  # noqa: F401 -- must run before any app import

from app.config.settings import settings
from app.constants.db import LANGGRAPH_TABLES, RETIRED_TABLES
from app.db.postgresql import create_postgres_engine
from app.db.schema_migrations import upgrade_to_head
from app.db.tables import metadata

FROM_MODELS = "gaia_parity_models"
FROM_MIGRATIONS = "gaia_parity_migrations"
#: Tables no model declares: a library's own, and the ones waiting to be dropped.
UNDECLARED_TABLES = (
    LANGGRAPH_TABLES | RETIRED_TABLES | {"alembic_version", "store", "store_migrations"}
)

#: Each query lists one kind of schema object as (table, name, definition) rows.
CATALOG_QUERIES: dict[str, str] = {
    "constraint": """
        SELECT c.conrelid::regclass::text, c.conname, pg_get_constraintdef(c.oid)
        FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace
        WHERE n.nspname = 'public' AND c.conrelid <> 0""",
    "index": """
        SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'""",
    "column": """
        SELECT table_name, column_name,
               concat_ws(' ', data_type, character_maximum_length, is_nullable,
                         column_default, generation_expression, identity_generation)
        FROM information_schema.columns WHERE table_schema = 'public'""",
    "comment": """
        SELECT c.relname, a.attname, col_description(c.oid, a.attnum)
        FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind = 'r' AND a.attnum > 0
          AND col_description(c.oid, a.attnum) IS NOT NULL""",
    "table comment": """
        SELECT c.relname, c.relname, obj_description(c.oid, 'pg_class')
        FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND c.relkind = 'r'
          AND obj_description(c.oid, 'pg_class') IS NOT NULL""",
}

#: Keys the migrations add unvalidated; the transfer validates them once their rows are loaded.
NOT_VALID = " NOT VALID"

Catalog = set[tuple[str, str, str, str]]


def _engine(database: str) -> AsyncEngine:
    url = make_url(settings.POSTGRES_URL).set(database=database)
    return create_postgres_engine(
        url.render_as_string(hide_password=False), isolation_level="AUTOCOMMIT"
    )


async def _recreate(server: AsyncEngine, database: str) -> None:
    async with server.connect() as connection:
        await connection.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        await connection.execute(text(f'CREATE DATABASE "{database}"'))


def _create_from_models(connection: Connection) -> None:
    connection.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
    metadata.create_all(connection)


async def _catalog(database: str) -> Catalog:
    engine = _engine(database)
    rows: Catalog = set()
    async with engine.connect() as connection:
        for kind, query in CATALOG_QUERIES.items():
            result = await connection.execute(text(query))
            rows |= {
                (kind, str(table), str(name), str(definition).removesuffix(NOT_VALID))
                for table, name, definition in result
                if str(table) not in UNDECLARED_TABLES
            }
    await engine.dispose()
    return rows


async def _build(database: str, build: Callable[[Connection], None]) -> None:
    engine = _engine(database)
    async with engine.connect() as connection:
        await connection.run_sync(build)
    await engine.dispose()


async def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--migrated-db",
        help="reuse an already-migrated database instead of running upgrade_to_head again",
    )
    opts = parser.parse_args(argv)
    server = _engine(make_url(settings.POSTGRES_URL).database or "postgres")
    reused = opts.migrated_db
    to_drop = (FROM_MODELS,) if reused else (FROM_MODELS, FROM_MIGRATIONS)
    for database in to_drop:
        await _recreate(server, database)
    try:
        await _build(FROM_MODELS, _create_from_models)
        migrations_db = reused or FROM_MIGRATIONS
        if not reused:
            await _build(FROM_MIGRATIONS, upgrade_to_head)
        models, migrations = await _catalog(FROM_MODELS), await _catalog(migrations_db)
    finally:
        async with server.connect() as connection:
            for database in to_drop:
                await connection.execute(text(f'DROP DATABASE IF EXISTS "{database}" WITH (FORCE)'))
        await server.dispose()
    drift = sorted(models ^ migrations)
    for row in drift:
        side = "models only    " if row in models else "migrations only"
        print(f"{side}  {row[0]:<10} {row[1]}.{row[2]}: {row[3]}")
    if drift:
        print(f"schema parity: {len(drift)} difference(s); fix the migration or the model")
        return 1
    print("schema parity: the migrations build exactly the models' schema")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
