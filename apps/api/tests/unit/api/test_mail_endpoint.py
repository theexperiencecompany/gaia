"""Unit tests for mail (Gmail) API endpoints.

Tests the Gmail endpoints with mocked service layer and integration
dependency to verify routing, status codes, response bodies, and validation.

Gmail endpoints use require_integration("gmail") which internally calls
check_integration_status.  We patch that function to return True so
the dependency passes without a real Composio/Redis connection.
"""

from unittest.mock import AsyncMock, call, patch

from httpx import AsyncClient
import pytest

from app.api.v1.endpoints.mail import _build_gmail_query
from app.constants.email import GMAIL_MULTIPLE_ATTACHMENTS_ERROR
from app.models.mail_models import (
    GmailMessagesResponse,
    GmailMessageSummary,
    GmailSearchFilters,
    GmailToolResult,
)

MAIL_BASE = "/api/v1"


# All tests in this module need the integration check to pass.
pytestmark = [
    pytest.mark.usefixtures("_bypass_integration_check"),
]


# ---------------------------------------------------------------------------
# GET /api/v1/gmail/search
# ---------------------------------------------------------------------------


class TestSearchEmails:
    @patch(
        "app.api.v1.endpoints.mail.search_messages",
        new_callable=AsyncMock,
    )
    async def test_search_emails_returns_200(self, mock_search: AsyncMock, client: AsyncClient):
        mock_search.return_value = GmailMessagesResponse(messages=[GmailMessageSummary(id="msg-1")])
        response = await client.get(f"{MAIL_BASE}/gmail/search", params={"query": "invoice"})
        assert response.status_code == 200

    @patch(
        "app.api.v1.endpoints.mail.search_messages",
        new_callable=AsyncMock,
    )
    async def test_search_emails_with_filters(self, mock_search: AsyncMock, client: AsyncClient):
        mock_search.return_value = GmailMessagesResponse(messages=[])
        response = await client.get(
            f"{MAIL_BASE}/gmail/search",
            params={
                "sender": "boss@company.com",
                "has_attachment": True,
                "is_read": False,
                "max_results": 5,
            },
        )
        assert response.status_code == 200
        # Verify the query was constructed with filters
        call_kwargs = mock_search.call_args.kwargs
        assert "from:boss@company.com" in call_kwargs["query"]
        assert "has:attachment" in call_kwargs["query"]
        assert "is:unread" in call_kwargs["query"]

    @patch(
        "app.api.v1.endpoints.mail.search_messages",
        new_callable=AsyncMock,
    )
    async def test_search_emails_caps_max_results_at_20(
        self, mock_search: AsyncMock, client: AsyncClient
    ):
        mock_search.return_value = GmailMessagesResponse(messages=[])
        await client.get(
            f"{MAIL_BASE}/gmail/search",
            params={"query": "test", "max_results": 100},
        )
        call_kwargs = mock_search.call_args.kwargs
        assert call_kwargs["max_results"] == 20

    @pytest.mark.regression
    @patch(
        "app.api.v1.endpoints.mail.search_messages",
        new_callable=AsyncMock,
        side_effect=RuntimeError("composio 502"),
    )
    async def test_a_failed_search_keeps_its_cause_to_the_logs(
        self, _mock_search: AsyncMock, client: AsyncClient
    ) -> None:
        response = await client.get(f"{MAIL_BASE}/gmail/search", params={"query": "test"})
        assert response.status_code == 500
        assert response.json()["message"] == "Failed to search emails"


# ---------------------------------------------------------------------------
# POST /api/v1/gmail/drafts/{draft_id}/send
# ---------------------------------------------------------------------------


class TestSendDraft:
    @pytest.mark.parametrize(
        ("result", "message_id", "thread_id"),
        [
            ({"id": "sent-001", "threadId": "thread-001"}, "sent-001", "thread-001"),
            ({}, "", ""),
        ],
    )
    async def test_a_sent_draft_answers_with_its_ids_and_logs_success(
        self, client: AsyncClient, result: dict[str, str], message_id: str, thread_id: str
    ) -> None:
        with (
            patch(
                "app.api.v1.endpoints.mail.send_draft",
                AsyncMock(
                    return_value=GmailToolResult.model_validate({"successful": True, **result})
                ),
            ),
            patch("app.api.v1.endpoints.mail.log") as log,
        ):
            response = await client.post(f"{MAIL_BASE}/gmail/drafts/draft-001/send")
        assert response.status_code == 200
        assert response.json() == {
            "message_id": message_id,
            "thread_id": thread_id,
            "status": "Draft sent successfully",
            "successful": True,
        }
        assert log.set.call_args_list == [
            call(operation="send_draft", email_id="draft-001"),
            call(thread_id=thread_id, outcome="success"),
        ]

    @pytest.mark.regression
    @patch(
        "app.api.v1.endpoints.mail.send_draft",
        new_callable=AsyncMock,
    )
    async def test_send_draft_failure_returns_500(self, mock_send: AsyncMock, client: AsyncClient):
        mock_send.return_value = GmailToolResult.model_validate(
            {"successful": False, "error": "Draft expired"}
        )
        with patch("app.api.v1.endpoints.mail.log") as log:
            response = await client.post(f"{MAIL_BASE}/gmail/drafts/draft-001/send")
        assert response.status_code == 500
        assert response.json()["message"] == "Failed to send draft"
        log.set.assert_called_with(outcome="failed")

    @pytest.mark.regression
    @patch(
        "app.api.v1.endpoints.mail.send_draft",
        new_callable=AsyncMock,
        side_effect=RuntimeError("composio 502"),
    )
    async def test_a_raising_draft_send_keeps_its_cause_to_the_logs(
        self, _mock_send: AsyncMock, client: AsyncClient
    ) -> None:
        response = await client.post(f"{MAIL_BASE}/gmail/drafts/draft-001/send")
        assert response.status_code == 500
        assert response.json()["message"] == "Failed to send draft"


