"""The rules a user sets in chat for how the brief reads each app ("stop showing X", "only DMs").

Revision ID: 0023_brief_app_preferences
Revises: 0022_scout_app_states
Create Date: 2026-12-19
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

from app.db.tables.touch import touch_trigger

revision: str = "0023_brief_app_preferences"
down_revision: str | Sequence[str] | None = "0022_scout_app_states"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "brief_app_preferences",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("integration_id", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("rule", sa.Text(), nullable=False, comment="The user's own words"),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint(
            "id ~ '^[0-9a-f]{24}$'", name=op.f("brief_app_preferences_id_object_id_check")
        ),
        sa.CheckConstraint(
            "kind IN ('dismiss', 'hide', 'only', 'watch')",
            name=op.f("brief_app_preferences_kind_check"),
        ),
        sa.ForeignKeyConstraint(
            ["integration_id"],
            ["integrations.integration_id"],
            name=op.f("brief_app_preferences_integration_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("brief_app_preferences_user_id_fkey"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("brief_app_preferences_pkey")),
        comment="A rule the user set in chat for how the brief reads one of their apps.",
    )
    op.create_index(
        "ix_brief_app_preferences_integration_id",
        "brief_app_preferences",
        ["integration_id"],
        unique=False,
    )
    op.create_index(
        "ix_brief_app_preferences_user_id", "brief_app_preferences", ["user_id"], unique=False
    )
    op.execute(touch_trigger("brief_app_preferences"))


def downgrade() -> None:
    op.drop_index("ix_brief_app_preferences_integration_id", table_name="brief_app_preferences")
    op.drop_index("ix_brief_app_preferences_user_id", table_name="brief_app_preferences")
    op.drop_table("brief_app_preferences")
