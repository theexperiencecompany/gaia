"""The todo, canvas, document and public-integration vector stores against real Postgres with pgvector.

Only the embedder is a deterministic keyword table, so ranking is exact; the SQL, the cosine
scan, the upserts, the revision guard and the cascading deletes are the production code on a real
database, over real users, todos and files rows.
"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock
import uuid

import pytest
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker
from tests.contracts.postgres.conftest import MakeUser

from app.constants.memory import HOSTED_EMBEDDING_MODEL, LOCAL_EMBEDDING_MODEL
from app.db.repositories.files import file_repository
from app.db.repositories.projects import project_repository
from app.db.repositories.todos import todo_repository
from app.db.tables.vectors import (
    CanvasEmbedding,
    DocumentEmbedding,
    TodoEmbedding,
)
from app.db.vector import canvas_vectors, document_vectors, public_integration_store, todo_vectors
from app.db.vector.canvas_vectors import CanvasRow
from app.db.vector.todo_vectors import TodoSearchFilters
from app.embeddings.engine import active_model
from app.models.files_models import DocumentPageModel, DocumentSummaryModel, FileDocument
from app.models.integration_models import StoredIntegrationTool
from app.models.todo_models import TodoDocument, TodoUpdate
from app.services.files import store as files_store
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")

_KEYWORDS = ("invoice", "garden", "flight", "recipe")


def _vector(text: str) -> list[float]:
    lowered = text.lower()
    counts = [float(lowered.count(word)) for word in _KEYWORDS]
    return counts if any(counts) else [0.01] * len(_KEYWORDS)


@pytest.fixture(autouse=True)
def keyword_embedder(monkeypatch: pytest.MonkeyPatch) -> None:
    for module in (todo_vectors, canvas_vectors, files_store, public_integration_store):
        monkeypatch.setattr(
            module, "embed_batch", AsyncMock(side_effect=lambda texts: [_vector(t) for t in texts])
        )
    for module in (todo_vectors, canvas_vectors, document_vectors, public_integration_store):
        monkeypatch.setattr(module, "embed_query", AsyncMock(side_effect=lambda t: _vector(t)))


@pytest.fixture
async def user_id(make_user: MakeUser) -> str:
    return await make_user(new_object_id())


async def _count(pg_engine: AsyncEngine, table: type, *where: ColumnElement[bool]) -> int:
    async with async_sessionmaker(pg_engine)() as session:
        return (
            await session.execute(select(func.count()).select_from(table).where(*where))
        ).scalar_one()


async def _todo(user_id: str, title: str, **fields: object) -> TodoDocument:
    return await todo_repository.create(
        TodoDocument.model_validate(
            {"id": new_object_id(), "user_id": user_id, "title": title, **fields}
        )
    )


async def _file(user_id: str) -> str:
    file_id = str(uuid.uuid4())
    await file_repository.create(
        FileDocument(
            user_id=user_id,
            file_id=file_id,
            filename="notes.pdf",
            type="application/pdf",
            size=1,
            url="https://files.example/notes.pdf",
            created_at=datetime.now(UTC),
        )
    )
    return file_id


async def test_a_todo_search_ranks_filters_and_scopes_to_the_user(
    user_id: str, make_user: MakeUser
) -> None:
    garden = await _todo(user_id, "water the garden", priority="high")
    invoice = await _todo(
        user_id, "pay the invoice", completed=True, completed_at=datetime.now(UTC)
    )
    stranger = await _todo(await make_user(new_object_id()), "pay the invoice")
    for todo in (garden, invoice, stranger):
        assert await todo_vectors.store_todo_embedding(todo)

    async def nearest(top_k: int, filters: TodoSearchFilters) -> list[str]:
        return await todo_vectors._nearest_todo_ids("invoice", user_id, top_k, filters)

    assert await nearest(5, TodoSearchFilters()) == [invoice.id, garden.id]
    assert await nearest(1, TodoSearchFilters()) == [invoice.id]
    assert await nearest(5, TodoSearchFilters(completed=False)) == [garden.id]
    assert await nearest(5, TodoSearchFilters(priority="high")) == [garden.id]


async def test_a_todo_search_narrows_to_one_project(user_id: str) -> None:
    errands = await project_repository.get_or_create_inbox(user_id)
    filed = await _todo(user_id, "pay the invoice", project_id=errands.id)
    loose = await _todo(user_id, "pay the other invoice")
    for todo in (loose, filed):
        assert await todo_vectors.store_todo_embedding(todo)

    in_project = await todo_vectors._nearest_todo_ids(
        "invoice", user_id, 5, TodoSearchFilters(project_id=errands.id)
    )

    assert in_project == [filed.id]


async def test_searches_see_only_the_vectors_of_the_model_serving_them(
    monkeypatch: pytest.MonkeyPatch, user_id: str
) -> None:
    todo = await _todo(user_id, "pay the invoice")
    assert await todo_vectors.store_todo_embedding(todo)
    file_id = await _file(user_id)
    await files_store.index_file(file_id, user_id, "invoice totals")
    other = (
        HOSTED_EMBEDDING_MODEL if active_model() is LOCAL_EMBEDDING_MODEL else LOCAL_EMBEDDING_MODEL
    )

    for module in (todo_vectors, document_vectors):
        monkeypatch.setattr(module, "active_model", lambda: other)

    assert await todo_vectors._nearest_todo_ids("invoice", user_id, 5, TodoSearchFilters()) == []
    assert await document_vectors.search_documents("invoice", user_id, [file_id], limit=5) == []


async def test_a_short_embedding_batch_writes_no_todo_vector(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    todos = [await _todo(user_id, "pay the invoice"), await _todo(user_id, "water the garden")]

    with pytest.raises(ValueError, match="zip"):
        await todo_vectors.upsert_todo_embeddings(todos, [_vector("invoice")])

    assert await _count(pg_engine, TodoEmbedding) == 0


async def test_storing_a_todo_twice_keeps_one_row_and_deleting_the_todo_removes_it(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    todo = await _todo(user_id, "book a flight")
    await todo_vectors.store_todo_embedding(todo)
    await todo_vectors.store_todo_embedding(todo)
    assert await _count(pg_engine, TodoEmbedding, TodoEmbedding.todo_id == todo.id) == 1

    assert await todo_repository.delete(todo.id, user_id=user_id)
    assert await _count(pg_engine, TodoEmbedding, TodoEmbedding.todo_id == todo.id) == 0


async def test_a_late_index_write_for_a_deleted_todo_is_refused(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    """A reindex finishing after its todo's delete must not leave a vector naming nothing."""
    todo = await _todo(user_id, "book a flight")
    assert await todo_repository.delete(todo.id, user_id=user_id)

    assert not await todo_vectors.store_todo_embedding(todo)
    assert not await canvas_vectors.update_canvas_embedding(
        CanvasRow(todo.id, user_id, "flight plan", revision=datetime(2026, 1, 1, tzinfo=UTC))
    )
    assert await _count(pg_engine, TodoEmbedding, TodoEmbedding.todo_id == todo.id) == 0
    assert await _count(pg_engine, CanvasEmbedding, CanvasEmbedding.todo_id == todo.id) == 0


