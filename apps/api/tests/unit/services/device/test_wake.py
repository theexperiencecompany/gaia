"""Unit tests for recovery wake: token storage and the wait-for-presence loop.

The Postgres session is a real in-memory SQLite database so the unique-token
move and the per-(device, provider) upsert are exercised as SQL, not as mocks.
Presence and FCM are faked at the module seam.
"""

from collections.abc import AsyncIterator
import contextlib
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.db.postgresql import Base
from app.models.device import Device, DeviceWakeToken
from app.services.device import fcm, wake

pytestmark = pytest.mark.unit

_DB = "app.services.device.wake.get_db_session"


@pytest.fixture
async def session_maker() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda c: Base.metadata.create_all(
                c, tables=[Device.__table__, DeviceWakeToken.__table__]
            )
        )
    maker = async_sessionmaker(engine, expire_on_commit=False)

    @contextlib.asynccontextmanager
    async def _cm() -> AsyncIterator[AsyncSession]:
        async with maker() as session:
            yield session

    with patch(_DB, _cm):
        yield maker
    await engine.dispose()


async def _rows(maker: async_sessionmaker[AsyncSession]) -> list[DeviceWakeToken]:
    async with maker() as session:
        return list((await session.execute(select(DeviceWakeToken))).scalars())


async def test_register_creates_one_row(session_maker: async_sessionmaker[AsyncSession]) -> None:
    await wake.register_wake_token("user-1", "device-1", "token-a")

    (row,) = await _rows(session_maker)
    assert row.device_id == "device-1"
    assert row.user_id == "user-1"
    assert row.provider == "fcm"
    assert row.token == "token-a"


async def test_register_replaces_token_in_place(
    session_maker: async_sessionmaker[AsyncSession],
) -> None:
    await wake.register_wake_token("user-1", "device-1", "token-a")
    await wake.register_wake_token("user-1", "device-1", "token-b")

    rows = await _rows(session_maker)
    assert len(rows) == 1
    assert rows[0].token == "token-b"


async def test_register_moves_a_token_off_another_device(
    session_maker: async_sessionmaker[AsyncSession],
) -> None:
    await wake.register_wake_token("user-1", "device-1", "token-a")
    await wake.register_wake_token("user-1", "device-2", "token-a")

    rows = await _rows(session_maker)
    assert len(rows) == 1
    assert rows[0].device_id == "device-2"


async def test_remove_deletes_only_that_device(
    session_maker: async_sessionmaker[AsyncSession],
) -> None:
    await wake.register_wake_token("user-1", "device-1", "token-a")
    await wake.register_wake_token("user-1", "device-2", "token-b")

    await wake.remove_wake_token("device-1")

    rows = await _rows(session_maker)
    assert [row.device_id for row in rows] == ["device-2"]


async def test_send_wake_is_false_without_firebase(
    session_maker: async_sessionmaker[AsyncSession],
) -> None:
    await wake.register_wake_token("user-1", "device-1", "token-a")

    with patch.object(fcm, "is_configured", return_value=False):
        assert await wake.send_wake("device-1") is False


async def test_send_wake_sends_the_registered_token(
    session_maker: async_sessionmaker[AsyncSession],
) -> None:
    await wake.register_wake_token("user-1", "device-1", "token-a")

    with (
        patch.object(fcm, "is_configured", return_value=True),
        patch.object(fcm, "send_wake", AsyncMock()) as send,
    ):
        assert await wake.send_wake("device-1") is True

    send.assert_awaited_once_with("token-a")


async def test_send_wake_is_false_when_delivery_fails(
    session_maker: async_sessionmaker[AsyncSession],
) -> None:
    await wake.register_wake_token("user-1", "device-1", "token-a")

    with (
        patch.object(fcm, "is_configured", return_value=True),
        patch.object(fcm, "send_wake", AsyncMock(side_effect=fcm.WakeDeliveryError("nope"))),
    ):
        assert await wake.send_wake("device-1") is False


async def test_wake_and_wait_returns_true_when_already_online() -> None:
    with (
        patch.object(wake, "is_online", AsyncMock(return_value=True)),
        patch.object(wake, "send_wake", AsyncMock()) as send,
    ):
        assert await wake.wake_and_wait("device-1", platform="android", timeout=0.01) is True

    send.assert_not_awaited()


async def test_wake_and_wait_never_wakes_a_desktop_device() -> None:
    with (
        patch.object(wake, "is_online", AsyncMock(return_value=False)),
        patch.object(wake, "send_wake", AsyncMock()) as send,
    ):
        assert await wake.wake_and_wait("device-1", platform="darwin", timeout=0.01) is False

    send.assert_not_awaited()


async def test_wake_and_wait_waits_for_presence_to_reappear() -> None:
    with (
        patch.object(wake, "is_online", AsyncMock(side_effect=[False, False, True])),
        patch.object(wake, "send_wake", AsyncMock(return_value=True)) as send,
        patch.object(wake, "DEVICE_WAKE_POLL_SECONDS", 0.001),
    ):
        assert await wake.wake_and_wait("device-1", platform="android", timeout=1.0) is True

    send.assert_awaited_once_with("device-1")


async def test_wake_and_wait_times_out_without_presence() -> None:
    with (
        patch.object(wake, "is_online", AsyncMock(return_value=False)),
        patch.object(wake, "send_wake", AsyncMock(return_value=True)),
        patch.object(wake, "DEVICE_WAKE_POLL_SECONDS", 0.001),
    ):
        assert await wake.wake_and_wait("device-1", platform="android", timeout=0.02) is False


async def test_wake_and_wait_skips_wait_when_wake_cannot_be_sent() -> None:
    with (
        patch.object(wake, "is_online", AsyncMock(return_value=False)),
        patch.object(wake, "send_wake", AsyncMock(return_value=False)),
    ):
        assert await wake.wake_and_wait("device-1", platform="android", timeout=5.0) is False


async def test_count_rows_helper_matches_unique_constraint(
    session_maker: async_sessionmaker[AsyncSession],
) -> None:
    """The unique token index is what makes the move-on-re-register delete necessary."""
    await wake.register_wake_token("user-1", "device-1", "token-a")
    async with session_maker() as session:
        count = (
            await session.execute(select(func.count()).select_from(DeviceWakeToken))
        ).scalar_one()
    assert count == 1
