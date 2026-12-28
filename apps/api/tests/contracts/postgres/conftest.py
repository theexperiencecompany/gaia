"""Real-Postgres fixtures for the Postgres repository contracts and the billing pilot.

Each xdist worker of each checkout gets its own database beside DATABASE_URL's
(<db>_pgrepo_<checkout>_<worker>), migrated to head once, and every test starts from empty
tables, so tests may count rows freely. The engine is patched into
app.db.postgresql.get_postgresql_engine, the seam unit_of_work dials through. Redis comes from
the contract conftest's autouse fixture. Every statement a repository sends is EXPLAINed when
the test ends, and a filtered read no index serves fails it (index_plans.py). Each is then replayed
on a database where every table is full, and one that reads far more than it returns fails it
(volume_scan.py).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
import uuid

import pytest
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests._harness.waits import until
from tests.contracts.postgres.index_plans import StatementRecorder, explain_unindexed
from tests.contracts.postgres.volume_scan import judged_at_volume
from tests.helpers import (
    create_test_engine,
    ensure_migrated_database,
    ensure_postgres_conversation,
    ensure_postgres_user,
    worker_database_url,
)
from tests.unit.services.conversation.runtime_doubles import FakeClock
from tests.unit.services.conversation.test_conversation_log_contract import UID

from app.agents.core.graph_builder.checkpointer_manager import CheckpointerManager
from app.config.oauth_config import OAUTH_INTEGRATIONS
from app.config.settings import settings
import app.db.postgresql as postgresql_module
from app.db.repositories.conversation_log import ConversationLogRepository
from app.db.repositories.integrations import integration_repository
from app.db.repositories.plans import plan_repository
from app.db.tables import metadata
from app.models.oauth_models import OAuthIntegration
from app.models.payment_models import PlanDocument, PlanDuration, PlanTier
from app.services.conversation.log_store import ConversationLogStore

#: Inserts the users row a user-owned row's foreign key needs, returning its id.
MakeUser = Callable[[str], Awaitable[str]]
#: Registers the platform integrations row a record naming an id outside the catalogue needs.
MakeIntegration = Callable[[str], Awaitable[str]]
#: Sets a per-database session default (a planner switch, the time zone) until the test ends.
SetDatabaseSetting = Callable[[str, str], Awaitable[None]]


#: Emptying the tables leaves ~100 KB of dead rows in pg_class each time, and autovacuum is off here:
#: 23,000 tests of one mutation shard filled the server's 2 GB and failed every module after it.
CATALOG_MAX_BYTES = 8 * 1024 * 1024
CATALOG_CHECK_EVERY = 25
_TRUNCATE_COUNTS: dict[str, int] = {}
_CATALOG_NEEDS_VACUUM: set[str] = set()
_ALL_TABLES_SQL = ", ".join(f'"{table.name}"' for table in metadata.sorted_tables)
_KNOWN_TABLES = frozenset(table.name for table in metadata.sorted_tables)
_NAMED_WRITES = ("INSERT", "UPDATE", "DELETE")
#: Per-worker dirty tables written by the previous test; None means full TRUNCATE required.
_DIRTY_TABLES: dict[str, set[str] | None] = {}
_PLATFORM_SEEDED: set[str] = set()


def _written_tables_from(sql: str) -> set[str] | None:
    """Return table names a DML statement writes, empty set for read-only SELECT, or None for DDL/unknown."""
    head = sql.lstrip().upper()
    if head.startswith(
        ("SELECT", "EXPLAIN", "SET", "SHOW", "BEGIN", "COMMIT", "ROLLBACK", "SAVEPOINT", "RELEASE")
    ):
        return set()
    if not head.startswith(_NAMED_WRITES):
        return None
    words = sql.replace("(", " ").replace(";", " ").split()
    found = {
        words[idx + 1].strip('"').split(".")[-1].strip('"')
        for idx, word in enumerate(words[:-1])
        if word.upper() in {"INTO", "UPDATE", "FROM"}
    }
    matched = found & _KNOWN_TABLES
    return matched if matched else None


async def _reset_dirty_tables(engine: AsyncEngine, url: str) -> bool:
    """Reset only tables written by the previous test via fast reverse-FK DELETE (~1ms vs ~100ms TRUNCATE).

    Returns True when the platform integrations catalogue must be (re-)seeded.
    """
    dirty = _DIRTY_TABLES.pop(url, None)
    if dirty is None or url not in _PLATFORM_SEEDED:
        await empty_every_table(engine, url_key=url)
        _PLATFORM_SEEDED.discard(url)
        return True
    if not dirty:
        return False
    async with engine.begin() as connection:
        for table in reversed(metadata.sorted_tables):
            if table.name in dirty:
                await connection.execute(table.delete())
    if "integrations" in dirty:
        _PLATFORM_SEEDED.discard(url)
        return True
    return False


async def empty_every_table(engine: AsyncEngine, *, url_key: str = "") -> None:
    """Empty every table, and rebuild the catalog's own table once that has left it too large."""
    count = _TRUNCATE_COUNTS.get(url_key, 0) + 1
    _TRUNCATE_COUNTS[url_key] = count
    check_size = count % CATALOG_CHECK_EVERY == 0 or url_key in _CATALOG_NEEDS_VACUUM
    size = 0
    async with engine.begin() as connection:
        await connection.execute(text(f"TRUNCATE {_ALL_TABLES_SQL} CASCADE"))
        if check_size:
            size = int(await connection.scalar(text("SELECT pg_relation_size('pg_class')")) or 0)
    if size > CATALOG_MAX_BYTES:
        async with engine.connect() as connection:
            await connection.execution_options(isolation_level="AUTOCOMMIT")
            await connection.execute(text("VACUUM FULL pg_class"))
            reclaimed = int(
                await connection.scalar(text("SELECT pg_relation_size('pg_class')")) or 0
            )
        if reclaimed > CATALOG_MAX_BYTES:
            _CATALOG_NEEDS_VACUUM.add(url_key)
        else:
            _CATALOG_NEEDS_VACUUM.discard(url_key)
    elif check_size:
        _CATALOG_NEEDS_VACUUM.discard(url_key)


