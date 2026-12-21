"""live_parents on real Postgres: which named parents of a user exist, held against deletion until commit."""

from __future__ import annotations

from collections.abc import Collection

import pytest
from sqlalchemy import Select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.factories import make_user_id
from tests.helpers import ensure_postgres_conversation, ensure_postgres_user

from app.db.live_parents import live_parents
from app.db.tables.conversations import ConversationRow

LOCK_TIMEOUT = "SET LOCAL lock_timeout = '200ms'"


def _live_conversations(user_id: str, keys: Collection[str]) -> Select[tuple[str]]:
    return live_parents(ConversationRow.conversation_id, ConversationRow.user_id, user_id, keys)


async def _delete_conversation(engine: AsyncEngine, conversation_id: str) -> None:
    async with engine.begin() as connection:
        await connection.execute(text(LOCK_TIMEOUT))
        await connection.execute(
            text("DELETE FROM conversations WHERE conversation_id = :id"), {"id": conversation_id}
        )


async def test_only_the_named_parents_of_the_user_come_back_in_key_order(
    pg_engine: AsyncEngine,
) -> None:
    user_id = make_user_id()
    for conversation_id in ("c-b", "c-c", "c-a"):
        await ensure_postgres_conversation(pg_engine, conversation_id, user_id)
    await ensure_postgres_conversation(pg_engine, "c-theirs", make_user_id())

    async with pg_engine.begin() as connection:
        found = (
            await connection.scalars(
                _live_conversations(user_id, ["c-b", "c-theirs", "c-a", "c-gone"])
            )
        ).all()

    assert list(found) == ["c-a", "c-b"]


async def test_a_large_batch_comes_back_in_key_order_whatever_order_it_was_stored_in(
    pg_engine: AsyncEngine,
) -> None:
    user_id = make_user_id()
    await ensure_postgres_user(pg_engine, user_id)
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO conversations (conversation_id, user_id, source)"
                " SELECT 'c-' || lpad(n::text, 4, '0'), :user_id, 'web'"
                " FROM generate_series(300, 1, -1) AS n"
            ),
            {"user_id": user_id},
        )
    keys = [f"c-{n:04d}" for n in range(1, 301)]

    async with pg_engine.begin() as connection:
        found = (await connection.scalars(_live_conversations(user_id, keys))).all()

    assert list(found) == keys


async def test_a_held_parent_can_be_edited_but_not_deleted_until_commit(
    pg_engine: AsyncEngine,
) -> None:
    user_id = make_user_id()
    await ensure_postgres_conversation(pg_engine, "c-held", user_id)

    async with pg_engine.connect() as holder:
        await holder.scalars(_live_conversations(user_id, ["c-held"]))
        async with pg_engine.begin() as editor:
            await editor.execute(text(LOCK_TIMEOUT))
            await editor.execute(
                text("UPDATE conversations SET starred = true WHERE conversation_id = 'c-held'")
            )
        with pytest.raises(DBAPIError, match="lock timeout"):
            await _delete_conversation(pg_engine, "c-held")
