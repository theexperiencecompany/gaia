"""Idempotent backfill: keep desktop devices working once every device capability is default-denied.

Before grants existed, a paired desktop or CLI device exposed shell and every tool of
its bridge MCP servers. Grants deny everything not granted, so each active non-Android
device gets shell plus every stored tool name, under the name the tool has on its own
server. Only missing grants are inserted and no grant analytics fire; a re-run adds nothing.
Run it before the grants enforcement deploys.

    cd apps/api && uv run python -m scripts.backfill_device_grants [--apply]
"""

import asyncio

from sqlalchemy import or_, select

from app.constants.device_bridge import ANDROID_PLATFORM, CAPABILITY_SHELL
from app.db.postgresql import get_db_session
from app.db.repositories.integrations import integration_repository
from app.models.device import Device, DeviceMCPServer, DeviceStatus
from app.services.device.grants import list_grants_for_devices, seed_grants
from app.services.mcp.tool_naming import master_rename
from scripts._cli import apply_requested


async def _desktop_devices() -> tuple[list[Device], dict[str, list[str]]]:
    """Return the active non-Android devices and each one's bridge server integration ids."""
    async with get_db_session() as session:
        devices = list(
            (
                await session.execute(
                    select(Device).where(
                        Device.status == DeviceStatus.ACTIVE,
                        or_(Device.platform.is_(None), Device.platform != ANDROID_PLATFORM),
                    )
                )
            )
            .scalars()
            .all()
        )
        servers = (
            (
                await session.execute(
                    select(DeviceMCPServer).where(
                        DeviceMCPServer.device_id.in_([device.id for device in devices])
                    )
                )
            )
            .scalars()
            .all()
        )
    integrations: dict[str, list[str]] = {}
    for server in servers:
        integrations.setdefault(server.device_id, []).append(server.integration_id)
    return devices, integrations


async def _exposed_capabilities(integration_ids: list[str]) -> set[str]:
    """Shell plus every stored tool of the device's servers, by its name on its own server."""
    capabilities = {CAPABILITY_SHELL}
    for integration_id in integration_ids:
        for tool in await integration_repository.get_tools(integration_id):
            rename = master_rename(tool)
            capabilities.add(rename.original if rename is not None else tool.name)
    return capabilities


async def backfill(apply: bool) -> int:
    """Grant each active desktop device what it exposed before grants; return grants missing or added."""
    mode = "APPLY" if apply else "DRY RUN"
    print(f"[{mode}] Granting desktop devices the capabilities they exposed before grants\n")
    devices, integrations = await _desktop_devices()
    held = await list_grants_for_devices([device.id for device in devices])
    total = 0
    for device in devices:
        missing = await _exposed_capabilities(integrations.get(device.id, [])) - held.get(
            device.id, set()
        )
        if not missing:
            continue
        total += len(missing)
        print(f"  {device.id}: +{len(missing)} ({', '.join(sorted(missing))})")
        if apply:
            await seed_grants(device.user_id, device.id, missing)

    print(f"\n[{mode}] Done. devices={len(devices)} grants={total}")
    if not apply:
        print("Re-run with --apply to write these changes.")
    return total


if __name__ == "__main__":
    asyncio.run(backfill(apply=apply_requested(__doc__)))
