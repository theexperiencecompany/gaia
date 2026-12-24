"""migrate_schema on a database of its own: which one it migrates, and one older than the baseline."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
import re
from urllib.parse import urlsplit, urlunsplit

from alembic import command
import asyncpg
import pytest
from sqlalchemy import Connection
from sqlalchemy.pool import NullPool
from tests.helpers import worker_database_url

from app.config.settings import settings
from app.db.postgresql import create_postgres_engine
from app.db.schema_migrations import CONNECTION_ATTRIBUTE, alembic_config
from app.db.schema_release import UnknownRequiredColumnError, migrate_schema

PREVIOUS_REVISION = "0023_brief_app_preferences"


@pytest.fixture
async def release_database() -> AsyncGenerator[str, None]:
    """Create an empty database of its own: a release also creates LangGraph's tables, which the shared one must not carry."""
    url = worker_database_url("release")
    name = urlsplit(url).path.lstrip("/")
    admin = await asyncpg.connect(urlunsplit(urlsplit(url)._replace(path="/postgres", query="")))
    try:
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.execute(f'CREATE DATABASE "{name}"')
        yield url
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()


def _to_previous_revision(connection: Connection) -> None:
    config = alembic_config()
    config.attributes[CONNECTION_ATTRIBUTE] = connection
    command.upgrade(config, PREVIOUS_REVISION)


async def _run(url: str, *steps: Callable[[Connection], object]) -> None:
    engine = create_postgres_engine(url, poolclass=NullPool)
    try:
        async with engine.begin() as connection:
            for step in steps:
                await connection.run_sync(step)
    finally:
        await engine.dispose()


def _sql(statement: str) -> Callable[[Connection], object]:
    return lambda connection: connection.exec_driver_sql(statement)


async def test_without_a_migration_url_the_app_database_is_migrated(
    monkeypatch: pytest.MonkeyPatch, release_database: str
) -> None:
    monkeypatch.setattr(settings, "POSTGRES_MIGRATION_URL", None)
    monkeypatch.setattr(settings, "POSTGRES_URL", release_database)

    await migrate_schema()

    conn = await asyncpg.connect(urlunsplit(urlsplit(release_database)._replace(query="")))
    try:
        version = await conn.fetchval("SELECT version_num FROM alembic_version")
        checkpoints = await conn.fetchval("SELECT to_regclass('public.checkpoints')")
    finally:
        await conn.close()
    assert version is not None
    assert checkpoints is not None


@pytest.mark.regression
async def test_a_database_with_the_old_required_history_column_accepts_documents_again(
    release_database: str,
) -> None:
    """Production refused every memory document from 2026-12-14 on this column."""
    await _run(
        release_database,
        _to_previous_revision,
        _sql("ALTER TABLE memory_documents ADD COLUMN history jsonb NOT NULL"),
    )

    await migrate_schema(release_database)

    await _run(
        release_database,
        _sql("INSERT INTO users (id, email) VALUES ('507f1f77bcf86cd799439011', 'a@example.com')"),
        _sql(
            "INSERT INTO memory_documents (user_id, doc_type, content, version)"
            " VALUES ('507f1f77bcf86cd799439011', 'user_md', 'v1', 1)"
        ),
    )


async def test_a_release_refuses_a_database_that_requires_a_column_the_code_never_writes(
    release_database: str,
) -> None:
    await _run(
        release_database,
        _to_previous_revision,
        _sql("ALTER TABLE memory_documents ADD COLUMN leftover text NOT NULL"),
    )

    with pytest.raises(
        UnknownRequiredColumnError,
        match=re.escape(
            "The database requires ['memory_documents.leftover'], which this code never writes, so "
            "every insert into those tables would fail. Add a migration that drops each column or "
            "its NOT NULL."
        )
        + "$",
    ):
        await migrate_schema(release_database)
