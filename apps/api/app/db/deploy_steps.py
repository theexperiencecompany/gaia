"""The lock that lets one release runner apply the release steps at a time.

The lock is a session advisory lock held on its own connection for the whole release: a second
runner waits on it, then finds the steps applied. A runner that dies drops its connection and
Postgres releases the lock with it, so no claim is ever left behind to go stale. The connection
is the migrator's direct one: the app's URL may go through a transaction-mode pooler, which
hands each transaction a different server session and so cannot hold a session lock.
"""

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager

from sqlalchemy import func, select, text
from sqlalchemy.pool import NullPool

from app.config.settings import settings
from app.constants.db import RELEASE_STEPS_LOCK_ID
from app.db.postgresql import create_postgres_engine


@asynccontextmanager
async def release_lock(on_wait: Callable[[], None]) -> AsyncGenerator[None]:
    """Hold the release lock for the block, calling on_wait first when another runner holds it."""
    # pragma: no mutate start — the dispose in the finally closes a pooled connection just as NullPool does
    engine = create_postgres_engine(
        settings.POSTGRES_MIGRATION_URL or settings.POSTGRES_URL, poolclass=NullPool
    )
    # pragma: no mutate end
    try:
        async with engine.connect() as connection:
            taken = await connection.scalar(
                select(func.pg_try_advisory_lock(RELEASE_STEPS_LOCK_ID))
            )
            if not taken:
                on_wait()
                # Waiting out another runner's whole release is the point; the role's lock_timeout is not.
                # pragma: no mutate start — SQL keywords and setting names are case-insensitive
                await connection.execute(text("SET LOCAL lock_timeout = 0"))
                # pragma: no mutate end
                await connection.execute(select(func.pg_advisory_lock(RELEASE_STEPS_LOCK_ID)))
            # A session lock outlives the transaction; ending it keeps the connection idle, not open.
            await connection.commit()
            try:
                yield
            finally:
                # pragma: no mutate start — closing the connection right after frees the lock too
                await connection.execute(select(func.pg_advisory_unlock(RELEASE_STEPS_LOCK_ID)))
                # pragma: no mutate end
                await connection.commit()
    finally:
        await engine.dispose()
