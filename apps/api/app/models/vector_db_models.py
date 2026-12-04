"""SQLAlchemy models for the pgvector stores that are not the memory engine's.

Every row is keyed by the model that embedded it, so a model change fills in
beside the vectors in use. Search is an exact cosine scan of one scope; there is
no approximate index to miss a hit.
"""

from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import DateTime, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.postgresql import Base


class CatalogEmbedding(Base):
    """One tool or trigger document of the discovery catalog, embedded under one model.

    value is what a search returns for the row; content_hash is the hash of the
    value and the fields embedded from it, so an unchanged document is never re-embedded.
    """

    __tablename__ = "catalog_embeddings"

    namespace: Mapped[str] = mapped_column(String, primary_key=True)
    key: Mapped[str] = mapped_column(String, primary_key=True)
    model: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    embedding: Mapped[list[float]] = mapped_column(Vector(), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=func.now(), onupdate=func.now(), nullable=False
    )

    __table_args__ = (Index("ix_catalog_embeddings_model_namespace", "model", "namespace"),)
