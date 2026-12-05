"""Deleting a conversation takes what belongs to the chat and leaves what only came from it."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.unit.services.conversation.log_helpers import user
from tests.unit.services.conversation.runtime_doubles import FakeClock
from tests.unit.services.conversation.test_conversation_log_contract import UID

from app.db.repositories.conversation_log import ConversationLogRepository
from app.db.repositories.conversations import ConversationRepository
from app.services.conversation.log_store import ConversationLogStore
from shared.py.ids import new_object_id

_NOW = datetime(2026, 12, 5, tzinfo=UTC)


async def _execute(engine: AsyncEngine, sql: str, **params: object) -> None:
    async with engine.begin() as connection:
        await connection.execute(text(sql), params)


async def _count(engine: AsyncEngine, sql: str, **params: object) -> object:
    async with engine.connect() as connection:
        return (await connection.execute(text(sql), params)).scalar()


async def _seed_rows_naming(engine: AsyncEngine, conversation_id: str) -> str:
    """Seed one row of each table that names the conversation; return the todo's id."""
    todo_id = new_object_id()
    await _execute(
        engine,
        "INSERT INTO files (id, user_id, file_id, filename, type, size, url, created_at,"
        " conversation_id) VALUES (:id, :u, :f, 'a.txt', 'text/plain', 1, 'u', :at, :c)",
        id=new_object_id(),
        u=UID,
        f=f"file-{conversation_id}",
        at=_NOW,
        c=conversation_id,
    )
    await _execute(
        engine,
        "INSERT INTO bot_sessions (id, session_key, conversation_id, platform, platform_user_id)"
        " VALUES (:id, :k, :c, 'telegram', 'p1')",
        id=new_object_id(),
        k=f"telegram:{conversation_id}",
        c=conversation_id,
    )
    await _execute(
        engine,
        "INSERT INTO pending_brief_items (id, user_id, source, source_id, source_title,"
        " conversation_id, text, created_at) VALUES (:id, :u, 'todo', 's', 't', :c, 'x', :at)",
        id=new_object_id(),
        u=UID,
        c=conversation_id,
        at=_NOW,
    )
    await _execute(
        engine,
        "INSERT INTO todos (id, user_id, title, source_conversation_id) VALUES (:id, :u, 't', :c)",
        id=todo_id,
        u=UID,
        c=conversation_id,
    )
    await _execute(
        engine,
        "INSERT INTO user_onboarding (user_id, overlay_color, overlay_opacity,"
        " first_message_conversation_id) VALUES (:u, '#000', 1, :c)",
        u=UID,
        c=conversation_id,
    )
    return todo_id


async def test_deleting_a_conversation_takes_its_chat_rows_and_unlinks_the_rest(
    pg_engine: AsyncEngine, conversation: str
) -> None:
    await ConversationLogStore(ConversationLogRepository(), FakeClock()).append(
        conversation, UID, user("u1")
    )
    todo_id = await _seed_rows_naming(pg_engine, conversation)

    assert await ConversationRepository().delete(conversation, user_id=UID)

    left = await _count(
        pg_engine,
        "SELECT (SELECT count(*) FROM conversation_entries WHERE conversation_id = :c)"
        " + (SELECT count(*) FROM files WHERE conversation_id = :c)"
        " + (SELECT count(*) FROM pending_brief_items WHERE conversation_id = :c)",
        c=conversation,
    )
    assert left == 0
    # The platform thread outlives its chat: its next message starts a fresh one.
    session_kept = await _count(
        pg_engine,
        "SELECT conversation_id IS NULL FROM bot_sessions WHERE session_key = :k",
        k=f"telegram:{conversation}",
    )
    assert session_kept is True
    kept = await _count(
        pg_engine, "SELECT source_conversation_id IS NULL FROM todos WHERE id = :t", t=todo_id
    )
    assert kept is True
    unlinked = await _count(
        pg_engine,
        "SELECT first_message_conversation_id IS NULL FROM user_onboarding WHERE user_id = :u",
        u=UID,
    )
    assert unlinked is True


async def test_a_row_naming_a_conversation_that_does_not_exist_is_refused(
    pg_engine: AsyncEngine,
) -> None:
    with pytest.raises(IntegrityError, match="bot_sessions_conversation_id_fkey"):
        await _execute(
            pg_engine,
            "INSERT INTO bot_sessions (id, session_key, conversation_id, platform,"
            " platform_user_id) VALUES (:id, 'k', 'no-such-chat', 'telegram', 'p1')",
            id=new_object_id(),
        )
