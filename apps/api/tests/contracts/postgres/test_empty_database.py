"""The contract tests' own cleanup: a database emptied thousands of times stays the size of one emptied once."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests._harness.waits import until
from tests.contracts.postgres import conftest
from tests.contracts.postgres.conftest import MakeUser

_MB = 1024 * 1024


async def test_emptying_it_again_and_again_does_not_grow_the_database(
    pg_engine: AsyncEngine, make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: a mutation shard ran 23,000 of these tests and filled the server's 2 GB."""

    async def catalog_size() -> int:
        async with pg_engine.connect() as connection:
            return int(await connection.scalar(text("SELECT pg_relation_size('pg_class')")) or 0)

    async def emptied_to_its_first_size() -> bool:
        await conftest.empty_every_table(pg_engine)
        return await catalog_size() < 1.5 * _MB

    for _ in range(30):
        await conftest.empty_every_table(pg_engine)
    assert await catalog_size() > 1.5 * _MB
    await make_user("6812f0b3c9a14e2b7d5a9b01")

    monkeypatch.setattr(conftest, "CATALOG_MAX_BYTES", _MB)
    # A rebuild keeps what a transaction open anywhere on the server may still see, another worker's too.
    await until(emptied_to_its_first_size, "the catalog back at its first size")

    async with pg_engine.connect() as connection:
        assert await connection.scalar(text("SELECT count(*) FROM users")) == 0
