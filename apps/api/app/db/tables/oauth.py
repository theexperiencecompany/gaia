"""The MCP credential table."""

from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql import func

from app.db.postgresql import Base
from app.db.tables.columns import (
    INTEGRATIONS_ID,
    USERS_ID,
    EnumText,
    members,
    one_of,
    updated_at_column,
)
from app.models.oauth_models import MCPAuthType, MCPCredentialStatus


class MCPCredential(Base):
    """User's MCP integration connection state and encrypted credentials."""

    __tablename__ = "mcp_credentials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False, index=True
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
    token_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    client_registration: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        UniqueConstraint("user_id", "integration_id", name="uq_mcp_creds_user_integration"),
        one_of("auth_type", members(MCPAuthType)),
        one_of("status", members(MCPCredentialStatus)),
    )
