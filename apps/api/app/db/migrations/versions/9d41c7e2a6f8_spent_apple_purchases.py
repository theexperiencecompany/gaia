"""Add spent_apple_purchases: the Apple purchases of erased accounts, which no account gets Pro for again.

Revision ID: 9d41c7e2a6f8
Revises: 0051_temporary_chats
Create Date: 2026-12-28
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "9d41c7e2a6f8"
down_revision: str | Sequence[str] | None = "0051_temporary_chats"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('spent_apple_purchases',
    sa.Column('original_transaction_id', sa.Text(), nullable=False, comment='An id the App Store issues; not a row of ours'),
    sa.Column('period_start', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("original_transaction_id <> ''", name=op.f('spent_apple_purchases_original_transaction_id_nonblank_check')),
    sa.PrimaryKeyConstraint('original_transaction_id', name=op.f('spent_apple_purchases_pkey')),
    comment='The Apple purchases of erased accounts, so none gives Pro twice. Never name an account here.'
    )
    op.create_index('ix_spent_apple_purchases_period_start', 'spent_apple_purchases', ['period_start'], unique=False)


def downgrade() -> None:
    op.drop_table("spent_apple_purchases")
