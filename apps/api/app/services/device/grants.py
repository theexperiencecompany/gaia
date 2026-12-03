"""Capability grants: the single owner of the device_grants table.

Capabilities are default-denied; a row here is the explicit allow. Every read
and write of the table lives in this module, and so does the one canonical
emission of the capability granted and revoked events. A route never emits them.
"""

from __future__ import annotations

from functools import wraps
from typing import NamedTuple

from langchain_core.tools import BaseTool, ToolException
from redis.exceptions import RedisError
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.constants.device_bridge import (
    ANDROID_PLATFORM,
    CAPABILITY_SMS_OTP,
    FRAME_EVENTS_SUBSCRIBE,
)
from app.constants.log_tags import LogTag
from app.constants.mcp import MCP_DEVICE_ID_METADATA_KEY, MCP_SERVER_NAME_METADATA_KEY
from app.db.postgresql import get_db_session
from app.models.device import Device, DeviceGrant, DeviceStatus
from app.services.analytics_service import capture
from app.services.device.bridge import BridgeFrame, send_down
from app.services.device.redaction import redact_device_value
from shared.py.analytics import UserId
from shared.py.analytics.catalog.devices import DeviceCapabilityGranted, DeviceCapabilityRevoked
from shared.py.device.capabilities import event_type_from_grant, is_known_capability
from shared.py.wide_events import log

#: Platform stamped on a grant event when the row carries none (legacy devices).
_UNKNOWN_PLATFORM = "unknown"

#: Metadata key MCPClient stamps on a device tool with the device it runs on.


class DeviceToolRef(NamedTuple):
    """The device a tool runs on and the capability that tool needs there."""

    device_id: str
    capability: str


def device_tool_ref(tool: BaseTool) -> DeviceToolRef | None:
    """Return the device and capability a tool is stamped with, or None for a non-device tool."""
    metadata = tool.metadata or {}
    device_id = metadata.get(MCP_DEVICE_ID_METADATA_KEY)
    capability = metadata.get(MCP_SERVER_NAME_METADATA_KEY)
    if not isinstance(device_id, str) or not device_id:
        return None
    if not isinstance(capability, str) or not capability:
        raise ValueError(f"Device tool on {device_id} carries no {MCP_SERVER_NAME_METADATA_KEY}")
    return DeviceToolRef(device_id=device_id, capability=capability)


def stamp_device_id(tools: list[BaseTool], device_id: str) -> None:
    """Record on each tool the device it runs on."""
    for tool in tools:
        if tool.metadata is None:
            tool.metadata = {}
        tool.metadata[MCP_DEVICE_ID_METADATA_KEY] = device_id


def not_granted_message(capability: str) -> str:
    """Say which capability is missing and where the user grants it."""
    return (
        f"The '{capability}' capability is not granted on this device. "
        "Ask the user to allow it in Settings > Devices."
    )


def guard_device_tool(tool: BaseTool, ref: DeviceToolRef) -> None:
    """Make every call of a device tool check its grant and redact OTPs from the result."""
    inner = tool._arun

    @wraps(inner)
    async def guarded_arun(**kwargs: object) -> object:
        grants = await list_device_grants(ref.device_id)
        if ref.capability not in grants:
            raise ToolException(not_granted_message(ref.capability))
        result = await inner(**kwargs)
        return redact_device_value(result, allow_otp=CAPABILITY_SMS_OTP in grants)

    tool._arun = guarded_arun  # type: ignore[method-assign]  # swapping BaseTool._arun is the same dispatch mechanism wrap_tool_with_null_filter uses


async def list_grants_for_devices(device_ids: list[str]) -> dict[str, set[str]]:
    """Return the granted capability keys per device, for the given device ids."""
    if not device_ids:
        return {}
    async with get_db_session() as session:
        rows = (
            await session.execute(
                select(DeviceGrant.device_id, DeviceGrant.capability).where(
                    DeviceGrant.device_id.in_(device_ids)
                )
            )
        ).all()
    grouped: dict[str, set[str]] = {}
    for device_id, capability in rows:
        grouped.setdefault(device_id, set()).add(capability)
    return grouped


async def list_grants(device_id: str) -> list[str]:
    """Return one device's granted capability keys, sorted for stable rendering."""
    return sorted((await list_grants_for_devices([device_id])).get(device_id, set()))


async def list_device_grants(device_id: str) -> set[str]:
    """Return one device's granted capability keys."""
    return (await list_grants_for_devices([device_id])).get(device_id, set())


