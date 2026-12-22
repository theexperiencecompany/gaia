"""Add mobile_devices: phones linked to a web account through Settings → Link mobile.

Revision ID: 0024_mobile_devices
Revises: 0023_brief_app_preferences
Create Date: 2026-12-22
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

from app.db.tables.touch import drop_touch_trigger, touch_trigger

revision: str = "0024_mobile_devices"
down_revision: str | Sequence[str] | None = "0023_brief_app_preferences"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "mobile_devices",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column(
            "device_id",
            sa.Text(),
            nullable=False,
            comment="An id the client device issues; not a row of ours",
        ),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("platform", sa.Text(), server_default="ios", nullable=False),
        sa.Column("os_version", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("session_token_hash", sa.Text(), nullable=False),
        sa.CheckConstraint(
            "id ~ '^[0-9a-f]{24}$'", name=op.f("mobile_devices_id_object_id_check")
        ),
        sa.CheckConstraint(
            "platform IN ('android', 'ios')", name=op.f("mobile_devices_platform_check")
        ),
        sa.CheckConstraint(
            "device_id <> ''", name=op.f("mobile_devices_device_id_nonblank_check")
        ),
        sa.CheckConstraint(
            "session_token_hash <> ''",
            name=op.f("mobile_devices_session_token_hash_nonblank_check"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("mobile_devices_user_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("mobile_devices_pkey")),
        sa.UniqueConstraint(
            "user_id", "device_id", name=op.f("mobile_devices_user_id_device_id_key")
        ),
        sa.UniqueConstraint(
            "session_token_hash", name=op.f("mobile_devices_session_token_hash_key")
        ),
        comment="A phone linked to a web account through Settings → Link mobile.",
    )
    op.execute(touch_trigger("mobile_devices"))


def downgrade() -> None:
    op.execute(drop_touch_trigger("mobile_devices"))
    op.drop_table("mobile_devices")
