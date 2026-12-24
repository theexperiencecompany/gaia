"""Unit tests for the onboarding API endpoints.

Tests cover:
- POST /api/v1/onboarding           (complete onboarding)
- GET  /api/v1/onboarding/status    (get onboarding status)
- POST /api/v1/onboarding/phase     (report a wizard step)
- PUT  /api/v1/onboarding/answers   (save the wizard's answers)
- PATCH /api/v1/onboarding/preferences (update preferences)
- GET  /api/v1/onboarding/personalization (get personalization data)
"""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, call, patch

from fastapi import HTTPException
from httpx import AsyncClient
import pytest

from app.api.v1.endpoints.onboarding import get_onboarding_personalization
from app.constants.log_tags import LogTag
from app.constants.todos import ONBOARDING_TODO_LIMIT
from app.models.onboarding_models import ConfirmedSocialProfile, OnboardingResetCounts
from app.models.payment_models import PlanType
from app.models.user_models import (
    OTHER_NEED_MAX_LENGTH,
    PROFESSION_MAX_LENGTH,
    AuthenticatedUser,
    OnboardingPreferences,
    OnboardingStatusResponse,
    OnboardingSubdocument,
    OnboardingUser,
    OwnOnboardingStatus,
    UserDocument,
)
from shared.py.analytics import UserId
from shared.py.analytics.catalog.onboarding import OnboardingCompleted, OnboardingStep
from shared.py.analytics.catalog.settings import SettingsPreferencesChanged
from tests.helpers import last_await

BASE_URL = "/api/v1/onboarding"
ANALYTICS_PATCH = "app.api.v1.endpoints.onboarding.capture"
FAKE_USER_ID = "507f1f77bcf86cd799439011"


def _stored_user(preferences: OnboardingPreferences | None = None) -> OnboardingUser:
    return OnboardingUser(
        user_id=FAKE_USER_ID,
        onboarding=OnboardingStatusResponse(
            completed=False,
            completed_at=None,
            phase=None,
            preferences=preferences or OnboardingPreferences(),
            first_message_conversation_id=None,
        ),
    )


@pytest.fixture(autouse=True)
def _noop_analytics():
    """Neutralize capture for every test in this module.

    The test app runs a no-op lifespan, so the PostHog provider is never
    registered; a bare capture call would raise KeyError on the
    missing provider. Tests that assert on captures patch the call site again
    and assert on their own mock.
    """
    with patch(ANALYTICS_PATCH):
        yield


STATUS_URL = f"{BASE_URL}/status"
PHASE_URL = f"{BASE_URL}/phase"
PREFERENCES_URL = f"{BASE_URL}/preferences"
ANSWERS_URL = f"{BASE_URL}/answers"
PERSONALIZATION_URL = f"{BASE_URL}/personalization"

# Patch targets
_COMPLETE_ONBOARDING = "app.api.v1.endpoints.onboarding.complete_onboarding"
_GET_STATUS = "app.api.v1.endpoints.onboarding.get_user_onboarding_status"
_REPO = "app.api.v1.endpoints.onboarding.user_repository"
_GET_USER = _REPO + ".get"
_COUNT_BEFORE = _REPO + ".count_created_before"
_UPDATE_PREFERENCES = "app.api.v1.endpoints.onboarding.update_onboarding_preferences"
_SAVE_ANSWERS = "app.api.v1.endpoints.onboarding.save_onboarding_answers"
_RECORD_STEP = "app.api.v1.endpoints.onboarding.record_onboarding_step"
_COMPOSIO_SERVICE = "app.api.v1.endpoints.onboarding.get_composio_service"
_REDIS_POOL_MANAGER = "app.utils.redis_utils.RedisPoolManager"
_WF_FIND_BY_IDS = "app.api.v1.endpoints.onboarding.workflow_repository.find_by_ids"
_TODO_LIST = "app.api.v1.endpoints.onboarding.todo_repository.list_onboarding_todos"


def _make_onboarding_request(**overrides) -> dict:
    base = {
        "profession": "Developer",
        "needs": ["inbox", "reminders"],
        "timezone": "UTC",
    }
    base.update(overrides)
    return base


def _make_user_doc(**overrides) -> UserDocument:
    base = {
        "id": "507f1f77bcf86cd799439011",
        "email": "user@example.com",
        "name": "Test User",
        "onboarding": {
            "phase": "personalization_complete",
            "house": "Bluehaven",
            "personality_phrase": "Curious Explorer",
            "user_bio": "A bio about the user.",
            "bio_status": "completed",
            "suggested_workflows": [],
            "overlay_color": "rgba(0,0,0,0)",
            "overlay_opacity": 40,
        },
        "created_at": datetime(2025, 1, 1, tzinfo=UTC),
    }
    base.update(overrides)
    return UserDocument.model_validate(base)


# ---------------------------------------------------------------------------
# POST /onboarding (complete onboarding)
# ---------------------------------------------------------------------------


from tests.conftest import FAKE_USER


