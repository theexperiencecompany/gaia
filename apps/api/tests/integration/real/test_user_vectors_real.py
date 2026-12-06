"""The todo, canvas, document and public-integration vector stores against real Postgres with pgvector.

Only the embedder is a deterministic keyword table, so ranking is exact; the SQL, the cosine
scan, the upserts, the revision guard and the deletes are the production code on a real database.
"""

from collections.abc import AsyncGenerator
from unittest.mock import AsyncMock
import uuid

import pytest
from sqlalchemy import ColumnElement, delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

from app.db.tables.vectors import (
    CanvasEmbedding,
    DocumentEmbedding,
    PublicIntegrationEmbedding,
    TodoEmbedding,
)
from app.db.vector import canvas_vectors, document_vectors, public_integration_store, todo_vectors
from app.db.vector.canvas_vectors import CanvasRow
from app.db.vector.todo_vectors import TodoSearchFilters
from app.models.integration_models import StoredIntegrationTool
from app.models.todo_models import TodoDocument
from app.services.files import store as files_store

pytestmark = pytest.mark.integration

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
def user_id() -> str:
    return uuid.uuid4().hex


@pytest.fixture(autouse=True)
async def clean_tables(pg_engine: AsyncEngine) -> AsyncGenerator[None, None]:
    yield
    async with async_sessionmaker(pg_engine)() as session:
        for table in (
            TodoEmbedding,
            CanvasEmbedding,
            DocumentEmbedding,
            PublicIntegrationEmbedding,
        ):
            await session.execute(delete(table))
        await session.commit()


async def _count(pg_engine: AsyncEngine, table: type, *where: ColumnElement[bool]) -> int:
    async with async_sessionmaker(pg_engine)() as session:
        return (
            await session.execute(select(func.count()).select_from(table).where(*where))
        ).scalar_one()


def _todo(user_id: str, title: str, **fields: object) -> TodoDocument:
    return TodoDocument.model_validate(
        {"id": uuid.uuid4().hex, "user_id": user_id, "title": title, **fields}
    )


async def test_a_todo_search_ranks_filters_and_scopes_to_the_user(user_id: str) -> None:
    invoice = _todo(user_id, "pay the invoice", completed=True)
    garden = _todo(user_id, "water the garden")
    stranger = _todo(uuid.uuid4().hex, "pay the invoice")
    for todo in (invoice, garden, stranger):
        assert await todo_vectors.store_todo_embedding(todo)

    ranked = await todo_vectors._nearest_todo_ids("invoice", user_id, 5, TodoSearchFilters())
    open_only = await todo_vectors._nearest_todo_ids(
        "invoice", user_id, 5, TodoSearchFilters(completed=False)
    )

    assert ranked == [invoice.id, garden.id]
    assert open_only == [garden.id]


async def test_storing_a_todo_twice_keeps_one_row_and_deleting_removes_it(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    todo = _todo(user_id, "book a flight")
    await todo_vectors.store_todo_embedding(todo)
    await todo_vectors.store_todo_embedding(todo)
    assert await _count(pg_engine, TodoEmbedding, TodoEmbedding.todo_id == todo.id) == 1

    assert await todo_vectors.delete_todo_embedding(todo.id)
    assert await _count(pg_engine, TodoEmbedding, TodoEmbedding.todo_id == todo.id) == 0


async def test_a_canvas_write_with_an_older_revision_is_dropped(user_id: str) -> None:
    todo_id = uuid.uuid4().hex
    newer = CanvasRow(todo_id, user_id, "plan", "garden plan", revision="2026-02-01T00:00:00+00:00")
    older = CanvasRow(
        todo_id, user_id, "stale", "flight notes", revision="2026-01-01T00:00:00+00:00"
    )

    assert await canvas_vectors.update_canvas_embedding(newer)
    assert await canvas_vectors.update_canvas_embedding(older)

    [match] = await canvas_vectors.search_canvas_context("garden", user_id)
    assert (match["title"], match["snippet"]) == ("plan", "garden plan")


async def test_completing_a_canvas_hides_it_from_active_searches_and_a_rewrite_keeps_that(
    user_id: str,
) -> None:
    todo_id = uuid.uuid4().hex
    row = CanvasRow(todo_id, user_id, "plan", "invoice plan", revision="2026-01-01T00:00:00+00:00")
    await canvas_vectors.update_canvas_embedding(row)
    await canvas_vectors.set_canvas_completed(todo_id, completed=True)
    await canvas_vectors.update_canvas_embedding(
        CanvasRow(todo_id, user_id, "plan", "invoice plan v2", revision="2026-01-02T00:00:00+00:00")
    )

    everything = await canvas_vectors.search_canvas_context("invoice", user_id)
    active = await canvas_vectors.search_canvas_context("invoice", user_id, include_completed=False)

    assert [(m["completed"], m["snippet"]) for m in everything] == [(True, "invoice plan v2")]
    assert active == []

    await canvas_vectors.delete_canvas_embedding(todo_id)
    assert await canvas_vectors.search_canvas_context("invoice", user_id) == []


async def test_reindexing_a_multi_page_file_replaces_its_pages_and_deleting_it_removes_them(
    pg_engine: AsyncEngine, user_id: str
) -> None:
    file_id = uuid.uuid4().hex

    def pages(*summaries: str) -> list:
        from app.models.files_models import DocumentPageModel, DocumentSummaryModel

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

    await files_store.delete_from_index(file_id)
    assert await _count(pg_engine, DocumentEmbedding, DocumentEmbedding.file_id == file_id) == 0


async def test_a_document_search_only_sees_the_users_own_listed_files(user_id: str) -> None:
    mine, other_file = uuid.uuid4().hex, uuid.uuid4().hex
    await files_store.index_file(mine, user_id, "invoice from March")
    await files_store.index_file(other_file, uuid.uuid4().hex, "invoice from April")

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
