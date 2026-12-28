"""Unit tests for the shared device-creation path (device_service._create_device).

Proves the per-user active-device cap fires identically from BOTH entry points
(self_pair_device and approve_pairing), and that the browser-approval path leaves
client NULL while self-pair stamps it. The Postgres session and Redis are the
only fakes — the real service logic runs.
"""

import asyncio
import contextlib
from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch
import uuid

import pytest
import time_machine

from app.constants.device_bridge import (
    DEVICE_PAIRING_PREFIX,
    MAX_ACTIVE_DEVICES_PER_USER,
    PAIRING_TTL_SECONDS,
)
from app.db.redis import get_cache, redis_cache
from app.db.tables.devices import Device
from app.models.device_models import DeviceStatus
from app.services.device import device_service
from app.services.refresh_credential import hash_refresh_token
from app.utils.errors import AppError
from tests.helpers import captured_wide_event, overlapping

pytestmark = pytest.mark.unit

_DB_SESSION = "app.services.device.device_service.get_db_session"
_USER = "507f1f77bcf86cd799439011"


class _FakeResult:
    def __init__(self, value: int) -> None:
        self._value = value

    def scalar_one(self) -> int:
        return self._value


class _FakeSession:
    def __init__(self, active_count: int) -> None:
        self._active_count = active_count
        self.added: list[object] = []

    async def execute(self, _stmt: object) -> _FakeResult:
        return _FakeResult(self._active_count)

    def add(self, obj: object) -> None:
        self.added.append(obj)

    async def commit(self) -> None:
        return None


def _fake_session_factory(session: _FakeSession):
    @contextlib.asynccontextmanager
    async def _cm():
        yield session

    return _cm


class TestSelfPairDevice:
    async def test_stamps_client_and_mints_matching_token(self) -> None:
        session = _FakeSession(active_count=0)
        with patch(_DB_SESSION, _fake_session_factory(session)):
            device_id, refresh_token = await device_service.self_pair_device(
                _USER, "My Mac", "macos", "desktop", "1.2.3"
            )

        assert len(session.added) == 1
        device = session.added[0]
        assert isinstance(device, Device)
        # The row is stamped from the exact call arguments, and its id is the
        # value returned to the caller — a real uuid, not str(None).
        assert device.id == device_id
        uuid.UUID(device_id)  # raises if _create_device returned str(None) or garbage
        assert device.user_id == _USER
        assert device.name == "My Mac"
        assert device.client == "desktop"
        assert device.platform == "macos"
        assert device.daemon_version == "1.2.3"
        assert device.status == DeviceStatus.ACTIVE
        # The returned plaintext token is exactly the credential stored (hashed).
        assert hash_refresh_token(refresh_token) == device.refresh_token_hash

    async def test_emits_self_pair_wide_event(self) -> None:
        session = _FakeSession(active_count=0)
        with patch(_DB_SESSION, _fake_session_factory(session)):
            async with captured_wide_event() as event:
                device_id, _ = await device_service.self_pair_device(
                    _USER, "My Mac", "macos", "desktop", "1.2.3"
                )
        # The operation, the device id, and the owning user are all pinned on the
        # wide event — mutating device_code=None, the operation string, or the
        # user id must break this.
        assert event["device"] == {"operation": "self_pair", "device_id": device_id}
        assert event["user"] == {"id": _USER}

    async def test_cap_rejects_self_pair(self) -> None:
        session = _FakeSession(active_count=MAX_ACTIVE_DEVICES_PER_USER)
        with patch(_DB_SESSION, _fake_session_factory(session)):
            with pytest.raises(AppError) as exc:
                await device_service.self_pair_device(_USER, "My Mac", "macos", "desktop", None)
        assert exc.value.status_code == 409
        assert session.added == []

    async def test_cap_error_carries_exact_user_facing_strings(self) -> None:
        # The 409 payload is user-facing copy; a blanked/case-swapped/XX-wrapped
        # string is a shipped bug, so assert every field verbatim.
        session = _FakeSession(active_count=MAX_ACTIVE_DEVICES_PER_USER)
        with patch(_DB_SESSION, _fake_session_factory(session)):
            with pytest.raises(AppError) as exc:
                await device_service.self_pair_device(_USER, "My Mac", "macos", "desktop", None)
        err = exc.value
        assert err.message == "Device limit reached"
        assert err.why == f"You already have {MAX_ACTIVE_DEVICES_PER_USER} active devices."
        assert err.fix == "Revoke a device you no longer use, then pair this one again."


