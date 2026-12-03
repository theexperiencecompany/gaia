"""Unit tests for device capability grants and the desktop backfill.

The Postgres session is a real in-memory SQLite database, so default-deny, the
idempotent grant, the revoke and the backfill run as SQL. The bridge socket and
analytics are faked at their seams.
"""

from collections.abc import AsyncIterator, Iterator
import contextlib
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.constants.device_bridge import CAPABILITY_SHELL, FRAME_EVENTS_SUBSCRIBE
from app.db.postgresql import Base
from app.models.device import Device, DeviceGrant, DeviceMCPServer
from app.models.integration_models import StoredIntegrationTool
from app.services.device import grants
from scripts import backfill_device_grants
from shared.py.analytics.catalog.devices import DeviceCapabilityGranted, DeviceCapabilityRevoked

pytestmark = pytest.mark.unit

USER = "507f1f77bcf86cd799439011"
_GRANTS = "app.services.device.grants"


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
                c, tables=[Device.__table__, DeviceGrant.__table__, DeviceMCPServer.__table__]
            )
        )
    maker = async_sessionmaker(engine, expire_on_commit=False)

    @contextlib.asynccontextmanager
    async def _cm() -> AsyncIterator[AsyncSession]:
        async with maker() as session:
            yield session

    with (
        patch(f"{_GRANTS}.get_db_session", _cm),
        patch("scripts.backfill_device_grants.get_db_session", _cm),
    ):
        yield maker
    await engine.dispose()


@pytest.fixture
def capture() -> Iterator[MagicMock]:
    with patch(f"{_GRANTS}.capture") as mock:
        yield mock


@pytest.fixture
def send_down() -> Iterator[AsyncMock]:
    with patch(f"{_GRANTS}.send_down", new=AsyncMock()) as mock:
        yield mock


async def _add_device(
    maker: async_sessionmaker[AsyncSession], device_id: str, platform: str | None
) -> None:
    async with maker() as session:
        session.add(
            Device(
                id=device_id,
                user_id=USER,
                name=device_id,
                platform=platform,
                refresh_token_hash="h",
            )
        )
        await session.commit()


async def test_every_capability_is_denied_by_default(session_maker, send_down) -> None:
    await _add_device(session_maker, "d1", "android")

    assert await grants.list_device_grants("d1") == set()
    assert await grants.has_device_grant("d1", "sms_read") is False


async def test_grant_allows_and_is_idempotent(session_maker, capture, send_down) -> None:
    await _add_device(session_maker, "d1", "android")

    first = await grants.grant_capability(USER, "d1", "sms_read")
    second = await grants.grant_capability(USER, "d1", "sms_read")

    assert first == second == ["sms_read"]
    assert await grants.has_device_grant("d1", "sms_read") is True
    capture.assert_called_once()


async def test_a_grant_is_per_device(session_maker, send_down) -> None:
    await _add_device(session_maker, "d1", "android")
    await _add_device(session_maker, "d2", "android")

    await grants.grant_capability(USER, "d1", "sms_read")

    assert await grants.has_device_grant("d2", "sms_read") is False


async def test_revoke_denies_again_and_emits_once(session_maker, capture, send_down) -> None:
    await _add_device(session_maker, "d1", "android")
    await grants.grant_capability(USER, "d1", "sms_read")
    capture.reset_mock()

    remaining = await grants.revoke_capability(USER, "d1", "sms_read")
    await grants.revoke_capability(USER, "d1", "sms_read")

    assert remaining == []
    assert await grants.has_device_grant("d1", "sms_read") is False
    capture.assert_called_once()
    assert isinstance(capture.call_args.args[1], DeviceCapabilityRevoked)


async def test_grant_emits_the_catalog_event(session_maker, capture, send_down) -> None:
    await _add_device(session_maker, "d1", "android")

    await grants.grant_capability(USER, "d1", "sms_read")

    event = capture.call_args.args[1]
    assert isinstance(event, DeviceCapabilityGranted)
    assert (event.capability, event.platform) == ("sms_read", "android")


async def test_android_rejects_an_unknown_capability(session_maker, capture, send_down) -> None:
    await _add_device(session_maker, "d1", "android")

    with pytest.raises(ValueError, match="Unknown capability"):
        await grants.grant_capability(USER, "d1", "not_a_real_tool")

    assert await grants.list_device_grants("d1") == set()
    capture.assert_not_called()


