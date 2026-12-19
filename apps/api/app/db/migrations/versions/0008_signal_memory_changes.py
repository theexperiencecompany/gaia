"""Remember each scout row's due date, title, assignees and amount, when they changed, and when it went.

Revision ID: 0008_signal_memory_changes
Revises: 0007_open_item_anchors
Create Date: 2026-12-16
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0008_signal_memory_changes"
down_revision: str | Sequence[str] | None = "0007_open_item_anchors"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("signal_memory", sa.Column("last_due_at", sa.DateTime(timezone=True)))
    op.add_column("signal_memory", sa.Column("last_title", sa.Text()))
    op.add_column(
        "signal_memory",
        sa.Column(
            "last_assignees", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False
        ),
    )
    op.add_column("signal_memory", sa.Column("last_amount", sa.Numeric(asdecimal=False)))
    op.add_column(
        "signal_memory",
        sa.Column(
            "changed_at",
            sa.DateTime(timezone=True),
            comment="When the item's state, due date, title, assignees or amount last changed, as GAIA saw it",
        ),
    )
    op.add_column(
        "signal_memory",
        sa.Column(
            "gone_at",
            sa.DateTime(timezone=True),
            comment="The first complete read of its app that no longer returned it; cleared when seen again",
        ),
    )
    op.add_column("signal_memory", sa.Column("gone_state", sa.Text()))
    op.create_check_constraint(
        op.f("signal_memory_gone_state_check"),
        "signal_memory",
        "integration_id IS NOT NULL OR gone_state IN ('failed', 'gaia', 'lookback', 'note', 'you')",
    )
    op.create_index(
        "ix_signal_memory_user_id_gone_at",
        "signal_memory",
        ["user_id", "gone_at"],
        unique=False,
        postgresql_where=sa.text("gone_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_signal_memory_user_id_gone_at",
        table_name="signal_memory",
        postgresql_where=sa.text("gone_at IS NOT NULL"),
    )
    for column in (
        "gone_state",
        "gone_at",
        "changed_at",
        "last_amount",
        "last_assignees",
        "last_title",
        "last_due_at",
    ):
        op.drop_column("signal_memory", column)
