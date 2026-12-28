"""The paired bridge device tables and the MCP servers each device exposes."""

from datetime import datetime

from sqlalchemy import (
    ForeignKey,
    Identity,
    Integer,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped

from app.db.postgresql import Base
from app.db.tables.column_kinds import IdIssuer, provider_vocabulary
from app.db.tables.columns import (
    INTEGRATIONS_ID,
    USERS_ID,
    AwareDateTime,
    EnumText,
    OnDelete,
    created_at_column,
    mapped_column,
    members,
    one_of,
    owned_reference,
    owner_key,
    updated_at_column,
)
from app.db.timeline_rules import Records
from app.models.device_models import DeviceServerStatus, DeviceStatus


class Device(Base):
    """A user's paired machine running the gaia bridge daemon.

    refresh_token_hash holds the SHA-256 of the current long-lived refresh
    credential (never the plaintext). previous_refresh_token_hash retains the
    just-rotated value so a replay of an already-rotated token is detectable and
    triggers revocation (refresh-token reuse detection).
    """

    __tablename__ = "bridge_devices"
    timeline = Records("computer", keeps_name=True, name="name", changes=["status"])

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    platform: Mapped[str | None] = mapped_column(
        Text, nullable=True, **provider_vocabulary(IdIssuer.CONNECT_DAEMON)
    )
    daemon_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Which host paired the device: "desktop" (in-app self-pair) or "cli" (the
    # gaia bridge daemon). NULL for devices paired before the column existed.
    client: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[DeviceStatus] = mapped_column(
        EnumText(DeviceStatus), nullable=False, default=DeviceStatus.ACTIVE
    )
    refresh_token_hash: Mapped[str] = mapped_column(Text, nullable=False, index=True)
    previous_refresh_token_hash: Mapped[str | None] = mapped_column(Text, nullable=True, index=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(AwareDateTime(), nullable=True)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (owner_key(), one_of("status", members(DeviceStatus)))


class DeviceMCPServer(Base):
    """One MCP server a device exposes to the cloud over its tunnel.

    Each row is surfaced to the user as a custom integration (managed_by="mcp",
    category="device", mcp_config.transport="device") so the existing
    per-user subagent / namespace machinery exposes its tools to the agent.
    integration_id is that integration's id.
    """

    __tablename__ = "bridge_device_mcp_servers"
    timeline = Records(
        "computer_app", keeps_name=True, name="display_name", changes=["status", "error_message"]
    )

    id: Mapped[int] = mapped_column(Integer, Identity(always=True), primary_key=True)
    device_id: Mapped[str] = mapped_column(Text, nullable=False)
    user_id: Mapped[str] = mapped_column(
        Text, ForeignKey(USERS_ID, ondelete="CASCADE"), nullable=False, index=True
    )
    integration_id: Mapped[str] = mapped_column(
        Text, ForeignKey(INTEGRATIONS_ID, ondelete="CASCADE"), nullable=False, index=True
    )
    # Daemon-local identifier for this server (the --name slug, or "filesystem"
    # for the built-in server). Unique per device; the frame's server field.
    server_key: Mapped[str] = mapped_column(Text, nullable=False)
    display_name: Mapped[str] = mapped_column(Text, nullable=False)
    # The daemon's ServerConfig.type (stdio | url | filesystem). Plain text,
    # not SQLEnum, to avoid a Postgres enum ALTER when a new kind appears.
    kind: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        default="stdio",
        server_default="stdio",
        **provider_vocabulary(IdIssuer.CONNECT_DAEMON),
    )
    status: Mapped[DeviceServerStatus] = mapped_column(
        EnumText(DeviceServerStatus), nullable=False, default=DeviceServerStatus.CONNECTED
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    tools_synced_at: Mapped[datetime | None] = mapped_column(AwareDateTime(), nullable=True)
    created_at: Mapped[datetime] = created_at_column()
    updated_at: Mapped[datetime] = updated_at_column()

    __table_args__ = (
        owned_reference("device_id", "bridge_devices", OnDelete.CASCADE),
        UniqueConstraint("device_id", "server_key", name="uq_device_server_key"),
        one_of("status", members(DeviceServerStatus)),
    )
