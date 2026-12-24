"""The task, document and public-integration vector stores against real Postgres with pgvector.

Only the embedder is a deterministic keyword table, so ranking is exact; the SQL, the cosine
scan, the upserts, the revision guard and the cascading deletes are the production code on a real
database, over real users, tasks and files rows.
"""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
import uuid

import pytest
from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker
from tests.contracts.postgres.conftest import MakeUser

from app.constants.briefing import DAILY_BRIEFING_TASK_KEY
from app.constants.memory import HOSTED_EMBEDDING_MODEL, LOCAL_EMBEDDING_MODEL
from app.constants.tasks import TaskDocumentKind
from app.db.repositories.files import file_repository
from app.db.repositories.tasks import task_repository
from app.db.tables.vectors import (
    DocumentEmbedding,
    TaskEmbedding,
)
from app.db.vector import document_vectors, public_integration_store, task_vectors
from app.embeddings.engine import active_model
from app.models.files_models import DocumentPageModel, DocumentSummaryModel, FileDocument
from app.models.integration_models import StoredIntegrationTool
from app.models.task_models import TaskDocument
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
    for module in (task_vectors, files_store, public_integration_store):
        monkeypatch.setattr(
            module, "embed_batch", AsyncMock(side_effect=lambda texts: [_vector(t) for t in texts])
        )
    for module in (task_vectors, document_vectors, public_integration_store):
        monkeypatch.setattr(module, "embed_query", AsyncMock(side_effect=lambda t: _vector(t)))


@pytest.fixture
async def user_id(make_user: MakeUser) -> str:
    return await make_user(new_object_id())


async def _count(pg_engine: AsyncEngine, table: type, *where: ColumnElement[bool]) -> int:
    async with async_sessionmaker(pg_engine)() as session:
        return (
            await session.execute(select(func.count()).select_from(table).where(*where))
        ).scalar_one()


async def _task(user_id: str, title: str, **fields: object) -> TaskDocument:
    return await task_repository.create(
        TaskDocument.model_validate(
            {
                "id": new_object_id(),
                "user_id": user_id,
                "title": title,
                "assignee": "gaia",
                **fields,
            }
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


async def test_a_task_search_ranks_filters_and_scopes_to_the_user(
    user_id: str, make_user: MakeUser
) -> None:
    garden = await _task(user_id, "Water the garden")
    invoice = await _task(user_id, "Pay the invoice", completed_at=datetime.now(UTC))
    stranger = await _task(await make_user(new_object_id()), "Pay the invoice")
    for task in (garden, invoice, stranger):
        await task_vectors.index_task(task.user_id, task.id)

    async def nearest(limit: int = 5, *, include_done: bool = True) -> list[str]:
        found = await task_vectors.search_tasks(
            user_id, "invoice", limit=limit, include_done=include_done
        )
        return [match["task_id"] for match in found]

    assert await nearest() == [invoice.id, garden.id]
    assert await nearest(1) == [invoice.id]
    assert await nearest(include_done=False) == [garden.id]


async def test_a_task_is_found_by_what_gaia_noted_about_it(user_id: str) -> None:
    trip = await _task(user_id, "Sort the trip")
    await _task(user_id, "Pay the invoice")
    await task_repository.write_note(trip.id, TaskDocumentKind.CANVAS, "The flight is at nine")
    await task_vectors.index_task(user_id, trip.id)
    (best,) = await task_vectors.search_tasks(user_id, "flight", limit=1, include_done=True)
    assert (best["task_id"], best["title"]) == (trip.id, "Sort the trip")
    assert best["snippet"] == "Sort the trip\n\nThe flight is at nine"


async def test_a_found_task_says_how_near_it_is_and_whether_it_is_done(user_id: str) -> None:
    both = await _task(user_id, "Pay the invoice", body="for the garden")
    done = await _task(user_id, "Pay the invoice", completed_at=datetime.now(UTC))
    for task in (both, done):
        await task_vectors.index_task(user_id, task.id)

    found = await task_vectors.search_tasks(user_id, "invoice", limit=5, include_done=True)

    assert found == [
        {
            "task_id": done.id,
            "title": "Pay the invoice",
            "score": 1.0,
            "snippet": "Pay the invoice",
            "is_done": True,
        },
        {
            "task_id": both.id,
            "title": "Pay the invoice",
            "score": 0.707,
            "snippet": "Pay the invoice\n\nfor the garden",
            "is_done": False,
        },
    ]


async def test_a_task_is_indexed_only_for_the_user_whose_it_is(
    user_id: str, pg_engine: AsyncEngine
) -> None:
    task = await _task(user_id, "Pay the invoice")

    await task_vectors.index_task(new_object_id(), task.id)

    assert await _count(pg_engine, TaskEmbedding, TaskEmbedding.task_id == task.id) == 0


async def test_a_text_without_its_embedding_stores_nothing(
    user_id: str, pg_engine: AsyncEngine
) -> None:
    text = task_vectors.search_text(await _task(user_id, "Pay the invoice"), [])

    with pytest.raises(ValueError, match="shorter"):
        await task_vectors.upsert_task_embeddings([text], [])

    assert await _count(pg_engine, TaskEmbedding) == 0


async def test_a_brief_is_never_found_as_a_task(user_id: str) -> None:
    brief = await _task(
        user_id, "Morning invoice", assignee="gaia", system_key=DAILY_BRIEFING_TASK_KEY
    )
    await task_vectors.index_task(user_id, brief.id)
    assert await task_vectors.search_tasks(user_id, "invoice", limit=5, include_done=True) == []


async def test_searches_see_only_the_vectors_of_the_model_serving_them(
    user_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    serving, other = active_model(), LOCAL_EMBEDDING_MODEL
    if serving is other:
        other = HOSTED_EMBEDDING_MODEL
    task = await _task(user_id, "Pay the invoice")
    monkeypatch.setattr(task_vectors, "active_model", lambda: other)
    await task_vectors.index_task(user_id, task.id)
    monkeypatch.setattr(task_vectors, "active_model", lambda: serving)
    assert await task_vectors.search_tasks(user_id, "invoice", limit=5, include_done=True) == []


async def test_an_older_reading_of_a_task_never_replaces_a_newer_one(user_id: str) -> None:
    task = await _task(user_id, "Pay the invoice")
    now = task_vectors.search_text(task, [])
    older = now.model_copy(
        update={"text": "Water the garden", "revision": now.revision - timedelta(seconds=1)}
    )
    same = now.model_copy(update={"text": "Water the garden"})
    for text in (now, older, same):
        await task_vectors.upsert_task_embeddings([text], [_vector(text.text)])
    (match,) = await task_vectors.search_tasks(user_id, "invoice", limit=5, include_done=True)
    assert match["snippet"] == "Pay the invoice"


async def test_indexing_twice_keeps_one_row_and_deleting_the_task_removes_it(
    user_id: str, pg_engine: AsyncEngine
) -> None:
    task = await _task(user_id, "Pay the invoice")
    for _ in range(2):
        await task_vectors.index_task(user_id, task.id)
    assert await _count(pg_engine, TaskEmbedding, TaskEmbedding.task_id == task.id) == 1
    await task_repository.delete(task.id, user_id=user_id)
    assert await _count(pg_engine, TaskEmbedding, TaskEmbedding.task_id == task.id) == 0
    # A job that started before the delete finds nothing to index, and says nothing broke.
    await task_vectors.index_task(user_id, task.id)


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
