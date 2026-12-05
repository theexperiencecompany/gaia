"""Todos keep their own activity clock, apart from updated_at.

updated_at moves on every UPDATE (the rollback trigger stamps it so the export back to Mongo
sees every changed row), but a system repair of a todo's note bodies is not activity: dormancy
and recency read when the user or GAIA last touched the todo. activity_at carries that, written
by every repository write except a repair. Nullable with no default, so adding it rewrites no
rows; the transfer backfills it from Mongo's updated_at.

Revision ID: 0004_todo_activity_at
Revises: 0003_identity_foreign_keys
Create Date: 2026-12-05
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0004_todo_activity_at"
down_revision: str | Sequence[str] | None = "0003_identity_foreign_keys"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "todos",
        sa.Column(
            "activity_at",
            sa.DateTime(timezone=True),
            nullable=True,
            comment="When the user or GAIA last acted on the todo; a note repair leaves it",
        ),
    )


def downgrade() -> None:
    op.drop_column("todos", "activity_at")
