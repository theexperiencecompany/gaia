"""Let a todo be the user's day review: a new kind of external_ref_source.

Revision ID: 0049_day_review
Revises: 0048_experience_cap
Create Date: 2026-12-28
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0049_day_review"
down_revision: str | Sequence[str] | None = "0048_experience_cap"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECK = "todos_external_ref_source_check"
_BEFORE = "'app_learner', 'gmail_thread', 'inbox_desk'"
_AFTER = "'app_learner', 'day_review', 'gmail_thread', 'inbox_desk'"


def _allow(sources: str) -> None:
    op.execute(
        f"-- squawk-ignore ban-drop-constraint\nALTER TABLE todos DROP CONSTRAINT {_CHECK}"
    )
    op.create_check_constraint(op.f(_CHECK), "todos", f"external_ref_source IN ({sources})")


def upgrade() -> None:
    _allow(_AFTER)


def downgrade() -> None:
    op.execute("DELETE FROM todos WHERE external_ref_source = 'day_review'")
    _allow(_BEFORE)
