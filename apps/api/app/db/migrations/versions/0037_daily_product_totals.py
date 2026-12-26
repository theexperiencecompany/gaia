"""Add daily_product_totals: each finished day's use, counted without a user id.

Revision ID: 0037_daily_product_totals
Revises: 0036_account_deletions
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0037_daily_product_totals"
down_revision: str | Sequence[str] | None = "0036_account_deletions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('daily_product_totals',
    sa.Column('day', sa.Date(), nullable=False),
    sa.Column('metric', sa.Text(), nullable=False),
    sa.Column('plan', sa.Text(), nullable=False),
    sa.Column('surface', sa.Text(), nullable=False),
    sa.Column('count', sa.BigInteger(), nullable=False, comment='Recorded for analysis by operator queries; the app writes it, SQL reads it'),
    sa.CheckConstraint("metric IN ('active_users', 'briefs', 'messages', 'signups', 'workflow_runs')", name=op.f('daily_product_totals_metric_check')),
    sa.CheckConstraint("plan IN ('free', 'pro')", name=op.f('daily_product_totals_plan_check')),
    sa.CheckConstraint("surface IN ('all', 'background', 'desktop', 'discord', 'imessage', 'mcp', 'mobile', 'slack', 'telegram', 'voice', 'web', 'whatsapp', 'workflow_system')", name=op.f('daily_product_totals_surface_check')),
    sa.PrimaryKeyConstraint('day', 'metric', 'plan', 'surface', name=op.f('daily_product_totals_pkey')),
    comment='How many of one metric a UTC day had, per plan and surface; written once, so later deletions leave it.'
    )


def downgrade() -> None:
    op.drop_table("daily_product_totals")
