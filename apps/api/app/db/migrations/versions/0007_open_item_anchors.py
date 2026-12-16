"""Keep what an open item is about, and a question's offered answers, so an answer can be checked against them.

Revision ID: 0007_open_item_anchors
Revises: 0006_integration_read_issue
Create Date: 2026-12-14
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0007_open_item_anchors"
down_revision: str | Sequence[str] | None = "0006_integration_read_issue"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("waits", sa.Column("about", sa.Text(), nullable=True))
    op.add_column(
        "waits",
        sa.Column("choices", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False),
    )
    op.add_column("approval_ledger", sa.Column("about", sa.Text(), nullable=True))
    op.create_index(
        "ix_approval_ledger_conversation_id_proposing_run_id_undecided",
        "approval_ledger",
        ["conversation_id", "proposing_run_id"],
        unique=False,
        postgresql_where=sa.text("outcome IS NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_approval_ledger_conversation_id_proposing_run_id_undecided",
        table_name="approval_ledger",
        postgresql_where=sa.text("outcome IS NULL"),
    )
    op.drop_column("approval_ledger", "about")
    op.drop_column("waits", "choices")
    op.drop_column("waits", "about")
