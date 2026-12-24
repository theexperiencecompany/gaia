"""The hourly catch-up gives a memory and a task written without a vector the one they were missing."""

from collections.abc import AsyncGenerator
import uuid

import pytest
from sqlalchemy import delete, func, select

from app.constants.tasks import TaskAssignee
from app.db.postgresql import get_db_session
from app.db.repositories.tasks import task_repository
from app.db.tables.memory import MemoryEmbedding
from app.db.tables.vectors import TaskEmbedding
from app.embeddings.engine import active_model
from app.memory.pg_store._session import memory_session
from app.models.task_models import TaskDocument
from app.workers.tasks.vector_fill_tasks import fill_missing_vectors
from shared.py.ids import new_object_id
from tests.integration.real.memory.store import seed_memories

pytestmark = [pytest.mark.memory, pytest.mark.service]


@pytest.fixture
async def task_without_vector(memory_user: str) -> AsyncGenerator[TaskDocument, None]:
    task = await task_repository.create(
        TaskDocument(
            id=new_object_id(),
            user_id=memory_user,
            title="Renew the passport",
            assignee=TaskAssignee.USER,
        )
    )
    yield task
    await task_repository.delete(task.id, user_id=memory_user)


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


async def _task_vectors(task_id: str) -> int:
    async with get_db_session() as session:
        return (
            await session.execute(
                select(func.count())
                .select_from(TaskEmbedding)
                .where(TaskEmbedding.task_id == task_id, TaskEmbedding.model == active_model().name)
            )
        ).scalar_one()


async def test_the_catch_up_fills_a_memory_and_a_task_that_have_no_vector(
    memory_user: str, task_without_vector: TaskDocument
) -> None:
    [record] = await seed_memories(memory_user, [{"content": "Arjun is allergic to peanuts."}])
    async with memory_session() as session:
        await session.execute(delete(MemoryEmbedding).where(MemoryEmbedding.memory_id == record.id))
        await session.commit()
    assert (await _memory_vectors(record.id), await _task_vectors(task_without_vector.id)) == (0, 0)

    await fill_missing_vectors({})

    assert (await _memory_vectors(record.id), await _task_vectors(task_without_vector.id)) == (1, 1)


async def test_a_second_run_with_nothing_missing_writes_nothing(
    memory_user: str, task_without_vector: TaskDocument
) -> None:
    await seed_memories(memory_user, [{"content": "Arjun lives in Pune."}])
    await fill_missing_vectors({})

    assert await fill_missing_vectors({}) == (
        "memories=0 episodes=0 tasks=0 documents=0 public_integrations=0 passages=0"
    )
