"""The lock that lets one release runner apply the release steps at a time.

The lock is a session advisory lock held on its own connection for the whole release: a second
runner waits on it, then finds the steps applied. A runner that dies drops its connection and
Postgres releases the lock with it, so no claim is ever left behind to go stale.
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from sqlalchemy import func, select, text

from app.constants.db import RELEASE_STEPS_LOCK_ID
from app.db import postgresql


@asynccontextmanager
async def release_lock(on_wait: Callable[[], None]) -> AsyncIterator[None]:
    """Hold the release lock for the block, calling on_wait first when another runner holds it."""
    engine = await postgresql.get_postgresql_engine()
    async with engine.connect() as connection:
        taken = await connection.scalar(select(func.pg_try_advisory_lock(RELEASE_STEPS_LOCK_ID)))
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
            await connection.execute(select(func.pg_advisory_unlock(RELEASE_STEPS_LOCK_ID)))
            await connection.commit()
