"""Unit tests for user API endpoints.

Tests the user endpoints with mocked service layer to verify
routing, status codes, response bodies, auth, and validation.
"""

import asyncio
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from typing import get_type_hints
from unittest.mock import AsyncMock, MagicMock, patch

from httpx import AsyncClient
import pytest

from app.api.v1.endpoints.user import get_me
from app.config.settings import settings
from app.config.workos import workos_signing_keys
from app.constants.auth import SESSION_HINT_COOKIE
from app.constants.mascot import MascotEyeStyle, MascotSkin
from app.models.briefing_state_models import BriefingStateDocument
from app.models.mascot_models import Mascot
from app.models.quiet_hours_models import QuietHours
from app.models.user_models import (
    AuthenticatedUser,
    AuthenticatedUserResponse,
    Impersonator,
    OnboardingPreferences,
    OnboardingStatusResponse,
    OnboardingSubdocument,
    ProfilePictureUpload,
    UserDocument,
)
from app.services.onboarding.onboarding_service import get_user_onboarding_status
from shared.py.analytics import UserId
from shared.py.analytics.catalog.auth import UserLoggedOut
from shared.py.analytics.catalog.settings import ProfileUpdated, SettingsQuietHoursUpdated
from tests.conftest import FAKE_USER
from tests.helpers import captured_wide_event, last_await, session_cookie_morsel

USER_BASE = "/api/v1/user"
FAKE_USER_ID = "507f1f77bcf86cd799439011"

FAKE_USER_UPDATE = {
    "user_id": "507f1f77bcf86cd799439011",
    "name": "Updated User",
    "email": "test@example.com",
    "picture": None,
}

ONBOARDING_STATUS = OnboardingStatusResponse(
    completed=True,
    completed_at=None,
    phase=None,
    preferences=OnboardingPreferences(),
    first_message_conversation_id=None,
)


# ---------------------------------------------------------------------------
# /user/quiet-hours
# ---------------------------------------------------------------------------


