"""Proactive calendar: the calendar_proposal todo ref for mail-proposed events.

Revision ID: 0005_calendar_proposal
Revises: 0004_calendar_proactive
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005_calendar_proposal"
down_revision: str | Sequence[str] | None = "0004_calendar_proactive"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _replace_source_check(values: str) -> None:
    # Widen-only replacement in one transaction: every value the old check
    # allowed stays allowed, so no client guarantee is lost by the drop.
    op.execute(
        "-- squawk-ignore ban-drop-constraint\n"
        f"ALTER TABLE todos DROP CONSTRAINT {op.f('todos_external_ref_source_check')}"
    )
    op.create_check_constraint(
        op.f("todos_external_ref_source_check"),
        "todos",
        f"external_ref_source IN ({values})",
    )


def upgrade() -> None:
    _replace_source_check(
        "'app_learner', 'calendar_event', 'calendar_proposal', 'gmail_thread', 'inbox_desk'"
    )


def downgrade() -> None:
    _replace_source_check(
        "'app_learner', 'calendar_event', 'gmail_thread', 'inbox_desk'"
    )
