"""
Tests for conversation endpoints (/api/v1/conversations/*).

Covers:
- POST /conversations — create
- GET /conversations — list (paginated)
- GET /conversations/{id} — get single
- DELETE /conversations/{id} — delete single
- DELETE /conversations — delete all
- PUT /conversations/{id}/star — star/unstar
- PUT /conversations/{id}/description — update description
- PATCH /conversations/{id}/read — mark as read
- PATCH /conversations/{id}/unread — mark as unread
- PUT /conversations/{id}/messages/{msg_id}/pin — pin a message
- GET /messages/pinned — get pinned messages
"""

from datetime import UTC, datetime
from unittest.mock import AsyncMock, patch

from httpx import AsyncClient
import pytest

from app.constants.chat import ConversationSource
from app.models.conversation_frame_models import StateFrame
from app.models.conversation_log_models import DisplayState, LoggedEntry, UserMessage
from app.models.conversation_models import (
    ConversationActionResponse,
    ConversationListResponse,
    ConversationMessageHit,
    CreateConversationResponse,
    DeleteAllConversationsResponse,
    LoadedConversation,
    PinMessageResponse,
    PinnedMessagesResponse,
    StarConversationResponse,
    UpdateDescriptionResponse,
)
from app.models.conversation_send_models import MessageAccepted
from app.services.conversation.send import Sent
from tests.conftest import FAKE_USER
from tests.factories import make_reply_item
from tests.helpers import captured_wide_event

CONV_SERVICE = "app.api.v1.endpoints.conversations"


class TestSendMessage:
    async def test_the_response_is_the_accepted_message_not_the_logged_entry(
        self, client: AsyncClient
    ):
        accepted = MessageAccepted(conversation_id="conv_1", message_id="m1", seq=3)
        message = UserMessage(id="m1", text="hello", surface=ConversationSource.WEB)
        sent = Sent(
            accepted=accepted,
            message=message,
            logged=LoggedEntry(seq=3, at=datetime(2026, 12, 7, tzinfo=UTC), entry=message),
            duplicate=False,
        )
        with patch(f"{CONV_SERVICE}.submit_message", new=AsyncMock(return_value=sent)) as submit:
            resp = await client.post(
                "/api/v1/conversations/conv_1/messages",
                json={"message_id": "m1", "text": "hello"},
                headers={"X-Client-Type": "desktop"},
            )

        assert resp.status_code == 202
        assert resp.json() == {"conversation_id": "conv_1", "message_id": "m1", "seq": 3}
        conversation_id, user, body, source = submit.await_args.args
        assert (conversation_id, user.user_id, body.text, source) == (
            "conv_1",
            FAKE_USER.user_id,
            "hello",
            ConversationSource.DESKTOP,
        )


class TestCreateConversation:
    """POST /api/v1/conversations."""

    async def test_create_returns_response(self, client: AsyncClient):
        mock_resp = CreateConversationResponse(
            conversation_id="conv_123",
            user_id="user_1",
            createdAt="2024-01-01T00:00:00+00:00",
            detail="Conversation created successfully",
        )
        with (
            patch(
                f"{CONV_SERVICE}.create_conversation_service",
                new_callable=AsyncMock,
                return_value=mock_resp,
            ),
            patch(f"{CONV_SERVICE}.log") as mock_log,
        ):
            resp = await client.post(
                "/api/v1/conversations",
                json={"conversation_id": "conv_123", "description": "New Chat", "source": "web"},
            )

        assert resp.status_code == 200
        assert resp.json()["conversation_id"] == "conv_123"
        assert resp.json()["detail"] == "Conversation created successfully"
        mock_log.set.assert_any_call(
            user={"id": FAKE_USER.user_id},
            conversation={"operation": "create", "is_new": True},
        )
        mock_log.set.assert_any_call(
            conversation={"operation": "create", "is_new": True, "id": "conv_123"}
        )

    async def test_create_requires_auth(self, unauthed_client: AsyncClient):
        resp = await unauthed_client.post(
            "/api/v1/conversations",
            json={"conversation_id": "conv_nope"},
        )
        assert resp.status_code == 401


