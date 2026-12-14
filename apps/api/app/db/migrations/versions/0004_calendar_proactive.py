"""Proactive calendar: per-user leads/policies on the calendar row, and the calendar_event todo ref.

Revision ID: 0004_calendar_proactive
Revises: 0003_upgrade_steps
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0004_calendar_proactive"
down_revision: str | Sequence[str] | None = "0003_upgrade_steps"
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
    op.add_column(
        "calendar",
        sa.Column("prep_lead_minutes", sa.Integer(), nullable=False, server_default="60"),
    )
    op.add_column(
        "calendar",
        sa.Column("packet_lead_minutes", sa.Integer(), nullable=False, server_default="10"),
    )
    op.add_column(
        "calendar",
        sa.Column(
            "auto_add_provider_bookings", sa.Boolean(), nullable=False, server_default="true"
        ),
    )
    op.add_column(
        "calendar",
        sa.Column("all_day_reminders", sa.Boolean(), nullable=False, server_default="true"),
    )
    _replace_source_check(
        "'app_learner', 'calendar_event', 'gmail_thread', 'inbox_desk'"
    )


def downgrade() -> None:
    _replace_source_check("'app_learner', 'gmail_thread', 'inbox_desk'")
    op.drop_column("calendar", "all_day_reminders")
    op.drop_column("calendar", "auto_add_provider_bookings")
    op.drop_column("calendar", "packet_lead_minutes")
    op.drop_column("calendar", "prep_lead_minutes")
