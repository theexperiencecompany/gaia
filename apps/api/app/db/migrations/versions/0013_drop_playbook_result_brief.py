"""Drop the playbook result brief: a replayed run's write-up follows the workflow's own instructions.

Revision ID: 0013_drop_playbook_result_brief
Revises: 0012_workflow_delivery_channel
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0013_drop_playbook_result_brief"
down_revision: str | Sequence[str] | None = "0012_workflow_delivery_channel"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Nothing reads the brief any more; a release still serving during the rollout loses its playbook reads for the minutes it overlaps.
    op.execute("-- squawk-ignore ban-drop-column\nALTER TABLE playbooks DROP COLUMN result_brief")


def downgrade() -> None:
    op.add_column(
        "playbooks",
        sa.Column("result_brief", sa.Text(), server_default="", nullable=False),
    )
    op.alter_column("playbooks", "result_brief", server_default=None)
