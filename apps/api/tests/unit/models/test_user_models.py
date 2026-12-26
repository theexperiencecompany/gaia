"""Unit tests for user Pydantic models."""

from datetime import UTC, datetime

from pydantic import ValidationError
import pytest

from app.constants.email import EmailTopic
from app.models.user_models import (
    AuthenticatedUser,
    BioStatus,
    OnboardingNeed,
    OnboardingPhase,
    OnboardingPreferences,
    OnboardingRequest,
    UserDocument,
)
from app.services.notification.channel_preferences import wants_email

# ---------------------------------------------------------------------------
# OnboardingRequest.validate_timezone
# ---------------------------------------------------------------------------


class TestOnboardingRequestTimezone:
    """The timezone field is a ValidTimezone: canonical when known, refused when not."""

    def _build(self, timezone: object) -> OnboardingRequest:
        return OnboardingRequest.model_validate(
            {"profession": "Engineer", "needs": ["inbox"], "timezone": timezone}
        )

    @pytest.mark.parametrize(
        "tz",
        ["Asia/Kolkata", "America/New_York", "+05:30", "-08:00", "UTC"],
    )
    def test_valid_timezone_preserved(self, tz):
        m = self._build(tz)
        assert m.timezone == tz

    def test_valid_timezone_is_stripped(self):
        m = self._build("  Asia/Kolkata  ")
        assert m.timezone == "Asia/Kolkata"

    @pytest.mark.parametrize(
        "tz",
        ["Not/AZone", "Mars/Phobos", "+5:30", ""],
    )
    def test_invalid_timezone_raises(self, tz):
        with pytest.raises(ValidationError):
            self._build(tz)

    def test_none_timezone_allowed(self):
        m = self._build(None)
        assert m.timezone is None

    def test_a_lowercase_utc_is_stored_canonical(self):
        assert self._build("utc").timezone == "UTC"


@pytest.mark.unit
class TestOnboardingNeeds:
    """The needs a user picks are the closed OnboardingNeed set, at most NEEDS_MAX_SELECTION of them."""

    def test_known_needs_keep_their_order(self) -> None:
        prefs = OnboardingPreferences.model_validate(
            {"profession": "founder", "needs": ["inbox", "calendar"]}
        )

        assert prefs.needs == [OnboardingNeed.INBOX, OnboardingNeed.CALENDAR]

    def test_an_unknown_need_is_refused(self) -> None:
        with pytest.raises(ValidationError):
            OnboardingPreferences.model_validate({"profession": "founder", "needs": ["todos"]})

    def test_more_picks_than_the_cap_are_refused(self) -> None:
        with pytest.raises(ValidationError):
            OnboardingPreferences.model_validate(
                {"profession": "founder", "needs": ["inbox", "calendar", "reminders", "tools"]}
            )

    def test_the_request_model_rejects_an_unknown_need(self) -> None:
        with pytest.raises(ValidationError):
            OnboardingRequest.model_validate({"profession": "founder", "needs": ["todos"]})


# ---------------------------------------------------------------------------
# OnboardingSubdocument
# ---------------------------------------------------------------------------


@pytest.mark.unit
class TestOnboardingSubdocument:
    """The onboarding row is closed: every key it holds is declared and typed."""

    def test_an_unknown_key_is_refused(self) -> None:
        with pytest.raises(ValidationError):
            UserDocument.model_validate(
                {
                    "email": "user@example.com",
                    "id": "c6c289e49e9c05b214586038",
                    "onboarding": {"completed": True, "retired_wizard_step": 4},
                }
            )

    def test_declared_keys_are_coerced_to_their_real_types(self) -> None:
        doc = UserDocument.model_validate(
            {
                "email": "user@example.com",
                "id": "c6c289e49e9c05b214586038",
                "onboarding": {
                    "phase": "getting_started",
                    "bio_status": "processing",
                    "completed_at": "2026-01-02T03:04:05Z",
                    "gmail_personalization_at": "2026-01-02T03:04:06Z",
                    "preferences": {"profession": "Engineer", "needs": ["inbox"]},
                },
            }
        )

        onboarding = doc.onboarding
        assert onboarding is not None
        assert onboarding.phase is OnboardingPhase.GETTING_STARTED
        assert onboarding.bio_status is BioStatus.PROCESSING
        assert onboarding.completed_at == datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
        assert onboarding.gmail_personalization_at == datetime(2026, 1, 2, 3, 4, 6, tzinfo=UTC)
        assert onboarding.preferences is not None
        assert onboarding.preferences.needs == [OnboardingNeed.INBOX]

    def test_a_missing_subdocument_stays_none(self) -> None:
        assert (
            UserDocument.model_validate(
                {"email": "user@example.com", "id": "c6c289e49e9c05b214586038"}
            ).onboarding
            is None
        )


