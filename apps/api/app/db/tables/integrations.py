"""The integration catalogue, its stored tool lists, users' added integrations and their accounts, added Composio toolkits."""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.constants.connectors import MANAGED_BY_CONNECTOR
from app.constants.integrations import IntegrationStatus, ReadIssue, ToolsSetup
from app.constants.providers import CredentialProviderName
from app.db.postgresql import Base
from app.db.tables.column_kinds import (
    Author,
    IdIssuer,
    external_id,
    free_label,
    provider_vocabulary,
)
from app.db.tables.columns import (
    INTEGRATIONS_ID,
    USERS_ID,
    AwareDateTime,
    created_at_column,
    literal_members,
    members,
    one_of,
    updated_at_column,
    user_id_column,
)
from app.models.composio_toolkit_models import UNCATEGORISED_TOOLKIT_CATEGORY
from app.models.integration_models import Integration
from app.models.mcp_config import MCPConfig

#: The optional mcp_config fields, which exist only while its server_url does.
_MCP_OPTIONAL_COLUMNS = (
    "mcp_server_url_normalized",
    "mcp_auth_type",
    "mcp_transport",
    "mcp_client_id",
    "mcp_client_secret",
    "mcp_client_id_env",
    "mcp_client_secret_env",
    "mcp_oauth_scopes",
    "mcp_oauth_metadata",
)


class IntegrationRow(Base):
    """One row per integration id: a custom integration, or the identity row of a platform one defined elsewhere."""

    __tablename__ = "integrations"

    integration_id: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(
        Text, nullable=False, **free_label(Author.INTEGRATION_CREATOR)
    )
    managed_by: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default="custom")
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    # A deleted creator's integration stays: other users may have added it from the marketplace.
    created_by: Mapped[str | None] = mapped_column(Text, ForeignKey(USERS_ID, ondelete="SET NULL"))
    published_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    slug: Mapped[str | None] = mapped_column(Text)
    mcp_server_url: Mapped[str | None] = mapped_column(Text)
    mcp_server_url_normalized: Mapped[str | None] = mapped_column(Text)
    mcp_requires_auth: Mapped[bool | None] = mapped_column(Boolean)
    mcp_auth_type: Mapped[str | None] = mapped_column(Text)
    mcp_transport: Mapped[str | None] = mapped_column(Text)
    mcp_client_id: Mapped[str | None] = mapped_column(Text, **external_id(IdIssuer.MCP_SERVER))
    mcp_client_secret: Mapped[str | None] = mapped_column(Text)
    mcp_client_id_env: Mapped[str | None] = mapped_column(Text)
    mcp_client_secret_env: Mapped[str | None] = mapped_column(Text)
    mcp_oauth_scopes: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    mcp_oauth_metadata: Mapped[dict[str, str] | None] = mapped_column(
        JSONB, comment="The MCP server's OAuth metadata endpoints by name, read and written whole"
    )
    composio_auth_config_id: Mapped[str | None] = mapped_column(
        Text, **external_id(IdIssuer.COMPOSIO)
    )
    composio_toolkit: Mapped[str | None] = mapped_column(Text)
    connector_config: Mapped[dict[str, object] | None] = mapped_column(
        JSONB,
        comment="A connector's spec (what to install and run, its auth and hosts), read and written whole",
    )
    connector_verified_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    icon_url: Mapped[str | None] = mapped_column(Text)
    display_priority: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    is_featured: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    content: Mapped[dict[str, object] | None] = mapped_column(
        JSONB,
        comment="LLM-written marketplace copy (use cases, how it works, FAQs), written whole at publish",
    )
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        one_of("managed_by", literal_members(Integration, "managed_by")),
        one_of("source", literal_members(Integration, "source")),
        one_of("mcp_auth_type", literal_members(MCPConfig, "auth_type")),
        CheckConstraint(
            "(mcp_server_url IS NULL) = (mcp_requires_auth IS NULL)"
            f" AND (mcp_server_url IS NOT NULL OR num_nonnulls({', '.join(_MCP_OPTIONAL_COLUMNS)}) = 0)",
            name="mcp_config_whole",
        ),
        CheckConstraint(
            "(composio_auth_config_id IS NULL) = (composio_toolkit IS NULL)",
            name="composio_config_whole",
        ),
        PrimaryKeyConstraint("integration_id"),
        Index("ix_integrations_category", "category"),
        Index("ix_integrations_source_is_public_created_at", "source", "is_public", "created_at"),
        Index(
            "ix_integrations_created_by",
            "created_by",
            postgresql_where=text("created_by IS NOT NULL"),
        ),
        Index(
            "ix_integrations_slug",
            "slug",
            unique=True,
            postgresql_where=text("slug IS NOT NULL AND is_public"),
        ),
        CheckConstraint(
            # A platform connector's spec lives in the code catalogue, not on its identity row.
            f"(connector_config IS NOT NULL) = (source = 'custom' AND managed_by = '{MANAGED_BY_CONNECTOR}')",
            name="connector_config_iff_connector",
        ),
        CheckConstraint(
            # The unique index below ignores a NULL domain, so a spec without one would slip past it.
            "connector_config IS NULL OR (connector_config ->> 'provider_domain') IS NOT NULL",
            name="connector_config_has_domain",
        ),
        CheckConstraint(
            "connector_verified_at IS NULL OR connector_config IS NOT NULL",
            name="connector_verified_at_needs_connector",
        ),
        # One custom connector per creator and provider: the backstop behind define_connector's upsert.
        Index(
            "ix_integrations_created_by_connector_domain",
            "created_by",
            text("(connector_config ->> 'provider_domain')"),
            unique=True,
            postgresql_where=text(
                "source = 'custom' AND managed_by = 'connector' AND created_by IS NOT NULL"
            ),
        ),
        Index(
            "ix_integrations_created_by_mcp_server_url_normalized",
            "created_by",
            "mcp_server_url_normalized",
            unique=True,
            postgresql_where=text("source = 'custom' AND mcp_server_url_normalized IS NOT NULL"),
        ),
    )


