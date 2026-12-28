"""A workflow copied from someone else's published one is not worded by the user who copied it.

titled_by_gaia now says whether the title is the user's whoever worded the description, so a
row GAIA worded gets it too, and the public texts are indexed to find what a new row repeats.

Revision ID: 0051_copied_words
Revises: 0050_connectors
Create Date: 2026-12-28
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

from app.db.tables.touch import SUSPEND_ROW_TRIGGERS

revision: str = "0051_copied_words"
down_revision: str | Sequence[str] | None = "0050_connectors"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_WORDED_BEFORE = (
    "The last log entry of source_conversation_id when GAIA wrote the title or"
    " description; NULL while they are the user's or our code's. The default trusts nothing"
)
_WORDED = (
    "The last log entry of source_conversation_id when GAIA wrote the title or"
    " description, 0 when they were copied from someone else's workflow; NULL while they are"
    " the user's or our code's. The default trusts nothing"
)
_TITLED_BEFORE = "GAIA has reworded the title of a description that is the user's"
_TITLED = "The title is not the user's: GAIA worded it, or it was copied from someone else's workflow"

#: What GAIA described it also named.
TITLED_BY_GAIA = "UPDATE workflows SET titled_by_gaia = true WHERE worded_through_seq IS NOT NULL"


def _copied(column: str) -> str:
    """Match a user's own workflow whose text an older community workflow of someone else has."""
    return f"""
w.created_via = 'user_created' AND w.system_workflow_key IS NULL AND w.{column} <> ''
AND EXISTS (
    SELECT FROM workflows p
    WHERE p.is_public AND p.is_explore IS FALSE AND p.{column} = w.{column}
    AND p.user_id IS DISTINCT FROM w.user_id AND p.created_at < w.created_at
)
"""


COPIED_TITLES = f"UPDATE workflows w SET titled_by_gaia = true WHERE {_copied('title')}"
COPIED_DESCRIPTIONS = (
    "UPDATE workflows w SET worded_through_seq = 0, source_conversation_id = NULL"
    f" WHERE w.worded_through_seq IS NULL AND {_copied('description')}"
)


def _comment(column: str, type_: sa.Integer | sa.Boolean, new: str, old: str) -> None:
    op.alter_column(
        "workflows",
        column,
        existing_type=type_,
        existing_nullable=column == "worded_through_seq",
        comment=new,
        existing_comment=old,
    )


def upgrade() -> None:
    _comment("worded_through_seq", sa.Integer(), _WORDED, _WORDED_BEFORE)
    _comment("titled_by_gaia", sa.Boolean(), _TITLED, _TITLED_BEFORE)
    for column in ("title", "description"):
        # The table is small and a revision is one transaction, so CONCURRENTLY is not possible.
        op.execute(
            "-- squawk-ignore require-concurrent-index-creation\n"
            f"CREATE INDEX ix_workflows_public_{column} ON workflows USING hash ({column})"
            " WHERE is_public"
        )
    # Nobody edited these rows, so updated_at, which orders the user's lists, stays.
    op.execute(f"SET LOCAL {SUSPEND_ROW_TRIGGERS} = 'on'")
    op.execute(TITLED_BY_GAIA)
    op.execute(COPIED_TITLES)
    op.execute(COPIED_DESCRIPTIONS)
    op.execute(f"SET LOCAL {SUSPEND_ROW_TRIGGERS} = 'off'")


def downgrade() -> None:
    op.drop_index("ix_workflows_public_description", table_name="workflows")
    op.drop_index("ix_workflows_public_title", table_name="workflows")
    _comment("titled_by_gaia", sa.Boolean(), _TITLED_BEFORE, _TITLED)
    _comment("worded_through_seq", sa.Integer(), _WORDED_BEFORE, _WORDED)
