"""Throwaway users for a benchmark run: the rows a memory's foreign keys need, and nothing else."""

import hashlib

from sqlalchemy import text

from app.constants.chat import ConversationSource
from app.db.postgresql import get_postgresql_engine


def benchmark_user_id(name: str) -> str:
    """Return the user id a benchmark case always runs as: 24 hex characters, like any user's."""
    return hashlib.sha256(name.encode()).hexdigest()[:24]


async def create_user(user_id: str, conversation_ids: list[str]) -> None:
    """Start the case clean: delete what an earlier run left, then insert the user and its conversations."""
    await delete_user(user_id)
    async with (await get_postgresql_engine()).begin() as connection:
        await connection.execute(
            text("INSERT INTO users (id, email) VALUES (:id, :email)"),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )
        for conversation_id in conversation_ids:
            await connection.execute(
                text(
                    "INSERT INTO conversations (conversation_id, user_id, source)"
                    " VALUES (:conversation_id, :user_id, :source)"
                ),
                {
                    "conversation_id": conversation_id,
                    "user_id": user_id,
                    "source": ConversationSource.WEB.value,
                },
            )


async def delete_user(user_id: str) -> None:
    """Delete the user and, by cascade, everything the run stored."""
    async with (await get_postgresql_engine()).begin() as connection:
        await connection.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})