async def test_a_canvas_write_with_an_older_revision_is_dropped(user_id: str) -> None:
    todo_id = (await _todo(user_id, "plan")).id
    newer = CanvasRow(todo_id, user_id, "garden plan", revision=datetime(2026, 2, 1, tzinfo=UTC))
    older = CanvasRow(todo_id, user_id, "flight notes", revision=datetime(2026, 1, 1, tzinfo=UTC))

    assert await canvas_vectors.update_canvas_embedding(newer)
    assert await canvas_vectors.update_canvas_embedding(older)

    [match] = await canvas_vectors.search_canvas_context("garden", user_id)
    assert (match["title"], match["snippet"]) == ("plan", "garden plan")


async def test_completing_the_todo_hides_its_canvas_from_active_searches_and_a_rewrite_keeps_that(
    user_id: str,
) -> None:
    todo_id = (await _todo(user_id, "plan")).id
    row = CanvasRow(todo_id, user_id, "invoice plan", revision=datetime(2026, 1, 1, tzinfo=UTC))
    await canvas_vectors.update_canvas_embedding(row)
    await todo_repository.update(todo_id, user_id=user_id, update=TodoUpdate(completed=True))
    await canvas_vectors.update_canvas_embedding(
        CanvasRow(todo_id, user_id, "invoice plan v2", revision=datetime(2026, 1, 2, tzinfo=UTC))
    )

    everything = await canvas_vectors.search_canvas_context("invoice", user_id)
    active = await canvas_vectors.search_canvas_context("invoice", user_id, include_completed=False)

    assert [(m["completed"], m["snippet"]) for m in everything] == [(True, "invoice plan v2")]
    assert active == []

    assert await todo_repository.delete(todo_id, user_id=user_id)
    assert await canvas_vectors.search_canvas_context("invoice", user_id) == []