# ---------------------------------------------------------------------------
# _build_gmail_query (pure helper behind GET /gmail/search)
# ---------------------------------------------------------------------------


class TestBuildGmailQuery:
    def test_query_only(self) -> None:
        assert _build_gmail_query(GmailSearchFilters(query="invoice")) == "invoice"

    def test_all_prefixed_filters_joined_in_order(self) -> None:
        filters = GmailSearchFilters(
            query="report",
            sender="boss@company.com",
            recipient="me@company.com",
            subject="Q3",
            attachment_type="pdf",
            date_from="2026/01/01",
            date_to="2026/02/01",
            label="Work",
        )
        assert (
            _build_gmail_query(filters) == "report"
            " from:boss@company.com"
            " to:me@company.com"
            " subject:Q3"
            " filename:pdf"
            " after:2026/01/01"
            " before:2026/02/01"
            " label:Work"
        )

    @pytest.mark.parametrize(
        ("has_attachment", "expected"),
        [(True, "has:attachment"), (False, "-has:attachment")],
    )
    def test_has_attachment_flag(self, has_attachment: bool, expected: str) -> None:
        assert _build_gmail_query(GmailSearchFilters(has_attachment=has_attachment)) == expected

    def test_has_attachment_none_omits_flag(self) -> None:
        assert _build_gmail_query(GmailSearchFilters(has_attachment=None)) == ""

    @pytest.mark.parametrize(
        ("is_read", "expected"),
        [(True, "is:read"), (False, "is:unread")],
    )
    def test_read_flag(self, is_read: bool, expected: str) -> None:
        assert _build_gmail_query(GmailSearchFilters(is_read=is_read)) == expected

    def test_no_filters_yields_empty_string(self) -> None:
        assert _build_gmail_query(GmailSearchFilters()) == ""


# ---------------------------------------------------------------------------
# GET /api/v1/gmail/search — service-call contract
# ---------------------------------------------------------------------------


class TestSearchEmailsQueryContract:
    @patch("app.api.v1.endpoints.mail.log")
    @patch(
        "app.api.v1.endpoints.mail.search_messages",
        new_callable=AsyncMock,
    )
    async def test_search_passes_built_query_and_capped_results(
        self, mock_search: AsyncMock, mock_log: AsyncMock, client: AsyncClient
    ):
        mock_search.return_value = GmailMessagesResponse(
            messages=[GmailMessageSummary(id="m-1"), GmailMessageSummary(id="m-2")]
        )
        response = await client.get(
            f"{MAIL_BASE}/gmail/search",
            params={
                "query": "invoice",
                "sender": "boss@company.com",
                "label": "Work",
                "max_results": 100,
                "page_token": "tok-1",
            },
        )
        assert response.status_code == 200
        kwargs = mock_search.call_args.kwargs
        assert kwargs["query"] == "invoice from:boss@company.com label:Work"
        assert kwargs["max_results"] == 20
        assert kwargs["page_token"] == "tok-1"

        first_set = mock_log.set.call_args_list[0]
        assert first_set.kwargs["operation"] == "search_emails"
        assert first_set.kwargs["user"]["id"]

        final_set = mock_log.set.call_args_list[-1]
        assert final_set.kwargs == {
            "operation": "search_emails",
            "result_count": 2,
            "has_attachment": None,
            "label": "Work",
            "outcome": "success",
        }

    @patch("app.api.v1.endpoints.mail.log")
    @patch(
        "app.api.v1.endpoints.mail.search_messages",
        new_callable=AsyncMock,
    )
    async def test_search_passes_max_results_through_under_cap(
        self, mock_search: AsyncMock, mock_log: AsyncMock, client: AsyncClient
    ):
        mock_search.return_value = GmailMessagesResponse(messages=[])
        response = await client.get(
            f"{MAIL_BASE}/gmail/search",
            params={"query": "test", "max_results": 5},
        )
        assert response.status_code == 200
        kwargs = mock_search.call_args.kwargs
        assert kwargs["max_results"] == 5
        assert kwargs["page_token"] is None

        final_set = mock_log.set.call_args_list[-1]
        assert final_set.kwargs["result_count"] == 0


