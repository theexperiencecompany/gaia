"""The MCP credential table."""

from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Identity,
    Integer,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped

from app.db.postgresql import Base
from app.db.tables.columns import (
    INTEGRATIONS_ID,
    USERS_ID,
    AwareDateTime,
    EnumText,
    created_at_column,
    mapped_column,
    members,
    one_of,
    updated_at_column,
)
from app.models.oauth_models import MCPAuthType, MCPCredentialStatus


class MCPCredential(Base):
    """User's MCP integration connection state and encrypted credentials."""

    __tablename__ = "mcp_credentials"

    id: Mapped[int] = mapped_column(Integer, Identity(always=True), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False
    )
    integration_id: Mapped[str] = mapped_column(
        Text, ForeignKey(INTEGRATIONS_ID, ondelete="CASCADE"), nullable=False, index=True
    )
    auth_type: Mapped[MCPAuthType] = mapped_column(EnumText(MCPAuthType), nullable=False)
    status: Mapped[MCPCredentialStatus] = mapped_column(
        EnumText(MCPCredentialStatus), nullable=False, default=MCPCredentialStatus.PENDING
    )
    access_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_expires_at: Mapped[datetime | None] = mapped_column(AwareDateTime(), nullable=True)
    client_registration: Mapped[str | None] = mapped_column(Text, nullable=True)
    # A connector's sealed credential (its key's field values or a CLI login's files); only connectors use it.
    credential: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    connected_at: Mapped[datetime | None] = mapped_column(AwareDateTime(), nullable=True)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        UniqueConstraint("user_id", "integration_id", name="uq_mcp_creds_user_integration"),
        one_of("auth_type", members(MCPAuthType)),
        one_of("status", members(MCPCredentialStatus)),
        # A connector holds its one sealed credential and no token; nothing else holds one.
        CheckConstraint(
            f"CASE WHEN auth_type = '{MCPAuthType.CONNECTOR}'"
            " THEN num_nonnulls(access_token, refresh_token, token_expires_at, client_registration) = 0"
            f" AND (status <> '{MCPCredentialStatus.CONNECTED}' OR credential IS NOT NULL)"
            " ELSE credential IS NULL END",
            name="connector_credential_whole",
        ),
    )
