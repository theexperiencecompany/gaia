"""Canvas vectors: Postgres rows for semantic search across a user's tracked todos' canvases."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TypedDict

from sqlalchemy import delete, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.constants.log_tags import LogTag
from app.db.pgvector import cosine_similarity
from app.db.postgresql import get_db_session
from app.db.repositories.todo_sql import shown
from app.db.tables.productivity import TodoRow
from app.db.tables.vectors import CanvasEmbedding
from app.embeddings.engine import active_model, embed_batch, embed_query
from shared.py.wide_events import log

SNIPPET_CHARS = 500


@dataclass(frozen=True, slots=True)
class CanvasRow:
    """A tracked todo's canvas text as it is embedded; revision orders writes of one todo."""

    todo_id: str
    user_id: str
    text: str
    revision: datetime | None = None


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
    """Upsert canvas rows under the active model; a row replaces the stored one only when its revision is newer."""
    if not rows:
        return
    statement = pg_insert(CanvasEmbedding).values(
        [
            {
                "todo_id": row.todo_id,
                "model": active_model().name,
                "user_id": row.user_id,
                "revision": row.revision,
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
                    "revision": statement.excluded.revision,
                    "snippet": statement.excluded.snippet,
                    "embedding": statement.excluded.embedding,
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
    """Embed a canvas and upsert its row. Returns success; a failure is logged and repaired by the vector catch-up."""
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


async def search_canvas_context(
    query: str,
    user_id: str,
    top_k: int = 10,
    include_completed: bool = True,
) -> list[CanvasSearchMatch]:
    """Semantic search across all canvas content for a user; an embed or database error raises."""
    score = cosine_similarity(CanvasEmbedding.embedding, await embed_query(query))
    # The todo owns its title and completion; the vector row holds only what was embedded.
    statement = (
        select(
            CanvasEmbedding.todo_id,
            TodoRow.title,
            CanvasEmbedding.snippet,
            TodoRow.completed,
            score,
        )
        .join(
            TodoRow,
            (TodoRow.id == CanvasEmbedding.todo_id) & (TodoRow.user_id == CanvasEmbedding.user_id),
        )
        .where(
            CanvasEmbedding.user_id == str(user_id),
            CanvasEmbedding.model == active_model().name,
            shown(),
        )
        .order_by(score.desc())
        .limit(top_k)
    )
    if not include_completed:
        statement = statement.where(TodoRow.completed.is_(False))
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