class TestApprovePairingSharedCap:
    async def test_stamps_null_client(self) -> None:
        session = _FakeSession(active_count=0)
        pending = {
            "device_code": "dc",
            "name": "CLI box",
            "platform": "linux",
            "daemon_version": "0.1",
        }
        mock_set_cache = AsyncMock(return_value=True)
        mock_delete = AsyncMock(return_value={"device_code": "dc"})
        mock_lookup = AsyncMock(return_value=pending)
        with (
            patch(_DB_SESSION, _fake_session_factory(session)),
            patch.object(device_service, "lookup_pending_by_user_code", mock_lookup),
            patch.object(device_service, "set_cache", mock_set_cache),
            patch.object(device_service, "get_and_delete_cache", mock_delete),
        ):
            device_id, name = await device_service.approve_pairing(_USER, "gaia-7f3k")

        assert device_id
        assert name == "CLI box"
        assert len(session.added) == 1
        device = session.added[0]
        assert isinstance(device, Device)
        # The device carries the pending record's fields (pending.get key mutants)
        # and belongs to the approving user, not client-stamped (CLI keeps NULL).
        assert device.user_id == _USER
        assert device.name == "CLI box"
        assert device.platform == "linux"
        assert device.daemon_version == "0.1"
        assert device.client is None

        # The approved record is written back under the pending's OWN device_code
        # key (not None), so the daemon's poll finds it.
        assert mock_set_cache.call_count == 1
        key_arg, record_arg = mock_set_cache.call_args.args[0], mock_set_cache.call_args.args[1]
        assert key_arg == device_service._pairing_key("dc")
        assert record_arg["status"] == "approved"
        assert record_arg["device_id"] == device_id
        assert record_arg["refresh_token"]
        assert "device_code" not in record_arg
        # The spent user_code's reverse lookup is dropped so it can't be reused,
        # and the lookup is normalized to upper-case first.
        mock_delete.assert_awaited_once_with(device_service._user_code_key("GAIA-7F3K"))
        mock_lookup.assert_awaited_once_with("GAIA-7F3K")

    async def test_same_cap_rejects_approve_pairing(self) -> None:
        session = _FakeSession(active_count=MAX_ACTIVE_DEVICES_PER_USER)
        pending = {"device_code": "dc", "name": "CLI box", "platform": "linux"}
        with (
            patch(_DB_SESSION, _fake_session_factory(session)),
            patch.object(
                device_service, "lookup_pending_by_user_code", AsyncMock(return_value=pending)
            ),
            patch.object(device_service, "set_cache", AsyncMock(return_value=True)),
            patch.object(
                device_service,
                "get_and_delete_cache",
                AsyncMock(return_value={"device_code": "dc"}),
            ),
        ):
            with pytest.raises(AppError) as exc:
                await device_service.approve_pairing(_USER, "GAIA-7F3K")

        assert exc.value.status_code == 409
        assert session.added == []


