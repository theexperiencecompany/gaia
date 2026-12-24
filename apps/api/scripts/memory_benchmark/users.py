"""Throwaway users for a benchmark run: the rows a memory's foreign keys need, and nothing else."""

from datetime import datetime
import hashlib

from sqlalchemy import text

from app.constants.chat import ConversationSource
from app.db.postgresql import get_postgresql_engine
from app.db.repositories.conversation_log import conversation_log_repository
from app.models.conversation_log_models import Reply, UserMessage
from app.services.conversation.log_store import ConversationLogStore


def benchmark_user_id(name: str) -> str:
    """Return the user id a benchmark case always runs as: 24 hex characters, like any user's."""
    return hashlib.sha256(name.encode()).hexdigest()[:24]


async def create_user(user_id: str) -> None:
    """Start the case clean: delete what an earlier run left, then insert the user."""
    await delete_user(user_id)
    async with (await get_postgresql_engine()).begin() as connection:
        await connection.execute(
            text("INSERT INTO users (id, email) VALUES (:id, :email)"),
            {"id": user_id, "email": f"{user_id}@example.com"},
        )


async def create_chat(
    user_id: str, conversation_id: str, messages: list[dict[str, str]], at: datetime
) -> None:
    """Write a finished conversation to the log, as history the runtime will not answer."""
    async with (await get_postgresql_engine()).begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO conversations (conversation_id, user_id, source, created_at)"
                " VALUES (:conversation_id, :user_id, :source, :at)"
            ),
            {
                "conversation_id": conversation_id,
                "user_id": user_id,
                "source": ConversationSource.WEB.value,
                "at": at,
            },
        )
    log = ConversationLogStore(conversation_log_repository, lambda: at)
    for seq, message in enumerate(messages, 1):
        await log.append(conversation_id, user_id, _entry(conversation_id, seq, message))


def _entry(conversation_id: str, seq: int, message: dict[str, str]) -> UserMessage | Reply:
    name = f"{conversation_id}-{seq}"
    if message["role"] == "user":
        return UserMessage(
            id=name, text=message["content"], surface=ConversationSource.WEB, imported=True
        )
    return Reply(id=name, reply_id=name, attempt_id=name, text=message["content"], imported=True)


async def delete_user(user_id: str) -> None:
    """Delete the user and, by cascade, everything the run stored."""
    async with (await get_postgresql_engine()).begin() as connection:
        await connection.execute(text("DELETE FROM users WHERE id = :id"), {"id": user_id})