class TestQuietHours:
    """GET and PATCH /api/v1/user/quiet-hours."""

    async def test_a_user_who_never_set_them_reads_the_default(self, client: AsyncClient):
        with patch(
            "app.services.quiet_hours.user_repository.get",
            AsyncMock(return_value=UserDocument(email="user@example.com", id=FAKE_USER_ID)),
        ):
            response = await client.get(f"{USER_BASE}/quiet-hours")

        assert response.status_code == 200
        assert response.json() == {"enabled": True, "start_hour": 22, "end_hour": 8}

    async def test_a_user_reads_the_hours_they_saved_on_a_logged_read(self, client: AsyncClient):
        saved = QuietHours(enabled=False, start_hour=1, end_hour=6)
        with patch(
            "app.services.quiet_hours.user_repository.get",
            AsyncMock(
                return_value=UserDocument(
                    email="user@example.com", id=FAKE_USER_ID, quiet_hours=saved
                )
            ),
        ) as read:
            async with captured_wide_event() as live:
                response = await client.get(f"{USER_BASE}/quiet-hours")
                event = dict(live)

        assert response.status_code == 200
        assert response.json() == {"enabled": False, "start_hour": 1, "end_hour": 6}
        read.assert_awaited_once_with(FAKE_USER_ID)
        assert (event["user"], event["operation"]) == ({"id": FAKE_USER_ID}, "read_quiet_hours")

    async def test_saved_hours_are_stored_echoed_reported_and_move_the_brief(
        self, client: AsyncClient
    ):
        body = {"enabled": True, "start_hour": 23, "end_hour": 7}
        stored = UserDocument(email="user@example.com", id=FAKE_USER_ID)
        with (
            patch(
                "app.services.quiet_hours.user_repository.get",
                AsyncMock(return_value=UserDocument(email="user@example.com", id=FAKE_USER_ID)),
            ),
            patch(
                "app.services.quiet_hours.user_repository.set_quiet_hours",
                AsyncMock(return_value=stored),
            ) as update,
            patch("app.services.user_quiet_hours.resync_briefing_schedules") as resync,
            patch(
                "app.services.user_quiet_hours.briefing_state_repository.state_for",
                AsyncMock(return_value=BriefingStateDocument(user_id=FAKE_USER_ID)),
            ) as state_for,
            patch("app.services.user_quiet_hours.follow_the_brief") as desk,
            patch("app.services.user_quiet_hours.capture") as capture,
        ):
            async with captured_wide_event() as live:
                response = await client.patch(f"{USER_BASE}/quiet-hours", json=body)
                event = dict(live)

        assert response.status_code == 200
        assert response.json() == body
        assert (event["user"], event["operation"]) == ({"id": FAKE_USER_ID}, "update_quiet_hours")
        assert event["audit"] == [
            {"msg": "quiet hours updated", "actor": FAKE_USER_ID, "quiet_hours": body}
        ]
        update.assert_awaited_once_with(
            FAKE_USER_ID, QuietHours(enabled=True, start_hour=23, end_hour=7)
        )
        resync.assert_awaited_once_with(stored)
        state_for.assert_awaited_once_with(FAKE_USER_ID)
        desk.assert_awaited_once_with(FAKE_USER_ID, "0 7 * * *", "0 7 * * *")
        capture.assert_called_once_with(
            UserId(FAKE_USER_ID),
            SettingsQuietHoursUpdated(enabled=True, start_hour=23, end_hour=7),
        )

    async def test_a_user_deleted_while_saving_is_a_404_naming_them(self, client: AsyncClient):
        body = {"enabled": True, "start_hour": 23, "end_hour": 7}
        with (
            patch(
                "app.services.quiet_hours.user_repository.get",
                AsyncMock(return_value=UserDocument(email="user@example.com", id=FAKE_USER_ID)),
            ),
            patch(
                "app.services.quiet_hours.user_repository.set_quiet_hours",
                AsyncMock(return_value=None),
            ),
            patch("app.services.user_quiet_hours.resync_briefing_schedules") as resync,
        ):
            response = await client.patch(f"{USER_BASE}/quiet-hours", json=body)

        assert response.status_code == 404
        assert response.json()["why"] == f"User {FAKE_USER_ID} does not exist"
        resync.assert_not_awaited()

    async def test_hours_for_a_user_that_does_not_exist_are_a_404(self, client: AsyncClient):
        body = {"enabled": True, "start_hour": 23, "end_hour": 7}
        with (
            patch(
                "app.services.quiet_hours.user_repository.get", AsyncMock(return_value=None)
            ) as get,
            patch(
                "app.services.quiet_hours.user_repository.set_quiet_hours",
                AsyncMock(return_value=None),
            ),
            patch("app.services.user_quiet_hours.resync_briefing_schedules") as resync,
            patch("app.services.user_quiet_hours.capture") as capture,
        ):
            response = await client.patch(f"{USER_BASE}/quiet-hours", json=body)

        assert response.status_code == 404
        assert response.json()["message"] == "User not found"
        assert response.json()["why"] == f"User {FAKE_USER_ID} does not exist"
        assert response.json()["fix"] == "Sign in again"
        get.assert_awaited_once_with(FAKE_USER_ID)
        resync.assert_not_awaited()
        capture.assert_not_called()

    @pytest.mark.parametrize(
        "body",
        [
            {"enabled": True, "start_hour": 8, "end_hour": 8},
            {"enabled": True, "start_hour": 24, "end_hour": 8},
            {"enabled": True, "start_hour": 22, "end_hour": 8, "extra": 1},
            {"enabled": True, "start_hour": 22},
        ],
        ids=["no-span", "off-the-clock", "unknown-field", "half-a-window"],
    )
    async def test_hours_that_are_not_a_window_are_refused(
        self, client: AsyncClient, body: dict[str, object]
    ):
        with patch(
            "app.services.quiet_hours.user_repository.set_quiet_hours", AsyncMock()
        ) as update:
            response = await client.patch(f"{USER_BASE}/quiet-hours", json=body)

        assert response.status_code == 422
        update.assert_not_awaited()


# ---------------------------------------------------------------------------
# GET /user/me
# ---------------------------------------------------------------------------