@pytest.fixture
async def pg_engine(
    monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> AsyncIterator[AsyncEngine]:
    """Return this worker's migrated database with every table emptied, wired into the app's engine accessor."""
    url = worker_database_url("pgrepo")
    await ensure_migrated_database(url)
    # A database_setting is read at login, so only its tests log in for every operation.
    has_db_setting = "database_setting" in request.fixturenames
    engine = create_test_engine(url, pooled=not has_db_setting)
    need_platform_seed = await _reset_dirty_tables(engine, url)

    async def engine_accessor() -> AsyncEngine:
        return engine

    monkeypatch.setattr(postgresql_module, "get_postgresql_engine", engine_accessor)
    monkeypatch.setattr(settings, "POSTGRES_URL", url)
    if need_platform_seed:
        await integration_repository.register_platform(OAUTH_INTEGRATIONS)
        _PLATFORM_SEEDED.add(url)
    recorder = StatementRecorder()
    written: set[str] = set()
    need_full_reset = has_db_setting

    def _track_writes(_conn: object, _cursor: object, statement: str, *_rest: object) -> None:
        nonlocal need_full_reset
        if need_full_reset:
            return
        tables = _written_tables_from(statement)
        if tables is None:
            need_full_reset = True
        else:
            written.update(tables)

    event.listen(engine.sync_engine, "before_cursor_execute", recorder)
    event.listen(engine.sync_engine, "before_cursor_execute", _track_writes)
    try:
        yield engine
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", recorder)
        event.remove(engine.sync_engine, "before_cursor_execute", _track_writes)
        _DIRTY_TABLES[url] = None if need_full_reset else written
    issued = list(recorder.statements.values())
    unindexed = await explain_unindexed(engine, issued, cache_key=url)
    await engine.dispose()
    costly = await judged_at_volume(issued)
    assert not unindexed, "finders whose filter no index serves:\n" + "\n".join(
        str(scan) for scan in unindexed
    )
    assert not costly, "finders whose cost grows with everyone's rows (volume_scan.py):\n" + (
        "\n".join(str(read) for read in costly)
    )


@pytest.fixture
async def database_setting(pg_engine: AsyncEngine) -> AsyncIterator[SetDatabaseSetting]:
    """Return a setter of this database's session default for a setting, reset at teardown."""
    names: list[str] = []

    async def alter(name: str, value: str) -> None:
        names.append(name)
        async with pg_engine.begin() as connection:
            await connection.execute(
                text(
                    f"DO $$ BEGIN EXECUTE format('ALTER DATABASE %I SET {name} = %L',"
                    f" current_database(), '{value}'); END $$"
                )
            )

    yield alter
    for name in names:
        async with pg_engine.begin() as connection:
            await connection.execute(
                text(
                    f"DO $$ BEGIN EXECUTE format('ALTER DATABASE %I RESET {name}',"
                    " current_database()); END $$"
                )
            )


@pytest.fixture
async def scans_in_heap_order(database_setting: SetDatabaseSetting) -> None:
    """Keep the planner off every index, so rows come back as stored unless the query orders them."""
    for setting in ("enable_indexscan", "enable_bitmapscan", "enable_indexonlyscan"):
        await database_setting(setting, "off")


@pytest.fixture
def make_integration(pg_engine: AsyncEngine) -> MakeIntegration:
    """Return a registrar of platform integration rows for ids outside the code catalogue."""

    async def register(integration_id: str) -> str:
        await integration_repository.register_platform(
            [
                OAuthIntegration(
                    id=integration_id,
                    name=integration_id,
                    description="",
                    category="test",
                    provider=integration_id,
                    managed_by="internal",
                )
            ]
        )
        return integration_id

    return register


async def await_lock_wait(engine: AsyncEngine, *, longer_than: str = "0") -> None:
    """Return once some other session of this database is blocked on a lock, for longer_than on the server's clock."""

    async def waiting() -> object:
        async with engine.connect() as connection:
            return await connection.scalar(
                text(
                    "SELECT count(*) FROM pg_locks JOIN pg_stat_activity USING (pid)"
                    " WHERE datname = current_database() AND NOT granted"
                    " AND clock_timestamp() - waitstart > CAST(CAST(:longer_than AS text) AS interval)"
                ),
                {"longer_than": longer_than},
            )

    await until(waiting, "a session waiting on a lock", every=0.01)


@pytest.fixture
def make_user(pg_engine: AsyncEngine) -> MakeUser:
    """Return an inserter of bare users rows."""

    async def insert(user_id: str) -> str:
        await ensure_postgres_user(pg_engine, user_id)
        return user_id

    return insert


@pytest.fixture
async def pro_plan(pg_engine: AsyncEngine) -> PlanDocument:
    """Put the Pro plan the billing deliveries sell in the catalogue; without it they grant nothing."""
    now = datetime.now(UTC)
    return await plan_repository.create(
        PlanDocument(
            name="Pro",
            plan_type=PlanTier.PRO,
            amount=3000,
            currency="USD",
            duration=PlanDuration.MONTHLY,
            dodo_product_id="pdt_pro",
            created_at=now,
            updated_at=now,
        )
    )


@pytest.fixture
async def conversation(pg_engine: AsyncEngine) -> str:
    """Return the id of a fresh conversation head owned by UID."""
    conversation_id = f"c-{uuid.uuid4().hex}"
    await ensure_postgres_conversation(pg_engine, conversation_id, UID)
    return conversation_id


@pytest.fixture
async def checkpointer(pg_engine: AsyncEngine) -> AsyncIterator[CheckpointerManager]:
    """Yield a checkpointer over this worker's database."""
    del pg_engine
    manager = CheckpointerManager(
        conninfo=worker_database_url("pgrepo").replace("postgresql+asyncpg", "postgresql")
    )
    await manager.setup()
    yield manager
    await manager.close()


@pytest.fixture
def log() -> ConversationLogStore:
    """Return the stored conversation log on a fake clock."""
    return ConversationLogStore(ConversationLogRepository(), FakeClock())
