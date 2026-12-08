"""CRUD for core markdown documents (user.md, memory.md, agenda.md, ...)."""

from sqlalchemy import select, text

from app.constants.memory import MemoryDocType
from app.db.tables.memory import MemoryDocument
from app.memory.pg_store._session import memory_session


async def get_documents(user_id: str) -> list[MemoryDocument]:
    """All of a user's core documents."""
    async with memory_session() as session:
        result = await session.execute(
            select(MemoryDocument)
            .where(MemoryDocument.user_id == user_id)
            .order_by(MemoryDocument.doc_type)
        )
        return list(result.scalars().all())


async def get_document(user_id: str, doc_type: MemoryDocType) -> MemoryDocument | None:
    """One core document by type."""
    async with memory_session() as session:
        result = await session.execute(
            select(MemoryDocument).where(
                MemoryDocument.user_id == user_id,
                MemoryDocument.doc_type == doc_type.value,
            )
        )
        return result.scalar_one_or_none()


_UPSERT_DOCUMENT = text(
    """
    INSERT INTO memory_documents (user_id, doc_type, content, version)
    VALUES (:user_id, :doc_type, :content, 1)
    ON CONFLICT ON CONSTRAINT uq_memory_documents_user_doc DO UPDATE SET
        content = EXCLUDED.content,
        version = memory_documents.version + 1
    RETURNING id
    """
)


async def upsert_document(user_id: str, doc_type: MemoryDocType, content: str) -> MemoryDocument:
    """Create or rewrite a core document.

    One INSERT ... ON CONFLICT: the stored row decides the next version, so
    concurrent writers each get a distinct version and none is lost.
    """
    async with memory_session() as session:
        document_id = (
            await session.execute(
                _UPSERT_DOCUMENT,
                {"user_id": user_id, "doc_type": doc_type.value, "content": content},
            )
        ).scalar_one()
        document = (
            await session.execute(select(MemoryDocument).where(MemoryDocument.id == document_id))
        ).scalar_one()
        await session.commit()
    return document
