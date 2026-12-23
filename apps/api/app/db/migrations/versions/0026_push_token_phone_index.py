"""Find a phone's push token by the phone, to replace the one it had.

Revision ID: 0026_push_token_phone_index
Revises: 0025_phone_is_a_place
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0026_push_token_phone_index"
down_revision: str | Sequence[str] | None = "0025_phone_is_a_place"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_device_tokens_device_id", "device_tokens", ["device_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_device_tokens_device_id", table_name="device_tokens")
