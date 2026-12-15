"""Record why GAIA could not read a signed-in integration, on the user's integration record.

Revision ID: 0004_integration_read_issue
Revises: 0003_upgrade_steps
Create Date: 2026-12-14
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0004_integration_read_issue"
down_revision: str | Sequence[str] | None = "0003_upgrade_steps"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("user_integrations", sa.Column("read_issue", sa.Text(), nullable=True))
    op.add_column(
        "user_integrations",
        sa.Column("read_issue_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "user_integrations",
        sa.Column("first_read_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        op.f("user_integrations_read_issue_check"),
        "user_integrations",
        "read_issue IN ('connect_failed', 'no_read_tools', 'read_failed')",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("user_integrations_read_issue_check"), "user_integrations", type_="check"
    )
    op.drop_column("user_integrations", "first_read_at")
    op.drop_column("user_integrations", "read_issue_at")
    op.drop_column("user_integrations", "read_issue")
