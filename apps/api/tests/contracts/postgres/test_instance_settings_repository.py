"""InstanceSettingsRepository on real Postgres: one value per key."""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.repositories.instance_settings import InstanceSettingsRepository

pytestmark = pytest.mark.usefixtures("pg_engine")

repo = InstanceSettingsRepository()


async def _rows(engine: AsyncEngine) -> list[tuple[object, ...]]:
    async with engine.connect() as connection:
        result = await connection.execute(
            text("SELECT key, value FROM instance_settings ORDER BY key")
        )
        return [tuple(row) for row in result.fetchall()]


async def test_an_unset_key_reads_as_none() -> None:
    assert await repo.find_by_key("setup") is None


async def test_set_value_writes_then_replaces_one_row_per_key(pg_engine: AsyncEngine) -> None:
    await repo.set_value("setup", {"dismissed": False})
    await repo.set_value("setup", {"dismissed": True})
    await repo.set_value("registration", {"policy": "open"})

    stored = await repo.find_by_key("setup")
    assert stored is not None and stored.value == {"dismissed": True}
    assert await _rows(pg_engine) == [
        ("registration", {"policy": "open"}),
        ("setup", {"dismissed": True}),
    ]


async def test_a_nul_in_a_text_column_is_stored_as_the_stand_in(pg_engine: AsyncEngine) -> None:
    await repo.set_value("with\x00nul", {"value": "a\x00b"})

    assert await _rows(pg_engine) == [("with\ufffdnul", {"value": "a\ufffdb"})]


async def test_only_the_first_set_if_absent_wins() -> None:
    assert await repo.set_if_absent("secrets", {"instance_secret": "first"}) is True
    assert await repo.set_if_absent("secrets", {"instance_secret": "second"}) is False

    stored = await repo.find_by_key("secrets")
    assert stored is not None and stored.value == {"instance_secret": "first"}


async def test_of_concurrent_set_if_absent_exactly_one_wins() -> None:
    won = await asyncio.gather(
        *(repo.set_if_absent("secrets", {"instance_secret": str(n)}) for n in range(5))
    )

    assert sorted(won) == [False, False, False, False, True]


async def test_set_if_absent_never_replaces_a_value_set_value_stored(
    pg_engine: AsyncEngine,
) -> None:
    await repo.set_value("registration", {"policy": "open"})

    assert await repo.set_if_absent("registration", {"policy": "invite_only"}) is False
    assert await _rows(pg_engine) == [("registration", {"policy": "open"})]
