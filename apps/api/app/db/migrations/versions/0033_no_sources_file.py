"""Keep no file of how far a task read each app: a run's record holds it with the task's other details.

Revision ID: 0033_no_sources_file
Revises: 0032_meeting_jobs
Create Date: 2026-12-23
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0033_no_sources_file"
down_revision: str | Sequence[str] | None = "0032_meeting_jobs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS = ("activity", "canvas", "log")


def upgrade() -> None:
    op.execute("DELETE FROM task_documents WHERE kind = 'sources'")
    _kinds(_KINDS)


def downgrade() -> None:
    _kinds((*_KINDS, "sources"))


def _kinds(kinds: Sequence[str]) -> None:
    listed = ", ".join(f"'{kind}'" for kind in sorted(kinds))
    op.execute(
        "-- squawk-ignore ban-drop-constraint\n"
        "ALTER TABLE task_documents DROP CONSTRAINT task_documents_kind_check"
    )
    op.create_check_constraint(
        op.f("task_documents_kind_check"), "task_documents", f"kind IN ({listed})"
    )
