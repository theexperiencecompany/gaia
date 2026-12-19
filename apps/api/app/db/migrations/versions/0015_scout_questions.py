"""Scouts learn by the five questions: drop every recipe learned the old way, and name the utility verdict.

Every app relearns at its next brief prep (one model call each) except the ones found to have
nothing to watch, which stay utilities; signal memory is kept, so nothing the brief already showed
comes back as news.

Revision ID: 0015_scout_questions
Revises: 0008_query_indexes, 0008_signal_memory_changes (re-point to the newest head before merging)
Create Date: 2026-12-19
"""

from collections.abc import Sequence

from alembic import op
from sqlalchemy.dialects import postgresql

_OLD_COMMENT = "The learned ScoutWatch (playbook, sources, criteria), replaced whole on every learn"
_NEW_COMMENT = "The learned ScoutWatch (its calls, one per question), replaced whole on every learn"
# The check is recreated with its new members in the same transaction; no client relies on the old one.
_DROP_STATUS_CHECK = (
    "-- squawk-ignore ban-drop-constraint\nALTER TABLE scouts DROP CONSTRAINT scouts_status_check"
)


def _comment(new: str, old: str) -> None:
    op.alter_column(
        "scout_recipes",
        "watch",
        existing_type=postgresql.JSONB(),
        existing_nullable=True,
        comment=new,
        existing_comment=old,
    )

revision: str = "0015_scout_questions"
down_revision: str | Sequence[str] | None = ("0008_query_indexes", "0008_signal_memory_changes")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # An app found to have nothing to watch keeps that verdict as a utility, so a utility whose host
    # is down (Context7) is never named unread while it waits to be learned again.
    op.execute("DELETE FROM scouts WHERE status <> 'nothing_to_watch'")
    op.execute("UPDATE scouts SET recipe_id = NULL")
    op.execute("DELETE FROM scout_recipes")
    op.execute(_DROP_STATUS_CHECK)
    op.execute("UPDATE scouts SET status = 'utility'")
    op.create_check_constraint(
        op.f("scouts_status_check"),
        "scouts",
        "status IN ('learn_failed', 'utility', 'watching')",
    )
    _comment(_NEW_COMMENT, _OLD_COMMENT)


def downgrade() -> None:
    op.execute("DELETE FROM scouts WHERE status <> 'utility'")
    op.execute("DELETE FROM scout_recipes")
    op.execute(_DROP_STATUS_CHECK)
    op.execute("UPDATE scouts SET status = 'nothing_to_watch'")
    op.create_check_constraint(
        op.f("scouts_status_check"),
        "scouts",
        "status IN ('learn_failed', 'nothing_to_watch', 'watching')",
    )
    _comment(_OLD_COMMENT, _NEW_COMMENT)
