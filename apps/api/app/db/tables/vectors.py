"""SQLAlchemy models for the pgvector stores that are not the memory engine's.

Every row is keyed by the model that embedded it, so a model change fills in
beside the vectors in use. Search is an exact cosine scan of one scope; there is
no approximate index to miss a hit.
"""

from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import ForeignKey, Index, Integer, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.postgresql import Base
from app.db.tables.columns import (
    USERS_ID,
    AwareDateTime,
    OnDelete,
    created_at_column,
    owned_reference,
    updated_at_column,
)


class CatalogEmbedding(Base):
    """One tool or trigger document of the discovery catalog, embedded under one model.

    value is what a search returns for the row; content_hash is the hash of the
    value and the fields embedded from it, so an unchanged document is never re-embedded.
    """

    __tablename__ = "catalog_embeddings"

    namespace: Mapped[str] = mapped_column(Text, primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    model: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        comment="The catalog document this row embeds; read and written whole.",
    )
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(), nullable=False)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (Index("ix_catalog_embeddings_model_namespace", "model", "namespace"),)


class TaskEmbedding(Base):
    """A task's search vector under one model, over its words and GAIA's notes about it.

    revision is when what it was read from last changed: an older one never replaces a newer.
    """

    __tablename__ = "task_embeddings"

    task_id: Mapped[str] = mapped_column(Text, primary_key=True)
    model: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False
    )
    revision: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    #: The part of the text a search shows.
    snippet: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owned_reference("task_id", "tasks", OnDelete.CASCADE),
        Index("ix_task_embeddings_user_model", "user_id", "model"),
    )


class DocumentEmbedding(Base):
    """One search vector of an uploaded file: the file's, or one page's of a multi-page document.

    id is the file id, or file id and page number for a page, so re-indexing a
    file replaces its rows instead of adding to them.
    """

    __tablename__ = "document_embeddings"

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    model: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False
    )
    file_id: Mapped[str] = mapped_column(Text, nullable=False)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    embedding: Mapped[list[float]] = mapped_column(Vector(), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owned_reference("file_id", "files", OnDelete.CASCADE, parent_key="file_id"),
        Index("ix_document_embeddings_user_model", "user_id", "model"),
        Index("ix_document_embeddings_file_id_model", "file_id", "model"),
    )


class PublicIntegrationEmbedding(Base):
    """A published marketplace integration's search vector under one model."""

    __tablename__ = "public_integration_embeddings"

    integration_id: Mapped[str] = mapped_column(Text, primary_key=True)
    model: Mapped[str] = mapped_column(Text, primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(Vector(), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (Index("ix_public_integration_embeddings_model", "model"),)