class TestGetMe:
    """GET /api/v1/user/me."""

    @pytest.fixture(autouse=True)
    def stored_mascot(self) -> Iterator[AsyncMock]:
        """Stand in for the stored GAIA: none until a test saves one."""
        with patch("app.api.v1.endpoints.user.get_mascot", AsyncMock(return_value=None)) as stored:
            yield stored

    @patch(
        "app.api.v1.endpoints.user.get_user_onboarding_status",
        new_callable=AsyncMock,
        return_value=ONBOARDING_STATUS,
    )
    async def test_the_users_gaia_comes_with_them_once_they_have_met_it(
        self, mock_onboarding: AsyncMock, client: AsyncClient, stored_mascot: AsyncMock
    ):
        assert "mascot" not in (await client.get(f"{USER_BASE}/me")).json()

        stored_mascot.return_value = Mascot(
            name="Momo", skin=MascotSkin.KOI_POND, eye_style=MascotEyeStyle.PIXEL
        )
        body = (await client.get(f"{USER_BASE}/me")).json()

        assert body["mascot"] == {"name": "Momo", "skin": "koi-pond", "eye_style": "pixel"}
        stored_mascot.assert_awaited_with(FAKE_USER_ID)

    @patch(
        "app.api.v1.endpoints.user.get_user_onboarding_status",
        new_callable=AsyncMock,
    )
    async def test_the_session_load_stores_the_browsers_timezone(
        self, mock_onboarding: AsyncMock, client: AsyncClient
    ):
        mock_onboarding.return_value = ONBOARDING_STATUS
        with patch(
            "app.api.v1.dependencies.oauth_dependencies.set_user_timezone", AsyncMock()
        ) as store:
            response = await client.get(f"{USER_BASE}/me", headers={"x-timezone": "Asia/Kolkata"})
            await asyncio.sleep(0)

        assert response.status_code == 200
        assert response.json()["timezone"] == "Asia/Kolkata"
        store.assert_awaited_once_with(FAKE_USER_ID, "Asia/Kolkata")

    @patch(
        "app.api.v1.endpoints.user.get_user_onboarding_status",
        new_callable=AsyncMock,
    )
    async def test_get_me_success(self, mock_onboarding: AsyncMock, client: AsyncClient):
        # Must be the real return type, not a dict: a mock returning the
        # pre-refactor dict shape let this stay green while the endpoint
        # 500'd in production.
        mock_onboarding.return_value = OnboardingStatusResponse(
            completed=True,
            completed_at=None,
            phase=None,
            preferences=OnboardingPreferences(),
            first_message_conversation_id=None,
        )
        response = await client.get(f"{USER_BASE}/me")
        assert response.status_code == 200
        data = response.json()
        assert data["message"] == "User retrieved successfully"
        assert data["user_id"] == "507f1f77bcf86cd799439011"
        assert data["onboarding"]["completed"] is True
        mock_onboarding.assert_awaited_once_with(FAKE_USER_ID)

    @patch(
        "app.api.v1.endpoints.user.get_user_onboarding_status",
        new_callable=AsyncMock,
        return_value=ONBOARDING_STATUS,
    )
    async def test_a_plain_session_sends_no_auth_path_flags(
        self, mock_onboarding: AsyncMock, client: AsyncClient
    ):
        response = await client.get(f"{USER_BASE}/me")
        assert response.status_code == 200
        assert {"impersonated", "bot_authenticated", "dev_bypass"}.isdisjoint(response.json())

    @patch(
        "app.api.v1.endpoints.user.get_user_onboarding_status",
        new_callable=AsyncMock,
        return_value=ONBOARDING_STATUS,
    )
    async def test_unset_profile_fields_are_omitted_not_null(
        self, mock_onboarding: AsyncMock, client: AsyncClient
    ):
        # response_model_exclude_none is the only thing keeping nulls off the
        # wire, and clients have always read a missing key as "not set".
        response = await client.get(f"{USER_BASE}/me")
        body = response.json()
        assert "picture" not in body
        assert "created_at" not in body
        assert [key for key, value in body.items() if value is None] == []

    @patch(
        "app.api.v1.endpoints.user.get_user_onboarding_status",
        new_callable=AsyncMock,
        return_value=ONBOARDING_STATUS,
    )
    async def test_set_auth_path_flags_are_returned_as_true(self, mock_onboarding: AsyncMock):
        user = AuthenticatedUser(
            user_id=FAKE_USER_ID,
            auth_provider="workos",
            impersonated=True,
            bot_authenticated=True,
            dev_bypass=True,
        )
        with patch("app.api.v1.endpoints.user.log"):
            response = await get_me(user=user, home_timezone="UTC")
        assert response.impersonated is True
        assert response.bot_authenticated is True
        assert response.dev_bypass is True

    @patch(
        "app.api.v1.endpoints.user.get_user_onboarding_status",
        new_callable=AsyncMock,
        return_value=ONBOARDING_STATUS,
    )
    async def test_an_impersonated_session_names_its_impersonator(self, mock_onboarding: AsyncMock):
        staff = Impersonator(email="staff@heygaia.io", reason="Support ticket 42")
        user = AuthenticatedUser(user_id=FAKE_USER_ID, auth_provider="workos", impersonator=staff)
        with patch("app.api.v1.endpoints.user.log"):
            response = await get_me(user=user, home_timezone="UTC")
        assert response.impersonator == staff

    @patch(
        "app.api.v1.endpoints.user.get_user_onboarding_status",
        new_callable=AsyncMock,
        return_value=ONBOARDING_STATUS,
    )
    async def test_get_me_stamps_the_caller_on_the_wide_event(
        self, mock_onboarding: AsyncMock, client: AsyncClient
    ):
        with patch("app.api.v1.endpoints.user.log") as mock_log:
            response = await client.get(f"{USER_BASE}/me")
        assert response.status_code == 200
        mock_log.set.assert_any_call(
            user={"id": FAKE_USER_ID, "email": "test@example.com"}, operation="get_me"
        )

    async def test_get_me_unauthed(self, unauthed_client: AsyncClient):
        response = await unauthed_client.get(f"{USER_BASE}/me")
        assert response.status_code == 401

    def test_onboarding_field_type_tracks_the_service_return_type(self) -> None:
        # test_get_me_success can't catch a repeat of the drift bug above on
        # its own since it asserts against a hand-written mock; this compares
        # the declared field against the real annotation, with no mock.
        service_returns = get_type_hints(get_user_onboarding_status)["return"]
        field_type = AuthenticatedUserResponse.model_fields["onboarding"].annotation
        assert field_type is service_returns, (
            f"GET /me declares onboarding as {field_type}, but "
            f"get_user_onboarding_status returns {service_returns}"
        )


