"""The post-deploy release against real Postgres: each step once, in order, a failure retried."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from urllib.parse import urlencode, urlsplit, urlunsplit

import psycopg
import pytest
from redis.asyncio import Redis
from scripts.schema_db import role_timeout_violations
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import SetDatabaseSetting
from tests.factories import make_user_id
from tests.helpers import (
    ensure_postgres_conversation,
    ensure_postgres_user,
    worker_database_url,
    worker_redis_url,
)

from app.config.settings import settings
from app.constants.db import RELEASE_STEPS_LOCK_ID
from app.constants.workflows import EXECUTE_WORKFLOW_TASK, WorkflowDelivery
from app.db.deploy_steps import release_lock
import app.db.postgresql as postgresql_module
from app.db.repositories.workflows import workflow_repository
from app.db.role_timeouts import APP_ROLE_TIMEOUTS, MIGRATOR_ROLE_TIMEOUTS
from app.db.tables.release import DeployStepRow
from app.models.workflow_models import TriggerConfig, TriggerType, WorkflowDocument
from app.services.workflow.scheduler import workflow_scheduler
from scripts import post_deploy


@pytest.fixture
def steps(pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch) -> dict[str, AsyncMock]:
    fakes = {name: AsyncMock() for name in ("first", "second")}
    monkeypatch.setattr(post_deploy, "POST_DEPLOY_STEPS", tuple(fakes.items()))
    return fakes


@pytest.fixture(autouse=True)
def _release_lock_on_this_workers_database(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the per-database lock off the one database every xdist worker shares."""
    monkeypatch.setattr(settings, "POSTGRES_MIGRATION_URL", worker_database_url("pgrepo"))


async def _recorded(engine: AsyncEngine) -> list[str]:
    async with engine.connect() as connection:
        return list((await connection.scalars(select(DeployStepRow.name))).all())


async def test_a_dry_run_runs_each_step_as_a_dry_run_and_marks_nothing(
    steps: dict[str, AsyncMock], pg_engine: AsyncEngine
) -> None:
    assert await post_deploy.run_post_deploy(apply=False) == []

    for step in steps.values():
        step.assert_awaited_once_with(apply=False)
    assert await _recorded(pg_engine) == []


async def test_each_step_applies_once_in_order_and_never_again(
    steps: dict[str, AsyncMock], pg_engine: AsyncEngine
) -> None:
    assert await post_deploy.run_post_deploy(apply=True) == ["first", "second"]
    assert await post_deploy.run_post_deploy(apply=True) == []

    for step in steps.values():
        step.assert_awaited_once_with(apply=True)
    assert sorted(await _recorded(pg_engine)) == ["first", "second"]


async def test_a_failed_step_stops_the_run_and_is_retried_next_time(
    steps: dict[str, AsyncMock],
) -> None:
    steps["first"].side_effect = [RuntimeError("database blip"), None]

    with pytest.raises(RuntimeError, match="database blip"):
        await post_deploy.run_post_deploy(apply=True)
    steps["second"].assert_not_awaited()

    assert await post_deploy.run_post_deploy(apply=True) == ["first", "second"]


async def test_a_second_runner_waits_for_the_first_then_finds_its_steps_applied(
    steps: dict[str, AsyncMock],
) -> None:
    holding = asyncio.Event()
    finish = asyncio.Event()

    async def long_first(apply: bool) -> None:
        holding.set()
        await finish.wait()

    steps["first"].side_effect = long_first
    first = asyncio.create_task(post_deploy.run_post_deploy(apply=True))
    await holding.wait()
    second = asyncio.create_task(post_deploy.run_post_deploy(apply=True))
    await asyncio.sleep(0.2)
    assert not second.done()

    finish.set()
    assert await asyncio.wait_for(first, timeout=5) == ["first", "second"]
    assert await asyncio.wait_for(second, timeout=5) == []
    assert steps["first"].await_count == 1


