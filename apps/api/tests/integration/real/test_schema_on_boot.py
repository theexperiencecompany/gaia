"""Who runs DDL: development migrates on boot, every other deployment only checks, the release step migrates."""

from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import psycopg
import psycopg.errors
import pytest
from scripts.post_deploy import migrate_schema
from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.pool import NullPool

from app.config.deployment import DeploymentKind, DeploymentProfile, baseline_profile
from app.config.settings import Settings, settings
from app.db.postgresql import _adapt_url_for_asyncpg, bootstrap_schema
from app.db.schema_migrations import SchemaBehindError

pytestmark = [pytest.mark.service]

LANGGRAPH_TABLES = {"checkpoints", "checkpoint_migrations", "store", "store_migrations"}


def _engine(conninfo: str) -> AsyncEngine:
    url, connect_args = _adapt_url_for_asyncpg(conninfo)
    return create_async_engine(url, poolclass=NullPool, connect_args=connect_args)


async def _tables(conninfo: str) -> set[str]:
    engine = _engine(conninfo)
    try:
        async with engine.connect() as connection:
            return set(await connection.run_sync(lambda sync: inspect(sync).get_table_names()))
    finally:
        await engine.dispose()


def _run_as(monkeypatch: pytest.MonkeyPatch, kind: DeploymentKind) -> None:
    profile: DeploymentProfile = baseline_profile(kind)
    monkeypatch.setattr(Settings, "deployment", property(lambda _: profile))


async def _boot(conninfo: str) -> None:
    engine = _engine(conninfo)
    try:
        async with engine.begin() as connection:
            await bootstrap_schema(connection)
    finally:
        await engine.dispose()


@pytest.mark.parametrize("kind", [DeploymentKind.PRODUCTION, DeploymentKind.SELFHOST])
async def test_a_deployment_boot_refuses_an_unmigrated_database_and_creates_nothing(
    fresh_database: str, monkeypatch: pytest.MonkeyPatch, kind: DeploymentKind
) -> None:
    _run_as(monkeypatch, kind)

    with pytest.raises(SchemaBehindError, match="post_deploy"):
        await _boot(fresh_database)

    assert await _tables(fresh_database) == set()


async def test_a_development_boot_migrates_an_empty_database_to_head(
    fresh_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _run_as(monkeypatch, DeploymentKind.DEVELOPMENT)

    await _boot(fresh_database)

    assert {"alembic_version", "users", "conversations"} <= await _tables(fresh_database)


async def test_the_release_step_migrates_both_schemas_then_a_deployment_boots(
    fresh_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "POSTGRES_URL", fresh_database)
    _run_as(monkeypatch, DeploymentKind.PRODUCTION)

    await migrate_schema()
    await _boot(fresh_database)

    tables = await _tables(fresh_database)
    assert {"alembic_version", "users"} <= tables
    assert tables >= LANGGRAPH_TABLES


async def test_the_release_step_is_safe_to_run_again(
    fresh_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "POSTGRES_URL", fresh_database)

    await migrate_schema()
    await migrate_schema()

    async with await psycopg.AsyncConnection.connect(fresh_database) as connection:
        cursor = await connection.execute("SELECT count(*) FROM alembic_version")
        assert await cursor.fetchone() == (1,)


async def test_the_app_role_boots_on_what_the_migration_role_built_and_cannot_run_ddl(
    fresh_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    role = f"app_{uuid4().hex[:12]}"
    async with await psycopg.AsyncConnection.connect(fresh_database, autocommit=True) as admin:
        await admin.execute(
            f"CREATE ROLE {role} LOGIN PASSWORD 'app' IN ROLE pg_read_all_data, pg_write_all_data"
        )
    parts = urlsplit(fresh_database)
    app_url = urlunsplit(parts._replace(netloc=f"{role}:app@{parts.hostname}:{parts.port}"))
    monkeypatch.setattr(settings, "POSTGRES_URL", app_url)
    monkeypatch.setattr(settings, "POSTGRES_MIGRATION_URL", fresh_database)
    _run_as(monkeypatch, DeploymentKind.PRODUCTION)
    try:
        await migrate_schema()
        await _boot(app_url)

        async with await psycopg.AsyncConnection.connect(app_url) as app:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                await app.execute("CREATE TABLE app_may_not_build (id int)")
    finally:
        async with await psycopg.AsyncConnection.connect(fresh_database, autocommit=True) as admin:
            await admin.execute(f"DROP OWNED BY {role}")
            await admin.execute(f"DROP ROLE {role}")
