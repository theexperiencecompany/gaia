"""Chats that are never listed or learned from, and are deleted when they end.

Revision ID: 0050_temporary_chats
Revises: 0049_one_live_memory_per_chain
Create Date: 2026-12-28
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0050_temporary_chats"
down_revision: str | Sequence[str] | None = "0049_one_live_memory_per_chain"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "conversations"
_KIND = "conversations_temporary_check"
_ENDS = "conversations_only_temporary_ends_check"
_INDEX = "ix_conversations_temporary_activity_at"


def upgrade() -> None:
    op.add_column(
        _TABLE,
        sa.Column(
            "temporary",
            sa.Text(),
            nullable=True,
            comment="Set once on a chat that is never listed or learned from and is deleted when it"
            " ends: whether GAIA may read the user's memories in it",
        ),
    )
    op.add_column(
        _TABLE,
        sa.Column(
            "temporary_ended_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When a temporary chat ended; it is deleted once its work is done",
        ),
    )
    op.create_check_constraint(
        op.f(_KIND), _TABLE, "temporary IN ('with_memory', 'without_memory')"
    )
    op.create_check_constraint(
        op.f(_ENDS), _TABLE, "temporary_ended_at IS NULL OR temporary IS NOT NULL"
    )
    op.create_index(
        _INDEX, _TABLE, ["activity_at"], postgresql_where=sa.text("temporary IS NOT NULL")
    )


def downgrade() -> None:
    # The older build would list them.
    op.execute("DELETE FROM conversations WHERE temporary IS NOT NULL")
    op.drop_index(_INDEX, table_name=_TABLE)
    op.drop_constraint(op.f(_ENDS), _TABLE, type_="check")
    op.drop_constraint(op.f(_KIND), _TABLE, type_="check")
    op.drop_column(_TABLE, "temporary_ended_at")
    op.drop_column(_TABLE, "temporary")