class TestListConversations:
    """GET /api/v1/conversations."""

    async def test_list_default_pagination(self, client: AsyncClient):
        mock_resp = ConversationListResponse(
            conversations=[], total=0, page=1, limit=10, total_pages=1
        )
        with (
            patch(
                f"{CONV_SERVICE}.get_conversations",
                new_callable=AsyncMock,
                return_value=mock_resp,
            ) as mock_list,
            patch(f"{CONV_SERVICE}.log") as mock_log,
        ):
            resp = await client.get("/api/v1/conversations")

        assert resp.status_code == 200
        body = resp.json()
        assert "conversations" in body
        assert body["page"] == 1
        assert mock_list.await_args.kwargs == {"page": 1, "limit": 10}
        mock_log.set.assert_any_call(
            user={"id": FAKE_USER.user_id},
            conversation={"operation": "list", "page": 1, "limit": 10},
        )
        mock_log.set.assert_any_call(
            conversation={"operation": "list", "page": 1, "limit": 10, "total_returned": 0}
        )

    async def test_list_with_pagination(self, client: AsyncClient):
        mock_resp = ConversationListResponse(
            conversations=[], total=0, page=2, limit=5, total_pages=1
        )
        with patch(
            f"{CONV_SERVICE}.get_conversations",
            new_callable=AsyncMock,
            return_value=mock_resp,
        ) as mock_list:
            resp = await client.get("/api/v1/conversations?page=2&limit=5")

        assert resp.status_code == 200
        assert resp.json()["page"] == 2
        assert mock_list.await_args.kwargs == {"page": 2, "limit": 5}

    async def test_list_invalid_page(self, client: AsyncClient):
        resp = await client.get("/api/v1/conversations?page=0")
        assert resp.status_code == 422

    @pytest.mark.regression
    async def test_list_rejects_page_that_would_overflow_the_mongo_skip(
        self, client: AsyncClient
    ) -> None:
        """A page too large is a 422, not a 500: schemathesis drove skip to 10534517480782774985, past int64 max, which BSON cannot encode."""
        resp = await client.get("/api/v1/conversations?limit=55&page=191536681468777728")

        assert resp.status_code == 422


class TestGetConversation:
    """GET /api/v1/conversations/{id}."""

    async def test_get_existing(self, client: AsyncClient):
        # A stray top-level field a legacy row carries never reaches the client:
        # the document ignores what it does not declare.
        mock_resp = LoadedConversation.model_validate(
            {
                "conversation_id": "conv_123",
                "user_id": "user_1",
                "source": ConversationSource.WEB,
                "metadata": {"legacy": True},
                "state": StateFrame(head=0, display=DisplayState.IDLE, work=()),
            }
        )
        with (
            patch(
                f"{CONV_SERVICE}.get_conversation",
                new_callable=AsyncMock,
                return_value=mock_resp,
            ) as mock_get,
            patch(f"{CONV_SERVICE}.log") as mock_log,
        ):
            resp = await client.get("/api/v1/conversations/conv_123")

        assert resp.status_code == 200
        mock_log.set.assert_any_call(
            user={"id": FAKE_USER.user_id},
            conversation={"operation": "get", "id": "conv_123"},
        )
        # The lookup is scoped to the path id AND the caller — either dropped
        # would serve another user's conversation or nothing at all.
        assert mock_get.await_args.args == ("conv_123", FAKE_USER)
        assert mock_get.await_args.kwargs == {}
        body = resp.json()
        assert body["conversation_id"] == "conv_123"
        assert (body["items"], body["has_older"], body["state"]["head"]) == ([], False, 0)
        assert "metadata" not in body
        # The Mongo _id is excluded from the response model — it must not
        # reach the client.
        assert "id" not in body


class TestDeleteConversation:
    """DELETE /api/v1/conversations/{id}."""

    async def test_delete_single(self, client: AsyncClient):
        mock_resp = ConversationActionResponse(
            message="Conversation deleted successfully", conversation_id="conv_123"
        )
        with (
            patch(
                f"{CONV_SERVICE}.delete_conversation",
                new_callable=AsyncMock,
                return_value=mock_resp,
            ),
            patch(f"{CONV_SERVICE}.log") as mock_log,
        ):
            resp = await client.delete("/api/v1/conversations/conv_123")

        assert resp.status_code == 200
        assert resp.json()["conversation_id"] == "conv_123"
        mock_log.set.assert_any_call(
            user={"id": FAKE_USER.user_id},
            conversation={"operation": "delete", "id": "conv_123"},
        )

    async def test_delete_all(self, client: AsyncClient):
        mock_resp = DeleteAllConversationsResponse(message="All conversations deleted successfully")
        with (
            patch(
                f"{CONV_SERVICE}.delete_all_conversations",
                new_callable=AsyncMock,
                return_value=mock_resp,
            ),
            patch(f"{CONV_SERVICE}.log") as mock_log,
        ):
            resp = await client.delete("/api/v1/conversations")

        assert resp.status_code == 200
        assert resp.json()["message"] == "All conversations deleted successfully"
        mock_log.set.assert_any_call(
            user={"id": FAKE_USER.user_id},
            conversation={"operation": "delete_all"},
        )


class TestStarConversation:
    """PUT /api/v1/conversations/{id}/star."""

    async def test_star(self, client: AsyncClient):
        mock_resp = StarConversationResponse(message="Conversation starred", starred=True)
        with (
            patch(
                f"{CONV_SERVICE}.star_conversation",
                new_callable=AsyncMock,
                return_value=mock_resp,
            ),
            patch(f"{CONV_SERVICE}.log") as mock_log,
        ):
            resp = await client.put(
                "/api/v1/conversations/conv_123/star",
                json={"starred": True},
            )

        assert resp.status_code == 200
        assert resp.json()["starred"] is True
        mock_log.set.assert_any_call(
            user={"id": FAKE_USER.user_id},
            conversation={"operation": "star", "id": "conv_123", "is_starred": True},
        )


