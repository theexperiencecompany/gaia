"""Device grant and capability-status schema: uniqueness, FK cascade and JSON round-trip."""

from collections.abc import AsyncGenerator
from typing import Any

import pytest
from sqlalchemy import event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app.db.postgresql import Base
from app.models.device import Device, DeviceGrant

_TABLES = (Device.__table__, DeviceGrant.__table__)


def _device(**overrides: Any) -> Device:
    values: dict[str, Any] = {
        "id": "device-1",
        "user_id": "user-1",
        "name": "Pixel",
        "refresh_token_hash": "a" * 64,
    }
    values.update(overrides)
    return Device(**values)


@pytest.fixture
async def engine() -> AsyncGenerator[AsyncEngine, None]:
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _enable_foreign_keys(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    async with engine.begin() as conn:
        await conn.run_sync(lambda sync_conn: Base.metadata.create_all(sync_conn, tables=_TABLES))
    yield engine
    await engine.dispose()


@pytest.fixture
async def session(engine: AsyncEngine) -> AsyncGenerator[AsyncSession, None]:
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db_session:
        yield db_session


async def test_a_second_grant_for_the_same_capability_is_refused(session: AsyncSession) -> None:
    session.add(_device())
    session.add(DeviceGrant(device_id="device-1", user_id="user-1", capability="shell"))
    await session.commit()

    session.add(DeviceGrant(device_id="device-1", user_id="user-1", capability="shell"))
    with pytest.raises(IntegrityError):
        await session.commit()


async def test_deleting_a_device_cascades_to_its_grants(session: AsyncSession) -> None:
    device = _device()
    session.add(device)
    session.add_all(
        [
            DeviceGrant(device_id="device-1", user_id="user-1", capability="shell"),
            DeviceGrant(device_id="device-1", user_id="user-1", capability="sms_send"),
        ]
    )
    await session.commit()

    await session.delete(device)
    await session.commit()

    remaining = (await session.execute(select(DeviceGrant))).scalars().all()
    assert remaining == []


async def test_capability_status_round_trips_through_json(session: AsyncSession) -> None:
    status = {"screen": "ready", "input": "needs_setup:accessibility"}
    session.add(_device(capability_status=status))
    await session.commit()
    session.expunge_all()

    device = await session.get(Device, "device-1")

    assert device is not None
    assert device.capability_status == status
