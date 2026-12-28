"""SQLAlchemy models for the pgvector stores that are not the memory engine's.

Every row is keyed by the model that embedded it, so a model change fills in
beside the vectors in use. Search is an exact cosine scan of one scope; there is
no approximate index to miss a hit.
"""

from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, Index, Integer, Text
from sqlalchemy.orm import Mapped

from app.db.postgresql import Base
from app.db.tables.columns import (
    USERS_ID,
    AwareDateTime,
    OnDelete,
    created_at_column,
    jsonb,
    mapped_column,
    owned_reference,
    updated_at_column,
    vector,
)
from app.db.timeline_rules import NotRecorded


class CatalogEmbedding(Base):
    """One tool or trigger document of the discovery catalog, embedded under one model.

    value is what a search returns for the row; content_hash is the hash of the
    value and the fields embedded from it, so an unchanged document is never re-embedded.
    """

    __tablename__ = "catalog_embeddings"
    timeline = NotRecorded("a search index over things that are recorded")

    namespace: Mapped[str] = mapped_column(Text, primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    model: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(
        jsonb(),
        nullable=False,
        comment="The catalog document this row embeds; read and written whole.",
    )
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(vector(), nullable=False)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (Index("ix_catalog_embeddings_model_namespace", "model", "namespace"),)


class TodoEmbedding(Base):
    """A todo's search vector under one model; the filter columns are what search narrows on."""

    __tablename__ = "todo_embeddings"
    timeline = NotRecorded("a search index over things that are recorded")

    todo_id: Mapped[str] = mapped_column(Text, primary_key=True)
    model: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False
    )
    embedding: Mapped[list[float]] = mapped_column(vector(), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owned_reference("todo_id", "todos", OnDelete.CASCADE),
        Index("ix_todo_embeddings_user_model", "user_id", "model"),
    )


class CanvasEmbedding(Base):
    """A tracked todo's canvas and activity text under one model.

    revision is the todo's updated_at when the row was written; an upsert with an
    older revision is dropped, so a slow earlier write never replaces a newer one.
    snippet is the part of the text a search shows.
    """

    __tablename__ = "canvas_embeddings"
    timeline = NotRecorded("a search index over things that are recorded")

    todo_id: Mapped[str] = mapped_column(Text, primary_key=True)
    model: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False
    )
    revision: Mapped[datetime | None] = mapped_column(AwareDateTime(), nullable=True)
    snippet: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[list[float]] = mapped_column(vector(), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owned_reference("todo_id", "todos", OnDelete.CASCADE),
        Index("ix_canvas_embeddings_user_model", "user_id", "model"),
    )


class DocumentEmbedding(Base):
    """One search vector of an uploaded file: the file's, or one page's of a multi-page document.

    id is the file id, or file id and page number for a page, so re-indexing a
    file replaces its rows instead of adding to them.
    """

    __tablename__ = "document_embeddings"
    timeline = NotRecorded("a search index over things that are recorded")

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    model: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False
    )
    file_id: Mapped[str] = mapped_column(Text, nullable=False)
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    embedding: Mapped[list[float]] = mapped_column(vector(), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owned_reference("file_id", "files", OnDelete.CASCADE, parent_key="file_id"),
        Index("ix_document_embeddings_user_model", "user_id", "model"),
        Index("ix_document_embeddings_file_id_model", "file_id", "model"),
    )


class PublicIntegrationEmbedding(Base):
    """A published marketplace integration's search vector under one model."""

    __tablename__ = "public_integration_embeddings"
    timeline = NotRecorded("a search index over things that are recorded")

    integration_id: Mapped[str] = mapped_column(Text, primary_key=True)
    model: Mapped[str] = mapped_column(Text, primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(vector(), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (Index("ix_public_integration_embeddings_model", "model"),)
