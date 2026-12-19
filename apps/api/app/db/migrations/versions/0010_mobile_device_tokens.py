"""Add mobile_devices.session_token_hash: the bearer token a linked phone signs in with.

Revision ID: 0010_mobile_device_tokens
Revises: 0009_mobile_devices
Create Date: 2026-12-19
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0010_mobile_device_tokens"
down_revision: str | Sequence[str] | None = "0009_mobile_devices"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("mobile_devices", sa.Column("session_token_hash", sa.Text(), nullable=True))
    op.create_index(
        op.f("ix_mobile_devices_session_token_hash"),
        "mobile_devices",
        ["session_token_hash"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_mobile_devices_session_token_hash"), table_name="mobile_devices")
    op.drop_column("mobile_devices", "session_token_hash")
