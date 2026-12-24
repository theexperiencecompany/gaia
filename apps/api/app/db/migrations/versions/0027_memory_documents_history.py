"""Stop requiring memory_documents.history, a column from before the baseline that no code writes.

Databases older than Alembic still carry it as NOT NULL with no default, so every
insert of a memory document failed there. Its rows are left untouched.

Revision ID: 0027_memory_documents_history
Revises: 0026_seller_overlap_effect
Create Date: 2026-12-22
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0027_memory_documents_history"
down_revision: str | Sequence[str] | None = "0026_seller_overlap_effect"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'memory_documents'
                  AND column_name = 'history'
            ) THEN
                ALTER TABLE memory_documents ALTER COLUMN history DROP NOT NULL;
            END IF;
        END $$
    """)


def downgrade() -> None:
    """Nothing to restore: a rolled-back release does not write the column either."""
