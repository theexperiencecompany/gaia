"""The hourly catch-up gives a memory and a todo written without a vector the one they were missing."""

from collections.abc import AsyncGenerator
import uuid

import pytest
from sqlalchemy import delete, func, select

from app.db.postgresql import get_db_session
from app.db.repositories.projects import project_repository
from app.db.repositories.todos import todo_repository
from app.db.tables.memory import MemoryEmbedding
from app.db.tables.vectors import TodoEmbedding
from app.embeddings.engine import active_model
from app.memory.pg_store._session import memory_session
from app.models.todo_models import TodoDocument
from app.workers.tasks.vector_fill_tasks import fill_missing_vectors
from tests.integration.real.memory.store import seed_memories

pytestmark = [pytest.mark.memory, pytest.mark.service]


@pytest.fixture
async def todo_without_vector(memory_user: str) -> AsyncGenerator[TodoDocument, None]:
    inbox = await project_repository.get_or_create_inbox(memory_user)
    todo = await todo_repository.create(
        TodoDocument(user_id=memory_user, title="renew the passport", project_id=inbox.id)
    )
    yield todo
    await todo_repository.delete(todo.id, user_id=memory_user)


async def _memory_vectors(memory_id: uuid.UUID) -> int:
    async with memory_session() as session:
        return (
            await session.execute(
                select(func.count())
                .select_from(MemoryEmbedding)
                .where(
                    MemoryEmbedding.memory_id == memory_id,
                    MemoryEmbedding.model == active_model().name,
                )
            )
        ).scalar_one()


async def _todo_vectors(todo_id: str) -> int:
    async with get_db_session() as session:
        return (
            await session.execute(
                select(func.count())
                .select_from(TodoEmbedding)
                .where(TodoEmbedding.todo_id == todo_id, TodoEmbedding.model == active_model().name)
            )
        ).scalar_one()


async def test_the_catch_up_fills_a_memory_and_a_todo_that_have_no_vector(
    memory_user: str, todo_without_vector: TodoDocument
) -> None:
    [record] = await seed_memories(memory_user, [{"content": "Arjun is allergic to peanuts."}])
    async with memory_session() as session:
        await session.execute(delete(MemoryEmbedding).where(MemoryEmbedding.memory_id == record.id))
        await session.commit()
    assert (await _memory_vectors(record.id), await _todo_vectors(todo_without_vector.id)) == (0, 0)

    await fill_missing_vectors({})

    assert (await _memory_vectors(record.id), await _todo_vectors(todo_without_vector.id)) == (1, 1)


async def test_a_second_run_with_nothing_missing_writes_nothing(
    memory_user: str, todo_without_vector: TodoDocument
) -> None:
    await seed_memories(memory_user, [{"content": "Arjun lives in Pune."}])
    await fill_missing_vectors({})

    assert await fill_missing_vectors({}) == (
        "memories=0 episodes=0 todos=0 canvases=0 documents=0 public_integrations=0 passages=0"
    )
