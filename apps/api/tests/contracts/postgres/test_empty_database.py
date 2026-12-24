"""The contract tests' own cleanup: a database emptied thousands of times stays the size of one emptied once."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres import conftest
from tests.contracts.postgres.conftest import MakeUser

_MB = 1024 * 1024


async def test_emptying_it_again_and_again_does_not_grow_the_database(
    pg_engine: AsyncEngine, make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: a mutation shard ran 23,000 of these tests and filled the server's 2 GB."""
    monkeypatch.setattr(conftest, "CATALOG_MAX_BYTES", _MB)
    largest = 0
    for _ in range(60):
        await make_user("6812f0b3c9a14e2b7d5a9b01")
        await conftest.empty_every_table(pg_engine)
        async with pg_engine.connect() as connection:
            size = await connection.scalar(text("SELECT pg_relation_size('pg_class')"))
            left = await connection.scalar(text("SELECT count(*) FROM users"))
        assert left == 0
        largest = max(largest, size)
    assert largest < 1.5 * _MB
