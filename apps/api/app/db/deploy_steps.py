"""Which release steps have been applied, and the lock that lets one runner apply them at a time.

The lock is a session advisory lock held on its own connection for the whole release: a second
runner waits on it, then finds the steps applied. A runner that dies drops its connection and
Postgres releases the lock with it, so no claim is ever left behind to go stale.
"""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.constants.db import RELEASE_STEPS_LOCK_ID
from app.db import postgresql
from app.db.tables.release import DeployStepRow
from app.db.unit_of_work import unit_of_work


@asynccontextmanager
async def release_lock(on_wait: Callable[[], None]) -> AsyncIterator[None]:
    """Hold the release lock for the block, calling on_wait first when another runner holds it."""
    engine = await postgresql.get_postgresql_engine()
    async with engine.connect() as connection:
        taken = await connection.scalar(select(func.pg_try_advisory_lock(RELEASE_STEPS_LOCK_ID)))
        if not taken:
            on_wait()
            await connection.execute(select(func.pg_advisory_lock(RELEASE_STEPS_LOCK_ID)))
        # A session lock outlives the transaction; ending it keeps the connection idle, not open.
        await connection.commit()
        try:
            yield
        finally:
            await connection.execute(select(func.pg_advisory_unlock(RELEASE_STEPS_LOCK_ID)))
            await connection.commit()


async def applied_steps() -> set[str]:
    """Return the names of every step that has run to completion."""
    async with unit_of_work() as uow:
        names = (await uow.execute(select(DeployStepRow.name))).scalars().all()
    return set(names)


async def mark_applied(name: str) -> None:
    """Record that the step has run to completion."""
    async with unit_of_work() as uow:
        await uow.execute(pg_insert(DeployStepRow).values(name=name).on_conflict_do_nothing())