async def test_desktop_accepts_a_server_defined_tool_name(
    session_maker, capture, send_down
) -> None:
    await _add_device(session_maker, "d1", "darwin")

    assert await grants.grant_capability(USER, "d1", "read_file") == ["read_file"]


async def test_grant_for_a_device_the_user_does_not_own_is_refused(
    session_maker, capture, send_down
) -> None:
    await _add_device(session_maker, "d1", "android")

    with pytest.raises(ValueError, match="Device not found"):
        await grants.grant_capability("someone-else", "d1", "sms_read")


async def test_subscribed_event_types_are_the_granted_events(session_maker, send_down) -> None:
    await _add_device(session_maker, "d1", "android")
    await grants.grant_capability(USER, "d1", "events.sms.received")
    await grants.grant_capability(USER, "d1", "events.screen.on")
    await grants.grant_capability(USER, "d1", "sms_read")

    assert await grants.subscribed_event_types("d1") == ["screen.on", "sms.received"]


async def test_event_grant_and_revoke_push_the_subscription_list(session_maker, send_down) -> None:
    await _add_device(session_maker, "d1", "android")

    await grants.grant_capability(USER, "d1", "events.sms.received")
    send_down.assert_awaited_once_with(
        "d1", {"t": FRAME_EVENTS_SUBSCRIBE, "types": ["sms.received"]}
    )

    send_down.reset_mock()
    await grants.revoke_capability(USER, "d1", "events.sms.received")
    send_down.assert_awaited_once_with("d1", {"t": FRAME_EVENTS_SUBSCRIBE, "types": []})


async def test_a_tool_grant_pushes_no_subscription_list(session_maker, send_down) -> None:
    await _add_device(session_maker, "d1", "android")

    await grants.grant_capability(USER, "d1", "sms_read")

    send_down.assert_not_awaited()


async def test_a_failed_push_is_logged_and_does_not_fail_the_grant(
    session_maker, capture, send_down
) -> None:
    await _add_device(session_maker, "d1", "android")
    send_down.side_effect = RuntimeError("Device bridge unavailable (no Redis connection)")

    result = await grants.grant_capability(USER, "d1", "events.sms.received")

    assert result == ["events.sms.received"]


async def test_backfill_grants_shell_and_every_stored_tool_to_desktop_only(
    session_maker, capture, send_down
) -> None:
    await _add_device(session_maker, "desk", "darwin")
    await _add_device(session_maker, "phone", "android")
    async with session_maker() as session:
        session.add_all(
            [
                DeviceMCPServer(
                    device_id="desk",
                    user_id=USER,
                    integration_id="int-desk",
                    server_key="filesystem",
                    display_name="fs",
                ),
                DeviceMCPServer(
                    device_id="phone",
                    user_id=USER,
                    integration_id="int-phone",
                    server_key="android",
                    display_name="phone",
                ),
            ]
        )
        await session.commit()
    stored = {
        "int-desk": [StoredIntegrationTool(name="read_file"), StoredIntegrationTool(name="ls")],
        "int-phone": [StoredIntegrationTool(name="sms_read")],
    }

    with patch(
        "scripts.backfill_device_grants.integration_repository.get_tools",
        new=AsyncMock(side_effect=lambda integration_id: stored[integration_id]),
    ):
        dry_run = await backfill_device_grants.backfill(apply=False)
        assert await grants.list_device_grants("desk") == set()
        added = await backfill_device_grants.backfill(apply=True)
        again = await backfill_device_grants.backfill(apply=True)

    assert dry_run == 3
    assert added == 3
    assert again == 0
    assert await grants.list_device_grants("desk") == {CAPABILITY_SHELL, "read_file", "ls"}
    assert await grants.list_device_grants("phone") == set()
    capture.assert_not_called()


async def test_new_tools_are_auto_granted_on_a_desktop_without_events(
    session_maker, capture, send_down
) -> None:
    await _add_device(session_maker, "desk", "darwin")

    await grants.auto_grant_new_device_tools(USER, "desk", {"read_file", "ls"})

    assert await grants.list_device_grants("desk") == {"read_file", "ls"}
    capture.assert_not_called()


async def test_new_tools_are_never_auto_granted_on_android(
    session_maker, capture, send_down
) -> None:
    await _add_device(session_maker, "phone", "android")

    await grants.auto_grant_new_device_tools(USER, "phone", {"sms_read"})

    assert await grants.list_device_grants("phone") == set()
