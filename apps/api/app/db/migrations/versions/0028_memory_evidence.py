"""Which memories a learned pattern was concluded from.

Revision ID: 0028_memory_evidence
Revises: 0027_memory_documents_history
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0028_memory_evidence"
down_revision: str | Sequence[str] | None = "0027_memory_documents_history"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "memory_evidence",
        sa.Column("pattern_id", sa.UUID(), nullable=False),
        sa.Column("source_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["pattern_id", "user_id"],
            ["memories.id", "memories.user_id"],
            name=op.f("memory_evidence_pattern_id_user_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_id", "user_id"],
            ["memories.id", "memories.user_id"],
            name=op.f("memory_evidence_source_id_user_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("memory_evidence_user_id_fkey"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("pattern_id", "source_id", name=op.f("memory_evidence_pkey")),
        comment="The memories a learned pattern was concluded from.",
    )
    op.create_index(
        "ix_memory_evidence_pattern_id_user_id", "memory_evidence", ["pattern_id", "user_id"], unique=False
    )
    op.create_index(
        "ix_memory_evidence_source_id_user_id", "memory_evidence", ["source_id", "user_id"], unique=False
    )
    op.create_index(
        "ix_memory_evidence_user_id", "memory_evidence", ["user_id"], unique=False
    )
    op.create_index(
        "ix_memories_live_patterns",
        "memories",
        ["user_id"],
        unique=False,
        postgresql_where=sa.text("is_forgotten IS FALSE AND relation_type = 'derives'"),
    )


def downgrade() -> None:
    op.drop_index("ix_memories_live_patterns", table_name="memories")
    op.drop_table("memory_evidence")
