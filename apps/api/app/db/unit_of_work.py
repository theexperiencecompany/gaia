"""One Postgres transaction per service operation, and the side effects that wait for its commit.

A function decorated @unit_of_work is one transaction: every repository call it makes, however
deep, joins it through a context variable, so a service writes several rows atomically without
threading a session through its call chain, and a repository call made outside any unit runs as
a transaction of its own. A unit_of_work function called inside an open unit joins it. When
Postgres aborts the transaction as the loser of a deadlock or serialization conflict, the
outermost function is re-run whole in a fresh unit, so it must be safe to run again: it writes
through the unit and registers its effects on it (current_unit()), never elsewhere. A unit whose
statement failed raises even when the failure was caught, since Postgres saves none of it. Work
that must not happen unless the writes land and is safe to lose (analytics, a cache refresh) is
registered with after_commit, which runs once the committing attempt commits. An effect the commit
owes (a job, an email, billing) is an outbox row instead (app/services/outbox/), which survives a
crash and is retried. A unit that runs no statement takes no connection.
See app/db/repositories/CLAUDE.md.
"""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager
from contextvars import ContextVar
import functools
from types import CoroutineType
from typing import Any, ParamSpec, TypeVar, cast
from weakref import WeakSet

from sqlalchemy import Executable, Result, TextClause
from sqlalchemy.ext.asyncio import AsyncTransaction
from tenacity import (
    AsyncRetrying,
    RetryCallState,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential_jitter,
)

from app.constants.db import (
    DEADLOCK_DETECTED,
    SERIALIZATION_FAILURE,
    TRANSACTION_CONFLICT_ATTEMPTS,
    TRANSACTION_CONFLICT_RETRY_INITIAL_SECONDS,
    TRANSACTION_CONFLICT_RETRY_MAX_SECONDS,
)
from app.db import postgresql
from app.db.timeline_context import timeline_setting
from shared.py.wide_events import log

_T = TypeVar("_T")
_P = ParamSpec("_P")

#: A side effect run after commit: a coroutine factory, so it starts only once the writes landed.
AfterCommit = Callable[[], Awaitable[None]]
_CONFLICT_SQLSTATES = frozenset({DEADLOCK_DETECTED, SERIALIZATION_FAILURE})


class AfterCommitError(ExceptionGroup[Exception]):
    """Side effects that failed after their unit committed; the writes stand, every effect ran."""


class UnitFailedError(Exception):
    """The unit cannot save: one of its statements failed, or it had already ended."""


#: The words a hand-written statement that changes rows can open with.
_WRITE_WORDS = ("INSERT", "UPDATE", "DELETE", "MERGE", "WITH")


def _writes(statement: Executable) -> bool:
    """Whether statement may change rows; one that only sets the transaction up must stay its first."""
    if isinstance(statement, TextClause):
        return statement.text.lstrip().upper().startswith(_WRITE_WORDS)
    return statement.is_dml


class UnitOfWork:
    """One open transaction: the statements repositories run in it and the effects awaiting its commit.

    Statements are serialized on a lock, so concurrent repository calls inside one unit
    (an asyncio.gather) take turns on the one connection instead of colliding on it.
    """

    def __init__(self) -> None:
        self._transaction: AsyncTransaction | None = None
        self._lock = asyncio.Lock()
        self._effects: list[AfterCommit] = []
        self._discarded = False  # pragma: no mutate — read only as a truth test
        self._attributed = False  # pragma: no mutate — read only as a truth test
        self._written: set[str] = set()
        self._statement_failure: BaseException | None = None
        self._steps: WeakSet[asyncio.Task[object]] = WeakSet()
        self._rolled_back = False  # pragma: no mutate — read only as a truth test
        self.closed = False  # pragma: no mutate — read only as a truth test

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
        """Run statement inside this unit's transaction, opening it on first use.

        The first write is preceded by who acts and what caused it, for the timeline triggers.
        """
        async with self._lock:
            if self.closed:
                raise UnitFailedError("a statement reached a unit of work that had already ended")
            if self._transaction is None:
                engine = await postgresql.get_postgresql_engine()
                self._transaction = await (await engine.connect()).begin()
            if (step := asyncio.current_task()) is not None:
                self._steps.add(step)
            try:
                if not self._attributed and _writes(statement):
                    self._attributed = True
                    await self._transaction.connection.execute(timeline_setting())
                result = await self._transaction.connection.execute(statement)
            except BaseException as error:
                self._statement_failure = self._statement_failure or error
                raise
            return cast("Result[tuple[object, ...]]", result)

    def refuse_step_after_rollback(self) -> None:
        """Raise when the running task was a step of this unit and the unit rolled back.

        A gather leaves its other steps running when one fails; on their own they would save
        their half of what was undone.
        """
        if self._rolled_back and asyncio.current_task() in self._steps:
            raise UnitFailedError("the unit of work this step belongs to was rolled back")

    async def _commit(self) -> None:
        """Save the unit's writes, or raise when a statement failed: Postgres would only roll back.

        It answers COMMIT without an error then, so a caught failure would read as success.
        """
        self.closed = True
        async with self._lock:
            # Read under the lock: the statement in flight can still fail.
            failure = self._statement_failure
            if failure is None:
                await self._end(AsyncTransaction.commit)
                return
            self._rolled_back = True
            await self._end(AsyncTransaction.rollback)
        raise UnitFailedError(
            "a statement in this unit of work failed, so nothing it wrote was saved"
        ) from failure

    async def _roll_back(self) -> None:
        self.closed = True
        self._rolled_back = True
        async with self._lock:
            await self._end(AsyncTransaction.rollback)

    async def _end(self, end: Callable[[AsyncTransaction], Awaitable[None]]) -> None:
        """End the transaction with end if a statement opened one, and give its connection back.

        The caller holds the lock, so a step still opening the transaction or running its
        statement has finished with it.
        """
        if self._transaction is None:
            return
        try:
            await end(self._transaction)
        finally:
            await self._transaction.connection.close()

    async def _run_effects(self) -> None:
        failures: list[Exception] = []
        for effect in self._effects:
            try:
                await effect()
            except Exception as error:
                # pragma: no mutate start — log fields
                log.error(
                    "[unit_of_work] side effect failed after commit",
                    effect=getattr(effect, "__qualname__", type(effect).__name__),
                    error=str(error),
                    error_type=type(error).__name__,
                )
                # pragma: no mutate end
                failures.append(error)
        if failures:
            raise AfterCommitError("side effects failed after commit", failures)