# ---------------------------------------------------------------------------
# POST /api/v1/gmail/send — form-parsing and service-call contract
# ---------------------------------------------------------------------------


class TestSendEmailRouteContract:
    @patch(
        "app.api.v1.endpoints.mail.send_email",
        new_callable=AsyncMock,
    )
    async def test_send_splits_recipients_and_forwards_form_fields(
        self, mock_send: AsyncMock, client: AsyncClient
    ):
        mock_send.return_value = GmailToolResult.model_validate(
            {"data": {"id": "sent-100"}, "error": None, "successful": True}
        )
        response = await client.post(
            f"{MAIL_BASE}/gmail/send",
            data={
                "to": "a@x.com, b@x.com ,c@x.com",
                "subject": "Hello",
                "body": "Body",
                "cc": "cc1@x.com, cc2@x.com",
                "bcc": "bcc1@x.com, bcc2@x.com",
                "thread_id": "thread-42",
            },
            files={"attachments": ("note.txt", b"hello", "text/plain")},
        )
        assert response.status_code == 200
        assert response.json() == {
            "message_id": "sent-100",
            "status": "Email sent successfully",
            "attachments_count": 1,
        }
        kwargs = mock_send.call_args.kwargs
        assert kwargs["to"] == "a@x.com"
        content = kwargs["content"]
        assert content.subject == "Hello"
        assert content.body == "Body"
        assert content.extra_recipients == ["b@x.com", "c@x.com"]
        assert content.cc_list == ["cc1@x.com", "cc2@x.com"]
        assert content.bcc_list == ["bcc1@x.com", "bcc2@x.com"]
        assert len(kwargs["attachments"]) == 1
        assert kwargs["thread_id"] == "thread-42"

    @patch("app.api.v1.endpoints.mail.log")
    @patch(
        "app.api.v1.endpoints.mail.send_email",
        new_callable=AsyncMock,
    )
    async def test_send_without_cc_bcc_thread_attachments_passes_none(
        self, mock_send: AsyncMock, mock_log: AsyncMock, client: AsyncClient
    ):
        mock_send.return_value = GmailToolResult.model_validate(
            {"data": {"id": "sent-101"}, "error": None, "successful": True}
        )
        response = await client.post(
            f"{MAIL_BASE}/gmail/send",
            data={"to": "solo@x.com", "subject": "Hi", "body": "Body"},
        )
        assert response.status_code == 200
        assert response.json() == {
            "message_id": "sent-101",
            "status": "Email sent successfully",
            "attachments_count": 0,
        }
        kwargs = mock_send.call_args.kwargs
        content = kwargs["content"]
        assert content.extra_recipients == []
        assert content.cc_list is None
        assert content.bcc_list is None
        assert kwargs["attachments"] is None
        assert kwargs["thread_id"] is None

        final_set = mock_log.set.call_args_list[-1]
        assert final_set.kwargs == {
            "operation": "send_email",
            "thread_id": None,
            "has_attachment": False,
            "attachments_count": 0,
            "outcome": "success",
        }

    @pytest.mark.parametrize(
        ("error", "message"),
        [
            pytest.param(
                "quota exceeded for project 1234",
                "Failed to send email",
                marks=pytest.mark.regression,
            ),
            (None, "Failed to send email"),
            (GMAIL_MULTIPLE_ATTACHMENTS_ERROR, GMAIL_MULTIPLE_ATTACHMENTS_ERROR),
        ],
    )
    @patch(
        "app.api.v1.endpoints.mail.send_email",
        new_callable=AsyncMock,
    )
    async def test_a_refused_send_names_only_a_cause_the_user_can_fix(
        self, mock_send: AsyncMock, client: AsyncClient, error: str | None, message: str
    ) -> None:
        mock_send.return_value = GmailToolResult.model_validate(
            {"data": None, "error": error, "successful": False}
        )
        response = await client.post(
            f"{MAIL_BASE}/gmail/send",
            data={"to": "a@x.com", "subject": "Hi", "body": "Body"},
        )
        assert response.status_code == 500
        assert response.json()["message"] == message

    @pytest.mark.regression
    @patch(
        "app.api.v1.endpoints.mail.send_email",
        new_callable=AsyncMock,
        side_effect=RuntimeError("composio 502"),
    )
    async def test_a_raising_send_keeps_its_cause_to_the_logs(
        self, _mock_send: AsyncMock, client: AsyncClient
    ) -> None:
        response = await client.post(
            f"{MAIL_BASE}/gmail/send",
            data={"to": "a@x.com", "subject": "Hi", "body": "Body"},
        )
        assert response.status_code == 500
        assert response.json()["message"] == "Failed to send email"
