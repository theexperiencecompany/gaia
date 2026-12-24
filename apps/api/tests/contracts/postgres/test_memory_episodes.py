"""The episodic journal on real Postgres: each journal line is a row, appended set-based."""

from __future__ import annotations

import asyncio
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.db.memory_scope import TimeWindow
from app.memory.pg_store import (
    EpisodeEntry,
    append_episode_entries,
    get_episode,
    journal_entries,
    search_episode_entries,
)

OWNER = "6812f0b3c9a14e2b7d5a9b01"
DAY = date(2026, 12, 8)

pytestmark = pytest.mark.usefixtures("pg_engine")


def _line(line: str) -> EpisodeEntry:
    return EpisodeEntry(time="09:00", text=line, source="conversation")


@pytest.fixture(autouse=True)
async def owner(make_user: MakeUser) -> str:
    return await make_user(OWNER)


async def test_concurrent_appends_to_a_new_day_both_land(pg_engine: AsyncEngine) -> None:
    await asyncio.gather(
        append_episode_entries(OWNER, DAY, [_line("Booked flights"), _line("Packed")]),
        append_episode_entries(OWNER, DAY, [_line("Called the bank"), _line("Paid rent")]),
    )

    stored = {entry["text"] for entry in journal_entries(await get_episode(OWNER, DAY))}
    assert stored == {"Booked flights", "Packed", "Called the bank", "Paid rent"}
    async with pg_engine.connect() as connection:
        episodes = await connection.scalar(text("SELECT count(*) FROM memory_episodes"))
        rows = await connection.scalar(text("SELECT count(*) FROM memory_episode_entries"))
    assert (episodes, rows) == (1, 4)


async def test_lines_keep_their_ingestion_order_across_appends() -> None:
    await append_episode_entries(OWNER, DAY, [_line("first"), _line("second")])
    await append_episode_entries(OWNER, DAY, [_line("third")])

    texts = [entry["text"] for entry in journal_entries(await get_episode(OWNER, DAY))]
    assert texts == ["first", "second", "third"]


async def test_a_repeated_line_is_not_appended_twice() -> None:
    await append_episode_entries(OWNER, DAY, [_line("Introduced myself")])
    await append_episode_entries(
        OWNER, DAY, [_line("introduced myself."), _line("Asked for a plan")]
    )

    texts = [entry["text"] for entry in journal_entries(await get_episode(OWNER, DAY))]
    assert texts == ["Introduced myself", "Asked for a plan"]


async def test_search_matches_a_line_and_returns_its_fields() -> None:
    await append_episode_entries(OWNER, DAY, [_line("Booked flights"), _line("Packed")])

    hits = await search_episode_entries(OWNER, ["flight"], window=TimeWindow(since=DAY), limit=5)

    assert hits == [(DAY, _line("Booked flights"))]


async def test_deleting_the_user_deletes_their_journal(
    pg_engine: AsyncEngine,
) -> None:
    await append_episode_entries(OWNER, DAY, [_line("Booked flights")])

    async with pg_engine.begin() as connection:
        await connection.execute(text("DELETE FROM users WHERE id = :id"), {"id": OWNER})
        rows = await connection.scalar(text("SELECT count(*) FROM memory_episode_entries"))
    assert rows == 0
