"""The connected-apps routes' HTTP contract; the services behind them run in their own suites."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
import pytest

from app.models.connected_app_models import (
    ConnectedAppAccess,
    ConnectedAppGrantDocument,
    ConnectedAppScope,
)
from app.services.connected_apps.clients import client_identity
from app.services.connected_apps.consent import (
    AccessNotOffered,
    ConsentPrompt,
    ConsentRequestExpired,
)
from app.services.connected_apps.grants import GrantedApp
from tests.conftest import FAKE_USER
from tests.connected_app_fakes import client_row
from tests.helpers import captured_wide_event

pytestmark = pytest.mark.unit

BASE = "/api/v1/connected-apps"
_ENDPOINT = "app.api.v1.endpoints.connected_apps"
CIMD_CLIENT = "https://claude.ai/.well-known/oauth-client"
NOW = datetime(2026, 12, 7, 12, 0, tzinfo=UTC)
GRANT_ID = "6812f0b3c9a14e2b7d5a9100"

CLAUDE = client_row(
    CIMD_CLIENT,
    client_name="Claude",
    logo_uri="https://claude.ai/logo.png",
    redirect_uris=["https://claude.ai/api/mcp/auth_callback"],
)
USER = {"id": FAKE_USER.user_id}
CLAUDE_IDENTITY = {
    "name": "Claude",
    "identity_host": "claude.ai",
    "verified": True,
    "logo_uri": "https://claude.ai/logo.png",
    "redirect_host": "claude.ai",
}


def _grant(scopes: list[ConnectedAppScope]) -> GrantedApp:
    grant = ConnectedAppGrantDocument(
        id=GRANT_ID,
        user_id=FAKE_USER.user_id,
        client_id=CIMD_CLIENT,
        scopes=scopes,
        created_at=NOW,
        last_seen_at=NOW,
    )
    return GrantedApp(grant=grant, client=CLAUDE)


class TestConsentPrompt:
    async def test_it_describes_the_app_and_the_request(self, client: AsyncClient) -> None:
        prompt = ConsentPrompt(
            client_id=CLAUDE.client_id,
            identity=client_identity(CLAUDE),
            offered=ConnectedAppAccess.READ_WRITE,
            current_access=ConnectedAppAccess.READ,
            requires_upgrade=False,
        )
        levels = {
            ConnectedAppAccess.READ: ["Your todos", "Your GAIA plan"],
            ConnectedAppAccess.READ_WRITE: ["Your todos", "Your GAIA settings"],
        }
        with (
            patch(f"{_ENDPOINT}.consent.consent_prompt", AsyncMock(return_value=prompt)) as read,
            patch(
                f"{_ENDPOINT}.access_level_categories", AsyncMock(return_value=levels)
            ) as categories,
        ):
            async with captured_wide_event() as live:
                response = await client.get(f"{BASE}/consent/req-1")
                event = dict(live)

        assert response.status_code == 200
        assert response.json() == {
            "app": CLAUDE_IDENTITY,
            "offered": "read_write",
            "current_access": "read",
            "requires_upgrade": False,
            "access_levels": [
                {"access": "read", "allows": ["Your todos", "Your GAIA plan"]},
                {"access": "read_write", "allows": ["Your todos", "Your GAIA settings"]},
            ],
        }
        read.assert_awaited_once_with("req-1", FAKE_USER.user_id)
        categories.assert_awaited_once_with(FAKE_USER.user_id)
        assert event["connected_app"] == {"operation": "consent_prompt", "client_id": CIMD_CLIENT}
        assert event["user"] == USER

    async def test_an_expired_request_is_gone(self, client: AsyncClient) -> None:
        with patch(
            f"{_ENDPOINT}.consent.consent_prompt", AsyncMock(side_effect=ConsentRequestExpired)
        ):
            response = await client.get(f"{BASE}/consent/req-1")

        assert response.status_code == 410
        body = response.json()
        assert body["code"] == "consent_request_expired"
        assert body["message"] == "This connection request has expired"
        assert body["fix"] == "Go back to the app and connect again"

    async def test_a_visitor_with_no_session_is_refused(self, unauthed_client: AsyncClient) -> None:
        response = await unauthed_client.get(f"{BASE}/consent/req-1")

        assert response.status_code == 401


class TestDecisions:
    async def test_declining_hands_back_the_apps_redirect(self, client: AsyncClient) -> None:
        with patch(
            f"{_ENDPOINT}.consent.decline",
            AsyncMock(return_value="https://claude.ai/cb?error=access_denied"),
        ) as decline:
            async with captured_wide_event() as live:
                response = await client.post(f"{BASE}/consent/req-1/decline")
                event = dict(live)

        assert response.status_code == 200
        assert response.json() == {"redirect_url": "https://claude.ai/cb?error=access_denied"}
        decline.assert_awaited_once_with("req-1", FAKE_USER.user_id)
        assert event["connected_app"] == {"operation": "consent_decline"}
        assert event["user"] == USER

    async def test_approving_hands_back_the_apps_redirect(self, client: AsyncClient) -> None:
        with patch(
            f"{_ENDPOINT}.consent.approve", AsyncMock(return_value="https://claude.ai/cb?code=c")
        ) as approve:
            async with captured_wide_event() as live:
                response = await client.post(
                    f"{BASE}/approve", json={"request_id": "req-1", "access": "read"}
                )
                event = dict(live)

        assert response.status_code == 200
        assert response.json() == {"redirect_url": "https://claude.ai/cb?code=c"}
        approve.assert_awaited_once_with("req-1", FAKE_USER.user_id, ConnectedAppAccess.READ)
        assert event["connected_app"] == {"operation": "consent_approve", "access": "read"}
        assert event["user"] == USER

    async def test_approving_more_than_the_app_asked_for_is_refused(
        self, client: AsyncClient
    ) -> None:
        with patch(f"{_ENDPOINT}.consent.approve", AsyncMock(side_effect=AccessNotOffered)):
            response = await client.post(
                f"{BASE}/approve", json={"request_id": "req-1", "access": "read_write"}
            )

        assert response.status_code == 422
        assert response.json()["code"] == "access_not_offered"
        assert response.json()["message"] == "The app did not ask for that much access"

    async def test_an_unknown_access_value_never_reaches_the_service(
        self, client: AsyncClient
    ) -> None:
        with patch(f"{_ENDPOINT}.consent.approve", AsyncMock()) as approve:
            response = await client.post(
                f"{BASE}/approve", json={"request_id": "req-1", "access": "admin"}
            )

        assert response.status_code == 422
        approve.assert_not_awaited()


class TestGrants:
    async def test_the_list_shows_each_app_with_its_access_and_dates(
        self, client: AsyncClient
    ) -> None:
        listed = [_grant([ConnectedAppScope.READ, ConnectedAppScope.WRITE])]
        with patch(
            f"{_ENDPOINT}.grants.list_connected_apps", AsyncMock(return_value=listed)
        ) as list_apps:
            async with captured_wide_event() as live:
                response = await client.get(f"{BASE}/grants")
                event = dict(live)

        assert response.status_code == 200
        assert response.json() == {
            "apps": [
                {
                    "grant_id": GRANT_ID,
                    "app": CLAUDE_IDENTITY,
                    "access": "read_write",
                    "connected_at": "2026-12-07T12:00:00Z",
                    "last_used_at": "2026-12-07T12:00:00Z",
                }
            ]
        }
        list_apps.assert_awaited_once_with(FAKE_USER.user_id)
        assert event["connected_app"] == {"operation": "list", "count": 1}
        assert event["user"] == USER

    async def test_narrowing_returns_the_read_only_app(self, client: AsyncClient) -> None:
        with patch(
            f"{_ENDPOINT}.grants.narrow_to_read",
            AsyncMock(return_value=_grant([ConnectedAppScope.READ])),
        ) as narrow:
            async with captured_wide_event() as live:
                response = await client.patch(f"{BASE}/grants/{GRANT_ID}", json={"access": "read"})
                event = dict(live)

        assert response.status_code == 200
        assert response.json()["access"] == "read"
        narrow.assert_awaited_once_with(FAKE_USER.user_id, GRANT_ID)
        assert event["connected_app"] == {
            "operation": "narrow",
            "grant_id": GRANT_ID,
            "access": "read",
        }
        assert event["user"] == USER

    async def test_widening_is_not_a_request_the_api_accepts(self, client: AsyncClient) -> None:
        with patch(f"{_ENDPOINT}.grants.narrow_to_read", AsyncMock()) as narrow:
            response = await client.patch(
                f"{BASE}/grants/{GRANT_ID}", json={"access": "read_write"}
            )

        assert response.status_code == 422
        narrow.assert_not_awaited()

    async def test_narrowing_a_grant_that_is_not_the_users_is_not_found(
        self, client: AsyncClient
    ) -> None:
        with patch(f"{_ENDPOINT}.grants.narrow_to_read", AsyncMock(return_value=None)):
            response = await client.patch(f"{BASE}/grants/theirs", json={"access": "read"})

        assert response.status_code == 404
        assert response.json()["code"] == "connected_app_not_found"
        assert response.json()["message"] == "No such connected app"

    async def test_disconnecting_answers_with_nothing(self, client: AsyncClient) -> None:
        with patch(f"{_ENDPOINT}.grants.revoke_grant", AsyncMock(return_value=True)) as revoke:
            async with captured_wide_event() as live:
                response = await client.delete(f"{BASE}/grants/{GRANT_ID}")
                event = dict(live)

        assert response.status_code == 204
        assert response.content == b""
        revoke.assert_awaited_once_with(FAKE_USER.user_id, GRANT_ID)
        assert event["connected_app"] == {"operation": "disconnect", "grant_id": GRANT_ID}
        assert event["user"] == USER

    async def test_disconnecting_a_grant_that_is_not_live_is_not_found(
        self, client: AsyncClient
    ) -> None:
        with patch(f"{_ENDPOINT}.grants.revoke_grant", AsyncMock(return_value=False)):
            response = await client.delete(f"{BASE}/grants/gone")

        assert response.status_code == 404
