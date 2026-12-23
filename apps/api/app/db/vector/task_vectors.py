"""Task vectors: one search row per task, over its words and GAIA's notes about it."""

from collections.abc import Sequence
from datetime import datetime
from typing import TypedDict

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.constants.log_tags import LogTag
from app.constants.tasks import TaskDocumentKind
from app.db.pgvector import cosine_similarity
from app.db.postgresql import get_db_session
from app.db.repositories.tasks import IS_SHOWN, task_repository
from app.db.tables.tasks import TaskRow
from app.db.tables.vectors import TaskEmbedding
from app.embeddings.engine import active_model, embed_batch, embed_query
from app.models.task_models import TaskDocument, TaskNote, TaskSearchText
from shared.py.wide_events import log

SNIPPET_CHARS = 500
#: The notes a search reads; what GAIA counts about senders holds nothing to look for.
_SEARCHED_NOTES = (TaskDocumentKind.CANVAS, TaskDocumentKind.ACTIVITY)


class TaskMatch(TypedDict):
    """One task a search found, best first."""

    task_id: str
    title: str
    score: float
    snippet: str
    is_done: bool


def search_text(task: TaskDocument, notes: Sequence[TaskNote]) -> TaskSearchText:
    """Write what a task is searched by: its title, its details, then GAIA's notes."""
    written = {note.kind: note for note in notes}
    read = [written[kind] for kind in _SEARCHED_NOTES if kind in written]
    parts = [task.title, task.body or "", *(note.body for note in read)]
    return TaskSearchText(
        task_id=task.id,
        user_id=task.user_id,
        text="\n\n".join(part for part in parts if part),
        revision=max([task.updated_at, *(note.updated_at for note in read)]),
    )


async def upsert_task_embeddings(
    texts: Sequence[TaskSearchText], embeddings: Sequence[Sequence[float]]
) -> None:
    """Store one row per task under the active model, unless a newer one is there."""
    if not texts:
        return
    statement = pg_insert(TaskEmbedding).values(
        [
            {
                "task_id": each.task_id,
                "model": active_model().name,
                "user_id": each.user_id,
                "revision": each.revision,
                "snippet": each.text[:SNIPPET_CHARS],
                "embedding": list(embedding),
            }
            for each, embedding in zip(texts, embeddings, strict=True)
        ]
    )
    async with get_db_session() as session:
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[TaskEmbedding.task_id, TaskEmbedding.model],
                set_={
                    "revision": statement.excluded.revision,
                    "snippet": statement.excluded.snippet,
                    "embedding": statement.excluded.embedding,
                },
                where=TaskEmbedding.revision < statement.excluded.revision,
            )
        )
        await session.commit()


async def index_task(user_id: str, task_id: str) -> None:
    """Embed a task as it stands now; a failure is logged and made good by the nightly fill."""
    try:
        task = await task_repository.get(task_id, user_id=user_id)
        if task is None:
            return
        text = search_text(task, await task_repository.notes(task_id))
        await upsert_task_embeddings([text], await embed_batch([text.text]))
    except Exception as e:
        log.error(
            f"{LogTag.VECTOR} Could not index a task",
            task_id=task_id,
            user_id=user_id,
            error=str(e),
            error_type=type(e).__name__,
        )


async def search_tasks(
    user_id: str, query: str, *, limit: int, include_done: bool = True
) -> list[TaskMatch]:
    """Return the user's tasks nearest in meaning to query, best first."""
    score = cosine_similarity(TaskEmbedding.embedding, await embed_query(query))
    # The task owns its title and whether it is done; the row holds only what was embedded.
    statement = (
        select(
            TaskEmbedding.task_id, TaskRow.title, TaskEmbedding.snippet, TaskRow.completed_at, score
        )
        .join(
            TaskRow,
            (TaskRow.id == TaskEmbedding.task_id) & (TaskRow.user_id == TaskEmbedding.user_id),
        )
        .where(
            TaskEmbedding.user_id == user_id,
            TaskEmbedding.model == active_model().name,
            IS_SHOWN,
        )
        .order_by(score.desc())
        .limit(limit)
    )
    if not include_done:
        statement = statement.where(TaskRow.completed_at.is_(None))
    async with get_db_session() as session:
        rows: Sequence[tuple[str, str, str, datetime | None, float]] = [
            tuple(row) for row in (await session.execute(statement)).all()
        ]
    return [
        TaskMatch(
            task_id=task_id,
            title=title,
            score=round(float(similarity), 3),
            snippet=snippet,
            is_done=completed_at is not None,
        )
        for task_id, title, snippet, completed_at, similarity in rows
    ]
