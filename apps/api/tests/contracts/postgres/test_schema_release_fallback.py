"""migrate_schema with no url and no migration url migrates the app's own database."""

from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest
from tests.helpers import worker_database_url

from app.config.settings import settings
from app.db.schema_release import migrate_schema


async def _admin(url: str) -> asyncpg.Connection:
    return await asyncpg.connect(urlunsplit(urlsplit(url)._replace(path="/postgres", query="")))


async def test_without_a_migration_url_the_app_database_is_migrated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Its own empty database: a release also creates LangGraph's tables, which the shared
    # contracts database must not carry (test_schema_rules reads it).
    url = worker_database_url("release")
    name = urlsplit(url).path.lstrip("/")
    admin = await _admin(url)
    await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
    await admin.execute(f'CREATE DATABASE "{name}"')
    monkeypatch.setattr(settings, "POSTGRES_MIGRATION_URL", None)
    monkeypatch.setattr(settings, "POSTGRES_URL", url)
    try:
        await migrate_schema()

        conn = await asyncpg.connect(urlunsplit(urlsplit(url)._replace(query="")))
        try:
            version = await conn.fetchval("SELECT version_num FROM alembic_version")
            checkpoints = await conn.fetchval("SELECT to_regclass('public.checkpoints')")
        finally:
            await conn.close()
    finally:
        await admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        await admin.close()
    assert version is not None
    assert checkpoints is not None
