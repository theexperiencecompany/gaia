"""The episodic journal on real Postgres: each journal line is a row, appended set-based."""

from __future__ import annotations

import asyncio
from datetime import date

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.memory import HOSTED_EMBEDDING_MODEL
from app.db.memory_scope import TimeWindow
from app.db.vector import memory_vectors
from app.memory.pg_store.episodes import (
    EpisodeEntry,
    append_episode_entries,
    delete_journal_lines,
    get_episode,
    get_journal_lines,
    journal_entries,
    search_episode_entries,
    set_episode_summary,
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


async def test_the_lines_of_the_asked_days_and_user_are_read_and_dropped(
    make_user: MakeUser,
) -> None:
    other, next_day = await make_user("6812f0b3c9a14e2b7d5a9b02"), date(2026, 12, 9)
    await append_episode_entries(OWNER, DAY, [_line("mine")])
    await append_episode_entries(OWNER, next_day, [_line("mine too")])
    await append_episode_entries(other, DAY, [_line("theirs")])

    [(mine, words)] = await get_journal_lines(OWNER, {DAY})
    [(theirs, _)] = await get_journal_lines(other, {DAY})
    assert words == "mine"
    await delete_journal_lines(OWNER, [mine, theirs])

    assert await get_journal_lines(OWNER, {DAY, next_day}) != []
    assert await get_episode(OWNER, DAY) is None
    assert [line for _, line in await get_journal_lines(other, {DAY})] == ["theirs"]


async def test_dropping_a_line_leaves_a_day_that_never_had_one(pg_engine: AsyncEngine) -> None:
    await append_episode_entries(OWNER, DAY, [_line("mine")])
    async with pg_engine.begin() as connection:
        await connection.execute(
            text("INSERT INTO memory_episodes (user_id, date) VALUES (:user, '2026-12-01')"),
            {"user": OWNER},
        )
    [(mine, _)] = await get_journal_lines(OWNER, {DAY})

    await delete_journal_lines(OWNER, [mine])

    assert await get_episode(OWNER, date(2026, 12, 1)) is not None


async def test_dropping_a_line_drops_what_was_written_from_it_and_no_other_day(
    pg_engine: AsyncEngine,
) -> None:
    next_day = date(2026, 12, 9)
    for day in (DAY, next_day):
        await append_episode_entries(OWNER, day, [_line("gone"), _line("kept")])
        await set_episode_summary(OWNER, day, "both")
        await memory_vectors.upsert_episode(OWNER, day, HOSTED_EMBEDDING_MODEL.name, [0.5] * 1536)
    [(gone, _), _] = sorted(await get_journal_lines(OWNER, {DAY}))

    await delete_journal_lines(OWNER, [gone])

    today, tomorrow = await get_episode(OWNER, DAY), await get_episode(OWNER, next_day)
    assert today is not None and tomorrow is not None
    assert [entry["text"] for entry in journal_entries(today)] == ["kept"]
    assert (today.summary, tomorrow.summary) == (None, "both")
    async with pg_engine.connect() as connection:
        embedded = await connection.scalars(
            text("SELECT episode_id FROM memory_episode_embeddings")
        )
    assert list(embedded) == [tomorrow.id]