class IntegrationToolRow(Base):
    """One tool an integration exposes, stored for display; keyed by integration id, catalogue row or not."""

    __tablename__ = "integration_tools"

    # Deferred: an integration's create writes its tools before its row, so RETURNING reads them.
    integration_id: Mapped[str] = mapped_column(
        Text,
        ForeignKey(INTEGRATIONS_ID, ondelete="CASCADE", deferrable=True, initially="DEFERRED"),
        nullable=False,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        UniqueConstraint("integration_id", "name"),
        PrimaryKeyConstraint("integration_id", "position"),
    )


class UserIntegrationRow(Base):
    """An integration a user added, and whether it is connected."""

    __tablename__ = "user_integrations"

    user_id: Mapped[str] = user_id_column()
    integration_id: Mapped[str] = mapped_column(
        Text, ForeignKey(INTEGRATIONS_ID, ondelete="CASCADE"), nullable=False
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="created")
    created_at: Mapped[datetime] = created_at_column()
    connected_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    expired_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    expired_reason: Mapped[str | None] = mapped_column(
        Text, **provider_vocabulary(IdIssuer.COMPOSIO)
    )
    # When the stored status was last confirmed against its provider; the
    # daily verification sweep orders by it (null = never verified).
    last_verified_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    tools_setup: Mapped[str | None] = mapped_column(Text)
    #: Why GAIA could not read it the last time it tried; None while it reads (services/integrations/read_status.py).
    read_issue: Mapped[str | None] = mapped_column(Text)
    read_issue_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    #: When GAIA first read it: the read before it is an app's backlog, never news.
    first_read_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    primary_account_id: Mapped[str | None] = mapped_column(Text)
    approved_connector: Mapped[dict[str, object] | None] = mapped_column(
        JSONB,
        comment="The connector spec this user's connect approved, kept whole so it outlives its publisher's copy",
    )
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("user_id", "integration_id"),
        one_of("status", members(IntegrationStatus)),
        one_of("tools_setup", members(ToolsSetup)),
        one_of("read_issue", members(ReadIssue)),
        # The primary account is one of the record's own; checked at commit, since replacing the
        # account list deletes and reinserts the rows it names.
        ForeignKeyConstraint(
            ["user_id", "integration_id", "primary_account_id"],
            [
                "user_integration_accounts.user_id",
                "user_integration_accounts.integration_id",
                "user_integration_accounts.id",
            ],
            ondelete="SET NULL (primary_account_id)",
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        Index("ix_user_integrations_user_id_status_created_at", "user_id", "status", "created_at"),
        Index("user_integration_last_verified", "last_verified_at"),
        Index("ix_user_integrations_user_id_created_at", "user_id", "created_at"),
        # An integration's adders: its clone count and the cascade from the integration both read it.
        Index("ix_user_integrations_integration_id_user_id", "integration_id", "user_id"),
    )