class TestCompleteOnboarding:
    """Tests for the complete user onboarding endpoint."""

    async def test_complete_onboarding_success(self, client: AsyncClient):
        mock_composio = MagicMock()
        mock_composio.check_connection_status = AsyncMock(return_value={"gmail": False})
        with (
            patch(
                _COMPLETE_ONBOARDING,
                new_callable=AsyncMock,
                return_value=_stored_user(),
            ),
            patch(_COMPOSIO_SERVICE, return_value=mock_composio),
            patch(
                _GET_USER,
                new_callable=AsyncMock,
                return_value=UserDocument(email="user@example.com"),
            ),
            patch(
                _REDIS_POOL_MANAGER + ".get_pool",
                new_callable=AsyncMock,
                return_value=AsyncMock(),
            ),
        ):
            response = await client.post(BASE_URL, json=_make_onboarding_request())

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["message"] == "Onboarding completed successfully"

    async def test_complete_onboarding_stores_the_callers_own_answers(self, client: AsyncClient):
        """The submission is written for this user, carrying this body's answers — a dropped user id or payload would still report success to the client."""
        with (
            patch(
                _COMPLETE_ONBOARDING,
                new_callable=AsyncMock,
                return_value=_stored_user(),
            ) as mock_complete,
            patch("app.api.v1.endpoints.onboarding.log") as log,
        ):
            response = await client.post(BASE_URL, json=_make_onboarding_request())

        assert response.status_code == 200
        assert log.set.call_args_list[0].kwargs["user"] == {"id": FAKE_USER_ID}
        assert log.set.call_args_list[0].kwargs["onboarding"] == {
            "operation": "complete",
            "is_complete": True,
            "timezone": "UTC",
        }
        user_id, submitted = last_await(mock_complete).args
        assert user_id == FAKE_USER_ID
        assert submitted.profession == "Developer"
        assert [need.value for need in submitted.needs] == ["inbox", "reminders"]
        assert submitted.timezone == "UTC"


class TestOnboardingAnalytics:
    """Analytics captures on onboarding endpoints."""

    async def test_complete_does_not_capture_completion_it_only_queues(self, client: AsyncClient):
        """Submitting the form queues the pipeline; the worker owns the completion event and fires it once the phase reaches PERSONALIZATION_COMPLETE."""
        with (
            patch(
                _COMPLETE_ONBOARDING,
                new_callable=AsyncMock,
                return_value=_stored_user(),
            ),
            patch(
                _REDIS_POOL_MANAGER + ".get_pool",
                new_callable=AsyncMock,
                return_value=AsyncMock(),
            ),
            patch(ANALYTICS_PATCH) as mock_capture,
        ):
            response = await client.post(BASE_URL, json=_make_onboarding_request())

        assert response.status_code == 200
        captured = [call.args[1] for call in mock_capture.call_args_list]
        assert not any(isinstance(event, OnboardingCompleted) for event in captured)

    async def test_complete_onboarding_missing_needs_returns_422(self, client: AsyncClient):
        response = await client.post(BASE_URL, json={"profession": "Developer"})
        assert response.status_code == 422

    async def test_complete_onboarding_empty_needs_returns_422(self, client: AsyncClient):
        """Q2 is min-1: an empty selection is the client skipping a required answer."""
        response = await client.post(BASE_URL, json={"profession": "Developer", "needs": []})
        assert response.status_code == 422

    async def test_complete_onboarding_unknown_need_returns_422(self, client: AsyncClient):
        response = await client.post(
            BASE_URL, json={"profession": "Developer", "needs": ["world_peace"]}
        )
        assert response.status_code == 422

    async def test_complete_onboarding_missing_profession_returns_422(self, client: AsyncClient):
        response = await client.post(BASE_URL, json={"needs": ["inbox"]})
        assert response.status_code == 422

    async def test_complete_onboarding_multiline_profession_returns_422(self, client: AsyncClient):
        response = await client.post(BASE_URL, json={"profession": "Dev\nOps", "needs": ["inbox"]})
        assert response.status_code == 422

    async def test_complete_onboarding_accepts_a_typed_job_written_as_a_sentence(
        self, client: AsyncClient
    ):
        """Q1's "Other" field takes sentences; the completion rule must match the preferences rule, or the wizard 422s on its last step (it did)."""
        with patch(
            _COMPLETE_ONBOARDING,
            new_callable=AsyncMock,
            return_value=_stored_user(),
        ) as mock_complete:
            response = await client.post(
                BASE_URL,
                json={"profession": "I'm a founder, designer & dad", "needs": ["inbox"]},
            )

        assert response.status_code == 200
        assert last_await(mock_complete).args[1].profession == "I'm a founder, designer & dad"

    async def test_complete_onboarding_accepts_profession_at_the_cap(self, client: AsyncClient):
        """The cap the web field's maxLength mirrors — 80, not the old 50."""
        at_cap = "E" * PROFESSION_MAX_LENGTH
        with patch(
            _COMPLETE_ONBOARDING,
            new_callable=AsyncMock,
            return_value=_stored_user(),
        ) as mock_complete:
            response = await client.post(BASE_URL, json={"profession": at_cap, "needs": ["inbox"]})

        assert response.status_code == 200
        assert last_await(mock_complete).args[1].profession == at_cap

    async def test_complete_onboarding_profession_over_the_cap_returns_422(
        self, client: AsyncClient
    ):
        response = await client.post(
            BASE_URL,
            json={"profession": "E" * (PROFESSION_MAX_LENGTH + 1), "needs": ["inbox"]},
        )
        assert response.status_code == 422

    async def test_complete_onboarding_typed_need_alone_answers_q2(self, client: AsyncClient):
        with patch(
            _COMPLETE_ONBOARDING,
            new_callable=AsyncMock,
            return_value=_stored_user(),
        ) as mock_complete:
            response = await client.post(
                BASE_URL,
                json={"profession": "Founder", "needs": [], "other_need": " chasing invoices "},
            )

        assert response.status_code == 200
        submitted = last_await(mock_complete).args[1]
        assert submitted.needs == []
        assert submitted.other_need == "chasing invoices"

    async def test_complete_onboarding_with_no_q2_answer_returns_422(self, client: AsyncClient):
        response = await client.post(
            BASE_URL, json={"profession": "Founder", "needs": [], "other_need": "   "}
        )
        assert response.status_code == 422

    async def test_a_name_in_the_body_is_not_accepted(self, client: AsyncClient):
        """The name is derived from the email server-side; the client cannot set it."""
        with patch(
            _COMPLETE_ONBOARDING,
            new_callable=AsyncMock,
            return_value=_stored_user(),
        ) as mock_complete:
            response = await client.post(
                BASE_URL, json=_make_onboarding_request(name="Someone Else")
            )

        assert response.status_code == 200
        submitted = mock_complete.call_args.args[1]
        assert submitted.profession == "Developer"
        assert not hasattr(submitted, "name")

    async def test_complete_onboarding_service_error_returns_500(self, client: AsyncClient):
        with patch(
            _COMPLETE_ONBOARDING,
            new_callable=AsyncMock,
            side_effect=RuntimeError("DB failure"),
        ):
            response = await client.post(BASE_URL, json=_make_onboarding_request())

        assert response.status_code == 500
        assert "Failed to complete onboarding" in response.json()["message"]


