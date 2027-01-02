"""Drop the chat index that memory_passages replaced.

Migration 0029 kept memory_conversation_chunks for the version still serving while the release
built the new index. No version that reads it runs any more.

Revision ID: 0031_drop_old_chat_index
Revises: 0030_forgotten_exchanges
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op
from pgvector.sqlalchemy import Vector
import sqlalchemy as sa

revision: str = "0031_drop_old_chat_index"
down_revision: str | Sequence[str] | None = "0030_forgotten_exchanges"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "memory_conversation_chunks"


def upgrade() -> None:
    op.execute(f"-- squawk-ignore ban-drop-table\nDROP TABLE {_TABLE}")


def downgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("conversation_id", sa.Text(), nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", Vector(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint("id <> ''", name=op.f("memory_conversation_chunks_id_nonblank_check")),
        sa.CheckConstraint(
            "model <> ''", name=op.f("memory_conversation_chunks_model_nonblank_check")
        ),
        sa.ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["conversations.conversation_id", "conversations.user_id"],
            name=op.f("memory_conversation_chunks_conversation_id_user_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("memory_conversation_chunks_user_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", "model", name=op.f("memory_conversation_chunks_pkey")),
    )
    op.create_index("ix_memory_conversation_chunks_user_model", _TABLE, ["user_id", "model"])
    op.create_index(
        "ix_memory_conversation_chunks_user_conversation", _TABLE, ["user_id", "conversation_id"]
    )