async def test_a_runner_stopped_mid_step_frees_the_lock_and_leaves_the_step_pending(
    steps: dict[str, AsyncMock],
) -> None:
    holding = asyncio.Event()

    async def hangs_the_first_time(apply: bool) -> None:
        if not holding.is_set():
            holding.set()
            await asyncio.Event().wait()

    steps["first"].side_effect = hangs_the_first_time
    dying = asyncio.create_task(post_deploy.run_post_deploy(apply=True))
    await asyncio.wait_for(holding.wait(), timeout=5)
    dying.cancel()
    with pytest.raises(asyncio.CancelledError):
        await dying

    run = post_deploy.run_post_deploy(apply=True)
    assert await asyncio.wait_for(run, timeout=5) == ["first", "second"]


async def test_the_lock_tells_the_caller_it_is_waiting_only_while_another_runner_holds_it(
    pg_engine: AsyncEngine,
) -> None:
    waits: list[datetime] = []
    async with release_lock(on_wait=lambda: waits.append(datetime.now(UTC))):
        assert waits == []
        waiting = asyncio.Event()
        inner = asyncio.create_task(_take_lock(waits, waiting))
        await asyncio.wait_for(waiting.wait(), timeout=5)
        assert len(waits) == 1
        assert not inner.done()
    await asyncio.wait_for(inner, timeout=timedelta(seconds=5).total_seconds())