_current: ContextVar[UnitOfWork | None] = ContextVar("unit_of_work", default=None)


@asynccontextmanager
async def _open_unit() -> AsyncGenerator[UnitOfWork]:
    """Open a fresh unit as this context's, committing it when the block ends and rolling it back when it raises."""
    uow = UnitOfWork()
    token = _current.set(uow)
    try:
        yield uow
    except BaseException:
        await uow._roll_back()
        raise
    finally:
        _current.reset(token)
    if uow._discarded:
        await uow._roll_back()
        return
    await uow._commit()
    await uow._run_effects()


def _conflict_sqlstate(error: BaseException | None) -> str | None:
    """Return the SQLSTATE of the lost conflict behind error, or None when error is not one.

    Follows the cause chain, where the driver's own error carries the SQLSTATE: a repository
    raises it as the cause of its RepositoryError, SQLAlchemy as the cause of its DBAPIError.
    """
    while error is not None:
        sqlstate = getattr(error, "sqlstate", None)
        if sqlstate in _CONFLICT_SQLSTATES:
            return str(sqlstate)
        error = error.__cause__
    return None


def _log_conflict_retry(state: RetryCallState) -> None:
    error = state.outcome.exception() if state.outcome is not None else None
    # pragma: no mutate start — log fields
    log.warning(
        "[unit_of_work] transaction lost a conflict, re-running it from the start",
        sqlstate=_conflict_sqlstate(error),
        attempt=state.attempt_number,
        retry_in_s=state.upcoming_sleep,
        error_type=type(error).__name__,
    )
    # pragma: no mutate end


# Iterate a .copy() per call: a tenacity controller carries per-call state.
_CONFLICT_RETRY = AsyncRetrying(
    stop=stop_after_attempt(TRANSACTION_CONFLICT_ATTEMPTS),
    wait=wait_exponential_jitter(
        initial=TRANSACTION_CONFLICT_RETRY_INITIAL_SECONDS,
        max=TRANSACTION_CONFLICT_RETRY_MAX_SECONDS,
    ),
    retry=retry_if_exception(lambda error: _conflict_sqlstate(error) is not None),
    before_sleep=_log_conflict_retry,
    reraise=True,
)


def unit_of_work(
    function: Callable[_P, Coroutine[object, object, _T]],
) -> Callable[_P, "CoroutineType[Any, Any, _T]"]:
    """Make function one transaction, re-run whole in a fresh unit when Postgres aborts it as a conflict loser.

    Only the attempt that commits runs its after-commit effects. Called inside an open unit, it
    joins that unit and is not retried: only the outermost unit can restart the transaction. A
    unit that already closed does not count as open: a task spawned inside one that outlives it
    starts its own, unless it was a step of a unit that rolled back, which may save nothing more.
    """

    @functools.wraps(function)
    async def transaction(*args: _P.args, **kwargs: _P.kwargs) -> _T:
        outer = _current.get()
        if outer is not None:
            if not outer.closed:
                return await function(*args, **kwargs)
            outer.refuse_step_after_rollback()

        async def attempt() -> _T:
            async with _open_unit():
                return await function(*args, **kwargs)

        return await _CONFLICT_RETRY.copy()(attempt)

    return transaction


def current_unit() -> UnitOfWork:
    """Return the unit open in this context, to register an effect on it or discard it."""
    uow = _current.get()
    if uow is None or uow.closed:
        raise RuntimeError("current_unit() called outside a @unit_of_work function")
    return uow


def written_in_open_unit(cache_scope: str) -> bool:
    """Whether the unit open in this context wrote under cache_scope: its reads there must bypass the cache.

    The cache holds committed state, and this unit's own writes are not committed yet, so a
    cached copy would hide them; a read of them must not be published either.
    """
    uow = _current.get()
    return uow is not None and not uow.closed and cache_scope in uow._written
