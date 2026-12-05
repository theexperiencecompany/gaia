"""Rows that name a conversation reference it, now that conversations live in Postgres.

The identity, leaf and productivity waves left these keys out while conversations were still in
Mongo, where each would have refused every write naming one. A row that belongs to its chat goes
with it (a chat platform session, a file or artifact the chat made, a brief item held for the
chat); a row that only came from a chat outlives it with no conversation (onboarding's pointers,
a notification, a todo, a reminder, a workflow run). Each is added NOT VALID, so rows written
while conversations lived in Mongo are checked once the transfer has loaded every conversation
(VALIDATE CONSTRAINT then), and every new write is checked now.

Revision ID: 0005_conversation_foreign_keys
Revises: 0004_todo_activity_at
Create Date: 2026-12-05
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005_conversation_foreign_keys"
down_revision: str | Sequence[str] | None = "0004_todo_activity_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: (table, column, ON DELETE) for each key to conversations(conversation_id).
CONVERSATION_KEYS: tuple[tuple[str, str, str], ...] = (
    ("bot_sessions", "conversation_id", "CASCADE"),
    ("files", "conversation_id", "CASCADE"),
    ("artifacts", "conversation_id", "CASCADE"),
    ("pending_brief_items", "conversation_id", "CASCADE"),
    ("user_onboarding", "first_message_conversation_id", "SET NULL"),
    ("user_onboarding", "getting_started_conversation_id", "SET NULL"),
    ("user_onboarding", "holo_conversation_id", "SET NULL"),
    ("notifications", "request_conversation_id", "SET NULL"),
    ("todos", "source_conversation_id", "SET NULL"),
    ("reminders", "source_conversation_id", "SET NULL"),
    ("workflow_executions", "conversation_id", "SET NULL"),
)


def upgrade() -> None:
    for table, column, on_delete in CONVERSATION_KEYS:
        op.create_foreign_key(
            f"{table}_{column}_fkey",
            table,
            "conversations",
            [column],
            ["conversation_id"],
            ondelete=on_delete,
            postgresql_not_valid=True,
        )


def downgrade() -> None:
    for table, column, _ in CONVERSATION_KEYS:
        op.drop_constraint(f"{table}_{column}_fkey", table, type_="foreignkey")
