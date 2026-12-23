"""Who runs DDL: development migrates on boot, every other deployment only checks, the release step migrates."""

from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import psycopg
import psycopg.errors
import pytest
from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.pool import NullPool

from app.config.deployment import DeploymentKind, DeploymentProfile, baseline_profile
from app.config.settings import Settings, settings
from app.db.postgresql import bootstrap_schema, create_postgres_engine
from app.db.schema_migrations import SchemaBehindError
from app.db.schema_release import migrate_schema

pytestmark = [pytest.mark.service]

LANGGRAPH_TABLES = {"checkpoints", "checkpoint_migrations"}
UNUSED_LANGGRAPH_STORE = {"store", "store_migrations"}


def _engine(conninfo: str) -> AsyncEngine:
    return create_postgres_engine(conninfo, poolclass=NullPool)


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
    assert not tables & UNUSED_LANGGRAPH_STORE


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
            f"CREATE ROLE {role} LOGIN PASSWORD 'app' IN ROLE pg_read_all_data, pg_write_all_data".encode()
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
            await admin.execute(f"DROP OWNED BY {role}".encode())
            await admin.execute(f"DROP ROLE {role}".encode())


async def test_the_release_step_drops_core_documents_of_a_retired_type(
    fresh_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: an older database's insights_md row (retired in #1094) failed the doc_type CHECK."""
    async with await psycopg.AsyncConnection.connect(fresh_database, autocommit=True) as conn:
        await conn.execute(
            "CREATE TABLE memory_documents (id uuid PRIMARY KEY, user_id varchar NOT NULL,"
            " doc_type varchar(20) NOT NULL, content text NOT NULL, version integer NOT NULL,"
            " history jsonb NOT NULL, updated_at timestamptz NOT NULL)"
        )
        await conn.execute(
            "INSERT INTO memory_documents VALUES"
            " (gen_random_uuid(), %(user)s, 'insights_md', '', 1, '[]', now()),"
            " (gen_random_uuid(), %(user)s, 'user_md', '', 1, '[]', now())",
            {"user": "6812f0b3c9a14e2b7d5a91cc"},
        )
    monkeypatch.setattr(settings, "POSTGRES_URL", fresh_database)
    _run_as(monkeypatch, DeploymentKind.PRODUCTION)

    await migrate_schema()

    async with await psycopg.AsyncConnection.connect(fresh_database) as conn:
        cursor = await conn.execute("SELECT doc_type FROM memory_documents")
        assert await cursor.fetchall() == [("user_md",)]


async def test_the_release_step_unforks_a_memory_superseded_twice(
    fresh_database: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: an older build superseded one memory twice, and uq_memories_parent refused the fork."""
    parent, first, second, grandchild = uuid4(), uuid4(), uuid4(), uuid4()
    async with await psycopg.AsyncConnection.connect(fresh_database, autocommit=True) as conn:
        await conn.execute(
            "CREATE TABLE memories (id uuid PRIMARY KEY, user_id varchar NOT NULL,"
            " kind varchar(20) NOT NULL, content text NOT NULL, category_path varchar(255) NOT NULL,"
            " occurred_start timestamptz, occurred_end timestamptz, mentioned_at timestamptz NOT NULL,"
            " version integer NOT NULL, is_latest boolean NOT NULL, parent_id uuid, root_id uuid,"
            " relation_type varchar(20), is_forgotten boolean NOT NULL, forget_after timestamptz,"
            " forget_reason varchar(200), source_type varchar(20) NOT NULL, source_id varchar,"
            " importance double precision NOT NULL, metadata_json jsonb NOT NULL,"
            " search_tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,"
            " created_at timestamptz NOT NULL, updated_at timestamptz NOT NULL,"
            " shelf_life varchar(20) NOT NULL DEFAULT 'durable')"
        )
        for memory, parent_id, age in (
            (parent, None, 4),
            (first, parent, 3),
            (second, parent, 2),
            (grandchild, first, 1),
        ):
            await conn.execute(
                "INSERT INTO memories (id, user_id, kind, content, category_path, mentioned_at,"
                " version, is_latest, parent_id, root_id, relation_type, is_forgotten, source_type,"
                " importance, metadata_json, created_at, updated_at) VALUES (%(id)s, %(user)s,"
                " 'fact', 'x', 'a', now(), 1, true, %(parent)s, %(root)s,"
                " CASE WHEN %(parent)s::uuid IS NULL THEN NULL ELSE 'updates' END, false,"
                " 'conversation', 0.5, '{}', now() - make_interval(hours => %(age)s), now())",
                {
                    "id": memory,
                    "user": "6812f0b3c9a14e2b7d5a91cc",
                    "parent": parent_id,
                    "root": None if parent_id is None else parent,
                    "age": age,
                },
            )
    monkeypatch.setattr(settings, "POSTGRES_URL", fresh_database)
    _run_as(monkeypatch, DeploymentKind.PRODUCTION)

    await migrate_schema()

    async with await psycopg.AsyncConnection.connect(fresh_database) as conn:
        cursor = await conn.execute("SELECT id, parent_id, root_id FROM memories")
        links = {
            memory: (parent_id, root_id) for memory, parent_id, root_id in await cursor.fetchall()
        }
    assert links == {
        parent: (None, None),
        first: (parent, parent),
        second: (None, parent),
        grandchild: (first, parent),
    }
