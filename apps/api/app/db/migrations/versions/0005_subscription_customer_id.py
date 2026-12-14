"""Add subscriptions.customer_id for billing-portal sessions.

Revision ID: 0005_customer_id
Revises: 0004_last_verified
Create Date: 2026-12-14
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0005_customer_id"
down_revision: str | Sequence[str] | None = "0004_last_verified"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "subscriptions",
        sa.Column(
            "customer_id",
            sa.Text(),
            nullable=True,
            comment="An id the Dodo issues; not a row of ours",
        ),
    )


def downgrade() -> None:
    op.drop_column("subscriptions", "customer_id")