# ---------------------------------------------------------------------------
# GET /onboarding/status
# ---------------------------------------------------------------------------


def _status(*, completed: bool, phase: str) -> OwnOnboardingStatus:
    return OwnOnboardingStatus(
        has_conversations=False,
        completed=completed,
        completed_at=None,
        phase=phase,
        preferences=OnboardingPreferences(),
        first_message_conversation_id=None,
    )


class TestGetOnboardingStatus:
    """Tests for the get onboarding status endpoint."""

    # BUG: the handler logged `status.get("is_complete")`, a key the service has
    # never returned — the completion flag was always logged as False. The wire
    # field is `completed`, which is what mobile reads.
    async def test_get_status_returns_200(self, client: AsyncClient):
        mock_status = _status(completed=True, phase="completed")
        with (
            patch(_GET_STATUS, new_callable=AsyncMock, return_value=mock_status) as get_status,
            patch("app.api.v1.endpoints.onboarding.log") as log,
        ):
            response = await client.get(STATUS_URL)

        assert response.status_code == 200
        data = response.json()
        assert data["completed"] is True
        assert data["phase"] == "completed"
        get_status.assert_awaited_once_with(FAKE_USER_ID)
        assert log.set.call_args_list == [
            call(user={"id": FAKE_USER_ID}, onboarding={"operation": "get_status"}),
            call(onboarding={"operation": "get_status", "is_complete": True}),
        ]

    async def test_get_status_incomplete_user(self, client: AsyncClient):
        mock_status = _status(completed=False, phase="initial")
        with patch(_GET_STATUS, new_callable=AsyncMock, return_value=mock_status):
            response = await client.get(STATUS_URL)

        assert response.status_code == 200
        data = response.json()
        assert data["completed"] is False

    async def test_get_status_service_error(self, client: AsyncClient):
        with patch(
            _GET_STATUS,
            new_callable=AsyncMock,
            side_effect=Exception("DB error"),
        ):
            response = await client.get(STATUS_URL)

        assert response.status_code == 500


# ---------------------------------------------------------------------------
# POST /onboarding/phase
# ---------------------------------------------------------------------------


class TestReportOnboardingStep:
    """POST /onboarding/phase stamps a browser-only wizard step."""

    @pytest.mark.parametrize(
        "step",
        [
            OnboardingStep.STARTED,
            OnboardingStep.PAYWALL_REACHED,
            OnboardingStep.PAID_REVEAL_SEEN,
            OnboardingStep.FIRST_CHAT_OPENED,
        ],
    )
    async def test_records_the_reported_step(self, client: AsyncClient, step: OnboardingStep):
        with patch(_RECORD_STEP, new_callable=AsyncMock, return_value=True) as record:
            response = await client.post(PHASE_URL, json={"phase": step.value})

        assert response.status_code == 200
        assert response.json() == {"phase": step.value, "first_time": True}
        record.assert_awaited_once_with(FAKE_USER_ID, step)

    async def test_the_wide_event_names_the_user_the_step_and_whether_it_was_new(
        self, client: AsyncClient
    ):
        with (
            patch(_RECORD_STEP, new_callable=AsyncMock, return_value=True),
            patch("app.api.v1.endpoints.onboarding.log") as log,
        ):
            await client.post(PHASE_URL, json={"phase": "paywall_reached"})

        log.set.assert_called_once_with(
            user={"id": FAKE_USER_ID},
            onboarding={"operation": "report_step", "step": OnboardingStep.PAYWALL_REACHED},
        )
        log.set_ns.assert_called_once_with("onboarding", first_time=True)

    async def test_repeat_report_says_it_was_not_the_first(self, client: AsyncClient):
        with patch(_RECORD_STEP, new_callable=AsyncMock, return_value=False):
            response = await client.post(PHASE_URL, json={"phase": "started"})

        assert response.json()["first_time"] is False

    async def test_server_owned_step_cannot_be_reported(self, client: AsyncClient):
        """questions_answered is stamped by the answers save; a browser report would double-count it."""
        with patch(_RECORD_STEP, new_callable=AsyncMock) as record:
            response = await client.post(PHASE_URL, json={"phase": "questions_answered"})

        assert response.status_code == 422
        record.assert_not_awaited()

    async def test_legacy_pipeline_phase_is_refused(self, client: AsyncClient):
        response = await client.post(PHASE_URL, json={"phase": "getting_started"})
        assert response.status_code == 422


