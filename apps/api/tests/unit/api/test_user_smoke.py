"""
Tests for user endpoints (/api/v1/user/*).

Covers:
- GET /me — retrieve authenticated user
- PATCH /me — update profile (name + picture)
- PATCH /name — update name only
- PATCH /timezone — update timezone
- POST /logout — logout (cookie-based)
"""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
import pytest

from app.models.user_models import (
    OnboardingPreferences,
    OnboardingStatusResponse,
    UserDocument,
)
from tests.conftest import FAKE_USER
from tests.helpers import last_await


class TestGetMe:
    """GET /api/v1/user/me."""

    async def test_returns_current_user(self, client: AsyncClient):
        # Must be the real return type. A bare dict silently passed while the field
        # was dict[str, Any]; it can never validate as OnboardingStatusResponse, so
        # this asserted a shape get_user_onboarding_status cannot produce.
        with (
            patch("app.api.v1.endpoints.user.get_mascot", AsyncMock(return_value=None)),
            patch(
                "app.api.v1.endpoints.user.get_user_onboarding_status",
                new_callable=AsyncMock,
                return_value=OnboardingStatusResponse(
                    completed=True,
                    completed_at=None,
                    phase="done",
                    preferences=OnboardingPreferences(),
                    first_message_conversation_id=None,
                ),
            ),
        ):
            resp = await client.get("/api/v1/user/me")

        assert resp.status_code == 200
        body = resp.json()
        assert body["user_id"] == FAKE_USER.user_id
        assert body["email"] == FAKE_USER.email
        assert "onboarding" in body

    async def test_requires_auth(self, unauthed_client: AsyncClient):
        resp = await unauthed_client.get("/api/v1/user/me")
        assert resp.status_code == 401


class TestUpdateName:
    """PATCH /api/v1/user/name."""

    async def test_update_name_success(self, client: AsyncClient):
        mock_result = {**FAKE_USER.model_dump(), "name": "New Name"}
        with patch(
            "app.api.v1.endpoints.user.update_user_profile",
            new_callable=AsyncMock,
            return_value=mock_result,
        ):
            resp = await client.patch(
                "/api/v1/user/name",
                data={"name": "New Name"},
            )

        assert resp.status_code == 200
        assert resp.json()["name"] == "New Name"

    async def test_update_name_requires_auth(self, unauthed_client: AsyncClient):
        resp = await unauthed_client.patch(
            "/api/v1/user/name",
            data={"name": "Hacker"},
        )
        assert resp.status_code == 401


class TestUpdateTimezone:
    """PATCH /api/v1/user/timezone."""

    @pytest.fixture(autouse=True)
    def resync(self) -> Iterator[AsyncMock]:
        with patch("app.services.user_timezone.resync_briefing_schedules", AsyncMock()) as mock:
            yield mock

    @pytest.fixture(autouse=True)
    def follow(self) -> Iterator[AsyncMock]:
        with patch("app.services.user_timezone.follow_the_user", AsyncMock()) as mock:
            yield mock

    async def test_valid_timezone(
        self, client: AsyncClient, resync: AsyncMock, follow: AsyncMock
    ) -> None:
        updated = UserDocument.model_validate(
            {
                "id": FAKE_USER.user_id,
                "email": FAKE_USER.email,
                "timezone": "America/New_York",
            }
        )
        with patch("app.services.user_timezone.user_repository") as mock_repo:
            mock_repo.update = AsyncMock(return_value=updated)
            resp = await client.patch(
                "/api/v1/user/timezone",
                data={"timezone": "America/New_York"},
            )

        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert body["timezone"] == "America/New_York"
        # The write must go through the users repository, scoped to the caller.
        mock_repo.update.assert_awaited_once()
        user_id, update = last_await(mock_repo.update).args
        assert user_id == FAKE_USER.user_id
        assert update.timezone == "America/New_York"
        # The briefs move onto the new clock with it.
        resync.assert_awaited_once_with(updated, has_moved=True)
        assert last_await(follow).args[:2] == (FAKE_USER.user_id, "America/New_York")

    async def test_unknown_user_returns_404(self, client: AsyncClient, resync: AsyncMock):
        with patch("app.services.user_timezone.user_repository") as mock_repo:
            mock_repo.update = AsyncMock(return_value=None)
            resp = await client.patch(
                "/api/v1/user/timezone",
                data={"timezone": "America/New_York"},
            )

        assert resp.status_code == 404
        resync.assert_not_awaited()

    async def test_invalid_timezone(self, client: AsyncClient):
        resp = await client.patch(
            "/api/v1/user/timezone",
            data={"timezone": "Not/A/Timezone"},
        )
        assert resp.status_code == 400
        assert "Invalid timezone" in resp.json()["message"]


class TestLogout:
    """POST /api/v1/user/logout."""

    async def test_logout_without_session_cookie(self, client: AsyncClient):
        resp = await client.post("/api/v1/user/logout")
        assert resp.status_code == 401
        assert "No active session" in resp.json()["message"]
