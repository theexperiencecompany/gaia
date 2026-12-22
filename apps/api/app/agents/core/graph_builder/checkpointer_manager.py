"""LangGraph checkpointing backed by Postgres, lazily provided.

Flow
- Requires POSTGRES_URL from app.config.settings.
- @lazy_provider registers a provider for the checkpointer.
- First providers.aget(...) creates an async pool and checkpointer, then reuses it.
- Use helpers get_checkpointer_manager().

Add/change config
- Set POSTGRES_URL in settings; in dev it can be Optional.
- To alter pool size, adjust CheckpointerManager init params.
"""

import asyncio
from typing import TypedDict, cast

from langgraph.checkpoint.postgres.aio import (
    AsyncPostgresSaver,
)
from psycopg import AsyncConnection
from psycopg.rows import DictRow, TupleRow
from psycopg.sql import SQL, Identifier
from psycopg_pool import AsyncConnectionPool

from app.config.settings import settings
from app.constants.db import (
    LANGGRAPH_REDUNDANT_INDEXES,
    LANGGRAPH_SETUP_LOCK_ATTEMPTS,
    LANGGRAPH_SETUP_LOCK_ID,
    LANGGRAPH_SETUP_LOCK_POLL_SECONDS,
)
from app.core.lazy_loader import MissingKeyStrategy, lazy_provider, providers


class _SessionSettings(TypedDict):
    autocommit: bool
    prepare_threshold: int


#: Every checkpointer connection's session: autocommit, since the saver's DDL builds indexes
#: concurrently, and every query prepared on first run (PgBouncer tracks protocol-level ones).
SESSION_SETTINGS: _SessionSettings = _SessionSettings(autocommit=True, prepare_threshold=0)


class CheckpointerManager:
    """A manager class to handle checkpointer initialization and lifecycle."""

    def __init__(
        self, conninfo: str, max_pool_size: int = settings.POSTGRES_CHECKPOINTER_POOL_SIZE
    ) -> None:
        self.conninfo = conninfo
        self.max_pool_size = max_pool_size
        # Tuple rows, deliberately — see the note in setup() on the dict_row cast.
        self.pool: AsyncConnectionPool[AsyncConnection[TupleRow]] | None = None
        self.checkpointer: AsyncPostgresSaver | None = None

    async def setup(self) -> "CheckpointerManager":
        """Initialize the connection pool and checkpointer."""
        # Swarm VXLAN drops idle TCP after ~15 min (conntrack timeout); without
        # keepalives + pool recycling the pool hands out dead sockets. Defence
        # in depth: libpq keepalives, max_idle/max_lifetime recycling, check=....
        connection_kwargs = {
            **SESSION_SETTINGS,
            "keepalives": 1,
            "keepalives_idle": 30,
            "keepalives_interval": 10,
            "keepalives_count": 5,
        }

        self.pool = AsyncConnectionPool(
            conninfo=self.conninfo,
            min_size=1,
            max_size=self.max_pool_size,
            max_idle=300,  # close connections idle for > 5 min
            max_lifetime=1800,  # recycle every 30 min regardless
            kwargs=connection_kwargs,
            check=AsyncConnectionPool.check_connection,
            open=False,
            timeout=30,
        )
        await self.pool.open(wait=True, timeout=30)

        # AsyncPostgresSaver sets row_factory=dict_row on every cursor itself,
        # so the pool's own factory is irrelevant — kept on default tuple rows
        # since other callers (cleanup, retention) index by position.
        self.checkpointer = AsyncPostgresSaver(
            conn=cast(AsyncConnectionPool[AsyncConnection[DictRow]], self.pool)  # ty: ignore[disjoint-cast]  # the saver sets its own row factory on every cursor
        )
        if settings.deployment.migrates_on_boot:
            await migrate_langgraph_tables(self.conninfo)
        return self

    async def close(self) -> None:
        """Close the connection pool and cleanup resources."""
        if self.pool:
            await self.pool.close()

    def get_pool(self) -> AsyncConnectionPool[AsyncConnection[TupleRow]]:
        """Get the initialized connection pool."""
        if self.pool is None:
            raise RuntimeError("Checkpointer has not been initialized. Call setup() first.")
        return self.pool

    def get_checkpointer(self) -> AsyncPostgresSaver:
        """Get the initialized checkpointer."""
        if not self.checkpointer:
            raise RuntimeError("Checkpointer has not been initialized. Call setup() first.")
        return self.checkpointer


async def migrate_langgraph_tables(conninfo: str) -> None:
    """Create or migrate the checkpointer's tables, one starter at a time, minus their redundant indexes."""
    # A session lock on an autocommit connection, held across the setup, so concurrent
    # starters (dev API replicas, xdist workers, two release runners) run the DDL in turn.
    async with await AsyncConnection.connect(
        conninfo,
        autocommit=SESSION_SETTINGS["autocommit"],
        prepare_threshold=SESSION_SETTINGS["prepare_threshold"],
    ) as conn:
        await _take_setup_lock(conn)
        try:
            # The saver sets dict rows on every cursor it opens, as on the pool.
            await AsyncPostgresSaver(conn=cast(AsyncConnection[DictRow], conn)).setup()
            for index in LANGGRAPH_REDUNDANT_INDEXES:
                await conn.execute(
                    SQL("DROP INDEX CONCURRENTLY IF EXISTS {}").format(Identifier(index))
                )
        finally:
            await conn.execute("SELECT pg_advisory_unlock(%s)", (LANGGRAPH_SETUP_LOCK_ID,))


async def _take_setup_lock(conn: AsyncConnection[TupleRow]) -> None:
    """Take the setup lock without waiting inside a statement, which the holder's concurrent index build would wait on."""
    for _ in range(LANGGRAPH_SETUP_LOCK_ATTEMPTS):
        cursor = await conn.execute("SELECT pg_try_advisory_lock(%s)", (LANGGRAPH_SETUP_LOCK_ID,))
        row = await cursor.fetchone()
        if row is not None and row[0]:
            return
        await asyncio.sleep(LANGGRAPH_SETUP_LOCK_POLL_SECONDS)
    raise RuntimeError(
        f"LangGraph setup lock {LANGGRAPH_SETUP_LOCK_ID} still held by another starter "
        f"after {LANGGRAPH_SETUP_LOCK_ATTEMPTS} attempts"
    )


@lazy_provider(
    name="checkpointer_manager",
    required_keys=[settings.POSTGRES_URL],
    strategy=MissingKeyStrategy.WARN,
    auto_initialize=True,
    warning_message="PostgreSQL URL not configured. Langraph checkpointing features will be disabled. Langraph graph persistence will not work.",
)
async def init_checkpointer_manager() -> CheckpointerManager:
    """
    Initialize the main checkpointer manager.

    Returns:
        CheckpointerManager: The main checkpointer manager
    """
    conninfo: str = settings.POSTGRES_URL
    manager = CheckpointerManager(conninfo=conninfo)
    await manager.setup()
    return manager


async def get_checkpointer_manager() -> CheckpointerManager:
    """
    Get the main checkpointer manager instance.

    Returns:
        CheckpointerManager: The main checkpointer manager
    """
    manager = await providers.aget("checkpointer_manager")
    if not manager:
        raise RuntimeError("Checkpointer manager is not available")
    return cast(CheckpointerManager, manager)
