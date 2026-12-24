"""The app pool's liveness check on real Postgres: only an idle connection is checked, and a dead one replaced."""

import asyncio
from collections.abc import AsyncGenerator
import time
from types import SimpleNamespace
from unittest.mock import patch

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db import postgresql
from app.db.postgresql import TimedQueuePool, create_postgres_engine


@pytest.fixture
async def engine(pg_engine: AsyncEngine) -> AsyncGenerator[AsyncEngine, None]:
    engine = create_postgres_engine(
        pg_engine.url.render_as_string(hide_password=False),
        poolclass=TimedQueuePool,
        pool_pre_ping=True,
        pool_size=1,
    )
    yield engine
    await engine.dispose()


async def _backend(engine: AsyncEngine) -> int:
    async with engine.connect() as connection:
        return int(await connection.scalar(text("SELECT pg_backend_pid()")) or 0)


@pytest.mark.parametrize(("idle_limit", "pings"), [(60.0, 0), (0.0, 2)])
async def test_only_a_connection_idle_past_the_limit_is_pinged(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch, idle_limit: float, pings: int
) -> None:
    monkeypatch.setattr(postgresql, "PING_AFTER_IDLE_SECONDS", idle_limit)
    # A stopped clock: a connection idle for exactly the limit is pinged.
    stopped = SimpleNamespace(monotonic=lambda: 1_000.0, perf_counter=time.perf_counter)
    monkeypatch.setattr(postgresql, "time", stopped)
    dialect = engine.sync_engine.dialect
    with patch.object(dialect, "do_ping", wraps=dialect.do_ping) as ping:
        backends = {await _backend(engine) for _ in range(3)}

    assert len(backends) == 1
    assert ping.call_count == pings


async def test_an_idle_connection_the_server_closed_is_replaced_unseen(
    engine: AsyncEngine, pg_engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    closed = asyncio.Event()
    async with engine.connect() as connection:
        dead = await connection.scalar(text("SELECT pg_backend_pid()"))
        driver = (await connection.get_raw_connection()).driver_connection
        assert isinstance(driver, asyncpg.Connection)
        driver.add_termination_listener(lambda _: closed.set())
    async with pg_engine.connect() as connection:
        await connection.execute(text("SELECT pg_terminate_backend(:pid)"), {"pid": dead})
    await asyncio.wait_for(closed.wait(), 5)
    monkeypatch.setattr(postgresql, "PING_AFTER_IDLE_SECONDS", 0.0)

    assert await _backend(engine) != dead
