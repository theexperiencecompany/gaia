"""Unit tests for the nurture skip predicates (app/services/nurture/predicates.py).

Each predicate decides whether a nurture step is skipped for a user. The
predicates are the gate before any nurture email is sent — a regression
here silently stops or spams the sequence, so every branch is pinned.
"""

from unittest.mock import AsyncMock, patch

import pytest

from app.constants.integrations import GMAIL_INTEGRATION_ID, GOOGLE_CALENDAR_INTEGRATION_ID
from app.constants.tasks import TaskAssignee
from app.models.user_models import UserDocument
from app.services.nurture.predicates import (
    SKIP_PREDICATES,
    google_suite_connected,
    has_handed_over,
    linked_platform,
    onboarding_completed,
    stopped_in_questions,
    used_chat,
    used_gaia,
    uses_own_tasks,
)

COUNT_MADE = "app.services.nurture.predicates.task_repository.count_made"


def _user(user_id: str = "a24a7f55f278dd49fb1f99c5", **overrides) -> UserDocument:
    return UserDocument(id=user_id, email="u@example.com", **overrides)


class TestOnboardingCompleted:
    async def test_true_when_marked_completed(self) -> None:
        assert await onboarding_completed(_user(onboarding={"completed": True})) is True

    async def test_false_when_not_completed(self) -> None:
        assert await onboarding_completed(_user()) is False
        assert await onboarding_completed(_user(onboarding={"completed": False})) is False


class TestUsedChat:
    @patch(
        "app.services.nurture.predicates.conversation_repository.count_non_onboarding",
        new_callable=AsyncMock,
    )
    async def test_true_with_a_real_conversation(self, mock_count) -> None:
        mock_count.return_value = 1
        assert await used_chat(_user()) is True
        mock_count.assert_awaited_once_with("a24a7f55f278dd49fb1f99c5")

    @patch(
        "app.services.nurture.predicates.conversation_repository.count_non_onboarding",
        new_callable=AsyncMock,
    )
    async def test_false_without_conversations(self, mock_count) -> None:
        mock_count.return_value = 0
        assert await used_chat(_user()) is False


class TestGoogleSuiteConnected:
    @patch(
        "app.services.nurture.predicates.check_multiple_integrations_status", new_callable=AsyncMock
    )
    async def test_true_when_both_connected(self, mock_check) -> None:
        mock_check.return_value = {GMAIL_INTEGRATION_ID: True, GOOGLE_CALENDAR_INTEGRATION_ID: True}
        assert await google_suite_connected(_user()) is True

    @patch(
        "app.services.nurture.predicates.check_multiple_integrations_status", new_callable=AsyncMock
    )
    async def test_false_when_only_one_connected(self, mock_check) -> None:
        mock_check.return_value = {
            GMAIL_INTEGRATION_ID: True,
            GOOGLE_CALENDAR_INTEGRATION_ID: False,
        }
        assert await google_suite_connected(_user()) is False


class TestUsesOwnTasks:
    @pytest.mark.parametrize(("made", "uses"), [(4, False), (5, True)])
    async def test_five_tasks_of_their_own_count_as_using_it(self, made: int, uses: bool) -> None:
        with patch(COUNT_MADE, AsyncMock(return_value=made)) as count:
            assert await uses_own_tasks(_user()) is uses
        count.assert_awaited_once_with(_user().id, TaskAssignee.USER)


class TestHasHandedOver:
    @pytest.mark.parametrize(("made", "has"), [(0, False), (1, True)])
    async def test_one_task_gaia_does_is_enough(self, made: int, has: bool) -> None:
        with patch(COUNT_MADE, AsyncMock(return_value=made)) as count:
            assert await has_handed_over(_user()) is has
        count.assert_awaited_once_with(_user().id, TaskAssignee.GAIA)


class TestLinkedPlatform:
    async def test_true_when_any_platform_has_an_id(self) -> None:
        user = _user(platform_links={"whatsapp": {"id": "w-1"}})
        assert await linked_platform(user) is True

    async def test_false_when_links_empty_or_unlinked(self) -> None:
        assert await linked_platform(_user()) is False
        user = _user(platform_links={})
        assert await linked_platform(user) is False


def test_skip_predicates_map_exposes_every_predicate() -> None:
    assert set(SKIP_PREDICATES) == {
        "onboarding_completed",
        "used_chat",
        "google_suite_connected",
        "uses_own_tasks",
        "has_handed_over",
        "linked_platform",
    }
    for predicate in SKIP_PREDICATES.values():
        assert callable(predicate)


@pytest.mark.parametrize(
    ("onboarding", "stopped"),
    [
        (None, False),
        ({"completed": True, "preferences": {"profession": "founder"}}, False),
        (
            {
                "preferences": {"profession": "founder"},
                "steps_reached": {"questions_answered": "2026-06-01T00:00:00Z"},
            },
            False,
        ),
        ({"preferences": None}, False),
        ({"preferences": {"needs": ["inbox"]}}, False),
        ({"preferences": {"profession": "founder"}}, True),
    ],
)
async def test_stopped_in_questions_needs_a_saved_answer_and_no_finish(
    onboarding: dict[str, object] | None, stopped: bool
) -> None:
    assert await stopped_in_questions(_user(onboarding=onboarding)) is stopped


async def test_used_gaia_asks_about_this_account() -> None:
    with patch(
        "app.services.nurture.predicates.conversation_repository.has_sent_message",
        new=AsyncMock(return_value=True),
    ) as sent:
        assert await used_gaia(_user()) is True

    sent.assert_awaited_once_with("a24a7f55f278dd49fb1f99c5")