class TestUpdateDescription:
    """PUT /api/v1/conversations/{id}/description."""

    async def test_update_description(self, client: AsyncClient):
        mock_resp = UpdateDescriptionResponse(
            message="Description updated",
            conversation_id="conv_123",
            description="My important chat",
        )
        with (
            patch(
                f"{CONV_SERVICE}.update_conversation_description",
                new_callable=AsyncMock,
                return_value=mock_resp,
            ),
            patch(f"{CONV_SERVICE}.log") as mock_log,
        ):
            resp = await client.put(
                "/api/v1/conversations/conv_123/description",
                json={"description": "My important chat"},
            )

        assert resp.status_code == 200
        assert resp.json()["description"] == "My important chat"
        mock_log.set.assert_any_call(
            user={"id": FAKE_USER.user_id},
            conversation={"operation": "update_description", "id": "conv_123"},
        )


class TestReadUnread:
    """PATCH /api/v1/conversations/{id}/read and /unread."""

    async def test_mark_as_read(self, client: AsyncClient):
        mock_resp = ConversationActionResponse(
            message="Conversation marked as read", conversation_id="conv_123"
        )
        with (
            patch(
                f"{CONV_SERVICE}.mark_conversation_as_read",
                new_callable=AsyncMock,
                return_value=mock_resp,
            ),
            patch(f"{CONV_SERVICE}.log") as mock_log,
        ):
            resp = await client.patch("/api/v1/conversations/conv_123/read")

        assert resp.status_code == 200
        assert resp.json()["message"] == "Conversation marked as read"
        mock_log.set.assert_any_call(
            user={"id": FAKE_USER.user_id},
            conversation={"operation": "mark_read", "id": "conv_123"},
        )

    async def test_mark_as_unread(self, client: AsyncClient):
        mock_resp = ConversationActionResponse(
            message="Conversation marked as unread", conversation_id="conv_123"
        )
        with (
            patch(
                f"{CONV_SERVICE}.mark_conversation_as_unread",
                new_callable=AsyncMock,
                return_value=mock_resp,
            ),
            patch(f"{CONV_SERVICE}.log") as mock_log,
        ):
            resp = await client.patch("/api/v1/conversations/conv_123/unread")

        assert resp.status_code == 200
        assert resp.json()["message"] == "Conversation marked as unread"
        mock_log.set.assert_any_call(
            user={"id": FAKE_USER.user_id},
            conversation={"operation": "mark_unread", "id": "conv_123"},
        )


class TestPinnedMessages:
    """GET /api/v1/messages/pinned."""

    async def test_get_pinned(self, client: AsyncClient):
        # The payload key is "results", not "messages"; a non-empty row is
        # deliberate — results=[] can't tell a forwarded result from one the
        # endpoint invented itself.
        mock_resp = PinnedMessagesResponse(
            results=[
                ConversationMessageHit(
                    conversation_id="conv_123",
                    item=make_reply_item("pinned answer", seq=3),
                )
            ]
        )
        with (
            patch(
                f"{CONV_SERVICE}.get_starred_messages",
                new_callable=AsyncMock,
                return_value=mock_resp,
            ),
            patch(f"{CONV_SERVICE}.log") as mock_log,
        ):
            resp = await client.get("/api/v1/messages/pinned")

        assert resp.status_code == 200
        mock_log.set.assert_any_call(
            user={"id": FAKE_USER.user_id},
            conversation={"operation": "get_pinned"},
        )
        results = resp.json()["results"]
        assert len(results) == 1
        assert results[0]["conversation_id"] == "conv_123"
        assert results[0]["item"]["bubbles"] == ["pinned answer"]


class TestPinMessage:
    """PUT /api/v1/conversations/{id}/messages/{msg_id}/pin."""

    async def test_pinning_forwards_the_flag_and_tags_the_wide_event(self, client: AsyncClient):
        mock_resp = PinMessageResponse(message="Message pinned", pinned=True)
        with patch(
            f"{CONV_SERVICE}.pin_message", new_callable=AsyncMock, return_value=mock_resp
        ) as pin:
            async with captured_wide_event() as live:
                resp = await client.put(
                    "/api/v1/conversations/conv_123/messages/msg_9/pin", json={"pinned": True}
                )
                event = dict(live)

        assert resp.status_code == 200
        assert resp.json() == {"message": "Message pinned", "pinned": True}
        pin.assert_awaited_once_with("conv_123", "msg_9", True, FAKE_USER)
        assert (event["user"], event["conversation"]) == (
            {"id": FAKE_USER.user_id},
            {"operation": "pin_message", "id": "conv_123"},
        )

    async def test_pinning_a_message_the_log_lacks_is_a_404_naming_the_message(
        self, client: AsyncClient, owned_conversations: set[tuple[str, str]]
    ):
        owned_conversations.add(("conv_123", FAKE_USER.user_id))
        with patch(
            "app.services.conversation_service.conversation_log_repository.set_pinned",
            new_callable=AsyncMock,
            return_value=False,
        ):
            resp = await client.put(
                "/api/v1/conversations/conv_123/messages/missing/pin", json={"pinned": True}
            )

        assert resp.status_code == 404
        assert resp.json() == {"message": "Message not found in conversation"}
