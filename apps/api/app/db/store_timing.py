"""Each store client reports its round trips to the current chat turn's timings.

One hook per client, attached where the client is built: SQLAlchemy cursor
events on the Postgres engine, and a Redis client
whose commands and pipelines time themselves. Outside a request they record
nothing (record_store_call finds no current turn). The Postgres hooks also feed the
engine's statement latency and errors to Prometheus (app/db/metrics.py), in and out of a request.

LangGraph's checkpointer runs on its own psycopg pool, outside SQLAlchemy, so
its queries are not counted here; the agent_state step times them instead.
"""

import time
from typing import cast, override

from redis.asyncio.client import Pipeline, Redis
from redis.asyncio.connection import ConnectionPool
from sqlalchemy import event
from sqlalchemy.engine import Connection, ExceptionContext
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.metrics import (
    ERRORS_TOTAL,
    NO_SQLSTATE,
    STATEMENT_SECONDS,
    create_db_error_series,
)
from app.services.turn_timings import Store, record_store_call

#: Connection.info key holding the start times of the statements in flight on it.
_PG_STARTED = "turn_store_started"


def _statement_started(conn: Connection, *_: object) -> None:
    conn.info.setdefault(_PG_STARTED, []).append(time.perf_counter())


def _statement_finished(conn: Connection, *_: object) -> None:
    elapsed = time.perf_counter() - conn.info[_PG_STARTED].pop()
    record_store_call(Store.POSTGRES, elapsed)
    STATEMENT_SECONDS.observe(elapsed)


def _statement_failed(context: ExceptionContext) -> None:
    # A failed ping only means a stale pooled connection, which the pool replaces.
    if context.is_pre_ping:
        return
    started = context.connection.info.get(_PG_STARTED) if context.connection else None
    if context.execution_context is not None and started:
        started.pop()
    sqlstate = getattr(context.original_exception, "sqlstate", None)
    ERRORS_TOTAL.labels(sqlstate[:2] if sqlstate else NO_SQLSTATE).inc()


def instrument_postgres(engine: AsyncEngine) -> None:
    """Report every statement the engine executes, and every error it raises."""
    create_db_error_series()
    event.listen(engine.sync_engine, "before_cursor_execute", _statement_started)
    event.listen(engine.sync_engine, "after_cursor_execute", _statement_finished)
    event.listen(engine.sync_engine, "handle_error", _statement_failed)


class _TimedPipeline(Pipeline):
    """Report a pipeline batch as one round trip, and each immediate command as one too.

    A watched pipeline runs WATCH and its reads before MULTI immediately.
    """

    @override
    async def immediate_execute_command(self, *args: object, **options: object) -> object:
        started = time.perf_counter()
        try:
            return await Pipeline.immediate_execute_command(self, *args, **options)
        finally:
            record_store_call(Store.REDIS, time.perf_counter() - started)

    @override
    async def execute(self, raise_on_error: bool = True) -> list[object]:
        started = time.perf_counter()
        try:
            results = cast("list[object]", await super().execute(raise_on_error))
            return results
        finally:
            record_store_call(Store.REDIS, time.perf_counter() - started)


class TimedRedis(Redis):
    """Redis client that reports each command and each pipeline as one round trip."""

    @override
    async def execute_command(self, *args: object, **options: object) -> object:
        started = time.perf_counter()
        try:
            return await Redis.execute_command(self, *args, **options)
        finally:
            record_store_call(Store.REDIS, time.perf_counter() - started)

    @override
    def pipeline(self, transaction: bool = True, shard_hint: str | None = None) -> Pipeline:
        return _TimedPipeline(
            cast(ConnectionPool, self.connection_pool),
            self.response_callbacks,
            transaction,
            shard_hint,
        )