# ---------------------------------------------------------------------------
# PATCH /user/me
# ---------------------------------------------------------------------------


class TestUpdateMe:
    """PATCH /api/v1/user/me."""

    @patch(
        "app.api.v1.endpoints.user.update_user_profile",
        new_callable=AsyncMock,
    )
    async def test_update_me_name(self, mock_update: AsyncMock, client: AsyncClient):
        mock_update.return_value = FAKE_USER_UPDATE
        with patch("app.api.v1.endpoints.user.capture") as mock_capture:
            response = await client.patch(
                f"{USER_BASE}/me",
                data={"name": "Updated User"},
            )
        assert response.status_code == 200
        data = response.json()
        assert data["name"] == "Updated User"
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER.user_id),
            ProfileUpdated(changed_field_count=1, has_picture_upload=False),
        )

    @patch(
        "app.api.v1.endpoints.user.update_user_profile",
        new_callable=AsyncMock,
        return_value=FAKE_USER_UPDATE,
    )
    async def test_update_me_stamps_the_caller_on_the_wide_event(
        self, mock_update: AsyncMock, client: AsyncClient
    ):
        with (
            patch("app.api.v1.endpoints.user.capture"),
            patch("app.api.v1.endpoints.user.log") as mock_log,
        ):
            response = await client.patch(f"{USER_BASE}/me", data={"name": "Updated User"})
        assert response.status_code == 200
        mock_log.set.assert_any_call(
            user={"id": FAKE_USER_ID, "email": "test@example.com"},
            operation="update_me",
            has_picture_upload=False,
        )

    @patch(
        "app.api.v1.endpoints.user.update_user_profile",
        new_callable=AsyncMock,
    )
    async def test_update_me_with_picture(self, mock_update: AsyncMock, client: AsyncClient):
        mock_update.return_value = {
            **FAKE_USER_UPDATE,
            "picture": "https://img.example.com/a.png",
        }
        png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 100
        with patch("app.api.v1.endpoints.user.capture") as mock_capture:
            async with captured_wide_event() as event:
                response = await client.patch(
                    f"{USER_BASE}/me",
                    data={"name": "Updated User"},
                    files={"picture": ("avatar.png", png, "image/png")},
                )
        assert response.status_code == 200
        mock_update.assert_awaited_once_with(
            user_id=FAKE_USER_ID,
            name="Updated User",
            picture=ProfilePictureUpload(data=png, content_type="image/png"),
        )
        assert event["audit"] == [
            {"msg": "profile updated", "actor": FAKE_USER_ID, "changed_fields": ["name", "picture"]}
        ]
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER.user_id),
            ProfileUpdated(changed_field_count=2, has_picture_upload=True),
        )

    async def test_update_me_unauthed(self, unauthed_client: AsyncClient):
        response = await unauthed_client.patch(f"{USER_BASE}/me", data={"name": "X"})
        assert response.status_code == 401


# ---------------------------------------------------------------------------
# PATCH /user/name
# ---------------------------------------------------------------------------


class TestUpdateUserName:
    """PATCH /api/v1/user/name."""

    @patch(
        "app.api.v1.endpoints.user.update_user_profile",
        new_callable=AsyncMock,
    )
    async def test_update_name_success(self, mock_update: AsyncMock, client: AsyncClient):
        mock_update.return_value = FAKE_USER_UPDATE
        with patch("app.api.v1.endpoints.user.capture") as mock_capture:
            response = await client.patch(
                f"{USER_BASE}/name",
                data={"name": "Updated User"},
            )
        assert response.status_code == 200
        assert response.json()["name"] == "Updated User"
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER.user_id), ProfileUpdated(changed_field_count=1)
        )

    @patch(
        "app.api.v1.endpoints.user.update_user_profile",
        new_callable=AsyncMock,
    )
    async def test_update_name_service_error(self, mock_update: AsyncMock, client: AsyncClient):
        mock_update.side_effect = Exception("db error")
        response = await client.patch(
            f"{USER_BASE}/name",
            data={"name": "X"},
        )
        assert response.status_code == 500

    async def test_update_name_missing_field(self, client: AsyncClient):
        response = await client.patch(f"{USER_BASE}/name")
        assert response.status_code == 422