class UserIntegrationAccountRow(Base):
    """One provider account linked to a user's integration, in the order it was connected."""

    __tablename__ = "user_integration_accounts"

    user_id: Mapped[str] = mapped_column(Text, nullable=False)
    integration_id: Mapped[str] = mapped_column(Text, nullable=False)
    id: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    connected_account_id: Mapped[str] = mapped_column(
        Text, nullable=False, **external_id(IdIssuer.COMPOSIO)
    )
    identity: Mapped[dict[str, str]] = mapped_column(
        JSONB,
        nullable=False,
        server_default="{}",
        comment="Who the account is on the provider (email, handle, workspace), read and written whole",
    )
    label: Mapped[str] = mapped_column(Text, nullable=False)
    nickname: Mapped[str | None] = mapped_column(Text)
    connected_at: Mapped[datetime] = mapped_column(AwareDateTime(), nullable=False)
    expired_at: Mapped[datetime | None] = mapped_column(AwareDateTime())
    expired_reason: Mapped[str | None] = mapped_column(
        Text, **provider_vocabulary(IdIssuer.COMPOSIO)
    )
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        UniqueConstraint("connected_account_id"),
        # GAIA mints every account id, so a watch names its account by id alone.
        UniqueConstraint("id"),
        PrimaryKeyConstraint("user_id", "integration_id", "id"),
        # Deferred: saving the account list moves rows between positions one statement at a time.
        UniqueConstraint(
            "user_id", "integration_id", "position", deferrable=True, initially="DEFERRED"
        ),
        ForeignKeyConstraint(
            ["user_id", "integration_id"],
            ["user_integrations.user_id", "user_integrations.integration_id"],
            ondelete="CASCADE",
        ),
    )


class ProviderCredentialRow(Base):
    """A self-hosted instance's encrypted bring-your-own credential for one provider."""

    __tablename__ = "provider_credentials"

    provider: Mapped[str] = mapped_column(Text, nullable=False)
    data_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("provider"),
        one_of("provider", members(CredentialProviderName)),
    )


class ComposioToolkitRow(Base):
    """A Composio toolkit an instance offers beyond the code catalogue: one shared definition per slug."""

    __tablename__ = "composio_toolkits"

    slug: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    logo: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        server_default=UNCATEGORISED_TOOLKIT_CATEGORY,
        **provider_vocabulary(IdIssuer.COMPOSIO),
    )
    auth_scheme: Mapped[str] = mapped_column(
        Text, nullable=False, **provider_vocabulary(IdIssuer.COMPOSIO)
    )
    auth_config_id: Mapped[str] = mapped_column(
        Text, nullable=False, **external_id(IdIssuer.COMPOSIO)
    )
    # The definition is the instance's, not its adder's: it outlives the account.
    created_by: Mapped[str | None] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (PrimaryKeyConstraint("slug"),)
