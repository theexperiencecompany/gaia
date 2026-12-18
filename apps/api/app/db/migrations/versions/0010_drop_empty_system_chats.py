"""Delete the system conversations GAIA created and never wrote to, now that each opens with its first entry.

Revision ID: 0010_drop_empty_system_chats
Revises: 0009_todo_done_ends_schedule
Create Date: 2026-12-16
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010_drop_empty_system_chats"
down_revision: str | Sequence[str] | None = "0009_todo_done_ends_schedule"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "DELETE FROM conversations c WHERE c.source = 'workflow_system' AND c.log_head = 0"
        " AND NOT EXISTS (SELECT 1 FROM conversation_entries e"
        " WHERE e.conversation_id = c.conversation_id AND e.user_id = c.user_id)"
    )


def downgrade() -> None:
    """Nothing to restore: the deleted chats held no entry."""