# ---------------------------------------------------------------------------
# PATCH /user/timezone
# ---------------------------------------------------------------------------


class TestUpdateTimezone:
    """PATCH /api/v1/user/timezone."""

    async def test_a_missing_user_is_a_404_naming_them(self, client: AsyncClient):
        with (
            patch(
                "app.services.user_timezone.user_repository.update",
                AsyncMock(return_value=None),
            ) as update,
            patch("app.services.user_timezone.resync_briefing_schedules") as resync,
        ):
            response = await client.patch(
                f"{USER_BASE}/timezone", data={"timezone": "Asia/Kolkata"}
            )

        assert response.status_code == 404
        assert response.json()["why"] == f"User {FAKE_USER_ID} does not exist"
        assert last_await(update).args[0] == FAKE_USER_ID
        resync.assert_not_awaited()

    async def test_the_stored_user_is_what_the_briefs_move_onto(self, client: AsyncClient):
        stored = UserDocument(email="user@example.com", timezone="Asia/Kolkata")
        with (
            patch(
                "app.services.user_timezone.user_repository.update",
                AsyncMock(return_value=stored),
            ),
            patch("app.services.user_timezone.resync_briefing_schedules") as resync,
            patch("app.api.v1.endpoints.user.schedule_account_sync"),
        ):
            response = await client.patch(
                f"{USER_BASE}/timezone", data={"timezone": "Asia/Kolkata"}
            )

        assert response.status_code == 200
        resync.assert_awaited_once_with(stored)

    @patch("app.services.user_timezone.resync_briefing_schedules", new=AsyncMock())
    @patch("app.services.user_timezone.user_repository.update", new_callable=AsyncMock)
    async def test_update_timezone_success(self, mock_update: AsyncMock, client: AsyncClient):
        mock_update.return_value = UserDocument(
            email="user@example.com", timezone="America/New_York"
        )
        with (
            patch("app.api.v1.endpoints.user.capture") as mock_capture,
            patch("app.api.v1.endpoints.user.schedule_account_sync") as mock_schedule_sync,
        ):
            response = await client.patch(
                f"{USER_BASE}/timezone",
                data={"timezone": "America/New_York"},
            )
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["timezone"] == "America/New_York"
        mock_schedule_sync.assert_called_once_with(FAKE_USER_ID)
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER.user_id), ProfileUpdated(changed_field_count=1)
        )

    @patch("app.services.user_timezone.resync_briefing_schedules", new=AsyncMock())
    @patch("app.services.user_timezone.user_repository.update", new_callable=AsyncMock)
    async def test_update_timezone_utc(self, mock_update: AsyncMock, client: AsyncClient):
        mock_update.return_value = UserDocument(email="user@example.com", timezone="UTC")
        response = await client.patch(
            f"{USER_BASE}/timezone",
            data={"timezone": "UTC"},
        )
        assert response.status_code == 200

    async def test_update_timezone_invalid(self, client: AsyncClient):
        response = await client.patch(
            f"{USER_BASE}/timezone",
            data={"timezone": "Invalid/Zone"},
        )
        assert response.status_code == 400

    @patch("app.services.user_timezone.resync_briefing_schedules", new=AsyncMock())
    @patch("app.services.user_timezone.user_repository.update", new_callable=AsyncMock)
    async def test_update_timezone_user_not_found(
        self, mock_update: AsyncMock, client: AsyncClient
    ):
        mock_update.return_value = None
        response = await client.patch(
            f"{USER_BASE}/timezone",
            data={"timezone": "America/New_York"},
        )
        assert response.status_code == 404

    async def test_update_timezone_missing_field(self, client: AsyncClient):
        response = await client.patch(f"{USER_BASE}/timezone")
        assert response.status_code == 422

    @patch("app.services.user_timezone.resync_briefing_schedules", new=AsyncMock())
    @patch("app.services.user_timezone.user_repository.update", new_callable=AsyncMock)
    async def test_update_timezone_db_error(self, mock_update: AsyncMock, client: AsyncClient):
        mock_update.side_effect = Exception("db error")
        response = await client.patch(
            f"{USER_BASE}/timezone",
            data={"timezone": "America/New_York"},
        )
        assert response.status_code == 500


# ---------------------------------------------------------------------------
# GET /user/holo-card/{card_id}
# ---------------------------------------------------------------------------