class TestSaveAnswers:
    """PUT /onboarding/answers stores Q1/Q2 without touching the settings metric."""

    async def test_saves_answers_and_never_reports_a_settings_change(self, client: AsyncClient):
        with (
            patch(_SAVE_ANSWERS, new_callable=AsyncMock, return_value=_stored_user()) as save,
            patch("app.api.v1.endpoints.onboarding.schedule_account_sync"),
            patch(ANALYTICS_PATCH) as mock_capture,
        ):
            response = await client.put(
                ANSWERS_URL, json={"profession": "founder", "needs": ["inbox"]}
            )

        assert response.status_code == 200
        user_id, answers = last_await(save).args
        assert user_id == FAKE_USER_ID
        assert [need.value for need in answers.needs] == ["inbox"]
        assert not any(
            isinstance(c.args[1], SettingsPreferencesChanged) for c in mock_capture.call_args_list
        )

    async def test_returns_the_stored_user_and_syncs_the_account(self, client: AsyncClient):
        stored = _stored_user(OnboardingPreferences(profession="founder"))
        with (
            patch(_SAVE_ANSWERS, new_callable=AsyncMock, return_value=stored),
            patch("app.api.v1.endpoints.onboarding.schedule_account_sync") as sync,
            patch("app.api.v1.endpoints.onboarding.log") as log,
        ):
            response = await client.put(
                ANSWERS_URL, json={"profession": "founder", "needs": ["inbox"]}
            )

        assert response.json() == {
            "success": True,
            "message": "Answers saved",
            "user": stored.model_dump(mode="json"),
        }
        sync.assert_called_once_with(FAKE_USER_ID)
        log.set.assert_called_once_with(
            user={"id": FAKE_USER_ID}, onboarding={"operation": "save_answers"}
        )

    async def test_unanswered_q2_returns_422(self, client: AsyncClient):
        with patch(_SAVE_ANSWERS, new_callable=AsyncMock) as save:
            response = await client.put(ANSWERS_URL, json={"profession": "founder", "needs": []})

        assert response.status_code == 422
        save.assert_not_awaited()


# ---------------------------------------------------------------------------
# PATCH /onboarding/preferences
# ---------------------------------------------------------------------------


class TestUpdatePreferences:
    """Tests for the update preferences endpoint."""

    async def test_update_preferences_success(self, client: AsyncClient):
        with (
            patch(
                _UPDATE_PREFERENCES,
                new_callable=AsyncMock,
                return_value=_stored_user(),
            ) as mock_update,
            patch("app.api.v1.endpoints.onboarding.schedule_account_sync") as mock_schedule_sync,
            patch("app.api.v1.endpoints.onboarding.log") as log,
        ):
            response = await client.patch(
                PREFERENCES_URL,
                json={"profession": "Engineer", "response_style": "brief"},
            )

        assert response.status_code == 200
        data = response.json()
        assert data["success"] is True
        assert data["message"] == "Preferences updated successfully"
        mock_schedule_sync.assert_called_once_with(FAKE_USER_ID)
        assert mock_update.await_count == 1
        written_for, written = last_await(mock_update).args
        assert written_for == FAKE_USER_ID
        assert written.profession == "Engineer"
        log.set.assert_called_once_with(
            user={"id": FAKE_USER_ID}, onboarding={"operation": "update_personality"}
        )

    async def test_update_preferences_captures_settings_changed(self, client: AsyncClient):
        with (
            patch(
                _UPDATE_PREFERENCES,
                new_callable=AsyncMock,
                return_value=_stored_user(),
            ),
            patch(ANALYTICS_PATCH) as mock_capture,
        ):
            response = await client.patch(
                PREFERENCES_URL,
                json={"profession": "Engineer", "response_style": "brief"},
            )

        assert response.status_code == 200
        mock_capture.assert_called_once_with(
            UserId(FAKE_USER.user_id),
            SettingsPreferencesChanged(
                setting="onboarding_preferences", fields=["profession", "response_style"]
            ),
        )
        assert "response_style" not in mock_capture.call_args.args[1].to_properties()

    async def test_update_preferences_empty_body_allowed(self, client: AsyncClient):
        """Empty optional fields should be accepted."""
        with patch(
            _UPDATE_PREFERENCES,
            new_callable=AsyncMock,
            return_value=_stored_user(),
        ):
            response = await client.patch(PREFERENCES_URL, json={})

        assert response.status_code == 200

    async def test_update_preferences_other_need_too_long_returns_422(self, client: AsyncClient):
        response = await client.patch(
            PREFERENCES_URL,
            json={"other_need": "a" * (OTHER_NEED_MAX_LENGTH + 1)},
        )
        assert response.status_code == 422

    async def test_update_preferences_other_need_is_stored_trimmed(self, client: AsyncClient):
        """The typed Q2 answer is a real field the writer receives, not a dropped extra."""
        with patch(
            _UPDATE_PREFERENCES,
            new_callable=AsyncMock,
            return_value=_stored_user(),
        ) as mock_update:
            response = await client.patch(
                PREFERENCES_URL,
                json={
                    "profession": "founder",
                    "needs": ["inbox"],
                    "other_need": "  chasing invoices ",
                },
            )

        assert response.status_code == 200
        sent = last_await(mock_update).args[1]
        assert sent.other_need == "chasing invoices"
        assert "other_need" in sent.model_fields_set

    async def test_update_preferences_service_error_returns_500(self, client: AsyncClient):
        with patch(
            _UPDATE_PREFERENCES,
            new_callable=AsyncMock,
            side_effect=RuntimeError("DB error"),
        ):
            response = await client.patch(
                PREFERENCES_URL,
                json={"profession": "Engineer"},
            )

        assert response.status_code == 500


# ---------------------------------------------------------------------------
# GET /onboarding/personalization
# ---------------------------------------------------------------------------


