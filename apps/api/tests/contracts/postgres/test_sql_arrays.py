"""appended_unique on a real text[] column, nullable as the helper promises."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import ARRAY, Text, delete as sql_delete, insert, select, update as sql_update
from sqlalchemy.ext.asyncio import AsyncEngine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from app.db.repositories.sql_arrays import appended_unique


class _Base(DeclarativeBase):
    pass


class _Probe(_Base):
    __tablename__ = "array_probe"

    id: Mapped[int] = mapped_column(primary_key=True)
    tags: Mapped[list[str] | None] = mapped_column(ARRAY(Text))


@pytest.fixture
async def probe(pg_engine: AsyncEngine) -> AsyncIterator[AsyncEngine]:
    async with pg_engine.begin() as connection:
        await connection.run_sync(_Base.metadata.create_all)
    yield pg_engine
    async with pg_engine.begin() as connection:
        await connection.run_sync(_Base.metadata.drop_all)


async def _append(
    engine: AsyncEngine, stored: list[str] | None, values: list[str]
) -> list[str] | None:
    async with engine.begin() as connection:
        await connection.execute(sql_delete(_Probe))
        await connection.execute(insert(_Probe).values(id=1, tags=stored))
        await connection.execute(
            sql_update(_Probe).values(tags=appended_unique(_Probe.tags, values))
        )
        return (await connection.execute(select(_Probe.tags))).scalar_one()


async def test_only_the_missing_values_are_appended_in_the_order_given(
    probe: AsyncEngine,
) -> None:
    result = await _append(probe, ["m"], ["z", "a", "m", "z", "c"])

    assert result == ["m", "z", "a", "c"]


async def test_a_null_array_takes_every_value(probe: AsyncEngine) -> None:
    assert await _append(probe, None, ["b", "a"]) == ["b", "a"]


async def test_a_null_array_given_nothing_becomes_empty(probe: AsyncEngine) -> None:
    assert await _append(probe, None, []) == []


async def test_an_empty_array_takes_every_value(probe: AsyncEngine) -> None:
    assert await _append(probe, [], ["b", "a"]) == ["b", "a"]
