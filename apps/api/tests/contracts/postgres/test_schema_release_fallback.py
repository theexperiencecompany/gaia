"""migrate_schema with no url and no migration url migrates the app's own database."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.helpers import worker_database_url

from app.config.settings import settings
from app.db.schema_release import migrate_schema


async def test_without_a_migration_url_the_app_database_is_migrated(
    pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "POSTGRES_MIGRATION_URL", None)
    monkeypatch.setattr(settings, "POSTGRES_URL", worker_database_url("pgrepo"))

    await migrate_schema()

    async with pg_engine.connect() as connection:
        version = await connection.scalar(text("SELECT version_num FROM alembic_version"))
    assert version is not None
