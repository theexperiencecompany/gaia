"""Add user_integrations.last_verified_at for the daily verification sweep.

Revision ID: 0004_last_verified
Revises: 0003_upgrade_steps
Create Date: 2026-12-14
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "0004_last_verified"
down_revision: str | Sequence[str] | None = "0003_upgrade_steps"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "user_integrations",
        sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "user_integration_last_verified", "user_integrations", ["last_verified_at"]
    )


def downgrade() -> None:
    op.drop_index("user_integration_last_verified", table_name="user_integrations")
    op.drop_column("user_integrations", "last_verified_at")
