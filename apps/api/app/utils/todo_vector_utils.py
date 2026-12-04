from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.constants.log_tags import LogTag
from app.db.pgvector import cosine_distance
from app.db.postgresql import get_db_session
from app.db.repositories.todos import todo_repository
from app.embeddings.engine import active_model, embed_batch, embed_query
from app.models.todo_models import Priority, TodoDocument, TodoResponse, TodoUpdate
from app.models.vector_db_models import TodoEmbedding
from app.utils.log_identifiers import user_text_shape
from shared.py.wide_events import log


@dataclass(frozen=True, slots=True)
class TodoSearchFilters:
    """Optional narrowing applied to a todo search."""

    completed: bool | None = None
    priority: str | None = None
    project_id: str | None = None


_NO_FILTERS = TodoSearchFilters()


#: The todo fields create_todo_content_for_embedding reads; an update that sets none of them keeps the vector.
EMBEDDED_TODO_FIELDS = frozenset(
    {"title", "description", "labels", "priority", "project_id", "completed", "subtasks"}
)


def changes_embedded_text(update: TodoUpdate) -> bool:
    """Whether an update sets a field the todo's embedding is built from."""
    return not EMBEDDED_TODO_FIELDS.isdisjoint(update.model_fields_set)


def create_todo_content_for_embedding(todo: TodoDocument) -> str:
    """Build a text representation of a todo for embedding generation."""
    parts = []

    # Add title (most important)
    if todo.title:
        parts.append(f"Title: {todo.title}")

    # Add description if available
    if todo.description:
        parts.append(f"Description: {todo.description}")

    # Add labels for context
    if todo.labels:
        labels_text = ", ".join(todo.labels)
        parts.append(f"Labels: {labels_text}")

    # Add priority information
    if todo.priority != Priority.NONE:
        parts.append(f"Priority: {todo.priority.value}")

    # Add project context if available (we'll need to fetch project name)
    if todo.project_id:
        parts.append(f"Project ID: {todo.project_id}")

    # Add completion status
    status = "completed" if todo.completed else "pending"
    parts.append(f"Status: {status}")

    # Add subtasks information
    if todo.subtasks:
        subtask_titles = [subtask.title for subtask in todo.subtasks if subtask.title]
        if subtask_titles:
            parts.append(f"Subtasks: {', '.join(subtask_titles)}")

    return " | ".join(parts)


async def upsert_todo_embeddings(
    todos: Sequence[TodoDocument], embeddings: Sequence[Sequence[float]]
) -> None:
    """Upsert one vector row per todo under the active model."""
    if not todos:
        return
    statement = pg_insert(TodoEmbedding).values(
        [
            {
                "todo_id": todo.id,
                "model": active_model().name,
                "user_id": todo.user_id,
                "completed": todo.completed,
                "priority": todo.priority.value,
                "project_id": todo.project_id,
                "embedding": list(embedding),
            }
            for todo, embedding in zip(todos, embeddings, strict=True)
        ]
    )
    async with get_db_session() as session:
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[TodoEmbedding.todo_id, TodoEmbedding.model],
                set_={
                    "completed": statement.excluded.completed,
                    "priority": statement.excluded.priority,
                    "project_id": statement.excluded.project_id,
                    "embedding": statement.excluded.embedding,
                    "updated_at": func.now(),
                },
            )
        )
        await session.commit()


async def store_todo_embedding(todo: TodoDocument) -> bool:
    """Embed a todo and upsert its vector row. Returns success; a failure is logged and repaired by reindex_vectors."""
    log.set(operation="store_todo_embedding", todo_id=todo.id, user_id=todo.user_id)
    try:
        embeddings = await embed_batch([create_todo_content_for_embedding(todo)])
        await upsert_todo_embeddings([todo], embeddings)
        log.info(f"{LogTag.VECTOR} Stored embedding for todo", todo_id=todo.id)
        return True
    except Exception as e:
        log.error(
            f"{LogTag.VECTOR} Error storing embedding for todo",
            todo_id=todo.id,
            error=str(e),
            error_type=type(e).__name__,
            user_id=todo.user_id,
        )
        return False


async def delete_todo_embedding(todo_id: str) -> bool:
    """Delete a todo's vector rows under every model. Returns success."""
    try:
        async with get_db_session() as session:
            await session.execute(
                delete(TodoEmbedding).where(TodoEmbedding.todo_id == str(todo_id))
            )
            await session.commit()
        log.info(f"{LogTag.VECTOR} Deleted embedding for todo", todo_id=todo_id)
        return True
    except Exception as e:
        log.error(
            f"{LogTag.VECTOR} Error deleting embedding for todo",
            todo_id=todo_id,
            error=str(e),
            error_type=type(e).__name__,
        )
        return False


