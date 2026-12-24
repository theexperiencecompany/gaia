"""Which exchanges the user had GAIA forget, so no rebuild of the chat index brings one back.

Revision ID: 0030_forgotten_exchanges
Revises: 0029_chat_index
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0030_forgotten_exchanges"
down_revision: str | Sequence[str] | None = "0029_chat_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "memory_forgotten_exchanges",
        sa.Column("conversation_id", sa.Text(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["conversation_id", "user_id"],
            ["conversations.conversation_id", "conversations.user_id"],
            name=op.f("memory_forgotten_exchanges_conversation_id_user_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("memory_forgotten_exchanges_user_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "conversation_id", "seq", name=op.f("memory_forgotten_exchanges_pkey")
        ),
        comment="An exchange the user had forgotten, named by the log entry that opens it; never indexed again.",
    )
    op.create_index(
        "ix_memory_forgotten_exchanges_user",
        "memory_forgotten_exchanges",
        ["user_id", "conversation_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("memory_forgotten_exchanges")