@pytest.mark.usefixtures("fake_redis")
class TestPairingCodesAreSingleUse:
    @pytest.mark.regression
    async def test_two_approvals_racing_on_one_code_create_one_device(self) -> None:
        started = await device_service.start_pairing("CLI box", "linux", "0.1")
        session = _FakeSession(active_count=0)

        lookup = overlapping(device_service.lookup_pending_by_user_code)
        with (
            patch(_DB_SESSION, _fake_session_factory(session)),
            patch.object(device_service, "lookup_pending_by_user_code", lookup),
        ):
            results = await asyncio.gather(
                device_service.approve_pairing(_USER, started.user_code),
                device_service.approve_pairing(_USER, started.user_code),
                return_exceptions=True,
            )

        refused = [result for result in results if isinstance(result, BaseException)]
        assert [str(error) for error in refused] == ["Pairing code is invalid or expired"]
        assert isinstance(refused[0], device_service.PairingError)
        assert len(session.added) == 1

    async def test_a_code_refused_at_the_device_cap_still_works_once_there_is_room(self) -> None:
        with time_machine.travel(datetime(2026, 12, 22, 9, tzinfo=UTC), tick=False):
            await self._refuse_at_the_cap_then_approve()

    async def _refuse_at_the_cap_then_approve(self) -> None:
        started = await device_service.start_pairing("CLI box", "linux", "0.1")
        full = _FakeSession(active_count=MAX_ACTIVE_DEVICES_PER_USER)
        with patch(_DB_SESSION, _fake_session_factory(full)), pytest.raises(AppError):
            await device_service.approve_pairing(_USER, started.user_code)
        assert (await device_service.poll_pairing(started.device_code)).status == "pending"
        code_key = device_service._user_code_key(started.user_code)
        assert await redis_cache.client.ttl(code_key) == PAIRING_TTL_SECONDS

        with patch(_DB_SESSION, _fake_session_factory(_FakeSession(active_count=0))):
            device_id, _ = await device_service.approve_pairing(_USER, started.user_code)

        polled = await device_service.poll_pairing(started.device_code)
        assert (polled.status, polled.device_id) == ("approved", device_id)

    async def test_a_code_that_cannot_be_given_back_says_to_start_again(self) -> None:
        started = await device_service.start_pairing("CLI box", "linux", "0.1")
        full = _FakeSession(active_count=MAX_ACTIVE_DEVICES_PER_USER)

        with (
            patch(_DB_SESSION, _fake_session_factory(full)),
            patch.object(device_service, "set_cache", AsyncMock(return_value=False)),
            pytest.raises(
                device_service.PairingError,
                match=r"^Pairing could not finish\. Start pairing again\.$",
            ) as refused,
        ):
            await device_service.approve_pairing(_USER, started.user_code)

        assert isinstance(refused.value.__cause__, AppError)

    @pytest.mark.regression
    async def test_two_polls_racing_on_an_approved_pairing_hand_out_one_token(self) -> None:
        started = await device_service.start_pairing("CLI box", "linux", "0.1")
        with patch(_DB_SESSION, _fake_session_factory(_FakeSession(active_count=0))):
            await device_service.approve_pairing(_USER, started.user_code)

        with patch.object(device_service, "get_cache", overlapping(get_cache)):
            polls = await asyncio.gather(
                device_service.poll_pairing(started.device_code),
                device_service.poll_pairing(started.device_code),
            )

        assert sorted(poll.status for poll in polls) == ["approved", "expired"]
        assert sum(poll.refresh_token is not None for poll in polls) == 1


@pytest.mark.usefixtures("fake_redis")
class TestDescribePendingPairing:
    @pytest.mark.regression
    async def test_says_which_device_asked_and_when(self) -> None:
        asked_at = datetime(2026, 12, 22, 9, tzinfo=UTC)
        with time_machine.travel(asked_at, tick=False):
            started = await device_service.start_pairing("CLI box", "linux", "0.1")
            described = await device_service.describe_pending_pairing(
                f" {started.user_code.lower()} "
            )

        assert described.model_dump() == {
            "name": "CLI box",
            "platform": "linux",
            "requested_at": asked_at,
        }

    async def test_describing_a_device_leaves_its_code_usable(self) -> None:
        started = await device_service.start_pairing("CLI box", None, None)
        described = await device_service.describe_pending_pairing(started.user_code)
        assert described.platform is None

        with patch(_DB_SESSION, _fake_session_factory(_FakeSession(active_count=0))):
            _, name = await device_service.approve_pairing(_USER, started.user_code)

        assert name == "CLI box"

    async def test_an_approved_code_describes_nothing(self) -> None:
        started = await device_service.start_pairing("CLI box", "linux", "0.1")
        with patch(_DB_SESSION, _fake_session_factory(_FakeSession(active_count=0))):
            await device_service.approve_pairing(_USER, started.user_code)

        with pytest.raises(
            device_service.PairingError, match=r"^Pairing code is invalid or expired$"
        ):
            await device_service.describe_pending_pairing(started.user_code)

    async def test_a_code_stored_without_its_request_time_has_to_be_started_again(self) -> None:
        started = await device_service.start_pairing("CLI box", "linux", "0.1")
        key = f"{DEVICE_PAIRING_PREFIX}{started.device_code}"
        record = await get_cache(key)
        assert isinstance(record, dict)
        del record["requested_at"]
        await redis_cache.set(key, record)

        with pytest.raises(
            device_service.PairingError, match=r"^Pairing code is invalid or expired$"
        ):
            await device_service.describe_pending_pairing(started.user_code)