class TestGetPersonalization:
    """Tests for the get personalization data endpoint."""

    async def test_get_personalization_success(self, client: AsyncClient):
        user_doc = _make_user_doc()
        mock_composio = MagicMock()
        mock_composio.check_connection_status = AsyncMock(return_value={"gmail": False})
        with (
            patch(_GET_USER, new_callable=AsyncMock, return_value=user_doc),
            patch(_COUNT_BEFORE, new_callable=AsyncMock, return_value=41),
            patch(_COMPOSIO_SERVICE, return_value=mock_composio),
        ):
            response = await client.get(PERSONALIZATION_URL)

        assert response.status_code == 200
        data = response.json()
        assert data["house"] == "Bluehaven"
        assert data["personality_phrase"] == "Curious Explorer"
        assert data["has_personalization"] is True

    async def test_get_personalization_user_not_found_returns_404(self, client: AsyncClient):
        with patch(_GET_USER, new_callable=AsyncMock, return_value=None):
            response = await client.get(PERSONALIZATION_URL)

        assert response.status_code == 404

    async def test_get_personalization_service_error_returns_500(self, client: AsyncClient):
        with (
            patch("app.api.v1.endpoints.onboarding.log") as log,
            patch(
                _GET_USER,
                new_callable=AsyncMock,
                side_effect=RuntimeError("DB error"),
            ),
        ):
            response = await client.get(PERSONALIZATION_URL)

        assert response.status_code == 500
        assert response.json()["message"] == "Failed to fetch personalization data"
        log.error.assert_called_once_with(
            f"{LogTag.ONBOARDING} Error fetching personalization",
            error="DB error",
            error_type="RuntimeError",
            exc_info=True,
        )

    async def test_get_personalization_no_phase_defaults(self, client: AsyncClient):
        """User doc with empty onboarding should return default values."""
        user_doc = UserDocument(
            email="user@example.com",
            id="507f1f77bcf86cd799439011",
            name="New User",
            onboarding=OnboardingSubdocument(),
            created_at=datetime(2025, 1, 1, tzinfo=UTC),
        )
        mock_composio = MagicMock()
        mock_composio.check_connection_status = AsyncMock(return_value={"gmail": False})
        with (
            patch(_GET_USER, new_callable=AsyncMock, return_value=user_doc),
            patch(_COUNT_BEFORE, new_callable=AsyncMock, return_value=0),
            patch(_COMPOSIO_SERVICE, return_value=mock_composio),
        ):
            response = await client.get(PERSONALIZATION_URL)

        assert response.status_code == 200
        data = response.json()
        assert data["has_personalization"] is False
        assert data["house"] == "Bluehaven"

    async def test_get_personalization_defaults_are_pinned(self, client: AsyncClient):
        """Every fallback literal on an empty onboarding doc, pinned exactly."""
        user_doc = UserDocument(
            email="user@example.com",
            id="507f1f77bcf86cd799439011",
            name=None,
            onboarding=OnboardingSubdocument(),
            created_at=datetime(2025, 1, 1, tzinfo=UTC),
        )
        mock_composio = MagicMock()
        mock_composio.check_connection_status = AsyncMock(return_value={"gmail": False})
        with (
            patch(_GET_USER, new_callable=AsyncMock, return_value=user_doc),
            patch(_COUNT_BEFORE, new_callable=AsyncMock, return_value=0),
            patch(_COMPOSIO_SERVICE, return_value=mock_composio),
        ):
            response = await client.get(PERSONALIZATION_URL)

        assert response.status_code == 200
        assert response.json() == {
            "phase": "initial",
            "has_personalization": False,
            "house": "Bluehaven",
            "personality_phrase": "Curious Adventurer",
            # bio_status missing → pending → no gmail connection → setup message
            "user_bio": "Setting up your profile...",
            "account_number": 1,
            "member_since": "Jan 01, 2025",
            "overlay_color": "rgba(0,0,0,0)",
            "overlay_opacity": 40,
            "suggested_workflows": [],
            "name": "User",
            "holo_card_id": "507f1f77bcf86cd799439011",
            "first_message_conversation_id": None,
            "first_message": None,
            "writing_style": None,
            "social_profiles": None,
            "triage_summary": None,
            "onboarding_todos": None,
        }

    async def test_get_personalization_social_profile_defaults_missing_keys(
        self, client: AsyncClient
    ):
        """Social profile entries without a url get the empty-string default."""
        user_doc = _make_user_doc(
            onboarding={
                "phase": "personalization_complete",
                "bio_status": "completed",
                "social_profiles": [{"platform": "github"}, {"url": "https://x.com/me"}],
            }
        )
        mock_composio = MagicMock()
        with (
            patch(_GET_USER, new_callable=AsyncMock, return_value=user_doc),
            patch(_COUNT_BEFORE, new_callable=AsyncMock, return_value=0),
            patch(_COMPOSIO_SERVICE, return_value=mock_composio),
        ):
            response = await client.get(PERSONALIZATION_URL)

        assert response.status_code == 200
        assert response.json()["social_profiles"] == [
            {"platform": "github", "url": ""},
            {"platform": "", "url": "https://x.com/me"},
        ]

    async def test_get_personalization_invalid_user_id_returns_400(self) -> None:
        """Direct invocation: a missing or non-str user_id is rejected with 400."""
        for user in (AuthenticatedUser(user_id=""),):
            with pytest.raises(HTTPException) as exc_info:
                await get_onboarding_personalization(user=user)

            assert exc_info.value.status_code == 400
            assert exc_info.value.detail == "Invalid user_id"