class TestOnboardingSubdocumentRefusesUnknownShapes:
    @pytest.mark.parametrize(
        "onboarding",
        [
            {"phase": "retired_phase"},
            {"bio_status": "weird"},
            {"phase": "pending"},
            {"bio_status": "initial"},
            {"phase": {"step": 3}},
            {"bio_status": 7},
            {"preferences": "brief"},
            {"preferences": ["brief"]},
        ],
        ids=[
            "unknown-phase",
            "unknown-bio-status",
            "bio-status-as-phase",
            "phase-as-bio-status",
            "non-string-phase",
            "non-string-bio-status",
            "string-preferences",
            "list-preferences",
        ],
    )
    def test_a_value_outside_its_type_fails_validation(self, onboarding: dict[str, object]) -> None:
        with pytest.raises(ValidationError):
            UserDocument.model_validate(
                {
                    "id": "507f1f77bcf86cd799439011",
                    "email": "old@example.com",
                    "onboarding": onboarding,
                }
            )

    def test_the_value_the_two_enums_share_coerces_on_both_fields(self) -> None:
        """The value "completed" is a genuine member of each enum."""
        doc = UserDocument.model_validate(
            {
                "id": "507f1f77bcf86cd799439011",
                "email": "old@example.com",
                "onboarding": {"phase": "completed", "bio_status": "completed"},
            }
        )
        assert doc.onboarding is not None
        assert doc.onboarding.phase is OnboardingPhase.COMPLETED
        assert doc.onboarding.bio_status is BioStatus.COMPLETED

    def test_a_known_phase_coerces_to_the_enum(self) -> None:
        doc = UserDocument.model_validate(
            {
                "id": "507f1f77bcf86cd799439011",
                "email": "new@example.com",
                "onboarding": {"phase": OnboardingPhase.COMPLETED.value},
            }
        )
        assert doc.onboarding is not None
        assert doc.onboarding.phase is OnboardingPhase.COMPLETED


class TestOnboardingPreferencesLanguage:
    """The browser locale is stored as its primary subtag, the key every consumer reads."""

    @pytest.mark.parametrize(
        ("raw", "stored"),
        [("de-DE", "de"), ("pt_BR", "pt"), (" ES ", "es"), ("fil-PH", "fil"), ("en", "en")],
    )
    def test_a_locale_is_reduced_to_its_language(self, raw: str, stored: str) -> None:
        assert OnboardingPreferences(language=raw).language == stored

    @pytest.mark.parametrize("raw", ["", "  ", "123", "x", "deutsch", "*-DE"])
    def test_anything_that_is_not_a_language_tag_is_unset(self, raw: str) -> None:
        assert OnboardingPreferences(language=raw).language is None


@pytest.mark.regression
def test_an_account_loads_with_a_choice_only_a_newer_build_knows_and_keeps_it() -> None:
    topics = {"tips": False, "a_later_topic": False}
    stored = UserDocument.model_validate(
        {
            "id": "c6c289e49e9c05b214586038",
            "email": "user@example.com",
            "email_topic_prefs": topics,
        }
    )
    signed_in = AuthenticatedUser(user_id=stored.id, email_topic_prefs=stored.email_topic_prefs)

    assert stored.email_topic_prefs == signed_in.email_topic_prefs == topics
    assert not wants_email(stored, EmailTopic.TIPS)
    assert wants_email(stored, EmailTopic.UPDATES)