async def test_reindexing_a_multi_page_file_replaces_its_pages_and_deleting_the_file_removes_them(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    file_id = await _file(user_id)

    def pages(*summaries: str) -> list[DocumentSummaryModel]:
        return [
            DocumentSummaryModel(
                data=DocumentPageModel(page_number=number, content=text), summary=text
            )
            for number, text in enumerate(summaries, start=1)
        ]

    await files_store.index_file(file_id, user_id, pages("invoice totals", "garden layout"))
    await files_store.index_file(file_id, user_id, pages("flight times"))

    hits = await document_vectors.search_documents("flight", user_id, [file_id], limit=5)
    assert [(hit.file_id, hit.page_number) for hit in hits] == [(file_id, 1)]
    assert await _count(pg_engine, DocumentEmbedding, DocumentEmbedding.file_id == file_id) == 1

    assert await file_repository.delete_by_file_id(file_id, user_id)
    assert await _count(pg_engine, DocumentEmbedding, DocumentEmbedding.file_id == file_id) == 0


async def test_a_document_search_returns_the_nearest_pages_first_up_to_the_limit(
    user_id: str,
) -> None:
    file_id = await _file(user_id)
    await files_store.index_file(
        file_id,
        user_id,
        [
            DocumentSummaryModel(
                data=DocumentPageModel(page_number=number, content=text), summary=text
            )
            for number, text in enumerate(("garden layout", "invoice totals"), start=1)
        ],
    )

    hits = await document_vectors.search_documents("invoice", user_id, [file_id], limit=1)

    assert [(hit.file_id, hit.page_number) for hit in hits] == [(file_id, 2)]


async def test_a_short_embedding_batch_writes_no_document_vector(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    file_id = await _file(user_id)
    chunks = files_store.build_chunks(file_id, "invoice totals")

    with pytest.raises(ValueError, match="zip"):
        await document_vectors.replace_file_vectors(user_id, file_id, chunks, [])

    assert await _count(pg_engine, DocumentEmbedding) == 0


async def test_a_document_search_only_sees_the_users_own_listed_files(
    user_id: str, make_user: MakeUser
) -> None:
    stranger = await make_user(new_object_id())
    mine, other_file = await _file(user_id), await _file(stranger)
    await files_store.index_file(mine, user_id, "invoice from March")
    await files_store.index_file(other_file, stranger, "invoice from April")

    unlisted = await _file(user_id)
    await files_store.index_file(unlisted, user_id, "invoice from May")

    hits = await document_vectors.search_documents("invoice", user_id, [mine, other_file], limit=5)

    assert [hit.file_id for hit in hits] == [mine]


async def test_public_integrations_rank_by_similarity_and_removal_drops_them() -> None:
    tools = [StoredIntegrationTool(name="list", description="list items")]
    await public_integration_store.index_public_integration(
        "garden-app", "Garden", "plants and the garden", tools
    )
    await public_integration_store.index_public_integration(
        "invoice-app", "Invoicing", "send an invoice", tools
    )

    hits = await public_integration_store.search_public_integrations("invoice", limit=2)
    assert [hit.integration_id for hit in hits][0] == "invoice-app"

    await public_integration_store.remove_public_integration("invoice-app")
    remaining = await public_integration_store.search_public_integrations("invoice", limit=2)
    assert [hit.integration_id for hit in remaining] == ["garden-app"]
