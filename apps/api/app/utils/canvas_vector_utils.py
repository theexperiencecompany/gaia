"""Canvas vectors: Postgres rows for semantic search across a user's tracked todos' canvases."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TypedDict

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.constants.log_tags import LogTag
from app.db.pgvector import cosine_similarity
from app.db.postgresql import get_db_session
from app.embeddings.engine import active_model, embed_batch, embed_query
from app.models.vector_db_models import CanvasEmbedding
from shared.py.wide_events import log

SNIPPET_CHARS = 500


@dataclass(frozen=True, slots=True)
class CanvasRow:
    """A tracked todo's canvas text as it is embedded; revision orders writes of one todo."""

    todo_id: str
    user_id: str
    title: str
    text: str
    revision: str | None = None
    completed: bool = False
    completed_at: datetime | None = None


class CanvasSearchMatch(TypedDict):
    """One canvas hit from search_canvas_context, rendered as a line by the tool."""

    todo_id: str
    title: str
    score: float
    snippet: str
    completed: bool


async def upsert_canvas_embeddings(
    rows: Sequence[CanvasRow], embeddings: Sequence[Sequence[float]]
) -> None:
    """Upsert canvas rows under the active model.

    A row replaces the stored one only when its revision is newer, and a stored
    row keeps its completed and completed_at; they apply to a new row only.
    """
    if not rows:
        return
    statement = pg_insert(CanvasEmbedding).values(
        [
            {
                "todo_id": row.todo_id,
                "model": active_model().name,
                "user_id": row.user_id,
                "title": row.title,
                "revision": row.revision,
                "completed": row.completed,
                "completed_at": row.completed_at,
                "snippet": row.text[:SNIPPET_CHARS],
                "embedding": list(embedding),
            }
            for row, embedding in zip(rows, embeddings, strict=True)
        ]
    )
    async with get_db_session() as session:
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[CanvasEmbedding.todo_id, CanvasEmbedding.model],
                set_={
                    "title": statement.excluded.title,
                    "revision": statement.excluded.revision,
                    "snippet": statement.excluded.snippet,
                    "embedding": statement.excluded.embedding,
                    "updated_at": func.now(),
                },
                where=or_(
                    CanvasEmbedding.revision.is_(None),
                    statement.excluded.revision.is_(None),
                    CanvasEmbedding.revision < statement.excluded.revision,
                ),
            )
        )
        await session.commit()


async def update_canvas_embedding(row: CanvasRow) -> bool:
    """Embed a canvas and upsert its row. Returns success; a failure is logged and repaired by reindex_vectors."""
    try:
        embeddings = await embed_batch([row.text])
        await upsert_canvas_embeddings([row], embeddings)
        return True
    except Exception as e:
        log.error(
            f"{LogTag.VECTOR} Failed to index canvas for todo",
            todo_id=row.todo_id,
            error=str(e),
            error_type=type(e).__name__,
            user_id=row.user_id,
        )
        return False


async def delete_canvas_embedding(todo_id: str) -> bool:
    """Remove a todo's canvas rows under every model. Returns success."""
    try:
        async with get_db_session() as session:
            await session.execute(
                delete(CanvasEmbedding).where(CanvasEmbedding.todo_id == str(todo_id))
            )
            await session.commit()
        return True
    except Exception as e:
        log.error(
            f"{LogTag.VECTOR} Failed to delete canvas index for todo",
            todo_id=todo_id,
            error=str(e),
            error_type=type(e).__name__,
        )
        return False


async def set_canvas_completed(todo_id: str, *, completed: bool) -> None:
    """Tag a canvas row as completed or open again, keeping it searchable.

    Active-only searches filter a completed row out. Reopening keeps
    completed_at, which then names the last completion.
    """
    values: dict[str, object] = {"completed": completed}
    if completed:
        values["completed_at"] = datetime.now(UTC)
    try:
        async with get_db_session() as session:
            await session.execute(
                update(CanvasEmbedding)
                .where(CanvasEmbedding.todo_id == str(todo_id))
                .values(values)
            )
            await session.commit()
    except Exception as e:
        log.warning(
            "canvas.set_completed_failed", todo_id=todo_id, completed=completed, error=str(e)
        )


async def search_canvas_context(
    query: str,
    user_id: str,
    top_k: int = 10,
    include_completed: bool = True,
) -> list[CanvasSearchMatch]:
    """Semantic search across all canvas content for a user; an embed or database error raises."""
    score = cosine_similarity(CanvasEmbedding.embedding, await embed_query(query))
    statement = (
        select(
            CanvasEmbedding.todo_id,
            CanvasEmbedding.title,
            CanvasEmbedding.snippet,
            CanvasEmbedding.completed,
            score,
        )
        .where(
            CanvasEmbedding.user_id == str(user_id), CanvasEmbedding.model == active_model().name
        )
        .order_by(score.desc())
        .limit(top_k)
    )
    if not include_completed:
        statement = statement.where(CanvasEmbedding.completed.is_(False))
    async with get_db_session() as session:
        rows = (await session.execute(statement)).all()
    return [
        CanvasSearchMatch(
            todo_id=todo_id,
            title=title,
            score=round(float(similarity), 3),
            snippet=snippet,
            completed=completed,
        )
        for todo_id, title, snippet, completed, similarity in rows
    ]