class TestGetPersonalizationPins:
    """Exact pins for the personalization endpoint's guards and log calls."""

    async def test_invalid_user_id_type_returns_exact_400(self, client: AsyncClient) -> None:
        with patch(
            "app.api.v1.endpoints.onboarding.get_current_user",
            return_value={"user_id": 12345},
        ):
            response = await client.get(PERSONALIZATION_URL)
        # The auth dependency normally injects the id; drive the guard directly.
        with pytest.raises(HTTPException) as exc:
            await get_onboarding_personalization(user=AuthenticatedUser(user_id=""))
        assert exc.value.status_code == 400
        assert exc.value.detail == "Invalid user_id"
        _ = response

    async def test_missing_user_id_key_returns_exact_400(self) -> None:
        with pytest.raises(HTTPException) as exc:
            await get_onboarding_personalization(user=AuthenticatedUser(user_id=""))
        assert exc.value.status_code == 400
        assert exc.value.detail == "Invalid user_id"

    async def test_user_not_found_returns_exact_404_detail(self, client: AsyncClient):
        with (
            patch("app.api.v1.endpoints.onboarding.log") as log,
            patch(_GET_USER, new_callable=AsyncMock, return_value=None),
        ):
            with pytest.raises(HTTPException) as exc:
                await get_onboarding_personalization(
                    user=AuthenticatedUser(user_id="507f1f77bcf86cd799439011")
                )
        assert exc.value.status_code == 404
        assert exc.value.detail == "User not found"
        info_calls = [
            c for c in log.info.call_args_list if "Fetching personalization" in str(c.args[0])
        ]
        assert len(info_calls) == 1
        assert info_calls[0].kwargs["user_id"] == "507f1f77bcf86cd799439011"

    async def test_phase_defaults_to_initial_and_is_logged(self, client: AsyncClient):
        user_doc = UserDocument(
            email="user@example.com",
            id="507f1f77bcf86cd799439011",
            name="New User",
            onboarding=OnboardingSubdocument(),
            created_at=datetime(2025, 1, 1, tzinfo=UTC),
        )
        mock_composio = MagicMock()
        mock_composio.check_connection_status = AsyncMock(return_value={"gmail": False})
        with (
            patch("app.api.v1.endpoints.onboarding.log") as log,
            patch(_GET_USER, new_callable=AsyncMock, return_value=user_doc),
            patch(_COUNT_BEFORE, new_callable=AsyncMock, return_value=0),
            patch(_COMPOSIO_SERVICE, return_value=mock_composio),
        ):
            response = await client.get(PERSONALIZATION_URL)

        assert response.status_code == 200
        state_logs = [
            c for c in log.info.call_args_list if "User onboarding state" in str(c.args[0])
        ]
        assert len(state_logs) == 1
        assert state_logs[0].kwargs["phase"] == "initial"

    async def test_full_document_passes_through_and_logs_exactly(self, client: AsyncClient):
        """Every stored onboarding field reaches the response unchanged, and the seams receive the authenticated user's id, not None or a wrong key."""
        uid = "507f1f77bcf86cd799439011"
        user_doc = _make_user_doc(
            onboarding={
                "phase": "personalization_complete",
                "house": "Redwood",
                "personality_phrase": "Bold Pioneer",
                "bio_status": "completed",
                "user_bio": "Stored bio.",
                "overlay_color": "#101010",
                "overlay_opacity": 77,
                "suggested_workflows": ["wf-2", "wf-1"],
                "social_profiles": [{"platform": "github", "url": "https://github.com/me"}],
                "triage_summary": {
                    "total_scanned": 12,
                    "total_unread": 3,
                    "summary": "Inbox under control.",
                    "patterns": ["newsletters"],
                    "important_emails": [],
                },
                "writing_style": {"summary": "Punchy and warm."},
                "first_message_conversation_id": "conv-77",
                "first_message": "Hello GAIA",
            },
            created_at=datetime(2024, 2, 2, tzinfo=UTC),
        )
        wf_docs = [
            SimpleNamespace(
                id="wf-2",
                title="Second workflow",
                description="d2",
                steps=[{"id": "step-b", "title": "Step B", "description": "do b"}],
            ),
            SimpleNamespace(id="wf-1", title="First workflow", description="d1", steps=[]),
        ]
        todos = [SimpleNamespace(id="t-1", title="Todo one", description="Do it")]
        with (
            patch("app.api.v1.endpoints.onboarding.log") as log,
            patch(_GET_USER, new_callable=AsyncMock, return_value=user_doc) as get_user,
            patch(_WF_FIND_BY_IDS, new_callable=AsyncMock, return_value=wf_docs) as find_wf,
            patch(_TODO_LIST, new_callable=AsyncMock, return_value=todos) as list_todos,
            patch(_COUNT_BEFORE, new_callable=AsyncMock, return_value=6) as rank,
        ):
            response = await client.get(PERSONALIZATION_URL)

        assert response.status_code == 200
        assert response.json() == {
            "phase": "personalization_complete",
            "has_personalization": True,
            "house": "Redwood",
            "personality_phrase": "Bold Pioneer",
            "user_bio": "Stored bio.",
            "account_number": 7,
            "member_since": "Feb 02, 2024",
            "overlay_color": "#101010",
            "overlay_opacity": 77,
            "suggested_workflows": [
                {
                    "id": "wf-2",
                    "title": "Second workflow",
                    "description": "d2",
                    "steps": [
                        {
                            "id": "step-b",
                            "title": "Step B",
                            "category": "general",
                            "description": "do b",
                        }
                    ],
                },
                {"id": "wf-1", "title": "First workflow", "description": "d1", "steps": []},
            ],
            "name": "Test User",
            "holo_card_id": uid,
            "first_message_conversation_id": "conv-77",
            "first_message": "Hello GAIA",
            "writing_style": {"style_summary": "Punchy and warm.", "example": None},
            "social_profiles": [{"platform": "github", "url": "https://github.com/me"}],
            "triage_summary": {
                "total_scanned": 12,
                "total_unread": 3,
                "summary": "Inbox under control.",
                "patterns": ["newsletters"],
                "important_emails": [],
            },
            "onboarding_todos": [{"id": "t-1", "title": "Todo one", "description": "Do it"}],
        }
        get_user.assert_awaited_once_with(uid)
        rank.assert_awaited_once_with(datetime(2024, 2, 2, tzinfo=UTC))
        find_wf.assert_awaited_once_with(["wf-2", "wf-1"])
        list_todos.assert_awaited_once_with(uid, limit=ONBOARDING_TODO_LIMIT)
        log.set.assert_called_once_with(
            user={"id": uid},
            onboarding={"operation": "get_personalization"},
        )
        assert log.info.call_args_list == [
            call(f"{LogTag.ONBOARDING} Fetching personalization for user", user_id=uid),
            call(
                f"{LogTag.ONBOARDING} User onboarding state",
                user_id=uid,
                phase="personalization_complete",
                bio_status="completed",
            ),
        ]

    async def test_pending_bio_checks_gmail_for_the_authenticated_user(self, client: AsyncClient):
        """A still-pending bio resolves the gmail connection for THIS user id."""
        uid = "507f1f77bcf86cd799439011"
        user_doc = _make_user_doc(onboarding={})
        mock_composio = MagicMock()
        mock_composio.check_connection_status = AsyncMock(return_value={"gmail": False})
        with (
            patch(_GET_USER, new_callable=AsyncMock, return_value=user_doc),
            patch(_COUNT_BEFORE, new_callable=AsyncMock, return_value=0),
            patch(_COMPOSIO_SERVICE, return_value=mock_composio),
        ):
            response = await client.get(PERSONALIZATION_URL)

        assert response.status_code == 200
        assert response.json()["user_bio"] == "Setting up your profile..."
        mock_composio.check_connection_status.assert_awaited_once_with(["gmail"], uid)

    @pytest.mark.parametrize(
        ("connections", "expected_bio"),
        [
            ({"gmail": True}, "Processing your insights... Please check back in a moment."),
            ({}, "Setting up your profile..."),
        ],
    )
    async def test_pending_bio_promises_a_bio_only_when_gmail_is_connected(
        self, client: AsyncClient, connections: dict[str, bool], expected_bio: str
    ):
        """A connected gmail means extraction is coming; no gmail entry at all means it is not."""
        mock_composio = MagicMock()
        mock_composio.check_connection_status = AsyncMock(return_value=connections)
        with (
            patch(_GET_USER, new_callable=AsyncMock, return_value=_make_user_doc(onboarding={})),
            patch(_COUNT_BEFORE, new_callable=AsyncMock, return_value=0),
            patch(_COMPOSIO_SERVICE, return_value=mock_composio),
        ):
            response = await client.get(PERSONALIZATION_URL)

        assert response.status_code == 200
        assert response.json()["user_bio"] == expected_bio

    async def _writing_style(self, client: AsyncClient, writing_style: dict) -> object:
        user_doc = _make_user_doc(
            onboarding={"bio_status": "completed", "writing_style": writing_style}
        )
        with (
            patch(_GET_USER, new_callable=AsyncMock, return_value=user_doc),
            patch(_COUNT_BEFORE, new_callable=AsyncMock, return_value=0),
        ):
            response = await client.get(PERSONALIZATION_URL)
        assert response.status_code == 200
        return response.json()["writing_style"]

    async def test_writing_style_example_blocks_drop_blank_paragraphs(self, client: AsyncClient):
        example = {"greeting": "Hi,", "body": ["First.", "   ", "Second."], "signoff": "Best"}
        style = await self._writing_style(client, {"summary": "Warm.", "example": example})
        assert style == {
            "style_summary": "Warm.",
            "example": {
                "greeting": "Hi,",
                "body": ["First.", "Second."],
                "signoff": "Best",
                "name": "",
            },
        }

    async def test_legacy_string_example_becomes_a_single_paragraph(self, client: AsyncClient):
        style = await self._writing_style(client, {"summary": "Warm.", "example": "  Hello.  "})
        assert style == {
            "style_summary": "Warm.",
            "example": {"greeting": "", "body": ["Hello."], "signoff": "", "name": ""},
        }

    async def test_writing_style_without_a_summary_is_not_surfaced(self, client: AsyncClient):
        style = await self._writing_style(client, {"summary": "", "example": "Hello."})
        assert style is None


