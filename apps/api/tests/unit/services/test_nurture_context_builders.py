"""Unit tests for the nurture step context builders (app/services/nurture/context_builders.py).

Each builder adapts a nurture step's copy to what the user has already set
up, merging its keys over the engine's base context. The cta_label overrides
are the critical branches — a step that asks the user to connect an
integration they already have is dead copy.
"""

from unittest.mock import AsyncMock, patch

from app.constants.integrations import GMAIL_INTEGRATION_ID, GOOGLE_CALENDAR_INTEGRATION_ID
from app.models.user_models import OnboardingNeed, UserDocument
from app.services.nurture.context_builders import CONTEXT_BUILDERS, google_connection_status
from app.services.nurture.need_lines import NEED_LINES


def _user(user_id: str = "a24a7f55f278dd49fb1f99c5", **overrides) -> UserDocument:
    return UserDocument(id=user_id, email="u@example.com", **overrides)


def _statuses(gmail: bool, calendar: bool) -> dict[str, bool]:
    return {GMAIL_INTEGRATION_ID: gmail, GOOGLE_CALENDAR_INTEGRATION_ID: calendar}


class TestGoogleConnectionStatus:
    @patch(
        "app.services.nurture.context_builders.check_multiple_integrations_status",
        new_callable=AsyncMock,
    )
    async def test_both_connected_returns_flags_without_cta_override(self, mock_check) -> None:
        mock_check.return_value = _statuses(gmail=True, calendar=True)
        assert await google_connection_status(_user()) == {
            "gmail_connected": True,
            "calendar_connected": True,
        }

    @patch(
        "app.services.nurture.context_builders.check_multiple_integrations_status",
        new_callable=AsyncMock,
    )
    async def test_neither_connected_returns_flags_without_cta_override(self, mock_check) -> None:
        mock_check.return_value = _statuses(gmail=False, calendar=False)
        assert await google_connection_status(_user()) == {
            "gmail_connected": False,
            "calendar_connected": False,
        }

    @patch(
        "app.services.nurture.context_builders.check_multiple_integrations_status",
        new_callable=AsyncMock,
    )
    async def test_calendar_missing_asks_to_connect_calendar(self, mock_check) -> None:
        mock_check.return_value = _statuses(gmail=True, calendar=False)
        assert await google_connection_status(_user()) == {
            "gmail_connected": True,
            "calendar_connected": False,
            "cta_label": "Connect Google Calendar",
        }

    @patch(
        "app.services.nurture.context_builders.check_multiple_integrations_status",
        new_callable=AsyncMock,
    )
    async def test_gmail_missing_asks_to_connect_gmail(self, mock_check) -> None:
        mock_check.return_value = _statuses(gmail=False, calendar=True)
        assert await google_connection_status(_user()) == {
            "gmail_connected": False,
            "calendar_connected": True,
            "cta_label": "Connect Gmail",
        }

    @patch(
        "app.services.nurture.context_builders.check_multiple_integrations_status",
        new_callable=AsyncMock,
    )
    async def test_checks_both_google_integrations_for_user(self, mock_check) -> None:
        mock_check.return_value = _statuses(gmail=True, calendar=True)
        await google_connection_status(_user("086cd6f120b8c934031754b9"))
        mock_check.assert_awaited_once_with(
            [GMAIL_INTEGRATION_ID, GOOGLE_CALENDAR_INTEGRATION_ID], "086cd6f120b8c934031754b9"
        )


def test_context_builders_map_exposes_every_builder() -> None:
    assert set(CONTEXT_BUILDERS) == {
        "google_connection_status",
        "picked_need",
        "questions_left",
        "why_left_links",
    }
    for builder in CONTEXT_BUILDERS.values():
        assert callable(builder)


def test_every_need_has_a_subject_that_agrees_and_a_line_to_try() -> None:
    assert set(NEED_LINES) == set(OnboardingNeed)
    for need, line in NEED_LINES.items():
        assert line.subject.startswith("your ") and line.subject.endswith(" still waiting"), need
        noun, verb = line.waiting.split()[-2:]
        plural = noun.endswith("s") and noun not in {"progress", "business"}
        assert verb == ("are" if plural else "is"), need
        assert line.try_it.startswith("Give it ") and line.try_it.endswith(" you'll know."), need
