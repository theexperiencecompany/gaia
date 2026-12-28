"""Rank memories by a short vector kept in the row, and drop the vector index no search used.

The fill_short_memory_vectors release step fills the column for the rows already there.

Revision ID: 5c4980b143bb
Revises: 0049_one_live_memory_per_chain
Create Date: 2026-12-28
"""

from collections.abc import Sequence

from alembic import op
from pgvector.sqlalchemy import HALFVEC
import sqlalchemy as sa

revision: str = "5c4980b143bb"
down_revision: str | Sequence[str] | None = "0049_one_live_memory_per_chain"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_HNSW = (
    ("ix_memory_embeddings_hnsw_mixedbread_ai_mxbai_embed_large_v1", "mixedbread-ai/mxbai-embed-large-v1", 1024),
    ("ix_memory_embeddings_hnsw_text_embedding_3_small", "text-embedding-3-small", 1536),
)


def upgrade() -> None:
    op.add_column("memory_embeddings", sa.Column("embedding_short", HALFVEC(), nullable=True))
    # CONCURRENTLY is refused inside the migration's transaction, whose ADD COLUMN already holds the
    # same lock; the drop itself only unlinks files.
    for name, _, _ in _HNSW:
        op.execute(
            f"-- squawk-ignore require-concurrent-index-deletion\nDROP INDEX IF EXISTS {name}"
        )


def downgrade() -> None:
    for name, model, dims in _HNSW:
        op.execute(
            f"CREATE INDEX {name} ON memory_embeddings "
            f"USING hnsw ((embedding::vector({dims})) vector_cosine_ops) WHERE model = '{model}'"
        )
    op.drop_column("memory_embeddings", "embedding_short")
