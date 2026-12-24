"""CRUD for the episodic journal: one row per (user, local date)."""

from collections.abc import Collection
from datetime import date as date_type
from typing import TypedDict

from sqlalchemy import delete, exists, insert, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.memory_scope import TimeWindow
from app.db.tables.memory import MemoryEpisode, MemoryEpisodeEmbedding, MemoryEpisodeEntry
from app.memory.pg_store._session import LIKE_ESCAPE_CHAR, escape_like, memory_session


class EpisodeEntry(TypedDict):
    """One journal line to write under a day's episode: time, text and source."""

    time: str
    text: str
    source: str


def journal_entries(episode: MemoryEpisode | None) -> list[EpisodeEntry]:
    """Return a day's stored journal lines, in ingestion order."""
    if episode is None:
        return []
    return [
        EpisodeEntry(time=row.time, text=row.text, source=row.source) for row in episode.entries
    ]


def entry_text(entry: EpisodeEntry) -> str:
    """Return the journal line of an entry."""
    return entry["text"]


_APOSTROPHES = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"'})


def _entry_key(text: str) -> str:
    """Normalize a journal line for duplicate detection.

    LLM output varies invisibly between calls (curly vs straight quotes,
    casing, spacing), so exact-match dedup misses repeats of the same line.
    """
    return " ".join(text.translate(_APOSTROPHES).casefold().split()).strip(" .!")


async def append_episode_entries(
    user_id: str, date: date_type, entries: list[EpisodeEntry]
) -> None:
    """Append timestamped journal lines to a day, creating the row if needed.

    One transaction of set-based statements, so concurrent ingestions each add their rows
    instead of overwriting each other. Lines whose text already exists in the day are dropped
    first: every turn of a conversation re-ingests the full transcript, so without this the
    journal repeats earlier lines ("Introduced myself" x4) on every message.
    """
    if not entries:
        return
    async with memory_session() as session:
        stored = await session.execute(
            select(MemoryEpisodeEntry.text)
            .join(MemoryEpisode, MemoryEpisode.id == MemoryEpisodeEntry.episode_id)
            .where(MemoryEpisode.user_id == user_id, MemoryEpisode.date == date)
        )
        seen = {_entry_key(text) for (text,) in stored.all()}
        fresh = [entry for entry in entries if _entry_key(entry_text(entry)) not in seen]
        if not fresh:
            return
        upsert = pg_insert(MemoryEpisode).values(user_id=user_id, date=date)
        episode_id = await session.scalar(
            upsert.on_conflict_do_update(
                constraint="uq_memory_episodes_user_date", set_={"date": upsert.excluded.date}
            ).returning(MemoryEpisode.id)
        )
        await session.execute(
            insert(MemoryEpisodeEntry).values(
                [{"episode_id": episode_id, "user_id": user_id, **entry} for entry in fresh]
            )
        )
        await session.commit()


async def get_episode(user_id: str, date: date_type) -> MemoryEpisode | None:
    """Fetch one day's journal page."""
    async with memory_session() as session:
        result = await session.execute(
            select(MemoryEpisode).where(
                MemoryEpisode.user_id == user_id,
                MemoryEpisode.date == date,
            )
        )
        return result.scalar_one_or_none()


async def get_episodes_range(user_id: str, start: date_type, end: date_type) -> list[MemoryEpisode]:
    """Journal pages for a date range (inclusive), oldest first."""
    async with memory_session() as session:
        result = await session.execute(
            select(MemoryEpisode)
            .where(
                MemoryEpisode.user_id == user_id,
                MemoryEpisode.date >= start,
                MemoryEpisode.date <= end,
            )
            .order_by(MemoryEpisode.date)
        )
        return list(result.scalars().all())


async def get_journal_lines(user_id: str, days: Collection[date_type]) -> list[tuple[int, str]]:
    """Return the id and text of every journal line written on the given days."""
    async with memory_session() as session:
        found = await session.execute(
            select(MemoryEpisodeEntry.id, MemoryEpisodeEntry.text)
            .join(MemoryEpisode)
            .where(MemoryEpisode.user_id == user_id, MemoryEpisode.date.in_(sorted(days)))
        )
        return [(line, text) for line, text in found.all()]


async def delete_journal_lines(user_id: str, lines: Collection[int]) -> None:
    """Drop journal lines, and the summary of each day they were on: it drew on them.

    The summary is written again from the lines left; a day with none left goes too.
    """
    async with memory_session() as session:
        touched = await session.scalars(
            delete(MemoryEpisodeEntry)
            .where(MemoryEpisodeEntry.user_id == user_id, MemoryEpisodeEntry.id.in_(sorted(lines)))
            .returning(MemoryEpisodeEntry.episode_id)
        )
        days = sorted(set(touched))
        await session.execute(
            delete(MemoryEpisode).where(
                MemoryEpisode.id.in_(days),
                ~exists().where(MemoryEpisodeEntry.episode_id == MemoryEpisode.id),
            )
        )
        await session.execute(
            update(MemoryEpisode).where(MemoryEpisode.id.in_(days)).values(summary=None)
        )
        await session.execute(
            delete(MemoryEpisodeEmbedding).where(MemoryEpisodeEmbedding.episode_id.in_(days))
        )
        await session.commit()


async def set_episode_summary(user_id: str, date: date_type, summary: str) -> None:
    """Write the lazy day-rollover summary onto a journal page."""
    async with memory_session() as session:
        result = await session.execute(
            select(MemoryEpisode).where(
                MemoryEpisode.user_id == user_id,
                MemoryEpisode.date == date,
            )
        )
        episode = result.scalar_one_or_none()
        if episode is None:
            return
        episode.summary = summary
        await session.commit()


async def search_episode_entries(
    user_id: str,
    tokens: list[str],
    *,
    window: TimeWindow,
    limit: int,
) -> list[tuple[date_type, EpisodeEntry]]:
    """Return journal entries in the window matching ANY query token, newest day first.

    Lines are matched with ILIKE; the indexed user_id + date filter bounds the scan to the
    days in the window.
    """
    if not tokens:
        return []
    statement = (
        select(MemoryEpisode.date, MemoryEpisodeEntry)
        .join(MemoryEpisodeEntry, MemoryEpisodeEntry.episode_id == MemoryEpisode.id)
        .where(
            MemoryEpisode.user_id == user_id,
            *window.covers_day(MemoryEpisode.date),
            or_(
                *[
                    MemoryEpisodeEntry.text.ilike(
                        f"%{escape_like(token)}%", escape=LIKE_ESCAPE_CHAR
                    )
                    for token in tokens
                ]
            ),
        )
        .order_by(MemoryEpisode.date.desc(), MemoryEpisodeEntry.id)
        .limit(limit)
    )
    async with memory_session() as session:
        result = await session.execute(statement)
        return [
            (date, EpisodeEntry(time=row.time, text=row.text, source=row.source))
            for date, row in result.all()
        ]


async def get_unsummarized_episode_dates(user_id: str, before_date: date_type) -> list[date_type]:
    """Past days that have journal entries but no summary yet, oldest first."""
    async with memory_session() as session:
        result = await session.execute(
            select(MemoryEpisode.date)
            .where(
                MemoryEpisode.user_id == user_id,
                MemoryEpisode.date < before_date,
                MemoryEpisode.summary.is_(None),
            )
            .order_by(MemoryEpisode.date)
        )
        return [date for (date,) in result.all()]
