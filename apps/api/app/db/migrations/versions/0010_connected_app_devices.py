"""Add grant scopes, connected_app_credentials (one per device under a grant) and connected_app_clients.

Revision ID: 0010_connected_app_devices
Revises: 0009_connected_app_grants
Create Date: 2026-12-19
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0010_connected_app_devices"
down_revision: str | Sequence[str] | None = "0009_connected_app_grants"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_REVOKE_REASON_CHECK = op.f("connected_app_grants_revoke_reason_check")


def upgrade() -> None:
    # No default: nothing before this revision creates a grant, so the table is empty here.
    op.add_column(
        "connected_app_grants",
        sa.Column("scopes", postgresql.ARRAY(sa.Text()), nullable=False),
    )
    op.create_check_constraint(
        op.f("connected_app_grants_scopes_check"),
        "connected_app_grants",
        "scopes <@ ARRAY['gaia:read', 'gaia:write']::text[]",
    )
    op.drop_constraint(_REVOKE_REASON_CHECK, "connected_app_grants", type_="check")
    op.create_check_constraint(
        _REVOKE_REASON_CHECK,
        "connected_app_grants",
        "revoke_reason IN ('client', 'idle', 'member_removed', 'refresh_reuse', 'user')",
    )
    op.create_unique_constraint(
        op.f("connected_app_grants_id_user_id_key"), "connected_app_grants", ["id", "user_id"]
    )
    op.create_index(
        "ix_connected_app_grants_client_id_active",
        "connected_app_grants",
        ["client_id"],
        unique=False,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_table(
        "connected_app_credentials",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("grant_id", sa.Text(), nullable=False),
        sa.Column("scopes", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("refresh_token_hash", sa.Text(), nullable=False),
        sa.Column("previous_refresh_token_hash", sa.Text(), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.CheckConstraint(
            "id ~ '^[0-9a-f]{24}$'", name=op.f("connected_app_credentials_id_object_id_check")
        ),
        sa.CheckConstraint(
            "refresh_token_hash <> ''",
            name=op.f("connected_app_credentials_refresh_token_hash_nonblank_check"),
        ),
        sa.CheckConstraint(
            "scopes <@ ARRAY['gaia:read', 'gaia:write']::text[]",
            name=op.f("connected_app_credentials_scopes_check"),
        ),
        sa.CheckConstraint(
            "status IN ('active', 'revoked')", name=op.f("connected_app_credentials_status_check")
        ),
        sa.ForeignKeyConstraint(
            ["grant_id", "user_id"],
            ["connected_app_grants.id", "connected_app_grants.user_id"],
            name=op.f("connected_app_credentials_grant_id_user_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("connected_app_credentials_user_id_fkey"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("connected_app_credentials_pkey")),
        sa.UniqueConstraint(
            "refresh_token_hash", name=op.f("connected_app_credentials_refresh_token_hash_key")
        ),
        comment="One device's rotating refresh credential under a grant, with that device's scope ceiling.\n\nOnly SHA-256 hashes are stored; previous_refresh_token_hash keeps the just-rotated value so a\nreplay of it is detectable. Ending the grant ends every credential under it.",
    )
    op.create_index(
        "ix_connected_app_credentials_grant_id_user_id",
        "connected_app_credentials",
        ["grant_id", "user_id"],
        unique=False,
    )
    op.create_index(
        "ix_connected_app_credentials_previous_refresh_token_hash",
        "connected_app_credentials",
        ["previous_refresh_token_hash"],
        unique=False,
    )
    op.create_index(
        "ix_connected_app_credentials_user_id",
        "connected_app_credentials",
        ["user_id"],
        unique=False,
    )
    op.create_table(
        "connected_app_clients",
        sa.Column("client_id", sa.Text(), nullable=False),
        sa.Column(
            "client_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            comment="RFC 7591 client metadata, validated as OAuthClientMetadata on every read; never the secret",
        ),
        sa.Column(
            "client_secret_hash",
            sa.Text(),
            nullable=True,
            comment="SHA-256 of a DCR confidential client's secret; NULL for a public client",
        ),
        sa.Column("client_id_issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "refreshed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            comment="CIMD: when the document was last fetched. DCR: the registration time",
        ),
        sa.CheckConstraint(
            "client_id <> ''", name=op.f("connected_app_clients_client_id_nonblank_check")
        ),
        sa.PrimaryKeyConstraint("client_id", name=op.f("connected_app_clients_pkey")),
        comment="A registered app: a DCR registration, or the cached copy of a CIMD document. Not per user.",
    )
    op.create_index(
        "ix_connected_app_clients_refreshed_at",
        "connected_app_clients",
        ["refreshed_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("connected_app_clients")
    op.drop_table("connected_app_credentials")
    op.drop_index(
        "ix_connected_app_grants_client_id_active",
        table_name="connected_app_grants",
        postgresql_where=sa.text("status = 'active'"),
    )
    op.drop_constraint(
        op.f("connected_app_grants_id_user_id_key"), "connected_app_grants", type_="unique"
    )
    op.drop_constraint(_REVOKE_REASON_CHECK, "connected_app_grants", type_="check")
    op.create_check_constraint(
        _REVOKE_REASON_CHECK,
        "connected_app_grants",
        "revoke_reason IN ('idle', 'member_removed', 'refresh_reuse', 'user')",
    )
    op.drop_constraint(
        op.f("connected_app_grants_scopes_check"), "connected_app_grants", type_="check"
    )
    op.drop_column("connected_app_grants", "scopes")
