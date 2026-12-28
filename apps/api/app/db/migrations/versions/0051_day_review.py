"""Let a todo be the user's day review, and a model call be made for it.

Revision ID: 0051_day_review
Revises: 0050_timeline
Create Date: 2026-12-28
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0051_day_review"
down_revision: str | Sequence[str] | None = "0050_timeline"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SOURCES_BEFORE = "'app_learner', 'gmail_thread', 'inbox_desk'"
_SOURCES_AFTER = "'app_learner', 'day_review', 'gmail_thread', 'inbox_desk'"
_JOBS_BEFORE = (
    "'app_setup', 'brief', 'chat', 'email_thread', 'event_gate', 'inbox_desk', 'indexing', "
    "'meeting_prep', 'memory', 'onboarding', 'search', 'todo', 'unattributed', 'workflow'"
)
_JOBS_AFTER = _JOBS_BEFORE.replace("'email_thread'", "'day_review', 'email_thread'")


def _allow(table: str, column: str, values: str) -> None:
    """Replace the column's CHECK with one over values, in the same transaction, so no write sees neither."""
    check = f"{table}_{column}_check"
    op.execute(
        f"-- squawk-ignore ban-drop-constraint\nALTER TABLE {table} DROP CONSTRAINT {check}"
    )
    op.create_check_constraint(op.f(check), table, f"{column} IN ({values})")


def upgrade() -> None:
    _allow("todos", "external_ref_source", _SOURCES_AFTER)
    _allow("llm_calls", "job", _JOBS_AFTER)


def downgrade() -> None:
    op.execute("UPDATE llm_calls SET job = 'todo' WHERE job = 'day_review'")
    _allow("llm_calls", "job", _JOBS_BEFORE)
    op.execute("DELETE FROM todos WHERE external_ref_source = 'day_review'")
    _allow("todos", "external_ref_source", _SOURCES_BEFORE)
