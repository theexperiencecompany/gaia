"""Alembic environment: the app's metadata, the app's database, one advisory lock per run."""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection, text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.sql.schema import SchemaItem

from app.config.settings import settings
from app.constants.db import SCHEMA_BOOTSTRAP_LOCK_ID
from app.db.postgresql import _adapt_url_for_asyncpg
from app.db.schema_migrations import CONNECTION_ATTRIBUTE
from app.db.tables import metadata

#: Tables langgraph's checkpointer and store create and migrate themselves.
LANGGRAPH_TABLES = frozenset(
    {
        "checkpoints",
        "checkpoint_blobs",
        "checkpoint_writes",
        "checkpoint_migrations",
        "store",
        "store_migrations",
    }
)
MIGRATION_LOCK_TIMEOUT = "10s"
MIGRATION_STATEMENT_TIMEOUT = "10min"


def _include_object(
    item: SchemaItem, name: str | None, type_: str, reflected: bool, compare_to: SchemaItem | None
) -> bool:
    return not (type_ == "table" and name in LANGGRAPH_TABLES)


def _run(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=metadata,
        include_object=_include_object,
        compare_server_default=True,
    )
    with context.begin_transaction():
        # Concurrent starters (API replicas, the worker) would each apply the same revision.
        connection.execute(
            text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": SCHEMA_BOOTSTRAP_LOCK_ID}
        )
        _bound_waits()
        context.run_migrations()


def _bound_waits() -> None:
    # After the advisory lock, which may rightly wait for another starter's whole run:
    # a migration that cannot take a table lock fails fast instead of queueing traffic.
    context.execute(f"SET LOCAL lock_timeout = '{MIGRATION_LOCK_TIMEOUT}'")
    context.execute(f"SET LOCAL statement_timeout = '{MIGRATION_STATEMENT_TIMEOUT}'")


async def _run_from_settings() -> None:
    url, connect_args = _adapt_url_for_asyncpg(settings.POSTGRES_URL)
    engine = create_async_engine(url, connect_args=connect_args)
    async with engine.connect() as connection:
        await connection.run_sync(_run)
        await connection.commit()
    await engine.dispose()


def _run_offline() -> None:
    context.configure(
        url=settings.POSTGRES_URL,
        target_metadata=metadata,
        include_object=_include_object,
        literal_binds=True,
    )
    with context.begin_transaction():
        _bound_waits()
        context.run_migrations()


# The CLI's alembic.ini configures its log output; the app keeps its own logging.
if context.config.config_file_name is not None:
    fileConfig(context.config.config_file_name, disable_existing_loggers=False)

if context.is_offline_mode():
    _run_offline()
elif (given := context.config.attributes.get(CONNECTION_ATTRIBUTE)) is not None:
    _run(given)
else:
    asyncio.run(_run_from_settings())
