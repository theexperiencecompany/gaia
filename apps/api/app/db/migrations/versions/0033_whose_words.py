"""Where, in the chat it was made in, what the user typed for a todo or a workflow ends.

Only what they typed may let later work act unasked, never what GAIA wrote about it. The default
on workflows trusts nothing: a row the running release adds, and one whose writer is not known.

Revision ID: 0033_whose_words
Revises: 0032_push_token_phone_index
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from app.db.tables.touch import SUSPEND_ROW_TRIGGERS

revision: str = "0033_whose_words"
down_revision: str | Sequence[str] | None = "0032_push_token_phone_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

#: The user or our code wrote these, by what made them.
NOT_WORDED_BY_GAIA = """
UPDATE workflows SET worded_through_seq = NULL
WHERE created_via <> 'chat_agent' OR system_workflow_key IS NOT NULL OR is_explore
"""
#: Only what they typed is read from there, so it is safe whoever reworded the workflow since.
WORKFLOWS_MADE_BEFORE = """
UPDATE workflows w SET worded_through_seq = coalesce((
    SELECT max(e.seq) FROM conversation_entries e
    WHERE e.conversation_id = w.source_conversation_id AND e.at <= w.created_at
), 0)
WHERE w.worded_through_seq IS NOT NULL AND w.source_conversation_id IS NOT NULL
"""
#: The clock is read this once: what is older than this column kept no place in the log.
TODOS_MADE_BEFORE = """
UPDATE todos t SET worded_through_seq = (
    SELECT max(e.seq) FROM conversation_entries e
    WHERE e.conversation_id = t.source_conversation_id AND e.at <= t.created_at
)
WHERE t.source_conversation_id IS NOT NULL
"""


def upgrade() -> None:
    op.add_column(
        "workflows",
        sa.Column(
            "worded_through_seq",
            sa.Integer(),
            server_default="0",
            nullable=True,
            comment="The last log entry of source_conversation_id when GAIA wrote the title or"
            " description; NULL while they are the user's or our code's. The default trusts nothing",
        ),
    )
    op.add_column(
        "workflows",
        sa.Column(
            "titled_by_gaia",
            sa.Boolean(),
            server_default="false",
            nullable=False,
            comment="GAIA has reworded the title of a description that is the user's",
        ),
    )
    op.add_column(
        "todos",
        sa.Column(
            "worded_through_seq",
            sa.Integer(),
            nullable=True,
            comment="The last log entry of source_conversation_id when GAIA made the todo",
        ),
    )
    op.add_column(
        "approval_ledger",
        sa.Column(
            "answered",
            postgresql.JSONB(),
            nullable=True,
            comment="The question the background run had asked and what the user typed to it; the run"
            " it resumes goes on with it",
        ),
    )
    # Nobody edited these rows, so updated_at, which orders the user's lists, stays.
    op.execute(f"SET LOCAL {SUSPEND_ROW_TRIGGERS} = 'on'")
    op.execute(NOT_WORDED_BY_GAIA)
    op.execute(WORKFLOWS_MADE_BEFORE)
    op.execute(TODOS_MADE_BEFORE)
    op.execute(f"SET LOCAL {SUSPEND_ROW_TRIGGERS} = 'off'")


def downgrade() -> None:
    op.drop_column("approval_ledger", "answered")
    op.drop_column("todos", "worded_through_seq")
    op.drop_column("workflows", "titled_by_gaia")
    op.drop_column("workflows", "worded_through_seq")
