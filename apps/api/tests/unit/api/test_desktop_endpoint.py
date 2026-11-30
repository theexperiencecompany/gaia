"""Unit tests for the desktop tool-result bridge endpoint (POST /api/v1/desktop/tool-result)."""

from unittest.mock import AsyncMock, patch

from httpx import AsyncClient

from app.schemas.desktop_schemas import (
    DesktopReleaseAsset,
    DesktopReleaseResponse,
    DesktopReleaseUnavailable,
    DesktopReleaseUnavailableReason,
)
from tests.conftest import FAKE_USER

_MOD = "app.api.v1.endpoints.desktop"


class TestDesktopToolResult:
    async def test_result_is_relayed_for_the_calling_user(self, client: AsyncClient) -> None:
        with (
            patch(f"{_MOD}.relay_desktop_result", new_callable=AsyncMock) as mock_relay,
            patch(f"{_MOD}.log") as mock_log,
        ):
            resp = await client.post(
                "/api/v1/desktop/tool-result",
                json={"request_id": "req-1", "ok": False, "error": "denied"},
            )

        assert resp.status_code == 200
        assert resp.json() == {"success": True}
        mock_relay.assert_awaited_once_with(
            request_id="req-1",
            user_id=FAKE_USER.user_id,
            ok=False,
            data=None,
            error="denied",
        )
        mock_log.set.assert_any_call(
            user={"id": FAKE_USER.user_id},
            desktop_tool={"request_id": "req-1", "ok": False},
        )


class TestLatestDesktopRelease:
    async def test_an_available_release_is_returned_and_logged_with_its_asset_count(
        self, client: AsyncClient
    ) -> None:
        release = DesktopReleaseResponse(
            tag="desktop-v1.2.3",
            html_url="https://github.com/x/releases/desktop-v1.2.3",
            assets=[
                DesktopReleaseAsset(name="GAIA.dmg", download_url="https://x/GAIA.dmg", size=1)
            ],
        )
        with (
            patch(f"{_MOD}.get_latest_desktop_release", new_callable=AsyncMock) as mock_lookup,
            patch(f"{_MOD}.log") as mock_log,
        ):
            mock_lookup.return_value = release
            resp = await client.get("/api/v1/desktop/releases/latest")

        assert resp.status_code == 200
        assert resp.json()["status"] == "available"
        assert resp.json()["tag"] == "desktop-v1.2.3"
        mock_log.set.assert_any_call(desktop_release={"tag": "desktop-v1.2.3", "asset_count": 1})

    async def test_an_unavailable_release_says_why_and_is_logged_with_its_reason(
        self, client: AsyncClient
    ) -> None:
        unavailable = DesktopReleaseUnavailable(
            reason=DesktopReleaseUnavailableReason.GITHUB_UNREACHABLE
        )
        with (
            patch(f"{_MOD}.get_latest_desktop_release", new_callable=AsyncMock) as mock_lookup,
            patch(f"{_MOD}.log") as mock_log,
        ):
            mock_lookup.return_value = unavailable
            resp = await client.get("/api/v1/desktop/releases/latest")

        assert resp.status_code == 200
        assert resp.json() == {"status": "unavailable", "reason": "github_unreachable"}
        mock_log.set.assert_any_call(desktop_release={"unavailable": "github_unreachable"})
