"""The search vectors of uploaded files (document_embeddings): replace, remove and search them."""

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.pgvector import cosine_distance
from app.db.tables.vectors import DocumentEmbedding
from app.db.unit_of_work import unit_of_work
from app.embeddings.engine import active_model, embed_query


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


async def replace_file_vectors(
    user_id: str,
    file_id: str,
    chunks: Sequence[DocumentChunk],
    embeddings: Sequence[Sequence[float]],
) -> None:
    """Replace every vector row of a file (under every model) with these chunks under the active model."""
    async with unit_of_work() as uow:
        await uow.execute(delete(DocumentEmbedding).where(DocumentEmbedding.file_id == file_id))
        if chunks:
            await uow.execute(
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


async def delete_file_vectors(file_id: str) -> None:
    """Remove every vector row of a file."""
    async with unit_of_work() as uow:
        await uow.execute(delete(DocumentEmbedding).where(DocumentEmbedding.file_id == file_id))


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
    async with unit_of_work() as uow:
        rows = (await uow.execute(statement)).all()
    return [DocumentHit(file_id, page_number) for file_id, page_number in rows]