class TestGetPublicHoloCard:
    """GET /api/v1/user/holo-card/{card_id}."""

    @patch(
        "app.api.v1.endpoints.user.user_repository.count_created_before",
        new_callable=AsyncMock,
        return_value=41,
    )
    @patch("app.api.v1.endpoints.user.user_repository.get", new_callable=AsyncMock)
    async def test_holo_card_success(
        self, mock_get: AsyncMock, _rank: AsyncMock, client: AsyncClient
    ):
        mock_get.return_value = UserDocument(
            email="user@example.com",
            id="507f1f77bcf86cd799439011",
            name="Alice",
            onboarding=OnboardingSubdocument.model_validate(
                {
                    "house": "phoenix",
                    "personality_phrase": "creative",
                    "user_bio": "Hello",
                }
            ),
            created_at=datetime(2025, 1, 1, tzinfo=UTC),
        )
        response = await client.get(f"{USER_BASE}/holo-card/507f1f77bcf86cd799439011")
        assert response.status_code == 200
        data = response.json()
        assert data["house"] == "phoenix"
        assert data["name"] == "Alice"
        assert data["account_number"] == 42

    @patch(
        "app.api.v1.endpoints.user.user_repository.count_created_before",
        new_callable=AsyncMock,
        return_value=0,
    )
    @patch("app.api.v1.endpoints.user.user_repository.get", new_callable=AsyncMock)
    async def test_a_stored_overlay_that_loads_a_url_is_never_served(
        self, mock_get: AsyncMock, _rank: AsyncMock, client: AsyncClient
    ):
        mock_get.return_value = UserDocument(
            email="user@example.com",
            id="507f1f77bcf86cd799439011",
            onboarding=OnboardingSubdocument.model_validate(
                {"house": "phoenix", "overlay_color": "url(https://tracker.example/p.gif)"}
            ),
            created_at=datetime(2025, 1, 1, tzinfo=UTC),
        )
        response = await client.get(f"{USER_BASE}/holo-card/507f1f77bcf86cd799439011")
        assert response.status_code == 200
        assert response.json()["overlay_color"] == "rgba(0,0,0,0)"

    async def test_holo_card_invalid_id(self, client: AsyncClient):
        response = await client.get(f"{USER_BASE}/holo-card/not-a-valid-id")
        assert response.status_code == 400

    @patch("app.api.v1.endpoints.user.user_repository.get", new_callable=AsyncMock)
    async def test_holo_card_not_found(self, mock_get: AsyncMock, client: AsyncClient):
        mock_get.return_value = None
        response = await client.get(f"{USER_BASE}/holo-card/507f1f77bcf86cd799439011")
        assert response.status_code == 404

    @patch("app.api.v1.endpoints.user.user_repository.get", new_callable=AsyncMock)
    async def test_holo_card_no_house(self, mock_get: AsyncMock, client: AsyncClient):
        mock_get.return_value = UserDocument(
            email="user@example.com",
            id="507f1f77bcf86cd799439011",
            onboarding=OnboardingSubdocument(),
        )
        response = await client.get(f"{USER_BASE}/holo-card/507f1f77bcf86cd799439011")
        assert response.status_code == 404

    @patch("app.api.v1.endpoints.user.user_repository.get", new_callable=AsyncMock)
    async def test_holo_card_db_error(self, mock_get: AsyncMock, client: AsyncClient):
        mock_get.side_effect = Exception("db error")
        response = await client.get(f"{USER_BASE}/holo-card/507f1f77bcf86cd799439011")
        assert response.status_code == 500


# ---------------------------------------------------------------------------
# PATCH /user/holo-card/colors
# ---------------------------------------------------------------------------


class TestUpdateHoloCardColors:
    """PATCH /api/v1/user/holo-card/colors."""

    @patch("app.api.v1.endpoints.user.user_repository.set_holo_card_colors", new_callable=AsyncMock)
    async def test_update_colors_success(self, mock_set: AsyncMock, client: AsyncClient):
        mock_set.return_value = True
        with patch("app.api.v1.endpoints.user.capture") as mock_capture:
            response = await client.patch(
                f"{USER_BASE}/holo-card/colors",
                data={"overlay_color": "rgba(255,0,0,1)", "overlay_opacity": 50},
            )
        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["overlay_opacity"] == 50
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER.user_id), ProfileUpdated(changed_field_count=2)
        )

    @patch("app.api.v1.endpoints.user.user_repository.set_holo_card_colors", new_callable=AsyncMock)
    async def test_update_colors_user_not_found(self, mock_set: AsyncMock, client: AsyncClient):
        mock_set.return_value = False
        response = await client.patch(
            f"{USER_BASE}/holo-card/colors",
            data={"overlay_color": "rgba(0,0,0,1)", "overlay_opacity": 50},
        )
        assert response.status_code == 404

    @patch("app.api.v1.endpoints.user.user_repository.set_holo_card_colors", new_callable=AsyncMock)
    async def test_an_overlay_that_loads_a_url_is_refused(
        self, mock_set: AsyncMock, client: AsyncClient
    ):
        response = await client.patch(
            f"{USER_BASE}/holo-card/colors",
            data={"overlay_color": "url(https://tracker.example/p.gif)", "overlay_opacity": 50},
        )
        assert response.status_code == 422
        mock_set.assert_not_called()

    async def test_update_colors_missing_fields(self, client: AsyncClient):
        response = await client.patch(f"{USER_BASE}/holo-card/colors")
        assert response.status_code == 422

    @patch("app.api.v1.endpoints.user.user_repository.set_holo_card_colors", new_callable=AsyncMock)
    async def test_update_colors_db_error(self, mock_set: AsyncMock, client: AsyncClient):
        mock_set.side_effect = Exception("db error")
        response = await client.patch(
            f"{USER_BASE}/holo-card/colors",
            data={"overlay_color": "rgba(0,0,0,1)", "overlay_opacity": 50},
        )
        assert response.status_code == 500

    async def test_update_colors_unauthed(self, unauthed_client: AsyncClient):
        response = await unauthed_client.patch(
            f"{USER_BASE}/holo-card/colors",
            data={"overlay_color": "rgba(0,0,0,1)", "overlay_opacity": 50},
        )
        assert response.status_code == 401