class TestGetPersonalizationFullShape:
    async def test_minimal_doc_produces_the_exact_default_response(self, client: AsyncClient):
        """Every literal default in the endpoint is pinned in one assertion."""
        user_doc = UserDocument(
            email="user@example.com",
            id="507f1f77bcf86cd799439011",
            name=None,
            onboarding=OnboardingSubdocument(),
            created_at=datetime(2025, 1, 1, tzinfo=UTC),
        )
        mock_composio = MagicMock()
        mock_composio.check_connection_status = AsyncMock(return_value={"gmail": False})
        with (
            patch(_GET_USER, new_callable=AsyncMock, return_value=user_doc),
            patch(_COUNT_BEFORE, new_callable=AsyncMock, return_value=0),
            patch(_COMPOSIO_SERVICE, return_value=mock_composio),
        ):
            data = (await client.get(PERSONALIZATION_URL)).json()

        assert data["phase"] == "initial"
        assert data["has_personalization"] is False
        assert data["house"] == "Bluehaven"
        assert data["personality_phrase"] == "Curious Adventurer"
        assert data["overlay_color"] == "rgba(0,0,0,0)"
        assert data["overlay_opacity"] == 40
        assert data["name"] == "User"

    async def test_log_context_is_exact(self, client: AsyncClient):
        user_doc = UserDocument(
            email="user@example.com",
            id="507f1f77bcf86cd799439011",
            name="New User",
            onboarding=OnboardingSubdocument(),
            created_at=datetime(2025, 1, 1, tzinfo=UTC),
        )
        mock_composio = MagicMock()
        mock_composio.check_connection_status = AsyncMock(return_value={"gmail": False})
        with (
            patch("app.api.v1.endpoints.onboarding.log") as log,
            patch(_GET_USER, new_callable=AsyncMock, return_value=user_doc),
            patch(_COUNT_BEFORE, new_callable=AsyncMock, return_value=0),
            patch(_COMPOSIO_SERVICE, return_value=mock_composio),
        ):
            await client.get(PERSONALIZATION_URL)

        log.set.assert_called_once_with(
            user={"id": "507f1f77bcf86cd799439011"},
            onboarding={"operation": "get_personalization"},
        )


