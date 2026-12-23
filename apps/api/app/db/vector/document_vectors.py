"""The search vectors of uploaded files (document_embeddings): replace, remove and search them."""

from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import Select, delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.db.pgvector import cosine_distance
from app.db.tables.vectors import DocumentEmbedding
from app.db.unit_of_work import current_unit, unit_of_work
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


@unit_of_work
async def replace_file_vectors(
    user_id: str,
    file_id: str,
    chunks: Sequence[DocumentChunk],
    embeddings: Sequence[Sequence[float]],
) -> None:
    """Replace every vector row of a file (under every model) with these chunks under the active model."""
    uow = current_unit()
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
    return await _hits(statement)


@unit_of_work
async def _hits(statement: Select[tuple[str, int | None]]) -> list[DocumentHit]:
    """Run the nearest-chunks read as a transaction of its own, after the slow query embedding."""
    rows = (await current_unit().execute(statement)).all()
    return [DocumentHit(file_id, page_number) for file_id, page_number in rows]