# ---------------------------------------------------------------------------
# POST /user/logout
# ---------------------------------------------------------------------------


# The shared signing-key cache is keyed by the session client's JWKS URL.
_JWKS_URL = "https://api.workos.com/sso/jwks/client_test"


class TestLogout:
    """POST /api/v1/user/logout."""

    @pytest.mark.parametrize(("forwarded_proto", "secure"), [("http", ""), ("https", True)])
    async def test_a_local_session_logout_clears_the_cookie_and_is_audited(
        self,
        client: AsyncClient,
        monkeypatch: pytest.MonkeyPatch,
        forwarded_proto: str,
        secure: bool | str,
    ):
        monkeypatch.setattr(settings, "ENV", "selfhost")
        monkeypatch.setattr(settings, "AUTH_MODE", "local")

        async with captured_wide_event() as live:
            response = await client.post(
                f"{USER_BASE}/logout", headers={"x-forwarded-proto": forwarded_proto}
            )
            event = dict(live)  # before the boundary stamps its own outcome on exit

        assert response.status_code == 200
        assert response.json() == {"logout_url": None}
        cleared = session_cookie_morsel(response.headers.get_list("set-cookie"), "gaia_session")
        assert cleared.value == ""
        assert (cleared["max-age"], cleared["path"], cleared["samesite"]) == ("0", "/", "lax")
        assert (cleared["httponly"], cleared["secure"]) == (True, secure)
        hint = session_cookie_morsel(response.headers.get_list("set-cookie"), SESSION_HINT_COOKIE)
        assert (hint.value, hint["max-age"]) == ("", "0")
        assert event["operation"] == "logout"
        assert event["outcome"] == "success"
        assert event["audit"] == [{"msg": "logged out", "actor": FAKE_USER_ID, "mode": "local"}]

    @pytest.mark.parametrize("auth_mode", ["workos", "local"])
    async def test_a_phone_signs_out_with_its_own_token_and_no_cookie(
        self, client: AsyncClient, monkeypatch: pytest.MonkeyPatch, auth_mode: str
    ):
        """A self-hosted server used to answer a phone's sign-out with success and end nothing."""
        monkeypatch.setattr(settings, "AUTH_MODE", auth_mode)
        with (
            patch("app.api.v1.endpoints.user.sign_out_phone", AsyncMock()) as sign_out,
            patch("app.api.v1.endpoints.user.capture") as mock_capture,
        ):
            async with captured_wide_event() as live:
                response = await client.post(
                    f"{USER_BASE}/logout", headers={"Authorization": "Bearer gmd_a-phone"}
                )
                event = dict(live)

        assert (response.status_code, response.json()) == (200, {"logout_url": None})
        sign_out.assert_awaited_once_with("gmd_a-phone")
        mock_capture.assert_called_once_with(UserId(FAKE_USER_ID), UserLoggedOut())
        assert event["operation"] == "logout"
        assert event["audit"] == [{"msg": "logged out", "actor": FAKE_USER_ID, "mode": "phone"}]

    @patch("app.api.v1.endpoints.user.get_workos_client")
    async def test_logout_success(self, mock_workos: MagicMock, client: AsyncClient):
        session = MagicMock()
        session.user_management.get_jwks_url.return_value = _JWKS_URL
        session.get_logout_url.return_value = "https://auth.example.com/logout"
        mock_workos.return_value.user_management.load_sealed_session.return_value = session
        client.cookies.set("wos_session", "sealed_token")
        with patch("app.api.v1.endpoints.user.capture") as mock_capture:
            response = await client.post(f"{USER_BASE}/logout")
        assert response.status_code == 200
        assert response.json()["logout_url"] == "https://auth.example.com/logout"
        mock_capture.assert_called_once_with(UserId("507f1f77bcf86cd799439011"), UserLoggedOut())
        mock_workos.return_value.user_management.load_sealed_session.assert_called_once_with(
            sealed_session="sealed_token", cookie_password=settings.WORKOS_COOKIE_PASSWORD
        )
        # Verified against the process's cached signing keys, not a fresh per-session fetch.
        assert session.jwks is workos_signing_keys(_JWKS_URL)

    @patch("app.api.v1.endpoints.user.get_workos_client")
    async def test_logout_to_switch_accounts_comes_back_to_sign_in_then_the_page(
        self, mock_workos: MagicMock, client: AsyncClient
    ):
        """Ending the hosted session too is what lets the next sign-in pick another account."""
        session = MagicMock()
        session.user_management.get_jwks_url.return_value = _JWKS_URL
        session.get_logout_url.return_value = "https://auth.example.com/logout"
        mock_workos.return_value.user_management.load_sealed_session.return_value = session
        client.cookies.set("wos_session", "sealed_token")
        with patch("app.api.v1.endpoints.user.capture"):
            response = await client.post(f"{USER_BASE}/logout", params={"return_url": "/l/abc"})

        assert response.status_code == 200
        session.get_logout_url.assert_called_once_with(
            return_to=f"{settings.FRONTEND_URL}/login?return_url=%2Fl%2Fabc"
        )

    @pytest.mark.parametrize("unsafe", ["//evil.com", "https://evil.com", "/\\evil.com"])
    async def test_logout_refuses_a_return_url_off_this_site(self, client: AsyncClient, unsafe):
        response = await client.post(f"{USER_BASE}/logout", params={"return_url": unsafe})

        assert response.status_code == 422
        assert response.json()["code"] == "invalid_return_url"
        assert response.json()["message"] == "return_url must be a path on this site"

    @patch("app.api.v1.endpoints.user.get_workos_client")
    async def test_logout_track_failure_is_logged_not_fatal(
        self,
        mock_workos: MagicMock,
        client: AsyncClient,
        posthog_provider: Callable[..., None],
    ):
        """A PostHog tracking failure must not break the logout flow — it is logged and the redirect still happens."""
        posthog_client = MagicMock()
        posthog_client.capture.side_effect = RuntimeError("ph down")
        posthog_provider(available=True, client=posthog_client)
        session = MagicMock()
        session.user_management.get_jwks_url.return_value = _JWKS_URL
        session.get_logout_url.return_value = "https://auth.example.com/logout"
        mock_workos.return_value.user_management.load_sealed_session.return_value = session
        client.cookies.set("wos_session", "sealed_token")
        with patch("app.services.analytics_service.log") as mock_log:
            response = await client.post(f"{USER_BASE}/logout")
        assert response.status_code == 200
        assert "logout_url" in response.json()
        posthog_client.capture.assert_called_once()
        mock_log.error.assert_called_once()
        assert mock_log.error.call_args.kwargs["error_type"] == "RuntimeError"
        assert mock_log.error.call_args.kwargs["error"] == "ph down"

    async def test_logout_no_session_cookie(self, client: AsyncClient):
        response = await client.post(f"{USER_BASE}/logout")
        assert response.status_code == 401

    @patch("app.api.v1.endpoints.user.get_workos_client")
    async def test_logout_invalid_session(self, mock_workos: MagicMock, client: AsyncClient):
        # The HTTPException(401) is inside a bare except that re-raises as 500
        mock_workos.return_value.user_management.load_sealed_session.return_value = None
        client.cookies.set("wos_session", "bad_token")
        response = await client.post(f"{USER_BASE}/logout")
        assert response.status_code == 500

    @patch("app.api.v1.endpoints.user.get_workos_client")
    async def test_logout_exception(self, mock_workos: MagicMock, client: AsyncClient):
        mock_workos.return_value.user_management.load_sealed_session.side_effect = Exception("boom")
        client.cookies.set("wos_session", "sealed_token")
        response = await client.post(f"{USER_BASE}/logout")
        assert response.status_code == 500


async def test_logout_without_a_cookie_password_fails_naming_it(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "WORKOS_COOKIE_PASSWORD", None)
    client.cookies.set("wos_session", "sealed_token")
    with (
        patch("app.api.v1.endpoints.user.get_workos_client"),
        patch("app.api.v1.endpoints.user.log") as log,
    ):
        response = await client.post(f"{USER_BASE}/logout")

    assert response.status_code == 500
    assert log.error.call_args.kwargs["error"] == "WORKOS_COOKIE_PASSWORD is not set"
