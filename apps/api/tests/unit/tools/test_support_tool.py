"""Unit tests for app.agents.tools.support_tool."""

from types import SimpleNamespace
from typing import Any, ClassVar
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
import pytest

from app.agents.tools.support_tool import _shows_a_card, create_support_ticket, send_support_request
from app.models.agent_models import RunUserMissingError
from app.models.user_models import UserDocument
from app.services.support_service import SUPPORT_REQUESTS_PER_DAY
from app.templates.docstrings.support_tool_docs import NO_CARD_HERE
from tests.helpers import last_await

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

FAKE_USER_ID = "507f1f77bcf86cd799439011"
MODULE = "app.agents.tools.support_tool"

assert (
    isinstance(create_support_ticket, StructuredTool)
    and create_support_ticket.coroutine is not None
)
_create_support_ticket = create_support_ticket.coroutine


def _cfg(user_id: str = FAKE_USER_ID) -> dict[str, Any]:
    return {"metadata": {"user_id": user_id}}


def _cfg_no_user() -> dict[str, Any]:
    return {"metadata": {}}


def _writer() -> MagicMock:
    return MagicMock()


# ---------------------------------------------------------------------------
# Tests: create_support_ticket
# ---------------------------------------------------------------------------


class TestCreateSupportTicket:
    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.user_service")
    async def test_happy_path_support(self, mock_user_svc: MagicMock, mock_gsw: MagicMock) -> None:
        w = _writer()
        mock_gsw.return_value = w
        mock_user_svc.get_user_by_id = AsyncMock(
            return_value=UserDocument(email="test@example.com", name="Test User")
        )

        result = await _create_support_ticket(
            config=_cfg(),
            ticket_type="support",
            title="App crashes on login",
            description="When I try to log in with Google, the app crashes immediately.",
        )
        assert result == (
            "Drafted a support ticket for you. Check it over and hit "
            "Submit Ticket when it looks right."
        )
        # Verify writer was called with progress and data
        assert w.call_count == 2
        progress_call = w.call_args_list[0][0][0]
        assert "progress" in progress_call
        data_call = w.call_args_list[1][0][0]
        assert "support_ticket_data" in data_call
        ticket = data_call["support_ticket_data"][0]
        assert ticket["type"] == "support"
        assert ticket["title"] == "App crashes on login"
        assert ticket["user_email"] == "test@example.com"

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.user_service")
    async def test_happy_path_feature(self, mock_user_svc: MagicMock, mock_gsw: MagicMock) -> None:
        mock_gsw.return_value = _writer()
        mock_user_svc.get_user_by_id = AsyncMock(
            return_value=UserDocument(email="test@example.com", name="Test User")
        )

        result = await _create_support_ticket(
            config=_cfg(),
            ticket_type="feature",
            title="Add dark mode",
            description="I would love to have a dark mode option in the settings.",
        )
        assert result.startswith("Drafted a feature request for you."), result

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.user_service")
    async def test_mixed_case_type_labels_correctly(
        self, mock_user_svc: MagicMock, mock_gsw: MagicMock
    ) -> None:
        """Regression: "Feature" used to be announced as a support ticket because the raw LLM string never equals SupportRequestType.FEATURE; the label must come from the normalized enum."""
        w = _writer()
        mock_gsw.return_value = w
        mock_user_svc.get_user_by_id = AsyncMock(
            return_value=UserDocument(email="test@example.com", name="Test User")
        )

        result = await _create_support_ticket(
            config=_cfg(),
            ticket_type="Feature",
            title="Add dark mode",
            description="I would love to have a dark mode option in the settings.",
        )
        data_call = w.call_args_list[1][0][0]
        ticket = data_call["support_ticket_data"][0]
        assert ticket["type"] == "feature"
        assert result.startswith("Drafted a feature request for you."), result

    async def test_no_user_id_is_refused(self) -> None:
        with pytest.raises(RunUserMissingError):
            await _create_support_ticket(
                config=_cfg_no_user(),
                ticket_type="support",
                title="Test",
                description="A test description for the ticket.",
            )

    async def test_config_without_metadata_is_refused(self) -> None:
        with pytest.raises(RunUserMissingError):
            await _create_support_ticket(
                config={},
                ticket_type="support",
                title="Test",
                description="A test description for the ticket.",
            )

    @patch(f"{MODULE}.user_service")
    async def test_user_not_found(self, mock_user_svc: MagicMock) -> None:
        mock_user_svc.get_user_by_id = AsyncMock(return_value=None)

        result = await _create_support_ticket(
            config=_cfg(),
            ticket_type="support",
            title="Test",
            description="A test description for the ticket.",
        )
        assert result.startswith("Error: user not found")

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.user_service")
    async def test_strips_whitespace(self, mock_user_svc: MagicMock, mock_gsw: MagicMock) -> None:
        w = _writer()
        mock_gsw.return_value = w
        mock_user_svc.get_user_by_id = AsyncMock(
            return_value=UserDocument(email="test@example.com", name="Test User")
        )

        await _create_support_ticket(
            config=_cfg(),
            ticket_type="support",
            title="  Padded title  ",
            description="  Padded description  ",
        )
        data_call = w.call_args_list[1][0][0]
        ticket = data_call["support_ticket_data"][0]
        assert ticket["title"] == "Padded title"
        assert ticket["description"] == "Padded description"

    @patch(f"{MODULE}.user_service")
    async def test_service_error(self, mock_user_svc: MagicMock) -> None:
        mock_user_svc.get_user_by_id = AsyncMock(side_effect=RuntimeError("DB down"))

        result = await _create_support_ticket(
            config=_cfg(),
            ticket_type="support",
            title="Test",
            description="A test description for the ticket.",
        )
        assert result.startswith("Error: could not prepare your support ticket:")
        assert "DB down" in result

    @patch(f"{MODULE}.current_stream_writer")
    @patch(f"{MODULE}.user_service")
    async def test_user_name_defaults(self, mock_user_svc: MagicMock, mock_gsw: MagicMock) -> None:
        w = _writer()
        mock_gsw.return_value = w
        mock_user_svc.get_user_by_id = AsyncMock(
            return_value=UserDocument(email="test@example.com")
        )

        await _create_support_ticket(
            config=_cfg(),
            ticket_type="support",
            title="Test",
            description="A test description for the ticket.",
        )
        data_call = w.call_args_list[1][0][0]
        ticket = data_call["support_ticket_data"][0]
        assert ticket["user_name"] == "User"  # default


