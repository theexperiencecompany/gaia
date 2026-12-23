"""Store clients report their round trips to the current chat turn."""

from collections.abc import Iterator
import itertools
from types import SimpleNamespace
from typing import cast
from unittest.mock import patch

import fakeredis
from fakeredis.aioredis import FakeConnection
from prometheus_client import REGISTRY
import pytest
from redis.asyncio import ConnectionPool
from redis.exceptions import ResponseError
from sqlalchemy import text
from sqlalchemy.engine.interfaces import ExceptionContext
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import create_async_engine

from app.db import store_timing
from app.db.store_timing import TimedRedis, instrument_postgres
from app.services import turn_timings
from app.services.turn_timings import (
    Store,
    StoreTally,
    TurnPhase,
    TurnStep,
    TurnTimings,
    begin_turn_timings,
)
from tests.helpers import present


@pytest.fixture(autouse=True)
def _no_current_turn() -> Iterator[None]:
    """Start each test with no current turn, as each request does."""
    token = turn_timings._turn.set(None)
    yield
    turn_timings._turn.reset(token)


#: Each perf_counter read advances the store hooks' clock by this much: a round trip lasts one tick.
_TICK = 0.25


@pytest.fixture(autouse=True)
def _ticking_clock() -> Iterator[None]:
    """Drive the hooks' clock, so a duration is exact rather than bounded by wall time."""
    ticks = itertools.count()
    clock = SimpleNamespace(perf_counter=lambda: next(ticks) * _TICK)
    with patch.object(store_timing, "time", clock):
        yield


def _calls(timings: TurnTimings, store: Store) -> StoreTally:
    return timings.stores[(TurnPhase.INGRESS, TurnStep.OTHER, store)]


def _timed_redis() -> TimedRedis:
    pool = ConnectionPool(
        connection_class=FakeConnection, server=fakeredis.FakeServer(), decode_responses=True
    )
    return TimedRedis(connection_pool=pool)


async def test_each_postgres_statement_is_one_round_trip() -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    instrument_postgres(engine)
    timings = begin_turn_timings()

    async with engine.connect() as conn:
        await conn.execute(text("select 1"))
        await conn.execute(text("select 2"))
    await engine.dispose()

    tally = _calls(timings, Store.POSTGRES)
    assert tally.calls == 2
    assert tally.seconds == tally.calls * _TICK


def _sample(name: str, labels: dict[str, str] | None = None) -> float:
    return REGISTRY.get_sample_value(name, labels or {}) or 0.0


async def test_each_postgres_statement_is_observed_in_the_latency_histogram() -> None:
    engine = create_async_engine("sqlite+aiosqlite://")
    instrument_postgres(engine)
    before = _sample("gaia_db_statement_seconds_count")
    slow_before = _sample("gaia_db_statement_seconds_bucket", {"le": "0.1"})

    async with engine.connect() as conn:
        await conn.execute(text("select 1"))
        await conn.execute(text("select 2"))
    await engine.dispose()

    assert _sample("gaia_db_statement_seconds_count") == before + 2
    # Each statement lasts one 0.25s tick: past the 0.1s edge, inside the 0.25s one.
    assert _sample("gaia_db_statement_seconds_bucket", {"le": "0.1"}) == slow_before


async def test_a_failed_statement_is_counted_by_its_error_class_and_does_not_skew_the_next() -> (
    None
):
    engine = create_async_engine("sqlite+aiosqlite://")
    instrument_postgres(engine)
    errors_before = _sample("gaia_db_errors_total", {"sqlstate_class": "none"})

    async with engine.connect() as conn:
        with pytest.raises(OperationalError):
            await conn.execute(text("select * from no_such_table"))
        await conn.execute(text("select 1"))
        assert not present(conn.sync_connection).info[store_timing._PG_STARTED]
    await engine.dispose()

    assert _sample("gaia_db_errors_total", {"sqlstate_class": "none"}) == errors_before + 1


def test_an_error_with_no_statement_of_its_own_leaves_other_statements_start_times_alone() -> None:
    started = [1.0]
    context = SimpleNamespace(
        is_pre_ping=False,
        connection=SimpleNamespace(info={store_timing._PG_STARTED: started}),
        execution_context=None,
        original_exception=RuntimeError("connect failed"),
    )

    store_timing._statement_failed(cast(ExceptionContext, context))

    assert started == [1.0]


async def test_each_redis_command_is_one_round_trip() -> None:
    client = _timed_redis()
    timings = begin_turn_timings()

    await client.set("k", "v")
    assert await client.get("k") == "v"

    tally = _calls(timings, Store.REDIS)
    assert tally.calls == 2
    assert tally.seconds == tally.calls * _TICK


async def test_a_redis_commands_options_reach_the_server() -> None:
    client = _timed_redis()
    await client.zadd("z", {"a": 1.5})

    assert await client.zrange("z", 0, -1, withscores=True) == [("a", 1.5)]


async def test_a_failed_command_in_a_pipeline_raises_by_default() -> None:
    client = _timed_redis()
    await client.set("text", "not a number")
    pipe = client.pipeline()
    pipe.incr("text")

    with pytest.raises(ResponseError):
        await pipe.execute()


def test_a_pipeline_keeps_its_transaction_mode_and_shard_hint() -> None:
    client = _timed_redis()

    assert client.pipeline().is_transaction is True
    assert client.pipeline(transaction=False).is_transaction is False
    assert client.pipeline(shard_hint="s1").shard_hint == "s1"


async def test_a_redis_pipeline_is_one_round_trip_however_many_commands_it_carries() -> None:
    client = _timed_redis()
    timings = begin_turn_timings()

    pipe = client.pipeline()
    pipe.set("a", "1")
    pipe.set("b", "2")
    pipe.get("a")
    assert await pipe.execute() == [True, True, "1"]

    tally = _calls(timings, Store.REDIS)
    assert tally.calls == 1
    assert tally.seconds == tally.calls * _TICK


async def test_store_calls_outside_a_request_are_not_recorded() -> None:
    client = _timed_redis()

    await client.set("k", "v")

    assert turn_timings._turn.get() is None


async def test_a_watched_pipelines_immediate_commands_are_round_trips_too() -> None:
    client = _timed_redis()
    await client.zadd("z", {"a": 1.5})
    timings = begin_turn_timings()
    async with client.pipeline() as pipe:
        await pipe.watch("counter")
        assert await pipe.zrange("z", 0, -1, withscores=True) == [("a", 1.5)]
        pipe.multi()
        pipe.incr("counter")
        assert await pipe.execute() == [1]

    # WATCH and ZRANGE run immediately (options intact), then MULTI/EXEC goes as one batch.
    tally = _calls(timings, Store.REDIS)
    assert tally.calls == 3
    assert tally.seconds == tally.calls * _TICK
