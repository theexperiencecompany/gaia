"""Add connected_app_grants: what a user has let each outside AI app do on their GAIA.

Revision ID: 0009_connected_app_grants
Revises: 0008_query_indexes
Create Date: 2026-12-19
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0009_connected_app_grants"
down_revision: str | Sequence[str] | None = "0008_query_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "connected_app_grants",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("client_id", sa.Text(), nullable=False),
        sa.Column("scopes", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoke_reason", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "(status = 'revoked') = (revoked_at IS NOT NULL)"
            " AND (revoked_at IS NULL) = (revoke_reason IS NULL)",
            name=op.f("connected_app_grants_revocation_recorded_check"),
        ),
        sa.CheckConstraint(
            "id ~ '^[0-9a-f]{24}$'", name=op.f("connected_app_grants_id_object_id_check")
        ),
        sa.CheckConstraint(
            "revoke_reason IN ('idle', 'member_removed', 'refresh_reuse', 'user')",
            name=op.f("connected_app_grants_revoke_reason_check"),
        ),
        sa.CheckConstraint(
            "scopes <@ ARRAY['gaia:read', 'gaia:write']::text[]",
            name=op.f("connected_app_grants_scopes_check"),
        ),
        sa.CheckConstraint(
            "status IN ('active', 'revoked')", name=op.f("connected_app_grants_status_check")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("connected_app_grants_user_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("connected_app_grants_pkey")),
        comment="One user's grant to one connected app: the truth every request checks for its scopes and revocation.\n\nRevoking is final; consenting again makes a new grant. last_seen_at moves on every token\nrefresh, and a grant unseen for CONNECTED_APP_GRANT_IDLE_EXPIRY has expired.",
    )
    op.create_index(
        "ix_connected_app_grants_user_id", "connected_app_grants", ["user_id"], unique=False
    )
    op.create_index(
        "uq_connected_app_grants_active",
        "connected_app_grants",
        ["user_id", "client_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )


def downgrade() -> None:
    op.drop_table("connected_app_grants")
