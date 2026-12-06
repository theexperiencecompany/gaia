"""The release's applied steps get a table of their own.

A row is written only once its step has finished, so a runner that dies mid-step leaves
none and the next release retries the step. Runners take turns through a session advisory
lock, not a claim on the row, so a dead runner cannot leave a claim behind.

Revision ID: 0006_deploy_steps
Revises: 0005_conversation_foreign_keys
Create Date: 2026-12-06
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0006_deploy_steps"
down_revision: str | Sequence[str] | None = "0005_conversation_foreign_keys"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "deploy_steps",
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "applied_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("name", name=op.f("deploy_steps_pkey")),
    )


def downgrade() -> None:
    op.drop_table("deploy_steps")
