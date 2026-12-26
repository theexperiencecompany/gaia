"""The contract tests' own cleanup: a database emptied thousands of times stays the size of one emptied once."""

from __future__ import annotations

from urllib.parse import urlsplit, urlunsplit

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests._harness.waits import until
from tests.contracts.postgres import conftest
from tests.contracts.postgres.conftest import MakeUser
from tests.helpers import worker_database_url

_MB = 1024 * 1024


async def test_emptying_it_again_and_again_does_not_grow_the_database(
    pg_engine: AsyncEngine, make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: a mutation shard ran 23,000 of these tests and filled the server's 2 GB."""
    monkeypatch.setattr(conftest, "CATALOG_MAX_BYTES", _MB)

    async def catalog_size() -> int:
        async with pg_engine.connect() as connection:
            return await connection.scalar(text("SELECT pg_relation_size('pg_class')"))

    async def emptied_small() -> bool:
        await conftest.empty_every_table(pg_engine)
        return await catalog_size() < 1.5 * _MB

    # A write open in any database of the server keeps dead rows in all of them, as the other workers' do.
    server = urlsplit(worker_database_url("pgrepo"))
    other_worker = await asyncpg.connect(urlunsplit(server._replace(path="/postgres", query="")))
    try:
        async with other_worker.transaction():
            await other_worker.execute("SELECT pg_current_xact_id()")
            for _ in range(30):
                await make_user("6812f0b3c9a14e2b7d5a9b01")
                await conftest.empty_every_table(pg_engine)
                async with pg_engine.connect() as connection:
                    assert await connection.scalar(text("SELECT count(*) FROM users")) == 0
            assert await catalog_size() > 1.5 * _MB
    finally:
        await other_worker.close()

    await until(emptied_small, "the catalog's table back under 1.5 MB", within=60)