class TestSendingFromAChatApp:
    ASKED: ClassVar[dict[str, str]] = {
        "ticket_type": "support",
        "title": "Reminders stopped",
        "description": "The 8am reminder has not come since Monday.",
    }

    @pytest.mark.parametrize("source", ["whatsapp", "telegram", "slack", "discord", "imessage"])
    async def test_the_draft_card_is_not_offered_where_it_cannot_be_submitted(
        self, source: str
    ) -> None:
        config: RunnableConfig = {
            "configurable": {"user_id": FAKE_USER_ID, "conversation_source": source}
        }
        assert await create_support_ticket.ainvoke(self.ASKED, config) == NO_CARD_HERE

    async def test_it_is_sent_and_the_user_is_told_its_number(self) -> None:
        user = UserDocument(id=FAKE_USER_ID, email="ilnar@example.com", name="Ilnar")
        sent = AsyncMock(return_value=SimpleNamespace(ticket_id="GAIA-1"))
        with (
            patch(f"{MODULE}.user_service.get_user_by_id", AsyncMock(return_value=user)),
            patch(f"{MODULE}.submit_from_chat", sent),
        ):
            said = await send_support_request.ainvoke(
                self.ASKED, {"configurable": {"user_id": FAKE_USER_ID}}
            )
        asker, request = last_await(sent).args
        assert (asker, request.title, request.type) == (user, "Reminders stopped", "support")
        assert said.startswith("Sent to GAIA's team as GAIA-1.")

    async def test_past_the_days_limit_nothing_is_sent(self) -> None:
        user = UserDocument(id=FAKE_USER_ID, email="ilnar@example.com", name="Ilnar")
        created = AsyncMock()
        with (
            patch(f"{MODULE}.user_service.get_user_by_id", AsyncMock(return_value=user)),
            patch(
                "app.services.support_service.support_request_repository.count_since",
                AsyncMock(return_value=SUPPORT_REQUESTS_PER_DAY),
            ),
            patch("app.services.support_service.create_support_request", created),
        ):
            said = await send_support_request.ainvoke(
                self.ASKED, {"configurable": {"user_id": FAKE_USER_ID}}
            )
        created.assert_not_awaited()
        assert said.startswith("Error: 10 requests were already sent today")

    async def test_it_is_sent_as_the_one_who_asked_and_says_where_the_answer_comes(self) -> None:
        user = UserDocument(id=FAKE_USER_ID, email="ilnar@example.com", name="Ilnar")
        read = AsyncMock(side_effect=[user, None])
        config: RunnableConfig = {"configurable": {"user_id": FAKE_USER_ID}}
        with (
            patch(f"{MODULE}.user_service.get_user_by_id", read),
            patch(
                f"{MODULE}.submit_from_chat",
                AsyncMock(return_value=SimpleNamespace(ticket_id="GAIA-1")),
            ),
        ):
            assert await send_support_request.ainvoke(self.ASKED, config) == (
                "Sent to GAIA's team as GAIA-1. They were emailed a copy at ilnar@example.com, and "
                "the team answers there."
            )
            gone = await send_support_request.ainvoke(self.ASKED, config)
        assert [call.args for call in read.await_args_list] == [(FAKE_USER_ID,), (FAKE_USER_ID,)]
        assert gone == "Error: user not found. Please ensure you are logged in."

    @pytest.mark.parametrize("source", [None, "web", "desktop", "mobile"])
    def test_gaias_own_apps_show_the_draft(self, source: str | None) -> None:
        assert _shows_a_card({"configurable": {"conversation_source": source}})
