"""Paired-device states, and the typed shapes of the list_devices agent tool (LLM-facing, so ISO strings)."""

from enum import StrEnum
from typing import TypedDict


class DeviceStatus(StrEnum):
    """Lifecycle of a paired device."""

    ACTIVE = "active"
    REVOKED = "revoked"


class DeviceServerStatus(StrEnum):
    """Connection state of one MCP server a device exposes."""

    CONNECTED = "connected"
    ERROR = "error"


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
