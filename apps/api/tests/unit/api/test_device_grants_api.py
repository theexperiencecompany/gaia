"""Unit tests for the device grant routes (app/api/v1/endpoints/device.py).

The routes run for real; the seams one layer down (device lookup, grant store,
list reads) are patched. Grant analytics live in the grants service, not here.
"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
import pytest

from app.models.device import Device, DeviceStatus
from app.models.user_models import AuthenticatedUser
from app.services.device.device_service import OTP_SCREENSHOT_NOTE
from shared.py.device.capabilities import ALL_CAPABILITIES

pytestmark = pytest.mark.unit

BASE = "/api/v1/device"
_MODULE = "app.api.v1.endpoints.device"
_GET_DEVICE = f"{_MODULE}.get_active_device"
_GRANT = f"{_MODULE}.grant_capability"
_REVOKE = f"{_MODULE}.revoke_capability"
_CAPTURE = f"{_MODULE}.capture"

DEVICE_ID = "dev-1"
ANDROID_CAPABILITY = "sms.otp"
EVENT_CAPABILITY = "events.sms.received"


def _device(user_id: str, platform: str = "android", **overrides: object) -> Device:
    fields: dict[str, object] = {
        "id": DEVICE_ID,
        "user_id": user_id,
        "name": "Test Device",
        "platform": platform,
        "daemon_version": "0.1.0",
        "status": DeviceStatus.ACTIVE,
        "capability_status": None,
        "last_seen_at": None,
        "created_at": datetime(2026, 12, 1, tzinfo=UTC),
    }
    fields.update(overrides)
    return Device(**fields)


class TestListDevices:
    async def test_returns_capability_status_and_sorted_grants(
        self, client: AsyncClient, fake_user: AuthenticatedUser
    ) -> None:
        device = _device(
            fake_user.user_id,
            capability_status={"sms.otp": "ready", "calendar.read": "needs_setup:permission"},
        )
        with (
            patch(f"{_MODULE}.list_devices", AsyncMock(return_value=[device])),
            patch(f"{_MODULE}.online_device_ids", AsyncMock(return_value={DEVICE_ID})),
            patch(f"{_MODULE}.list_device_servers", AsyncMock(return_value={})),
            patch(
                f"{_MODULE}.list_grants_for_devices",
                AsyncMock(
                    return_value={DEVICE_ID: {"sms.otp", "calendar.read", "events.sms.received"}}
                ),
            ),
        ):
            resp = await client.get(f"{BASE}/list")

        assert resp.status_code == 200
        [body] = resp.json()["devices"]
        assert body["capability_status"] == {
            "sms.otp": "ready",
            "calendar.read": "needs_setup:permission",
        }
        assert body["grants"] == ["calendar.read", "events.sms.received", "sms.otp"]
        assert body["online"] is True

    async def test_a_device_with_no_grants_lists_an_empty_grant_set(
        self, client: AsyncClient, fake_user: AuthenticatedUser
    ) -> None:
        with (
            patch(
                f"{_MODULE}.list_devices",
                AsyncMock(return_value=[_device(fake_user.user_id)]),
            ),
            patch(f"{_MODULE}.online_device_ids", AsyncMock(return_value=set())),
            patch(f"{_MODULE}.list_device_servers", AsyncMock(return_value={})),
            patch(f"{_MODULE}.list_grants_for_devices", AsyncMock(return_value={})),
        ):
            resp = await client.get(f"{BASE}/list")

        assert resp.json()["devices"][0]["grants"] == []


class TestCapabilityCatalog:
    async def test_returns_the_full_catalog_and_the_otp_screenshot_note(
        self, client: AsyncClient
    ) -> None:
        resp = await client.get(f"{BASE}/capabilities")

        assert resp.status_code == 200
        body = resp.json()
        assert len(body["items"]) == len(ALL_CAPABILITIES)
        assert {item["key"] for item in body["items"]} == set(ALL_CAPABILITIES)
        assert body["otp_screenshot_note"] == OTP_SCREENSHOT_NOTE

    async def test_unauthenticated_returns_401(self, unauthed_client: AsyncClient) -> None:
        assert (await unauthed_client.get(f"{BASE}/capabilities")).status_code == 401


class TestGrantCapability:
    async def test_known_android_capability_is_granted(
        self, client: AsyncClient, fake_user: AuthenticatedUser
    ) -> None:
        with (
            patch(_GET_DEVICE, AsyncMock(return_value=_device(fake_user.user_id))),
            patch(_GRANT, AsyncMock(return_value=[ANDROID_CAPABILITY])) as grant,
            patch(_CAPTURE) as mock_capture,
        ):
            resp = await client.put(
                f"{BASE}/{DEVICE_ID}/grants", json={"capability": ANDROID_CAPABILITY}
            )

        assert resp.status_code == 200
        assert resp.json() == {
            "device_id": DEVICE_ID,
            "capability": ANDROID_CAPABILITY,
            "granted": True,
            "grants": [ANDROID_CAPABILITY],
        }
        grant.assert_awaited_once_with(fake_user.user_id, DEVICE_ID, ANDROID_CAPABILITY)
        # Grant analytics are emitted by the grants service, never by the route.
        mock_capture.assert_not_called()

    async def test_unknown_capability_on_android_is_400(
        self, client: AsyncClient, fake_user: AuthenticatedUser
    ) -> None:
        with (
            patch(_GET_DEVICE, AsyncMock(return_value=_device(fake_user.user_id))),
            patch(_GRANT, AsyncMock()) as grant,
        ):
            resp = await client.put(
                f"{BASE}/{DEVICE_ID}/grants", json={"capability": "not.a_real_capability"}
            )

        assert resp.status_code == 400
        assert resp.json()["code"] == "device_capability_unknown"
        grant.assert_not_awaited()

    async def test_device_owned_by_someone_else_is_404(
        self, client: AsyncClient, fake_user_2: AuthenticatedUser
    ) -> None:
        with (
            patch(_GET_DEVICE, AsyncMock(return_value=_device(fake_user_2.user_id))),
            patch(_GRANT, AsyncMock()) as grant,
        ):
            resp = await client.put(
                f"{BASE}/{DEVICE_ID}/grants", json={"capability": ANDROID_CAPABILITY}
            )

        assert resp.status_code == 404
        grant.assert_not_awaited()

    async def test_missing_or_revoked_device_is_404(self, client: AsyncClient) -> None:
        with patch(_GET_DEVICE, AsyncMock(return_value=None)):
            resp = await client.put(
                f"{BASE}/{DEVICE_ID}/grants", json={"capability": ANDROID_CAPABILITY}
            )

        assert resp.status_code == 404

    @pytest.mark.parametrize("capability", ["shell", "read_file"])
    async def test_desktop_device_grants_its_own_tool_names(
        self, client: AsyncClient, fake_user: AuthenticatedUser, capability: str
    ) -> None:
        with (
            patch(_GET_DEVICE, AsyncMock(return_value=_device(fake_user.user_id, "darwin"))),
            patch(_GRANT, AsyncMock(return_value=[capability])) as grant,
        ):
            resp = await client.put(f"{BASE}/{DEVICE_ID}/grants", json={"capability": capability})

        assert resp.status_code == 200
        assert resp.json()["grants"] == [capability]
        grant.assert_awaited_once_with(fake_user.user_id, DEVICE_ID, capability)

    async def test_malformed_capability_is_422(
        self, client: AsyncClient, fake_user: AuthenticatedUser
    ) -> None:
        with patch(_GET_DEVICE, AsyncMock(return_value=_device(fake_user.user_id, "darwin"))):
            resp = await client.put(f"{BASE}/{DEVICE_ID}/grants", json={"capability": ""})

        assert resp.status_code == 422


class TestRevokeCapability:
    @pytest.mark.parametrize("capability", [ANDROID_CAPABILITY, EVENT_CAPABILITY])
    async def test_dotted_capability_names_resolve_through_the_path_param(
        self, client: AsyncClient, fake_user: AuthenticatedUser, capability: str
    ) -> None:
        with (
            patch(_GET_DEVICE, AsyncMock(return_value=_device(fake_user.user_id))),
            patch(_REVOKE, AsyncMock(return_value=[])) as revoke,
            patch(_CAPTURE) as mock_capture,
        ):
            resp = await client.delete(f"{BASE}/{DEVICE_ID}/grants/{capability}")

        assert resp.status_code == 200
        assert resp.json() == {
            "device_id": DEVICE_ID,
            "capability": capability,
            "granted": False,
            "grants": [],
        }
        revoke.assert_awaited_once_with(fake_user.user_id, DEVICE_ID, capability)
        mock_capture.assert_not_called()

    async def test_unknown_capability_on_android_is_400(
        self, client: AsyncClient, fake_user: AuthenticatedUser
    ) -> None:
        with (
            patch(_GET_DEVICE, AsyncMock(return_value=_device(fake_user.user_id))),
            patch(_REVOKE, AsyncMock()) as revoke,
        ):
            resp = await client.delete(f"{BASE}/{DEVICE_ID}/grants/bogus.capability")

        assert resp.status_code == 400
        revoke.assert_not_awaited()

    async def test_desktop_device_revokes_a_server_tool_name(
        self, client: AsyncClient, fake_user: AuthenticatedUser
    ) -> None:
        with (
            patch(_GET_DEVICE, AsyncMock(return_value=_device(fake_user.user_id, "linux"))),
            patch(_REVOKE, AsyncMock(return_value=[])) as revoke,
        ):
            resp = await client.delete(f"{BASE}/{DEVICE_ID}/grants/Read-File:v2")

        assert resp.status_code == 200
        revoke.assert_awaited_once_with(fake_user.user_id, DEVICE_ID, "Read-File:v2")

    async def test_desktop_device_rejects_a_malformed_capability(
        self, client: AsyncClient, fake_user: AuthenticatedUser
    ) -> None:
        with (
            patch(_GET_DEVICE, AsyncMock(return_value=_device(fake_user.user_id, "linux"))),
            patch(_REVOKE, AsyncMock()) as revoke,
        ):
            resp = await client.delete(f"{BASE}/{DEVICE_ID}/grants/{'a' * 129}")

        assert resp.status_code == 400
        revoke.assert_not_awaited()

    async def test_device_owned_by_someone_else_is_404(
        self, client: AsyncClient, fake_user_2: AuthenticatedUser
    ) -> None:
        with (
            patch(_GET_DEVICE, AsyncMock(return_value=_device(fake_user_2.user_id))),
            patch(_REVOKE, AsyncMock()) as revoke,
        ):
            resp = await client.delete(f"{BASE}/{DEVICE_ID}/grants/{ANDROID_CAPABILITY}")

        assert resp.status_code == 404
        revoke.assert_not_awaited()