async def _nearest_todo_ids(
    query: str, user_id: str, top_k: int, filters: TodoSearchFilters
) -> list[str]:
    """Return the ids of the user's todos nearest the query, best first."""
    distance = cosine_distance(TodoEmbedding.embedding, await embed_query(query))
    statement = (
        select(TodoEmbedding.todo_id)
        .where(TodoEmbedding.user_id == str(user_id), TodoEmbedding.model == active_model().name)
        .order_by(distance)
        .limit(top_k)
    )
    if filters.completed is not None:
        statement = statement.where(TodoEmbedding.completed.is_(filters.completed))
    if filters.priority and filters.priority != Priority.NONE.value:
        statement = statement.where(TodoEmbedding.priority == filters.priority)
    if filters.project_id:
        statement = statement.where(TodoEmbedding.project_id == str(filters.project_id))
    async with get_db_session() as session:
        return list((await session.execute(statement)).scalars())


async def semantic_search_todos(
    query: str,
    user_id: str,
    top_k: int = 10,
    filters: TodoSearchFilters = _NO_FILTERS,
) -> list[TodoResponse]:
    """Semantic-search a user's todos with optional filters; an embed or database error raises."""
    log.set(
        operation="semantic_search_todos",
        user_id=user_id,
        search_query=user_text_shape(query),
        top_k=top_k,
        filter_completed=filters.completed,
        filter_priority=filters.priority,
        filter_project_id=filters.project_id,
    )
    todo_ids = await _nearest_todo_ids(query, user_id, top_k, filters)
    if not todo_ids:
        log.info(f"{LogTag.VECTOR} No vector results for query", query=user_text_shape(query))
        return []

    todos = []
    for todo_id in todo_ids:
        todo_doc = await todo_repository.get(todo_id, user_id=user_id)
        if todo_doc:
            todos.append(TodoResponse.from_document(todo_doc))

    log.info(
        f"{LogTag.VECTOR} Semantic search returned todos",
        todo_count=len(todos),
        query=user_text_shape(query),
    )
    return todos


def _positional_scores(
    ranked: Sequence[TodoResponse], weight: float, top_k: int
) -> list[tuple[str, float]]:
    """Score the first top_k of a ranking by weight, falling linearly from the top to the bottom."""
    return [
        (todo.id, weight * (1.0 - (position / len(ranked))))
        for position, todo in enumerate(ranked[:top_k])
    ]


async def hybrid_search_todos(
    query: str,
    user_id: str,
    top_k: int = 10,
    semantic_weight: float = 0.7,
    filters: TodoSearchFilters = _NO_FILTERS,
) -> list[TodoResponse]:
    """Hybrid search combining semantic and traditional results.

    semantic_weight (0.0-1.0) weights the semantic ranking. A semantic search
    error raises; the traditional half is the Mongo text search, asked for explicitly.
    """
    semantic_results = await semantic_search_todos(
        query=query, user_id=user_id, top_k=top_k, filters=filters
    )

    from app.services.todos.todo_service import (  # noqa: PLC0415 -- todo_service imports this module at module level, so a top-level import back would be circular
        search_todos,
    )

    traditional_results = await search_todos(query, user_id)

    if filters.completed is not None:
        traditional_results = [t for t in traditional_results if t.completed == filters.completed]
    if filters.priority:
        traditional_results = [t for t in traditional_results if t.priority == filters.priority]
    if filters.project_id:
        traditional_results = [t for t in traditional_results if t.project_id == filters.project_id]

    combined_scores: defaultdict[str, float] = defaultdict(float)
    for todo_id, score in (
        *_positional_scores(semantic_results, semantic_weight, top_k),
        *_positional_scores(traditional_results, 1.0 - semantic_weight, top_k),
    ):
        combined_scores[todo_id] += score

    all_todos = {todo.id: todo for todo in semantic_results + traditional_results}
    sorted_todo_ids = sorted(combined_scores, key=lambda x: combined_scores[x], reverse=True)
    result = [all_todos[todo_id] for todo_id in sorted_todo_ids[:top_k]]

    log.info(
        f"{LogTag.VECTOR} Hybrid search returned todos",
        todo_count=len(result),
        query=user_text_shape(query),
    )
    return result
