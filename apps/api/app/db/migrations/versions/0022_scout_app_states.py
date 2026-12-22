"""Scouts say how each app stood: broken replaces the learn backoff, down_since counts an outage.

Drops the backoff and the replay-failure vote (failed_learns, next_learn_at, failed_replays and
scout_recipe_failures), and lets a read issue say an app is not shared with GAIA or is down.

Revision ID: 0022_scout_app_states
Revises: 0021_scout_questions
Create Date: 2026-12-19
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0022_scout_app_states"
down_revision: str | Sequence[str] | None = "0021_scout_questions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_DOWN_SINCE = "When its app first did not answer, in the run it has not answered"


def _breaking(rule: str, statement: str) -> None:
    """Run a drop squawk flags for old clients: the code that read it ships with this revision."""
    op.execute(f"-- squawk-ignore {rule}\n{statement}")


def _status(members: str) -> None:
    _breaking("ban-drop-constraint", "ALTER TABLE scouts DROP CONSTRAINT scouts_status_check")
    op.create_check_constraint(op.f("scouts_status_check"), "scouts", f"status IN ({members})")


def _read_issue(members: str) -> None:
    _breaking(
        "ban-drop-constraint",
        "ALTER TABLE user_integrations DROP CONSTRAINT user_integrations_read_issue_check",
    )
    op.create_check_constraint(
        op.f("user_integrations_read_issue_check"),
        "user_integrations",
        f"read_issue IN ({members})",
    )


def upgrade() -> None:
    # A failed learn relearns at its next prep under the new rules; nothing it held is kept.
    op.execute("DELETE FROM scouts WHERE status = 'learn_failed'")
    _status("'broken', 'utility', 'watching'")
    for column in ("failed_learns", "next_learn_at", "failed_replays"):
        _breaking("ban-drop-column", f"ALTER TABLE scouts DROP COLUMN {column}")
    op.add_column(
        "scouts",
        sa.Column("down_since", sa.DateTime(timezone=True), nullable=True, comment=_DOWN_SINCE),
    )
    _breaking("ban-drop-table", "DROP TABLE scout_recipe_failures")
    _read_issue("'connect_failed', 'down', 'no_read_tools', 'not_shared', 'read_failed'")


def downgrade() -> None:
    op.execute(
        "UPDATE user_integrations SET read_issue = 'read_failed' "
        "WHERE read_issue IN ('down', 'not_shared')"
    )
    _read_issue("'connect_failed', 'no_read_tools', 'read_failed'")
    op.create_table(
        "scout_recipe_failures",
        sa.Column("recipe_id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["recipe_id"],
            ["scout_recipes.id"],
            name=op.f("scout_recipe_failures_recipe_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("scout_recipe_failures_user_id_fkey"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("recipe_id", "user_id", name=op.f("scout_recipe_failures_pkey")),
    )
    op.create_index(
        "ix_scout_recipe_failures_user_id", "scout_recipe_failures", ["user_id"], unique=False
    )
    op.drop_column("scouts", "down_since")
    op.add_column(
        "scouts", sa.Column("failed_replays", sa.Integer(), server_default="0", nullable=False)
    )
    op.add_column("scouts", sa.Column("next_learn_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "scouts", sa.Column("failed_learns", sa.Integer(), server_default="0", nullable=False)
    )
    op.execute("DELETE FROM scouts WHERE status = 'broken'")
    _status("'learn_failed', 'utility', 'watching'")
