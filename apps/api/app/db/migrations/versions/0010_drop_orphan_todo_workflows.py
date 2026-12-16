"""Delete the todo workflows whose todo is gone, then require every todo workflow to keep its todo.

A todo's "Generate workflow" creates one with source_todo_id, and the foreign key deletes it with
its todo. Before Postgres nothing did: the move nulled the references to deleted todos, which left
103 "Todo: ..." workflows that no todo reaches showing as never-run manual workflows.

Revision ID: 0010_drop_orphan_todo_workflows
Revises: 0009_drop_empty_system_chats
Create Date: 2026-12-16
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010_drop_orphan_todo_workflows"
down_revision: str | Sequence[str] | None = "0009_drop_empty_system_chats"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECK = "workflows_todo_workflow_has_its_todo_check"


def upgrade() -> None:
    # A todo still linked to one is its todo: give the reference back rather than delete it.
    op.execute(
        "UPDATE workflows w SET source_todo_id = t.id FROM todos t"
        " WHERE w.created_via = 'todo_requested' AND w.source_todo_id IS NULL"
        " AND t.workflow_id = w.id AND t.user_id = w.user_id"
    )
    op.execute(
        "DELETE FROM workflows w WHERE w.created_via = 'todo_requested'"
        " AND w.source_todo_id IS NULL"
        " AND NOT EXISTS (SELECT 1 FROM todos t"
        " WHERE t.workflow_id = w.id AND t.user_id = w.user_id)"
    )
    op.create_check_constraint(
        op.f(_CHECK),
        "workflows",
        "created_via IS DISTINCT FROM 'todo_requested' OR source_todo_id IS NOT NULL",
    )


def downgrade() -> None:
    op.drop_constraint(op.f(_CHECK), "workflows", type_="check")
