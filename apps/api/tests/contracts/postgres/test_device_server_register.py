"""register_device_server on real Postgres: the integration, its membership and the server row land together."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.constants.device_bridge import DEVICE_CATEGORY
from app.constants.integrations import IntegrationStatus
from app.db.postgresql import get_db_session
from app.db.repositories.integrations import integration_repository
from app.db.repositories.user_integrations import user_integration_repository
from app.db.tables.devices import Device, DeviceMCPServer
from app.models.device_models import DeviceServerStatus, DeviceStatus
from app.services.device import device_service
from shared.py.ids import new_object_id

pytestmark = pytest.mark.usefixtures("pg_engine")

DEVICE_ID = "dev-register"


async def _seed_device(user_id: str) -> None:
    async with get_db_session() as session:
        session.add(
            Device(
                id=DEVICE_ID,
                user_id=user_id,
                name="Laptop",
                refresh_token_hash="0" * 64,
                status=DeviceStatus.ACTIVE,
            )
        )
        await session.commit()


async def _stored_servers() -> list[DeviceMCPServer]:
    async with get_db_session() as session:
        return list((await session.execute(select(DeviceMCPServer))).scalars())


async def test_a_new_server_lands_with_its_integration_and_membership(
    make_user: MakeUser, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_id = await make_user(new_object_id())
    await _seed_device(user_id)
    caches, manifest = AsyncMock(), AsyncMock()
    monkeypatch.setattr(device_service, "invalidate_user_integration_caches", caches)
    monkeypatch.setattr(device_service, "_invalidate_device_manifest", manifest)

    server = await device_service.register_device_server(
        user_id, DEVICE_ID, "fs", "Files", kind="url"
    )

    [stored] = await _stored_servers()
    assert (
        stored.device_id,
        stored.user_id,
        stored.integration_id,
        stored.server_key,
        stored.display_name,
        stored.kind,
        stored.status,
    ) == (
        DEVICE_ID,
        user_id,
        server.integration_id,
        "fs",
        "Files",
        "url",
        DeviceServerStatus.CONNECTED,
    )
    integration = await integration_repository.get(server.integration_id)
    assert integration is not None
    assert (integration.name, integration.category, integration.created_by) == (
        "Files",
        DEVICE_CATEGORY,
        user_id,
    )
    assert integration.mcp_config is not None
    assert integration.mcp_config.server_url == f"device://{DEVICE_ID}/fs"
    assert '"Laptop"' in integration.description
    membership = await user_integration_repository.get_for_user(user_id, server.integration_id)
    assert membership is not None and membership.status == IntegrationStatus.CONNECTED
    caches.assert_awaited_once_with(user_id)
    manifest.assert_awaited_once_with(user_id)


async def test_each_server_gets_an_integration_of_its_own(make_user: MakeUser) -> None:
    user_id = await make_user(new_object_id())
    await _seed_device(user_id)

    files = await device_service.register_device_server(user_id, DEVICE_ID, "fs", "Files")
    notes = await device_service.register_device_server(user_id, DEVICE_ID, "notes", "Notes")

    assert files.integration_id != notes.integration_id


async def test_a_server_that_cannot_be_stored_leaves_no_integration(
    make_user: MakeUser, pg_engine: AsyncEngine
) -> None:
    user_id = await make_user(new_object_id())

    # No device row: the server's foreign key refuses it, and the unit takes the integration with it.
    with pytest.raises(IntegrityError, match="foreign key"):
        await device_service.register_device_server(user_id, DEVICE_ID, "fs", "Files")

    assert await _stored_servers() == []
    assert await user_integration_repository.list_for_user(user_id) == []
    async with pg_engine.connect() as connection:
        created = await connection.execute(
            text("SELECT count(*) FROM integrations WHERE created_by = :user_id"),
            {"user_id": user_id},
        )
    assert created.scalar_one() == 0
