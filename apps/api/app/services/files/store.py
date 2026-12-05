"""Durable and indexed storage for uploaded files.

Three backends, one per concern:
- The blob store (app.services.blob_store) — the durable blob copy.
- MongoDB (via file_repository) — authoritative file metadata + summary.
- Postgres document_embeddings — the vector index powering search_uploaded_files.

Vector writes are best-effort: a failure degrades search but must never fail
the upload, so the blob + metadata are still persisted; reindex_vectors repairs it.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.pgvector import cosine_distance
from app.db.postgresql import get_db_session
from app.db.repositories.files import file_repository
from app.embeddings.engine import active_model, embed_batch, embed_query
from app.models.files_models import DocumentSummaryModel, FileDocument
from app.models.vector_db_models import DocumentEmbedding
from app.services.files.summaries import GeneratedSummary
from shared.py.wide_events import log


@dataclass(frozen=True, slots=True)
class DocumentChunk:
    """One embedded piece of a file: the file's summary, or one page's."""

    id: str
    file_id: str
    page_number: int | None
    text: str


@dataclass(frozen=True, slots=True)
class DocumentHit:
    """A search hit: the file, and the page when the file is indexed per page."""

    file_id: str
    page_number: int | None


async def insert_metadata(document: FileDocument) -> None:
    """Persist a file's metadata document."""
    await file_repository.create(document)


def stored_summary(document: FileDocument) -> GeneratedSummary | None:
    """Rebuild the summary a file was indexed from out of its Mongo document; None when it has none."""
    pages = document.page_wise_summary
    if isinstance(pages, list):
        return [DocumentSummaryModel.model_validate(page) for page in pages]
    if isinstance(pages, dict):
        return DocumentSummaryModel.model_validate(pages)
    return document.description


def build_chunks(file_id: str, summary: GeneratedSummary | None) -> list[DocumentChunk]:
    """Turn a summary into the chunks to embed.

    Multi-page documents get one chunk per page, keyed by file and page number;
    everything else is a single chunk keyed by file_id. Empty text is not indexed.
    """
    if isinstance(summary, list):
        chunks = [
            DocumentChunk(
                f"{file_id}:{page.data.page_number}", file_id, page.data.page_number, page.summary
            )
            for page in summary
        ]
    elif summary is not None:
        text = summary if isinstance(summary, str) else summary.summary
        chunks = [DocumentChunk(file_id, file_id, None, text)]
    else:
        chunks = []
    return [chunk for chunk in chunks if chunk.text.strip()]


async def replace_file_vectors(
    user_id: str,
    file_id: str,
    chunks: Sequence[DocumentChunk],
    embeddings: Sequence[Sequence[float]],
) -> None:
    """Replace every vector row of a file (under every model) with these chunks under the active model."""
    async with get_db_session() as session:
        await session.execute(delete(DocumentEmbedding).where(DocumentEmbedding.file_id == file_id))
        if chunks:
            await session.execute(
                pg_insert(DocumentEmbedding).values(
                    [
                        {
                            "id": chunk.id,
                            "model": active_model().name,
                            "user_id": user_id,
                            "file_id": chunk.file_id,
                            "page_number": chunk.page_number,
                            "embedding": list(embedding),
                        }
                        for chunk, embedding in zip(chunks, embeddings, strict=True)
                    ]
                )
            )
        await session.commit()


async def index_file(file_id: str, user_id: str, summary: GeneratedSummary) -> None:
    """Replace a file's vectors with its summary's. Best-effort: logs and swallows failures."""
    try:
        chunks = build_chunks(file_id, summary)
        embeddings = await embed_batch([chunk.text for chunk in chunks]) if chunks else []
        await replace_file_vectors(user_id, file_id, chunks, embeddings)
        log.info("[files] indexed in vector store", file_id=file_id, documents_count=len(chunks))
    except Exception as e:
        log.error(
            "[files] failed to index in vector store",
            file_id=file_id,
            error=str(e),
            error_type=type(e).__name__,
            user_id=user_id,
            exc_info=True,
        )


async def delete_from_index(file_id: str) -> None:
    """Best-effort removal of every vector row of a file."""
    try:
        async with get_db_session() as session:
            await session.execute(
                delete(DocumentEmbedding).where(DocumentEmbedding.file_id == file_id)
            )
            await session.commit()
        log.info("[files] removed from vector store", file_id=file_id)
    except Exception as e:
        log.warning(
            "[files] failed to remove from vector store",
            file_id=file_id,
            error=str(e),
            error_type=type(e).__name__,
        )


async def search_documents(
    query: str, user_id: str, file_ids: Sequence[str], limit: int
) -> list[DocumentHit]:
    """Return the user's chunks of these files nearest the query, best first; an embed or database error raises."""
    distance = cosine_distance(DocumentEmbedding.embedding, await embed_query(query))
    statement = (
        select(DocumentEmbedding.file_id, DocumentEmbedding.page_number)
        .where(
            DocumentEmbedding.user_id == user_id,
            DocumentEmbedding.model == active_model().name,
            DocumentEmbedding.file_id.in_(file_ids),
        )
        .order_by(distance)
        .limit(limit)
    )
    async with get_db_session() as session:
        rows = (await session.execute(statement)).all()
    return [DocumentHit(file_id, page_number) for file_id, page_number in rows]
