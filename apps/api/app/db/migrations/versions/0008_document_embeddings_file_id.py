"""Index document_embeddings by file and model, for the vector fill's files-without-a-vector read.

Revision ID: 0008_doc_vectors_by_file
Revises: 0007_open_item_anchors
Create Date: 2026-12-16
"""

from collections.abc import Sequence

from alembic import op


revision: str = "0008_doc_vectors_by_file"
down_revision: str | Sequence[str] | None = "0007_open_item_anchors"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_document_embeddings_file_id_model", "document_embeddings", ["file_id", "model"]
    )


def downgrade() -> None:
    op.drop_index("ix_document_embeddings_file_id_model", table_name="document_embeddings")
