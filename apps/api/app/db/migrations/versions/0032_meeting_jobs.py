"""Drop the playbooks the meeting tasks shipped with, since code does both now, and bring the reminder's words up to date.

Code writes the reminder that ships; one the user reworded is done by GAIA's agent. The words it
shipped with before were nearly the same, so they count as shipped, not as the user's.

Revision ID: 0032_meeting_jobs
Revises: 0031_mail_senders
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0032_meeting_jobs"
down_revision: str | Sequence[str] | None = "0031_mail_senders"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_BEGINS = (
    "Send the user a short reminder for the upcoming calendar event from the trigger. "
    "Include the event title, time, and join link or location if available. "
)
_BEFORE = f"{_BEGINS}Keep it to 2-3 lines \N{EM DASH} this is just a heads-up, not a full briefing."
_AFTER = f"{_BEGINS}Keep it to 2-3 lines. This is just a heads-up, not a full briefing."


def upgrade() -> None:
    op.execute(
        "DELETE FROM playbooks p USING tasks t WHERE t.id = p.task_id"
        " AND t.system_key IN ('calendar:meeting_prep', 'calendar:meeting_reminder')"
    )
    op.execute(
        sa.text(
            "UPDATE tasks SET body = :after"
            " WHERE system_key = 'calendar:meeting_reminder' AND body = :before"
        ).bindparams(before=_BEFORE, after=_AFTER)
    )


def downgrade() -> None:
    """Leave them out: the release before writes a task's playbook again after its next run."""
