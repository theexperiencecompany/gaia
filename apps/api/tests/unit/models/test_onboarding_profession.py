"""A profession is validated the same way wherever it enters: the request, the preferences model and a stored row."""

import pytest

from app.models.user_models import OnboardingPreferences, OnboardingRequest, UserDocument

pytestmark = pytest.mark.unit

# Nothing alphabetic, or an embedded newline/tab: what clean_profession refuses.
REFUSED_PROFESSIONS = ("12345", "---", "3.14", "Founder\nCEO", "Data\tScientist", "🚀")


def _user_row(profession: object) -> dict[str, object]:
    return {
        "_id": "507f1f77bcf86cd799439011",
        "email": "someone@example.com",
        "onboarding": {"preferences": {"profession": profession, "response_style": "warm"}},
    }


class TestProfessionValidation:
    @pytest.mark.parametrize("profession", REFUSED_PROFESSIONS)
    def test_the_write_path_refuses_it(self, profession: str) -> None:
        with pytest.raises(ValueError):
            OnboardingRequest(profession=profession, needs=[])

        with pytest.raises(ValueError):
            OnboardingPreferences(profession=profession)

    @pytest.mark.parametrize("profession", REFUSED_PROFESSIONS)
    def test_a_stored_row_holding_it_fails_validation(self, profession: str) -> None:
        with pytest.raises(ValueError):
            UserDocument.model_validate(_user_row(profession))

    def test_a_valid_stored_profession_is_untouched(self) -> None:
        document = UserDocument.model_validate(_user_row("Software Engineer"))

        assert document.onboarding is not None
        assert document.onboarding.preferences is not None
        assert document.onboarding.preferences.profession == "Software Engineer"
        assert document.onboarding.preferences.response_style == "warm"

    def test_an_empty_profession_reads_as_unset(self) -> None:
        document = UserDocument.model_validate(_user_row(""))

        assert document.onboarding is not None
        assert document.onboarding.preferences is not None
        assert document.onboarding.preferences.profession is None