async def has_device_grant(device_id: str, capability: str) -> bool:
    """Whether the capability is granted on the device; everything else is denied."""
    return capability in await list_device_grants(device_id)


async def subscribed_event_types(device_id: str) -> list[str]:
    """Return the event types whose events grant the device holds, sorted."""
    event_types = (event_type_from_grant(key) for key in await list_device_grants(device_id))
    return sorted(event_type for event_type in event_types if event_type is not None)


async def event_subscription_frame(device_id: str) -> BridgeFrame:
    """Build the events.subscribe frame naming the event types the device may emit."""
    return {"t": FRAME_EVENTS_SUBSCRIBE, "types": await subscribed_event_types(device_id)}


async def push_event_subscriptions(device_id: str) -> None:
    """Tell the phone which event types to emit; it also gets the list on its next hello."""
    try:
        await send_down(device_id, await event_subscription_frame(device_id))
    except (RuntimeError, RedisError) as e:
        log.warning(
            f"{LogTag.API} Failed to push event subscriptions to device",
            device_id=device_id,
            error_type=type(e).__name__,
        )


async def _active_owned_device(session: AsyncSession, user_id: str, device_id: str) -> Device:
    device = (
        await session.execute(
            select(Device).where(
                Device.id == device_id,
                Device.user_id == user_id,
                Device.status == DeviceStatus.ACTIVE,
            )
        )
    ).scalar_one_or_none()
    if device is None:
        raise ValueError("Device not found")
    return device


async def _push_if_event_grant(device_id: str, capability: str) -> None:
    if event_type_from_grant(capability) is not None:
        await push_event_subscriptions(device_id)


async def grant_capability(user_id: str, device_id: str, capability: str) -> list[str]:
    """Grant one capability on a device (idempotent); return the device's grants."""
    async with get_db_session() as session:
        device = await _active_owned_device(session, user_id, device_id)
        if device.platform == ANDROID_PLATFORM and not is_known_capability(capability):
            raise ValueError(f"Unknown capability {capability!r} for an Android device")
        platform = device.platform or _UNKNOWN_PLATFORM
        existing = (
            await session.execute(
                select(DeviceGrant.id).where(
                    DeviceGrant.device_id == device_id,
                    DeviceGrant.capability == capability,
                )
            )
        ).scalar_one_or_none()
        added = existing is None
        if added:
            session.add(DeviceGrant(device_id=device_id, user_id=user_id, capability=capability))
            await session.commit()

    if added:
        capture(UserId(user_id), DeviceCapabilityGranted(capability=capability, platform=platform))
        log.set_ns("device", capability=capability, granted=True)
        await _push_if_event_grant(device_id, capability)
    return await list_grants(device_id)


async def revoke_capability(user_id: str, device_id: str, capability: str) -> list[str]:
    """Revoke one capability from a device; return the device's remaining grants."""
    async with get_db_session() as session:
        device = await _active_owned_device(session, user_id, device_id)
        platform = device.platform or _UNKNOWN_PLATFORM
        deleted_ids = (
            await session.execute(
                delete(DeviceGrant)
                .where(
                    DeviceGrant.device_id == device_id,
                    DeviceGrant.capability == capability,
                )
                .returning(DeviceGrant.id)
            )
        ).all()
        await session.commit()

    if deleted_ids:
        capture(UserId(user_id), DeviceCapabilityRevoked(capability=capability, platform=platform))
        log.set_ns("device", capability=capability, granted=False)
        await _push_if_event_grant(device_id, capability)
    return await list_grants(device_id)


async def seed_grants(user_id: str, device_id: str, capabilities: set[str]) -> int:
    """Insert the missing grants without emitting events (a data migration); return how many were added."""
    async with get_db_session() as session:
        held = set(
            (
                await session.execute(
                    select(DeviceGrant.capability).where(DeviceGrant.device_id == device_id)
                )
            )
            .scalars()
            .all()
        )
        missing = sorted(capabilities - held)
        session.add_all(
            DeviceGrant(device_id=device_id, user_id=user_id, capability=capability)
            for capability in missing
        )
        await session.commit()
    return len(missing)


async def auto_grant_new_device_tools(user_id: str, device_id: str, tool_names: set[str]) -> None:
    """Grant tools first seen on a non-Android device: adding a server there is the user's consent. Android stays default-deny."""
    if not tool_names:
        return
    async with get_db_session() as session:
        device = await _active_owned_device(session, user_id, device_id)
    if device.platform == ANDROID_PLATFORM:
        return
    await seed_grants(user_id, device_id, tool_names)