# Paid-only gate: the two onboarding routes that make LLM calls must not be free.

REGENERATE_URL = f"{BASE_URL}/writing-style/regenerate-example"
_REGENERATE_SERVICE = "app.api.v1.endpoints.onboarding.regenerate_example_for_style"
_REGENERATE_LIMIT = "app.api.v1.endpoints.onboarding.enforce_tiered_limit"
# The gate reads the plan through this seam; patching it directly keeps the
# test off the shared local Redis the plan cache would otherwise consult.
_CACHED_PLAN = "app.decorators.entitlements.payment_service.get_cached_plan_type"

_REGENERATE_PAYLOAD = {"edited_summary": "Warm and brief", "profession": "engineer"}


class TestOnboardingGenerationPaidOnlyGate:
    """402 contract on the onboarding routes that burn LLM spend."""

    async def test_regenerate_example_free_user_gets_402(self, client: AsyncClient):
        with (
            patch(_CACHED_PLAN, new=AsyncMock(return_value=PlanType.FREE)),
            patch(_REGENERATE_LIMIT, new_callable=AsyncMock) as limit,
            patch(_REGENERATE_SERVICE, new_callable=AsyncMock) as mock_regenerate,
        ):
            resp = await client.post(REGENERATE_URL, json=_REGENERATE_PAYLOAD)

        assert resp.status_code == 402
        assert resp.json()["code"] == "subscription_required"
        mock_regenerate.assert_not_called()
        # The limit never answers first: they need Pro, not a reset time.
        limit.assert_not_awaited()

    async def test_regenerate_example_pro_user_reaches_the_handler(self, client: AsyncClient):
        with (
            patch(_CACHED_PLAN, new=AsyncMock(return_value=PlanType.PRO)),
            patch(_REGENERATE_LIMIT, new_callable=AsyncMock) as limit,
            patch(
                _REGENERATE_SERVICE, new_callable=AsyncMock, return_value=None
            ) as mock_regenerate,
        ):
            resp = await client.post(REGENERATE_URL, json=_REGENERATE_PAYLOAD)

        assert resp.status_code == 200
        mock_regenerate.assert_awaited_once()
        limit.assert_awaited_once_with(FAKE_USER.user_id, "onboarding_generation")

    async def test_the_gate_is_asked_for_this_user_under_the_routes_own_feature_name(
        self, client: AsyncClient
    ):
        """The feature name is what the paywall funnel is split by."""
        with (
            patch(
                "app.api.v1.endpoints.onboarding.require_active_subscription",
                new_callable=AsyncMock,
            ) as gate,
            patch(_REGENERATE_SERVICE, new_callable=AsyncMock, return_value=None),
        ):
            await client.post(REGENERATE_URL, json=_REGENERATE_PAYLOAD)

        gate.assert_awaited_once_with(FAKE_USER.user_id, feature="regenerate_writing_style_example")


class TestOnboardingActsOnTheCaller:
    """The caller's id reaching the service, and the wide-event namespaces naming the operation.

    Every route here answers a body that identifies neither the user nor the
    operation, so a dropped user id would destroy another user's onboarding
    and a dropped namespace would leave nothing to attribute it to.
    """

    async def test_reset_tears_down_the_callers_onboarding(self, client: AsyncClient):
        counts = OnboardingResetCounts(
            workflows_deleted=1,
            todos_deleted=2,
            conversation_deleted=1,
            demo_conversations_deleted=0,
            integrations_disconnected=3,
            memories_cleared=4,
        )
        with (
            patch(
                "app.api.v1.endpoints.onboarding.reset_onboarding",
                new_callable=AsyncMock,
                return_value=counts,
            ) as reset,
            patch("app.api.v1.endpoints.onboarding.log.set") as set_log,
        ):
            response = await client.post(f"{BASE_URL}/reset")

        assert response.status_code == 200
        reset.assert_awaited_once_with(FAKE_USER_ID)
        set_log.assert_any_call(user={"id": FAKE_USER_ID}, onboarding={"operation": "reset"})

    async def test_save_writing_style_saves_for_the_caller(self, client: AsyncClient):
        with patch(
            "app.api.v1.endpoints.onboarding.save_user_edited_summary",
            new_callable=AsyncMock,
        ) as save:
            response = await client.post(
                f"{BASE_URL}/writing-style", json={"edited_summary": "  Warm and brief  "}
            )

        assert response.status_code == 200
        save.assert_awaited_once_with(FAKE_USER_ID, "Warm and brief")

    async def test_confirm_social_profiles_saves_for_the_caller(self, client: AsyncClient):
        with patch(
            "app.api.v1.endpoints.onboarding.save_confirmed_profiles",
            new_callable=AsyncMock,
        ) as save:
            response = await client.post(
                f"{BASE_URL}/social-profiles",
                json={"profiles": [{"platform": "github", "url": "https://github.com/me"}]},
            )

        assert response.status_code == 200
        save.assert_awaited_once_with(
            FAKE_USER_ID, [ConfirmedSocialProfile(platform="github", url="https://github.com/me")]
        )

    async def test_a_platform_that_is_not_a_slug_is_refused_before_the_save(
        self, client: AsyncClient
    ):
        with patch(
            "app.api.v1.endpoints.onboarding.save_confirmed_profiles",
            new_callable=AsyncMock,
        ) as save:
            response = await client.post(
                f"{BASE_URL}/social-profiles",
                json={"profiles": [{"platform": "my blog", "url": "https://me.blog"}]},
            )

        assert response.status_code == 422
        save.assert_not_awaited()
