"""What migration 0029 marks as forgotten before past chats are read from the log again."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import asyncpg
import pytest
from tests.helpers import database_at_revision, migrate_database

BEFORE, REVISION = "0028_memory_evidence", "0029_chat_index"
#: Before memory went live on 2026-06-15, just after, and later.
OLD = datetime(2026, 1, 5, tzinfo=UTC)
EARLY = datetime(2026, 7, 1, tzinfo=UTC)
LATE = datetime(2026, 9, 1, tzinfo=UTC)


class Before:
    """A database as it stands the moment before the migration."""

    def __init__(self, url: str, db: asyncpg.Connection) -> None:
        self.url, self.db = url, db

    async def chat(self, user: str, name: str, at: datetime) -> None:
        await self.db.execute(
            "INSERT INTO users (id, email) VALUES ($1, $1 || '@example.com') ON CONFLICT DO NOTHING",
            _id(user),
        )
        await self.db.execute(
            "INSERT INTO conversations (conversation_id, user_id, source, log_head)"
            " VALUES ($1, $2, 'web', 4)",
            name,
            _id(user),
        )
        await self.db.execute(
            "INSERT INTO conversation_entries"
            " (id, conversation_id, user_id, seq, entry_id, at, kind, text)"
            " VALUES (substr(md5($1), 1, 24), $1, $2, 1, $1, $3, 'user_message', 'hi')",
            name,
            _id(user),
            at,
        )

    async def memory(
        self, user: str, at: datetime, source: str | None = None, forgotten: str | None = None
    ) -> None:
        await self.db.execute(
            "INSERT INTO memories (user_id, kind, content, category_path, source_type,"
            " source_conversation_id, is_forgotten, forget_reason, importance, version, is_latest,"
            " created_at, updated_at, mentioned_at)"
            " VALUES ($1, 'fact', 'x', 'c', 'conversation', $2, $3, $4, 0.5, 1, true, $5, $5, $5)",
            _id(user),
            source,
            forgotten is not None,
            forgotten,
            at,
        )

    async def forgotten(self) -> dict[str, int]:
        await migrate_database(self.url, REVISION)
        rows = await self.db.fetch("SELECT conversation_id, forgotten_through FROM memory_chats")
        return {row["conversation_id"]: row["forgotten_through"] for row in rows}


def _id(user: str) -> str:
    return user.encode().hex().ljust(24, "0")[:24]


@pytest.fixture
async def before() -> AsyncIterator[Before]:
    async with database_at_revision("chatindex", BEFORE) as url:
        db = await asyncpg.connect(url)
        yield Before(url, db)
        await db.close()


async def test_only_what_a_user_asked_to_forget_stays_forgotten(before: Before) -> None:
    reasons = {
        "deleted": "user_deleted",
        "asked": "the user no longer wants this stored",
        "unexplained": "",
        "closed": "agenda item resolved: sent the invoice",
        "expired": "expired",
        "merged": "duplicate",
        "replaced": "superseded by its EXTENDS child",
    }
    for name, reason in reasons.items():
        await before.chat("sam", name, LATE)
        await before.memory("sam", EARLY, source=name, forgotten=reason)

    assert await before.forgotten() == {"deleted": 4, "asked": 4, "unexplained": 4}


async def test_chats_of_a_user_who_may_have_wiped_memory_stay_forgotten(before: Before) -> None:
    for user in ("wiped", "wiped-since", "steady", "dormant"):
        await before.chat(user, f"{user}-old", OLD)
    for user in ("wiped", "wiped-since", "steady"):
        await before.chat(user, f"{user}-early", EARLY)
    await before.chat("wiped-since", "wiped-since-late", LATE)
    await before.memory("wiped-since", LATE)
    await before.memory("steady", EARLY)

    # Dormant has no chat since memory went live, so it held nothing to wipe.
    assert await before.forgotten() == {
        "wiped-old": 4,
        "wiped-early": 4,
        "wiped-since-old": 4,
        "wiped-since-early": 4,
    }


async def test_it_can_be_taken_back(before: Before) -> None:
    await migrate_database(before.url, REVISION)
    await migrate_database(before.url, BEFORE, down=True)
    await migrate_database(before.url, REVISION)

    assert await before.db.fetchval("SELECT to_regclass('memory_passages') IS NOT NULL")


async def test_the_version_still_serving_keeps_its_own_search(before: Before) -> None:
    """The release migrates, then builds the index for minutes, while the old version answers."""
    await before.chat("sam", "a", LATE)
    await before.db.execute(
        "INSERT INTO memory_conversation_chunks"
        " (id, model, user_id, conversation_id, date, content, embedding)"
        " VALUES ('1', 'm', $1, 'a', '2026-09-01', 'hi', '[1,2]')",
        _id("sam"),
    )

    await migrate_database(before.url, REVISION)

    kept = await before.db.fetch("SELECT content FROM memory_conversation_chunks")
    assert [row["content"] for row in kept] == ["hi"]
