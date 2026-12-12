"""check_access through the real tool: an integration answers from its stored sign-in, a site from its saved login.

The integration records and the browser's saved-login lookup are the mocked seams.
"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from langchain_core.runnables import RunnableConfig
import pytest

from app.agents.tools.access_tool import check_access
from app.constants.integrations import IntegrationStatus
from tests.integration_account_factories import make_integration_record

USER_ID = "6812f0b3c9a14e2b7d5a91cc"
CONFIG: RunnableConfig = {"metadata": {"user_id": USER_ID}}
TOOL = "app.agents.tools.access_tool"
SAVED = datetime(2026, 12, 1, 9, 30, tzinfo=UTC)


async def _ask(target: str, *, records: list, saved: datetime | None = None) -> str:
    with (
        patch(f"{TOOL}.get_user_integration_records", AsyncMock(return_value=records)),
        patch(f"{TOOL}.login_saved_on_for_loading", AsyncMock(return_value=saved)),
    ):
        answer = await check_access.ainvoke({"site_or_integration": target}, CONFIG)
    return answer


class TestAConnectedApp:
    async def test_a_connected_integration_can_be_used(self) -> None:
        record = make_integration_record(user_id=USER_ID, integration_id="gmail")

        answer = await _ask("gmail", records=[record])

        assert answer.startswith("Gmail is connected") and "cannot" not in answer.lower()

    @pytest.mark.parametrize("status", [IntegrationStatus.EXPIRED, IntegrationStatus.CREATED])
    async def test_a_signed_out_or_never_signed_in_integration_cannot_be_used(
        self, status: IntegrationStatus
    ) -> None:
        record = make_integration_record(user_id=USER_ID, integration_id="gmail", status=status)

        answer = await _ask("gmail", records=[record])

        assert "cannot" in answer.lower()

    async def test_a_known_integration_the_user_never_added_cannot_be_used(self) -> None:
        answer = await _ask("gmail", records=[])

        assert "cannot" in answer.lower() and "not connected" in answer.lower()


class TestHowTheTargetIsRead:
    @pytest.mark.parametrize("spelling", ["GMAIL", "Gmail", " gmail "])
    async def test_an_app_is_found_whatever_its_case_or_padding(self, spelling: str) -> None:
        record = make_integration_record(user_id=USER_ID, integration_id="gmail")

        answer = await _ask(spelling, records=[record])

        assert "connected" in answer.lower() and "cannot" not in answer.lower()

    @pytest.mark.parametrize(
        "spelling", ["googlecalendar", "GoogleCalendar", "calendar", "Calendar"]
    )
    async def test_an_app_is_found_by_its_id_or_its_short_name(self, spelling: str) -> None:
        record = make_integration_record(user_id=USER_ID, integration_id="googlecalendar")

        answer = await _ask(spelling, records=[record])

        assert "connected" in answer.lower() and "cannot" not in answer.lower()

    async def test_the_records_and_the_login_are_the_users_own(self) -> None:
        with (
            patch(f"{TOOL}.get_user_integration_records", AsyncMock(return_value=[])) as records,
            patch(f"{TOOL}.login_saved_on_for_loading", AsyncMock(return_value=None)) as login,
        ):
            await check_access.ainvoke({"site_or_integration": "gmail"}, CONFIG)
            await check_access.ainvoke({"site_or_integration": "example.com"}, CONFIG)

        records.assert_awaited_with(USER_ID)
        login.assert_awaited_once_with(USER_ID, "example.com")

    async def test_a_target_that_names_nothing_is_the_models_to_correct(self) -> None:
        answer = await _ask("", records=[])

        assert "neither a connected app nor a website" in answer


class TestACustomApp:
    async def test_a_connected_custom_app_is_found_by_its_id(self) -> None:
        """Regression: custom MCP apps live only in the user's records and fell through to the website lookup."""
        record = make_integration_record(
            user_id=USER_ID, integration_id="3f9c1a2e-7b44-4d0a-9a51-2c8e5b6d7f10"
        )

        answer = await _ask("3f9c1a2e-7b44-4d0a-9a51-2c8e5b6d7f10", records=[record])

        assert answer.startswith("3f9c1a2e-7b44-4d0a-9a51-2c8e5b6d7f10 is connected")


class TestASite:
    async def test_a_saved_login_says_when_it_was_saved(self) -> None:
        answer = await _ask("cloud.google.com", records=[], saved=SAVED)

        assert "2026-12-01" in answer and "cannot" not in answer.lower()

    async def test_no_saved_login_means_no_browser_sign_in(self) -> None:
        answer = await _ask("console.cloud.google.com", records=[])

        assert "no saved login" in answer.lower() and "cannot" in answer.lower()

    async def test_a_url_is_read_as_its_site(self) -> None:
        with (
            patch(f"{TOOL}.get_user_integration_records", AsyncMock(return_value=[])),
            patch(f"{TOOL}.login_saved_on_for_loading", AsyncMock(return_value=SAVED)) as login,
        ):
            await check_access.ainvoke(
                {"site_or_integration": "https://www.cloud.google.com/iam"}, CONFIG
            )

        login.assert_awaited_once_with(USER_ID, "cloud.google.com")
