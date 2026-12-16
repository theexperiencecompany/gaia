"""A completed todo has no next step: end the schedules done todos kept, then refuse any new one.

Revision ID: 0008_todo_done_ends_schedule
Revises: 0007_open_item_anchors
Create Date: 2026-12-16
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0008_todo_done_ends_schedule"
down_revision: str | Sequence[str] | None = "0007_open_item_anchors"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECK = "todos_completed_has_no_next_step_check"


def upgrade() -> None:
    op.execute(
        "UPDATE todos SET scheduled_at = NULL, waiting_on = NULL"
        " WHERE completed AND (scheduled_at IS NOT NULL OR waiting_on IS NOT NULL)"
    )
    op.create_check_constraint(
        op.f(_CHECK),
        "todos",
        "NOT completed OR (scheduled_at IS NULL AND waiting_on IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint(op.f(_CHECK), "todos", type_="check")