@pytest.mark.regression
async def test_the_lock_is_held_by_the_migrator_on_its_direct_url_not_by_the_app_pool(
    app_role: str, pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The app URL goes through PgBouncer in transaction mode, which cannot keep a session lock."""
    app_engine = postgresql_module.create_postgres_engine(settings.POSTGRES_URL)

    async def app_accessor() -> AsyncEngine:
        return app_engine

    monkeypatch.setattr(postgresql_module, "get_postgresql_engine", app_accessor)
    async with release_lock(on_wait=lambda: None), pg_engine.connect() as observer:
        holders = (
            await observer.scalars(
                text(
                    "SELECT a.usename FROM pg_locks l JOIN pg_stat_activity a USING (pid) "
                    "WHERE l.locktype = 'advisory' AND l.objid = :lock_id"
                ),
                {"lock_id": RELEASE_STEPS_LOCK_ID},
            )
        ).all()
    await app_engine.dispose()
    assert holders
    assert app_role not in holders

    async with pg_engine.connect() as other_session:
        taken = await other_session.scalar(select(func.pg_try_advisory_lock(RELEASE_STEPS_LOCK_ID)))
        await other_session.scalar(select(func.pg_advisory_unlock(RELEASE_STEPS_LOCK_ID)))
    assert taken is True


async def test_a_waiting_runner_outwaits_the_roles_lock_timeout(
    pg_engine: AsyncEngine, database_setting: SetDatabaseSetting
) -> None:
    await database_setting("lock_timeout", "100ms")
    waits: list[datetime] = []
    async with release_lock(on_wait=lambda: None):
        inner = asyncio.create_task(_take_lock(waits))
        await asyncio.sleep(0.5)
        assert not inner.done()
    await asyncio.wait_for(inner, timeout=5)


async def _take_lock(waits: list[datetime], waiting: asyncio.Event | None = None) -> None:
    def on_wait() -> None:
        waits.append(datetime.now(UTC))
        if waiting is not None:
            waiting.set()

    async with release_lock(on_wait=on_wait):
        pass


@pytest.mark.regression
async def test_a_workflow_a_release_step_arms_is_queued_in_arq_at_once(
    steps: dict[str, AsyncMock],
    redis: Redis,
    redis_url: str,
    monkeypatch: pytest.MonkeyPatch,
    pg_engine: AsyncEngine,
) -> None:
    """Regression: the release job had no ARQ pool, so every workflow it activated went unqueued."""
    monkeypatch.setattr(settings, "REDIS_URL", worker_redis_url(redis_url))
    owner = make_user_id()
    await ensure_postgres_user(pg_engine, owner)
    workflow = await workflow_repository.create(
        WorkflowDocument(
            user_id=owner,
            title="Digest",
            prompt="p",
            steps=[],
            trigger_config=TriggerConfig(type=TriggerType.MANUAL),
            delivery=WorkflowDelivery.NOW,
        )
    )
    workflow_id = workflow.id
    armed: list[bool] = []

    async def first(apply: bool) -> None:
        at = datetime.now(UTC) + timedelta(hours=1)
        armed.append(await workflow_scheduler.schedule_workflow_execution(workflow_id, at))

    steps["first"].side_effect = first

    assert await post_deploy.release(apply=True) == ["first", "second"]

    assert armed == [True]
    assert await redis.keys(f"arq:job:{EXECUTE_WORKFLOW_TASK}:{workflow_id}:*") != []
    assert workflow_scheduler.arq_pool is None


async def test_a_fresh_install_releases_without_the_chunk_migration(pg_engine: AsyncEngine) -> None:
    await post_deploy.require_chunk_migration(apply=True)


async def test_an_install_holding_a_conversation_refuses_to_release_without_the_chunk_migration(
    pg_engine: AsyncEngine,
) -> None:
    await ensure_postgres_conversation(pg_engine, "c-held", make_user_id())

    with pytest.raises(RuntimeError, match="ChromaDB"):
        await post_deploy.require_chunk_migration(apply=True)


APP_PASSWORD = "app-role"


def _quoted(role: str) -> str:
    return '"' + role.replace('"', '""') + '"'


@pytest.fixture
async def app_role(pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[str]:
    """Point POSTGRES_URL at a role of its own, kept apart from the migrator the suite connects as."""
    migrator_url = worker_database_url("pgrepo")
    database = urlsplit(migrator_url).path.lstrip("/")
    # A quote in the name proves the release step quotes the identifiers it builds.
    role = f'gaia-app"{database}'
    async with pg_engine.begin() as connection:
        await connection.exec_driver_sql(f"DROP ROLE IF EXISTS {_quoted(role)}")
        await connection.exec_driver_sql(
            f"CREATE ROLE {_quoted(role)} LOGIN PASSWORD '{APP_PASSWORD}'"
        )
    parts = urlsplit(migrator_url)
    # The user rides in the query, so the URL's own user names no role: the release step must ask
    # the server, as it must of PlanetScale, whose URL user carries a routing suffix.
    app_url = urlunsplit(
        parts._replace(
            netloc=f"{parts.hostname}:{parts.port}",
            query=urlencode({"user": role, "password": APP_PASSWORD}),
        )
    )
    monkeypatch.setattr(settings, "POSTGRES_URL", app_url)
    monkeypatch.setattr(settings, "POSTGRES_MIGRATION_URL", migrator_url)
    yield role
    async with pg_engine.begin() as connection:
        await connection.exec_driver_sql(
            f'ALTER ROLE {_quoted(role)} IN DATABASE "{database}" RESET ALL'
        )
        await connection.exec_driver_sql(f"DROP ROLE {_quoted(role)}")
        await connection.exec_driver_sql(
            f'ALTER ROLE CURRENT_USER IN DATABASE "{database}" RESET ALL'
        )


def _sync_url(url: str) -> str:
    parts = urlsplit(url)
    return urlunsplit(parts._replace(scheme=parts.scheme.split("+", 1)[0]))


async def test_the_release_gives_each_role_its_timeouts_and_a_repeat_changes_nothing(
    app_role: str, pg_engine: AsyncEngine
) -> None:
    migrator = str(urlsplit(worker_database_url("pgrepo")).username)
    expected = {app_role: APP_ROLE_TIMEOUTS, migrator: MIGRATOR_ROLE_TIMEOUTS}

    await post_deploy.set_role_timeouts()
    await post_deploy.set_role_timeouts()

    with psycopg.connect(_sync_url(worker_database_url("pgrepo"))) as conn:
        assert role_timeout_violations(conn, expected) == []
        assert conn.execute("SHOW statement_timeout").fetchone() == ("1h",)


async def test_the_schema_check_names_a_role_timeout_that_drifted(
    app_role: str, pg_engine: AsyncEngine
) -> None:
    await post_deploy.set_role_timeouts()
    database = urlsplit(worker_database_url("pgrepo")).path.lstrip("/")
    async with pg_engine.begin() as connection:
        await connection.exec_driver_sql(
            f"ALTER ROLE {_quoted(app_role)} IN DATABASE \"{database}\" SET lock_timeout = '1s'"
        )

    with psycopg.connect(_sync_url(worker_database_url("pgrepo"))) as conn:
        problems = role_timeout_violations(conn, {app_role: APP_ROLE_TIMEOUTS})

    assert problems == [
        f"{app_role}: sessions do not start with lock_timeout = {APP_ROLE_TIMEOUTS['lock_timeout']}"
    ]
