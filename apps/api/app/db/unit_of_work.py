"""One Postgres transaction per service operation, and the side effects that wait for its commit.

"async with unit_of_work() as uow" opens the transaction; every repository call made inside
the block, however deep, joins it through a context variable, so a service writes several rows
atomically without threading a session through its call chain, and a repository call made
outside any unit runs in a short transaction of its own (the same single-call atomicity a Mongo
write had). A nested unit_of_work() joins the outer one. Work that must not happen unless the
writes land (ARQ enqueue, email, analytics, cache refresh) is registered with uow.after_commit
and runs once the outermost unit commits; a unit that raises or is discarded rolls back and
drops it. The connection is taken on the first statement, so a unit that reads nothing costs no
round trip. See app/db/repositories/CLAUDE.md.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar

from sqlalchemy import Executable, Result
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncTransaction

from app.db import postgresql
from shared.py.wide_events import log

#: A side effect run after commit: a coroutine factory, so it starts only once the writes landed.
AfterCommit = Callable[[], Awaitable[None]]


class AfterCommitError(ExceptionGroup[Exception]):
    """Side effects that failed after their unit committed; the writes stand, every effect ran."""


class UnitOfWork:
    """One open transaction: the statements repositories run in it and the effects awaiting its commit.

    Statements are serialized on a lock, so concurrent repository calls inside one unit
    (an asyncio.gather) take turns on the one connection instead of colliding on it.
    """

    def __init__(self) -> None:
        self._connection: AsyncConnection | None = None
        self._transaction: AsyncTransaction | None = None
        self._lock = asyncio.Lock()
        self._effects: list[AfterCommit] = []
        self._discarded = False
        self._written: set[str] = set()
        self.closed = False

    def after_commit(self, effect: AfterCommit) -> None:
        """Run effect once this unit commits; dropped if it rolls back or is discarded."""
        self._effects.append(effect)

    def mark_written(self, cache_scope: str) -> None:
        """Record that this unit wrote under cache_scope, so its reads there skip the cache until commit."""
        self._written.add(cache_scope)

    def discard(self) -> None:
        """Roll the unit back when its block ends, as if it never ran, and drop its effects."""
        self._discarded = True

    async def execute(self, statement: Executable) -> Result[tuple[object, ...]]:
        """Run statement inside this unit's transaction, opening it on first use."""
        async with self._lock:
            if self._connection is None:
                engine = await postgresql.get_postgresql_engine()
                self._connection = await engine.connect()
                self._transaction = await self._connection.begin()
            return await self._connection.execute(statement)

    async def _finish(self, *, commit: bool) -> None:
        self.closed = True
        if self._connection is None or self._transaction is None:
            return
        try:
            if commit:
                await self._transaction.commit()
            else:
                await self._transaction.rollback()
        finally:
            await self._connection.close()

    async def _run_effects(self) -> None:
        failures: list[Exception] = []
        for effect in self._effects:
            try:
                await effect()
            except Exception as error:
                log.error(
                    "[unit_of_work] side effect failed after commit",
                    effect=getattr(effect, "__qualname__", type(effect).__name__),
                    error=str(error),
                    error_type=type(error).__name__,
                )
                failures.append(error)
        if failures:
            raise AfterCommitError("side effects failed after commit", failures)


_current: ContextVar[UnitOfWork | None] = ContextVar("unit_of_work", default=None)


@asynccontextmanager
async def unit_of_work() -> AsyncIterator[UnitOfWork]:
    """Open a transaction, or join the one already open in this context.

    A unit that already closed does not count as open: a task spawned inside one that
    outlives it starts its own.
    """
    outer = _current.get()
    if outer is not None and not outer.closed:
        yield outer
        return
    uow = UnitOfWork()
    token = _current.set(uow)
    try:
        yield uow
    except BaseException:
        await uow._finish(commit=False)
        raise
    finally:
        _current.reset(token)
    if uow._discarded:
        await uow._finish(commit=False)
        return
    await uow._finish(commit=True)
    await uow._run_effects()


def written_in_open_unit(cache_scope: str) -> bool:
    """Whether the unit open in this context wrote under cache_scope: its reads there must bypass the cache.

    The cache holds committed state, and this unit's own writes are not committed yet, so a
    cached copy would hide them; a read of them must not be published either.
    """
    uow = _current.get()
    return uow is not None and not uow.closed and cache_scope in uow._written
