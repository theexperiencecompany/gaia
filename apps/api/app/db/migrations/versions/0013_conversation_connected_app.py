"""Record which connected app's grant opened a conversation, so only that app may continue it.

Revision ID: 0013_conversation_connected_app
Revises: 0012_mcp_conversation_source
Create Date: 2026-12-19
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0013_conversation_connected_app"
down_revision: str | Sequence[str] | None = "0012_mcp_conversation_source"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column(
            "connected_app_grant_id",
            sa.Text(),
            nullable=True,
            comment="The connected app's grant whose ask opened the conversation; set once",
        ),
    )
    op.create_foreign_key(
        op.f("conversations_connected_app_grant_id_user_id_fkey"),
        "conversations",
        "connected_app_grants",
        ["connected_app_grant_id", "user_id"],
        ["id", "user_id"],
        ondelete="CASCADE",
    )
    op.create_index(
        "ix_conversations_connected_app_grant_id_user_id",
        "conversations",
        ["connected_app_grant_id", "user_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_conversations_connected_app_grant_id_user_id", table_name="conversations"
    )
    op.drop_constraint(
        op.f("conversations_connected_app_grant_id_user_id_fkey"),
        "conversations",
        type_="foreignkey",
    )
    op.drop_column("conversations", "connected_app_grant_id")
