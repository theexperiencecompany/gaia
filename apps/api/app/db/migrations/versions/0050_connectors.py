"""Connectors: an integration can be a CLI, REST API or SDK GAIA installs and runs in a sandbox.

The spec lives on the integration row, each user's approved copy on their link so it outlives
its publisher's, and the connector's credential sealed on the user's credential row.

Revision ID: 0050_connectors
Revises: 0049_one_live_memory_per_chain
Create Date: 2026-12-27
"""

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0050_connectors"
down_revision: str | Sequence[str] | None = "0049_one_live_memory_per_chain"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CONNECTOR_DOMAIN_INDEX = "ix_integrations_created_by_connector_domain"
_INTEGRATION_CHECKS = {
    "integrations_connector_config_iff_connector_check": (
        "(connector_config IS NOT NULL) = (source = 'custom' AND managed_by = 'connector')"
    ),
    "integrations_connector_config_has_domain_check": (
        "connector_config IS NULL OR (connector_config ->> 'provider_domain') IS NOT NULL"
    ),
    "integrations_connector_verified_at_needs_connector_check": (
        "connector_verified_at IS NULL OR connector_config IS NOT NULL"
    ),
}
_CREDENTIAL_CHECK = "mcp_credentials_connector_credential_whole_check"


def _add_check(table: str, name: str, condition: str) -> None:
    """Add a CHECK over a small table's rows; a revision is one transaction, so NOT VALID buys nothing."""
    op.execute(
        f"-- squawk-ignore constraint-missing-not-valid\n"
        f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({condition})"
    )


def _drop_check(table: str, name: str) -> None:
    op.execute(f"-- squawk-ignore ban-drop-constraint\nALTER TABLE {table} DROP CONSTRAINT {name}")


def _replace_check(table: str, column: str, members: tuple[str, ...]) -> None:
    """Replace a closed set's CHECK in the same transaction, so no write sees neither."""
    name = f"{table}_{column}_check"
    _drop_check(table, name)
    listed = ", ".join(f"'{member}'" for member in sorted(members))
    _add_check(table, name, f"{column} IN ({listed})")


def upgrade() -> None:
    op.add_column(
        "integrations",
        sa.Column(
            "connector_config",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="A connector's spec (what to install and run, its auth and hosts), read and written whole",
        ),
    )
    op.add_column(
        "integrations",
        sa.Column("connector_verified_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "user_integrations",
        sa.Column(
            "approved_connector",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
            comment="The connector spec this user's connect approved, kept whole so it outlives its publisher's copy",
        ),
    )
    op.add_column("mcp_credentials", sa.Column("credential", sa.Text(), nullable=True))
    _replace_check("integrations", "managed_by", ("composio", "connector", "internal", "mcp"))
    _replace_check("mcp_credentials", "auth_type", ("bearer", "connector", "none", "oauth"))
    for name, condition in _INTEGRATION_CHECKS.items():
        _add_check("integrations", name, condition)
    _add_check(
        "mcp_credentials",
        _CREDENTIAL_CHECK,
        "CASE WHEN auth_type = 'connector'"
        " THEN num_nonnulls(access_token, refresh_token, token_expires_at, client_registration) = 0"
        " AND (status <> 'connected' OR credential IS NOT NULL)"
        " ELSE credential IS NULL END",
    )
    op.create_index(
        _CONNECTOR_DOMAIN_INDEX,
        "integrations",
        ["created_by", sa.text("(connector_config ->> 'provider_domain')")],
        unique=True,
        postgresql_where=sa.text(
            "source = 'custom' AND managed_by = 'connector' AND created_by IS NOT NULL"
        ),
    )


def downgrade() -> None:
    op.drop_index(_CONNECTOR_DOMAIN_INDEX, table_name="integrations")
    for name in _INTEGRATION_CHECKS:
        _drop_check("integrations", name)
    _drop_check("mcp_credentials", _CREDENTIAL_CHECK)
    op.execute("DELETE FROM mcp_credentials WHERE auth_type = 'connector'")
    op.execute("DELETE FROM integrations WHERE managed_by = 'connector'")
    _replace_check("mcp_credentials", "auth_type", ("bearer", "none", "oauth"))
    _replace_check("integrations", "managed_by", ("composio", "internal", "mcp"))
    op.drop_column("mcp_credentials", "credential")
    op.drop_column("user_integrations", "approved_connector")
    op.drop_column("integrations", "connector_verified_at")
    op.drop_column("integrations", "connector_config")
