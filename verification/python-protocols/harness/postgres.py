"""A real Postgres behind the app's engine, every statement and transaction end a gate the model steps.

What runs is real: GAIA's async SQLAlchemy engine (create_postgres_engine, asyncpg, pooled and
pinged as the app's), its unit of work, its repositories, and a Postgres of the image the API's
tests use, migrated to head, at the isolation GAIA runs (the server default, READ COMMITTED). Row
locks, unique-index waits, FOR UPDATE, SKIP LOCKED, re-checks after a wait (EvalPlanQual),
constraint errors and deadlock aborts are Postgres's own, not a model of them.

The gate patches AsyncConnection.execute and AsyncTransaction.commit/rollback, the calls every
repository statement and unit-of-work end reach: each parks as an operation named
"pg.<verb> <table>" (pg.insert processed_webhooks, pg.update workflows, pg.select users,
pg.delete ..., pg.sql for raw text), "pg.commit" or "pg.rollback". A statement released into a
lock another actor's open transaction holds blocks inside Postgres; the gate asks Postgres
(pg_blocking_pids) and the scheduler reports the actor as "blocked: <operation>" until a later step
ends the holder's transaction, when it runs on to its next gate within that same step. A wait whose
chain of holders never reaches an actor parked at a gate (a deadlock) is not quiet: the settle
waits for Postgres to abort one side (deadlock_timeout, 1 s), as it does in production.

Faults (harness/interleave.py, at most one per behaviour): BEFORE terminates the actor's backend
and waits for it to exit, then sends the statement, so the code sees asyncpg's real "connection is
closed" and the server has already rolled the transaction back and freed its locks; AFTER lets the
statement (or COMMIT) finish, then raises TimeoutError, as asyncpg's command timeout does when the
reply is late. A crash terminates the actor's backends the same way, and its cleanup sends nothing.

Reset: each replay starts from a migrated database (one per process, beside DATABASE_URL's) whose
tables any earlier replay wrote are emptied (every table on a run's first replay); the area then seeds its rows through world.execute
or the app's own repositories (outside any actor a statement runs at once). The replays of one
area share one pooled engine, as one API process does; a replay ends by dropping the backends it
left inside a transaction, so its locks never reach the next. Run check.py under
`bash scripts/ci/test-services.sh exec --` (the nx target does), which exports DATABASE_URL.

Using it in an area (payments_webhook_claim is the worked example):

1. In model.py, one action per statement and per transaction end, each taking a fault argument
   (Literal["none", "before", "after"]) charged to a budget of 1. Model the lock: who holds the
   uncommitted row, and a "waiting" phase for an actor whose statement blocks on it. The action
   that ends the holder's transaction (commit, rollback, a BEFORE fault, a crash) also moves the
   waiter, because the real waiter runs on within that step. What a waiter does on waking is
   Postgres's rule, not the code's: an INSERT ... ON CONFLICT DO NOTHING inserts if the holder
   rolled back and returns nothing if it committed; an UPDATE re-checks its WHERE on the new
   version and, even when that fails, keeps the row locked to its COMMIT.
2. In conformance.py, open `async with gated_postgres(scheduler) as db`, seed, spawn each actor on
   the real entry point, and map actions to gates:
       OPERATION = {"claim": "pg.insert processed_webhooks",
                    "record": "pg.update processed_webhooks",
                    "commit": "pg.commit", "rollback": "pg.rollback"}
       PHASE_AT = {**OPERATION, "waiting": "blocked: pg.insert processed_webhooks"}
       await scheduler.step(delivery, OPERATION[action], None if fault == "none" else fault)
   then after each step compare committed rows (db.fetch, which sees only committed state) and
   scheduler.at(actor) with the model's phases.
3. Stub only what is not Postgres (an HTTP client, ARQ, analytics) at its seam; a stub that should
   interleave parks with `await scheduler.gate("<name>")`.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import TypeVar, cast
from unittest.mock import patch

import asyncpg
from harness.interleave import AFTER, BEFORE, Scheduler, actor_name
from sqlalchemy import Delete, Executable, Insert, Result, Select, Update, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncTransaction
from tests.helpers import ensure_migrated_database, worker_database_url

from app.db import postgresql
from app.db.tables import metadata
from shared.py.ids import new_object_id

#: How long a terminated backend gets to exit before the fault is called stuck.
TERMINATE_WAIT_SECONDS = 5.0
#: Postgres's own wait inside pg_terminate_backend rechecks only every 100 ms; this one does sooner.
TERMINATE_POLL_SECONDS = 0.002
#: A raw statement opening with one of these writes only tables it names; any other may write any.
_NAMED_WRITES = ("INSERT ", "UPDATE ", "DELETE ")
#: How long the reset's TRUNCATE waits for a lock before failing loud (a leaked backend).
RESET_LOCK_TIMEOUT = "5s"
#: The database every replay of this process uses, beside DATABASE_URL's (tests/helpers.py).
DATABASE_PURPOSE = "protocols"

_T = TypeVar("_T")
Parameters = Mapping[str, object] | Sequence[Mapping[str, object]] | None
ConnectionExecute = Callable[..., Awaitable[Result[tuple[object, ...]]]]
TransactionEnd = Callable[[AsyncTransaction], Awaitable[None]]

#: Tables written since the last reset; every table at first, since the database outlives a run.
_written_tables: set[str] = {table.name for table in metadata.sorted_tables}


def operation_of(statement: object) -> str:
    """Name the gate a statement parks on: pg.<verb> <table>, or pg.sql for raw text."""
    if isinstance(statement, Insert | Update | Delete):
        verb = type(statement).__name__.lower()
        return f"pg.{verb} {statement.table.name}"
    if isinstance(statement, Select):
        tables = [table.name for table in statement.get_final_froms() if hasattr(table, "name")]
        return f"pg.select {tables[0]}" if tables else "pg.select"
    return "pg.sql"


def _only_attributes(statement: object) -> bool:
    """Whether statement is a unit's note to the timeline triggers of who acts and why.

    It is one with the write it precedes: it reads and locks nothing, a crash between the two is a
    crash before the write, which is modelled, and the transaction (so now()) starts with it.
    """
    return isinstance(statement, Select) and any(
        getattr(column, "name", None) == "set_config" for column in statement.selected_columns
    )


@dataclass
class PostgresWorld:
    """The replay's database: the observer's own connection, and the backends each actor used.

    The observer is shared by the check, the settle's probe and an actor's fault, so one lock
    keeps them from talking over each other on it.
    """

    url: str
    engine: AsyncEngine
    observer: asyncpg.Connection
    backends: dict[str, set[int]] = field(default_factory=dict)
    #: The client side of each actor's backend: a kill is over only once this end has read it.
    clients: dict[int, asyncpg.Connection] = field(default_factory=dict)
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def fetch(self, sql: str, *arguments: object) -> list[asyncpg.Record]:
        """Read committed state, as a fresh transaction outside every actor sees it."""
        async with self._lock:
            return list(await self.observer.fetch(sql, *arguments))

    async def execute(self, sql: str, *arguments: object) -> None:
        """Write seed rows before the actors start (committed at once)."""
        async with self._lock:
            await self.observer.execute(sql, *arguments)
        _written_tables.update(_tables_in(sql))

    async def sell_pro_plan(self, product_id: str, created_at: datetime) -> None:
        """Put a Pro plan in the catalogue; a new subscription is written only for a plan in it."""
        await self.execute(
            "INSERT INTO subscription_plans "
            "(id, name, plan_type, dodo_product_id, amount, currency, duration, created_at, updated_at) "
            "VALUES ($1, 'Pro', 'pro', $2, 3000, 'USD', 'monthly', $3, $3)",
            new_object_id(),
            product_id,
            created_at,
        )

    async def blocked(self, names: Iterable[str]) -> dict[str, str]:
        """Return the actors among names Postgres has waiting on a lock a quiet backend holds."""
        rows = await self.fetch(
            "SELECT pid, pg_blocking_pids(pid) AS holders FROM pg_stat_activity"
            " WHERE datname = current_database()"
        )
        holders = {row["pid"]: set(row["holders"]) for row in rows}
        found: dict[str, str] = {}
        for name in names:
            for pid in self.backends.get(name, ()):
                if holders.get(pid) and _ends_at_a_quiet_backend(pid, holders):
                    found[name] = "lock"
        return found

    async def terminate(self, name: str) -> None:
        """Drop every connection an actor holds, as its process dying would."""
        for pid in self.backends.get(name, set()):
            await self.terminate_backend(pid)

    async def drop_busy_backends(self) -> None:
        """End the backends a replay left inside a transaction (a diverged or cancelled actor), freeing their locks."""
        pids = sorted({pid for used in self.backends.values() for pid in used})
        busy = await self.fetch(
            "SELECT pid FROM pg_stat_activity WHERE pid = ANY($1::int[]) AND state <> 'idle'", pids
        )
        for row in busy:
            await self.terminate_backend(row["pid"])

    async def terminate_backend(self, pid: int) -> bool:
        """End one backend and wait for it to exit, so its transaction is rolled back and its locks freed."""
        async with self._lock:
            if not await self.observer.fetchval("SELECT pg_terminate_backend($1)", pid):
                return False
            deadline = asyncio.get_running_loop().time() + TERMINATE_WAIT_SECONDS
            client = self.clients.get(pid)
            while (client is not None and not client.is_closed()) or await self.observer.fetchval(
                "SELECT 1 FROM pg_stat_activity WHERE pid = $1", pid
            ):
                if asyncio.get_running_loop().time() > deadline:
                    return False
                await asyncio.sleep(TERMINATE_POLL_SECONDS)
            return True


def _ends_at_a_quiet_backend(pid: int, holders: dict[int, set[int]]) -> bool:
    """Say whether following who-waits-on-whom from pid reaches a backend that waits on nothing."""
    seen = {pid}
    frontier = set(holders[pid])
    while frontier:
        if any(not holders.get(holder) for holder in frontier):
            return True
        seen |= frontier
        frontier = {nxt for holder in frontier for nxt in holders[holder]} - seen
    return False


def _written_by(sql: str) -> set[str]:
    """Return the tables a raw statement may have written: the ones it names, else every one."""
    if sql.lstrip().upper().startswith(_NAMED_WRITES):
        return _tables_in(sql)
    return {table.name for table in metadata.sorted_tables}


def _tables_in(sql: str) -> set[str]:
    words = sql.replace("(", " ").split()
    return {
        words[index + 1].strip('"')
        for index, word in enumerate(words[:-1])
        if word.upper() in {"INTO", "UPDATE", "FROM"}
    }


async def _database_url() -> str:
    """Return this checkout's protocols database, made and migrated by the API's own test helpers."""
    url = worker_database_url(DATABASE_PURPOSE)
    try:
        await ensure_migrated_database(url)
    except OSError as unreachable:
        raise RuntimeError(
            f"a Postgres-backed area needs DATABASE_URL to reach a Postgres ({unreachable}); "
            "run check.py under `bash scripts/ci/test-services.sh exec --`"
        ) from unreachable
    return url


async def _reset(database: "_Database") -> None:
    """Empty the tables written since the last reset: every table by TRUNCATE at first, else by DELETE.

    DELETE, dependents first, with the foreign keys' own cascades, costs ~1 ms on a replay's few
    rows; TRUNCATE ... CASCADE from users reaches ~100 tables and costs ~100 ms a replay.
    """
    tables = metadata.sorted_tables
    async with database.engine.begin() as connection:
        # A backend a replay leaked holding a lock fails the reset loud instead of hanging it.
        await connection.execute(text(f"SET LOCAL lock_timeout = '{RESET_LOCK_TIMEOUT}'"))
        if {table.name for table in tables} <= _written_tables:
            names = ", ".join(f'"{table.name}"' for table in tables)
            await connection.execute(text(f"TRUNCATE {names} CASCADE"))
        else:
            for table in reversed(tables):
                if table.name in _written_tables:
                    await connection.execute(table.delete())
    _written_tables.clear()


@dataclass
class _Database:
    """The engine and observer the replays of one event loop share, as an API process shares its engine."""

    url: str
    engine: AsyncEngine
    observer: asyncpg.Connection


_databases: dict[asyncio.AbstractEventLoop, _Database] = {}


async def _database() -> _Database:
    """Return this loop's engine (pooled, pinged, as the app's) and observer, opening them once.

    Connecting is the slow part of a replay (SCRAM in asyncpg costs ~70 ms a connection), so the
    pool outlives a replay; each replay ends by dropping only the connections it left busy.
    """
    loop = asyncio.get_running_loop()
    if loop not in _databases:
        url = await _database_url()
        observer = await asyncpg.connect(url)
        engine = postgresql.create_postgres_engine(url, pool_pre_ping=True)
        _databases[loop] = _Database(url, engine, observer)
    return _databases[loop]


class _Gate:
    """The patched execute, commit and rollback: park at the scheduler, then apply the step's fault."""

    def __init__(self, scheduler: Scheduler, world: PostgresWorld) -> None:
        self.scheduler = scheduler
        self.world = world
        # Each connection's backend as of its last statement: a dropped one can no longer say.
        self.backend_of: dict[int, int] = {}
        #: Each connection's note to the timeline, waiting for the write it is about.
        self.notes: dict[int, Executable] = {}

    async def remember(self, connection: AsyncConnection) -> int | None:
        """Record which backend the calling actor's connection is on; None outside every actor."""
        name = actor_name()
        if name is None:
            return None
        if not connection.invalidated:
            raw = await connection.get_raw_connection()
            pid = raw.driver_connection.get_server_pid()
            self.backend_of[id(connection)] = pid
            self.world.clients[pid] = raw.driver_connection
        pid = self.backend_of.get(id(connection))
        if pid is not None:
            self.world.backends.setdefault(name, set()).add(pid)
        return pid

    async def through(
        self, operation: str, pid: int | None, call: Callable[[], Awaitable[_T]]
    ) -> _T:
        """Park on operation, then run call, failing it before or after as the step asked.

        call is a thunk, so an actor stopped at the gate leaves no coroutine unawaited.
        """
        fault = await self.scheduler.gate(operation)
        if fault == BEFORE and (pid is None or not await self.world.terminate_backend(pid)):
            self.scheduler.harness_error(f"could not drop the connection before {operation}")
        result = await call()
        if fault == BEFORE:
            self.scheduler.harness_error(f"{operation} succeeded on a connection the fault dropped")
        if fault == AFTER:
            raise TimeoutError(f"injected: the reply to {operation} was lost after it ran")
        return result

    def executing(self) -> ConnectionExecute:
        """Return the AsyncConnection.execute to patch in: a plain function, so it binds the connection."""
        original = AsyncConnection.execute

        async def execute(
            connection: AsyncConnection,
            statement: Executable,
            parameters: Parameters = None,
            *,
            execution_options: Mapping[str, object] | None = None,
        ) -> Result[tuple[object, ...]]:
            if _only_attributes(statement):
                # Held until the write's own step: sent now, it would start the transaction early.
                self.notes[id(connection)] = statement
                return cast("Result[tuple[object, ...]]", None)
            operation = operation_of(statement)
            if isinstance(statement, Insert | Update | Delete):
                _written_tables.add(statement.table.name)
            elif operation == "pg.sql":
                _written_tables.update(_written_by(str(statement)))
            pid = await self.remember(connection)

            async def call() -> Result[tuple[object, ...]]:
                if (note := self.notes.pop(id(connection), None)) is not None:
                    await original(connection, note)
                return await original(
                    connection, statement, parameters, execution_options=execution_options
                )

            return await self.through(operation, pid, call)

        return execute

    def ending(self, original: TransactionEnd, operation: str) -> TransactionEnd:
        """Return a commit or rollback to patch in, parking as operation."""

        async def end(transaction: AsyncTransaction) -> None:
            pid = self.backend_of.get(id(transaction.connection))
            await self.through(operation, pid, lambda: original(transaction))

        return end


@asynccontextmanager
async def gated_postgres(scheduler: Scheduler) -> AsyncIterator[PostgresWorld]:
    """Back the app's engine with a real, emptied Postgres whose statements park at the scheduler."""
    database = await _database()
    world = PostgresWorld(database.url, database.engine, database.observer)
    await _reset(database)
    scheduler.watch(world.blocked, world.terminate)
    gate = _Gate(scheduler, world)

    async def engine_accessor() -> AsyncEngine:
        return database.engine

    async with AsyncExitStack() as stack:
        stack.enter_context(patch.object(postgresql, "get_postgresql_engine", engine_accessor))
        stack.enter_context(patch.object(AsyncConnection, "execute", gate.executing()))
        commit = gate.ending(AsyncTransaction.commit, "pg.commit")
        rollback = gate.ending(AsyncTransaction.rollback, "pg.rollback")
        stack.enter_context(patch.object(AsyncTransaction, "commit", commit))
        stack.enter_context(patch.object(AsyncTransaction, "rollback", rollback))
        try:
            yield world
        finally:
            await world.drop_busy_backends()
