"""The activation checklist derives every done from a real signal at read time; only the collapse is persisted."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest

from app.models.brief_settings_models import BriefingSchedule
from app.models.briefing_state_models import BriefingStateDocument
from app.models.first_steps_models import (
    FirstStepKey,
    FirstStepsResponse,
    FirstStepsState,
    PhoneFirstStepKey,
)
from app.models.integration_models import UserIntegrationDocument
from app.models.user_models import UserDocument
from app.services.first_steps_service import (
    get_first_steps,
    get_phone_first_steps,
    set_first_steps_collapsed,
)
from app.services.system_workflows.registry import UNLISTED_KEYS
from app.utils.errors import AppError
from shared.py.analytics import UserId
from shared.py.analytics.catalog.onboarding import FirstStepsCollapsed

MODULE = "app.services.first_steps_service"
USER_ID = "507f1f77bcf86cd799439011"


def _user(**overrides: object) -> UserDocument:
    return UserDocument.model_validate({"id": USER_ID, "email": "test@example.com", **overrides})


@pytest.fixture
def repos():
    """Every signal false, user present, not collapsed — tests flip one at a time."""
    with (
        patch(f"{MODULE}.user_repository") as users,
        patch(f"{MODULE}.conversation_repository") as conversations,
        patch(f"{MODULE}.get_all_integrations_status", new_callable=AsyncMock) as integrations,
        patch(f"{MODULE}.workflow_repository") as workflows,
        patch(f"{MODULE}.capture") as capture,
    ):
        users.get = AsyncMock(return_value=_user())
        users.set_first_steps_collapsed = AsyncMock(return_value=True)
        conversations.has_sent_message = AsyncMock(return_value=False)
        integrations.return_value = {"gmail": False, "notion": False}
        workflows.count_for_user = AsyncMock(return_value=0)
        yield {
            "users": users,
            "conversations": conversations,
            "integrations": integrations,
            "workflows": workflows,
            "capture": capture,
        }


def _done(response: FirstStepsResponse) -> dict[FirstStepKey, bool]:
    return {step.key: step.done for step in response.steps}


def _assert_user_not_found(error: AppError) -> None:
    """Assert the 404 every entry point raises, including the id an operator needs."""
    assert error.status_code == 404
    assert error.message == "User not found"
    assert error.why == "no user document matches the authenticated session's id"
    assert error.meta == {"user_id": USER_ID}


@pytest.mark.unit
class TestFirstStepKey:
    def test_members_in_checklist_order(self) -> None:
        assert [key.value for key in FirstStepKey] == [
            "say_hi",
            "connect_integration",
            "link_platform",
            "create_workflow",
        ]


@pytest.mark.unit
class TestGetFirstSteps:
    async def test_fresh_user_has_every_step_open_and_is_expanded(self, repos) -> None:
        result = await get_first_steps(USER_ID)

        assert [step.key for step in result.steps] == list(FirstStepKey)
        assert _done(result) == dict.fromkeys(FirstStepKey, False)
        assert result.collapsed is False
        repos["users"].get.assert_awaited_once_with(USER_ID)

    async def test_say_hi_is_the_sent_message_signal(self, repos) -> None:
        repos["conversations"].has_sent_message.return_value = True

        result = await get_first_steps(USER_ID)

        assert _done(result)[FirstStepKey.SAY_HI] is True
        repos["conversations"].has_sent_message.assert_awaited_once_with(USER_ID)

    async def test_connect_integration_counts_any_connected_integration(self, repos) -> None:
        repos["integrations"].return_value = {"gmail": False, "notion": True}

        result = await get_first_steps(USER_ID)

        assert _done(result)[FirstStepKey.CONNECT_INTEGRATION] is True
        repos["integrations"].assert_awaited_once_with(USER_ID)

    async def test_connect_integration_counts_gmail(self, repos) -> None:
        """A Gmail account counts through the canonical connected-set reader."""
        repos["integrations"].return_value = {"gmail": True, "notion": False}

        assert _done(await get_first_steps(USER_ID))[FirstStepKey.CONNECT_INTEGRATION] is True

    async def test_link_platform_needs_a_link_with_an_id(self, repos) -> None:
        repos["users"].get.return_value = _user(platform_links={"telegram": {"id": "42"}})

        assert _done(await get_first_steps(USER_ID))[FirstStepKey.LINK_PLATFORM] is True

    async def test_link_platform_ignores_a_link_without_an_id(self, repos) -> None:
        repos["users"].get.return_value = _user(platform_links={"telegram": {"id": ""}})

        assert _done(await get_first_steps(USER_ID))[FirstStepKey.LINK_PLATFORM] is False

    async def test_create_workflow_is_done_at_the_very_first_workflow(self, repos) -> None:
        repos["workflows"].count_for_user.return_value = 1

        assert _done(await get_first_steps(USER_ID))[FirstStepKey.CREATE_WORKFLOW] is True

    async def test_create_workflow_excludes_todo_and_system_workflows(self, repos) -> None:
        repos["workflows"].count_for_user.return_value = 2

        result = await get_first_steps(USER_ID)

        assert _done(result)[FirstStepKey.CREATE_WORKFLOW] is True
        repos["workflows"].count_for_user.assert_awaited_once_with(
            USER_ID,
            unlisted_keys=UNLISTED_KEYS,
            exclude_todo_workflows=True,
            exclude_system_workflows=True,
        )

    async def test_collapsed_is_read_from_the_user_document(self, repos) -> None:
        repos["users"].get.return_value = _user(first_steps=FirstStepsState(collapsed=True))

        assert (await get_first_steps(USER_ID)).collapsed is True

    async def test_missing_user_is_a_404(self, repos) -> None:
        repos["users"].get.return_value = None

        with pytest.raises(AppError) as excinfo:
            await get_first_steps(USER_ID)
        _assert_user_not_found(excinfo.value)


@pytest.mark.unit
class TestSetFirstStepsCollapsed:
    @pytest.mark.parametrize("collapsed", [True, False])
    async def test_persists_either_direction_and_returns_the_checklist(
        self, repos, collapsed: bool
    ) -> None:
        repos["users"].get.return_value = _user(first_steps=FirstStepsState(collapsed=collapsed))
        repos["conversations"].has_sent_message.return_value = True

        result = await set_first_steps_collapsed(USER_ID, collapsed)

        repos["users"].set_first_steps_collapsed.assert_awaited_once_with(USER_ID, collapsed)
        repos["users"].get.assert_awaited_once_with(USER_ID)
        assert result.collapsed is collapsed
        assert _done(result)[FirstStepKey.SAY_HI] is True

    async def test_emits_the_collapse_event_with_counts_only(self, repos) -> None:
        repos["users"].get.return_value = _user(
            first_steps=FirstStepsState(collapsed=True),
            platform_links={"telegram": {"id": "42"}},
        )
        repos["conversations"].has_sent_message.return_value = True

        await set_first_steps_collapsed(USER_ID, True)

        repos["capture"].assert_called_once_with(
            UserId(USER_ID),
            FirstStepsCollapsed(collapsed=True, steps_done=2, steps_total=len(FirstStepKey)),
        )

    async def test_missing_user_is_a_404_and_emits_nothing(self, repos) -> None:
        repos["users"].set_first_steps_collapsed.return_value = False

        with pytest.raises(AppError) as excinfo:
            await set_first_steps_collapsed(USER_ID, True)
        _assert_user_not_found(excinfo.value)
        repos["capture"].assert_not_called()


SET_UP_AT = datetime(2026, 12, 20, 9, tzinfo=UTC)


@pytest.fixture
def phone(repos):
    """Someone who just finished onboarding on their phone, without Gmail."""
    with (
        patch(f"{MODULE}.user_integration_repository") as integration_rows,
        patch(f"{MODULE}.briefing_state_repository") as briefing,
    ):
        repos["users"].get.return_value = _user(
            onboarding={"completed": True, "completed_at": SET_UP_AT}
        )
        integration_rows.get_for_user = AsyncMock(return_value=None)
        briefing.state_for = AsyncMock(return_value=BriefingStateDocument(user_id=USER_ID))
        yield {**repos, "integration_rows": integration_rows, "briefing": briefing}


def _connect_gmail(phone, *, at: datetime) -> None:
    phone["integrations"].return_value = {"gmail": True}
    phone["integration_rows"].get_for_user.return_value = UserIntegrationDocument(
        user_id=USER_ID, integration_id="gmail", connected_at=at
    )


async def _phone_steps() -> list[tuple[PhoneFirstStepKey, bool]]:
    return [(step.key, step.done) for step in (await get_phone_first_steps(USER_ID)).steps]


@pytest.mark.unit
class TestGetPhoneFirstSteps:
    async def test_without_gmail_it_is_the_step_to_take(self, phone) -> None:
        assert await _phone_steps() == [
            (PhoneFirstStepKey.SET_UP_GAIA, True),
            (PhoneFirstStepKey.CONNECT_GMAIL, False),
            (PhoneFirstStepKey.HAND_OVER_JOB, False),
            (PhoneFirstStepKey.PICK_BRIEF_TIME, False),
        ]

    async def test_with_gmail_from_onboarding_the_calendar_takes_its_place(self, phone) -> None:
        _connect_gmail(phone, at=SET_UP_AT - timedelta(minutes=2))

        assert await _phone_steps() == [
            (PhoneFirstStepKey.SET_UP_GAIA, True),
            (PhoneFirstStepKey.HAND_OVER_JOB, False),
            (PhoneFirstStepKey.CONNECT_CALENDAR, False),
            (PhoneFirstStepKey.PICK_BRIEF_TIME, False),
        ]

    async def test_an_app_the_server_does_not_mention_is_not_connected(self, phone) -> None:
        phone["integrations"].return_value = {}

        assert (PhoneFirstStepKey.CONNECT_GMAIL, False) in await _phone_steps()

    async def test_gmail_connected_as_onboarding_ended_was_no_later_step(self, phone) -> None:
        _connect_gmail(phone, at=SET_UP_AT)

        assert (PhoneFirstStepKey.CONNECT_CALENDAR, False) in await _phone_steps()

    async def test_gmail_connected_later_stays_on_the_list_done(self, phone) -> None:
        _connect_gmail(phone, at=SET_UP_AT + timedelta(days=1))

        assert await _phone_steps() == [
            (PhoneFirstStepKey.SET_UP_GAIA, True),
            (PhoneFirstStepKey.CONNECT_GMAIL, True),
            (PhoneFirstStepKey.HAND_OVER_JOB, False),
            (PhoneFirstStepKey.PICK_BRIEF_TIME, False),
        ]

    async def test_the_rest_are_done_by_what_the_user_really_did(self, phone) -> None:
        _connect_gmail(phone, at=SET_UP_AT)
        phone["integrations"].return_value = {"gmail": True, "googlecalendar": True}
        phone["conversations"].has_sent_message.return_value = True
        # Set to exactly what it already was: picking the default is picking.
        phone["briefing"].state_for.return_value = BriefingStateDocument.model_validate(
            {"user_id": USER_ID, "schedule": BriefingSchedule().model_dump()}
        )

        assert [done for _, done in await _phone_steps()] == [True] * 4
        phone["users"].get.assert_awaited_once_with(USER_ID)
        phone["conversations"].has_sent_message.assert_awaited_once_with(USER_ID)
        phone["integrations"].assert_awaited_once_with(USER_ID)
        phone["briefing"].state_for.assert_awaited_once_with(USER_ID)
        phone["integration_rows"].get_for_user.assert_awaited_once_with(USER_ID, "gmail")

    @pytest.mark.parametrize("collapsed", [True, False])
    async def test_collapsed_is_read_from_the_user_document(self, phone, collapsed: bool) -> None:
        phone["users"].get.return_value = _user(first_steps=FirstStepsState(collapsed=collapsed))

        assert (await get_phone_first_steps(USER_ID)).collapsed is collapsed

    async def test_a_brief_nobody_set_is_not_picked(self, phone) -> None:
        phone["briefing"].state_for.return_value = BriefingStateDocument.model_validate(
            {"user_id": USER_ID, "schedule": {}}
        )

        assert (PhoneFirstStepKey.PICK_BRIEF_TIME, False) in await _phone_steps()

    async def test_missing_user_is_a_404(self, phone) -> None:
        phone["users"].get.return_value = None

        with pytest.raises(AppError) as exc_info:
            await get_phone_first_steps(USER_ID)

        _assert_user_not_found(exc_info.value)
