"""The integration catalogue, its stored tool lists, users' added integrations and their accounts, added Composio toolkits."""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.constants.integrations import IntegrationStatus, ToolsSetup
from app.db.postgresql import Base
from app.db.tables.columns import (
    USERS_ID,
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
    """A custom or published MCP integration; platform integrations are defined in code, not here."""

    __tablename__ = "integrations"

    integration_id: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(Text, nullable=False)
    managed_by: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False, server_default="custom")
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    # A deleted creator's integration stays: other users may have added it from the marketplace.
    created_by: Mapped[str | None] = mapped_column(Text, ForeignKey(USERS_ID, ondelete="SET NULL"))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    clone_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    slug: Mapped[str | None] = mapped_column(Text)
    mcp_server_url: Mapped[str | None] = mapped_column(Text)
    mcp_server_url_normalized: Mapped[str | None] = mapped_column(Text)
    mcp_requires_auth: Mapped[bool | None] = mapped_column(Boolean)
    mcp_auth_type: Mapped[str | None] = mapped_column(Text)
    mcp_transport: Mapped[str | None] = mapped_column(Text)
    mcp_client_id: Mapped[str | None] = mapped_column(Text)
    mcp_client_secret: Mapped[str | None] = mapped_column(Text)
    mcp_client_id_env: Mapped[str | None] = mapped_column(Text)
    mcp_client_secret_env: Mapped[str | None] = mapped_column(Text)
    mcp_oauth_scopes: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    mcp_oauth_metadata: Mapped[dict[str, str] | None] = mapped_column(
        JSONB, comment="The MCP server's OAuth metadata endpoints by name, read and written whole"
    )
    composio_auth_config_id: Mapped[str | None] = mapped_column(Text)
    composio_toolkit: Mapped[str | None] = mapped_column(Text)
    # The legacy top-level mirror of mcp_config's auth flags that IntegrationResolver heals.
    requires_auth: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    auth_type: Mapped[str | None] = mapped_column(Text)
    icon_url: Mapped[str | None] = mapped_column(Text)
    display_priority: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    is_featured: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    content: Mapped[dict[str, object] | None] = mapped_column(
        JSONB,
        comment="LLM-written marketplace copy (use cases, how it works, FAQs), written whole at publish",
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()
    search_tsv: Mapped[str] = mapped_column(
        TSVECTOR, Computed("to_tsvector('english', name || ' ' || description)", persisted=True)
    )

    __table_args__ = (
        one_of("managed_by", literal_members(Integration, "managed_by")),
        one_of("source", literal_members(Integration, "source")),
        one_of("auth_type", literal_members(Integration, "auth_type")),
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
            "ix_integrations_is_public_clone_count_published_at",
            "is_public",
            "clone_count",
            "published_at",
        ),
        Index(
            "ix_integrations_created_by",
            "created_by",
            postgresql_where=text("created_by IS NOT NULL"),
        ),
        Index("ix_integrations_slug", "slug", postgresql_where=text("slug IS NOT NULL")),
        Index(
            "ix_integrations_created_by_mcp_server_url_normalized",
            "created_by",
            "mcp_server_url_normalized",
            unique=True,
            postgresql_where=text("source = 'custom' AND mcp_server_url_normalized IS NOT NULL"),
        ),
        Index("ix_integrations_search_tsv", "search_tsv", postgresql_using="gin"),
    )


class IntegrationToolRow(Base):
    """One tool an integration exposes, stored for display; keyed by integration id, catalogue row or not."""

    __tablename__ = "integration_tools"

    # No FK: platform integrations' ids name code-defined integrations, not integrations rows.
    integration_id: Mapped[str] = mapped_column(Text, nullable=False)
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
    # No FK: also names code-defined platform integrations that are not integrations rows.
    integration_id: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default="created")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expired_reason: Mapped[str | None] = mapped_column(Text)
    tools_setup: Mapped[str | None] = mapped_column(Text)
    primary_account_id: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        PrimaryKeyConstraint("user_id", "integration_id"),
        one_of("status", members(IntegrationStatus)),
        one_of("tools_setup", members(ToolsSetup)),
        # The primary account is one of the record's own; checked at commit, since replacing the
        # account list deletes and reinserts the rows it names.
        ForeignKeyConstraint(
            ["user_id", "integration_id", "primary_account_id"],
            [
                "user_integration_accounts.user_id",
                "user_integration_accounts.integration_id",
                "user_integration_accounts.id",
            ],
            deferrable=True,
            initially="DEFERRED",
            use_alter=True,
        ),
        Index("ix_user_integrations_user_id_status_created_at", "user_id", "status", "created_at"),
        Index("ix_user_integrations_user_id_created_at", "user_id", "created_at"),
    )


class UserIntegrationAccountRow(Base):
    """One provider account linked to a user's integration, in the order it was connected."""

    __tablename__ = "user_integration_accounts"

    user_id: Mapped[str] = mapped_column(Text, nullable=False)
    integration_id: Mapped[str] = mapped_column(Text, nullable=False)
    id: Mapped[str] = mapped_column(Text, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    connected_account_id: Mapped[str] = mapped_column(Text, nullable=False)
    identity: Mapped[dict[str, str]] = mapped_column(
        JSONB,
        nullable=False,
        server_default="{}",
        comment="Who the account is on the provider (email, handle, workspace), read and written whole",
    )
    label: Mapped[str] = mapped_column(Text, nullable=False)
    nickname: Mapped[str | None] = mapped_column(Text)
    connected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expired_reason: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        UniqueConstraint("connected_account_id"),
        PrimaryKeyConstraint("user_id", "integration_id", "id"),
        UniqueConstraint("user_id", "integration_id", "position"),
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

    __table_args__ = (PrimaryKeyConstraint("provider"),)


class ComposioToolkitRow(Base):
    """A Composio toolkit an instance offers beyond the code catalogue: one shared definition per slug."""

    __tablename__ = "composio_toolkits"

    slug: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    logo: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=UNCATEGORISED_TOOLKIT_CATEGORY
    )
    auth_scheme: Mapped[str] = mapped_column(Text, nullable=False)
    auth_config_id: Mapped[str] = mapped_column(Text, nullable=False)
    # The definition is the instance's, not its adder's: it outlives the account.
    created_by: Mapped[str | None] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="SET NULL"), index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (PrimaryKeyConstraint("slug"),)
