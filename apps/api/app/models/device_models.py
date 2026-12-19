"""Paired-device states and stored shape, and the typed shapes of the list_devices agent tool (LLM-facing, so ISO strings)."""

from datetime import datetime
from enum import StrEnum
from typing import TypedDict

from pydantic import BaseModel, ConfigDict

from app.models.document_models import OwnedDocument
from app.models.field_types import NonBlankStr


class DeviceStatus(StrEnum):
    """Lifecycle of a paired device."""

    ACTIVE = "active"
    REVOKED = "revoked"


class DeviceServerStatus(StrEnum):
    """Connection state of one MCP server a device exposes."""

    CONNECTED = "connected"
    ERROR = "error"


class DeviceDocument(OwnedDocument):
    """A paired bridge device; only SHA-256 hashes of its refresh credential are stored."""

    id: NonBlankStr
    name: str
    platform: str | None
    daemon_version: str | None
    client: str | None
    status: DeviceStatus
    refresh_token_hash: str
    previous_refresh_token_hash: str | None
    last_seen_at: datetime | None
    created_at: datetime
    updated_at: datetime

    @property
    def is_active(self) -> bool:
        return self.status == DeviceStatus.ACTIVE


class DeviceUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: DeviceStatus | None = None
    refresh_token_hash: str | None = None
    previous_refresh_token_hash: str | None = None
    last_seen_at: datetime | None = None


class DeviceServerInfo(TypedDict):
    server_key: str
    display_name: str
    integration_id: str
    kind: str
    status: str
    tools_synced_at: str | None


class DeviceInfo(TypedDict):
    id: str
    name: str
    platform: str | None
    online: bool
    last_seen_at: str | None
    servers: list[DeviceServerInfo]


class ListDevicesResult(TypedDict):
    devices: list[DeviceInfo]
