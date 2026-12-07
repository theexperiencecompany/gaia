"""ask_gaia through the real MCP app onto the real Mongo conversation log, the step left unrun."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, MagicMock, patch

from bson import ObjectId
import pytest
from redis.asyncio import Redis

from app.api import mcp_server
from app.constants.chat import ConversationSource
from app.db.redis import redis_cache
from app.db.repositories.conversations import conversation_repository
from app.models.connected_app import ConnectedAppScope
from app.models.conversation_log_models import Reply, ReplySettled, UserMessage
from app.services.connected_apps.access import ConnectedAppPrincipal
from app.services.conversation.mongo_log import MongoConversationLog
from shared.py.analytics.catalog.chat import ChatMessageSubmitted
from shared.py.conversation_wire import ReplyOutcome
from tests.connected_app_mcp import mcp_client_session

pytestmark = pytest.mark.service


def _write_grant(user_id: str) -> ConnectedAppPrincipal:
    return ConnectedAppPrincipal(
        grant_id=f"grant-{user_id}",
        user_id=user_id,
        client_id="client-1",
        scopes=frozenset({ConnectedAppScope.READ, ConnectedAppScope.WRITE}),
    )


@pytest.fixture
def captured(conversation_runtime: MongoConversationLog, real_redis: Redis) -> Iterator[MagicMock]:
    with (
        patch.object(redis_cache, "redis", real_redis),
        patch("app.services.conversation.send.enforce_cost_budget", new_callable=AsyncMock),
        patch("app.services.conversation.send.start_turn_prep"),
        patch("app.services.conversation.send.title_conversation", MagicMock()),
        patch("app.services.conversation.send.spawn_background_task"),
        patch("app.services.conversation.send.capture") as capture,
        patch.object(mcp_server, "ASK_GAIA_WAIT_SECONDS", 0.3),
        patch.object(mcp_server, "ASK_GAIA_STATUS_WAIT_SECONDS", 0.3),
    ):
        yield capture


async def test_an_ask_is_an_mcp_chat_message_whose_settled_reply_the_status_call_reads(
    conversation_runtime: MongoConversationLog, captured: MagicMock
) -> None:
    user_id = str(ObjectId())

    async with mcp_client_session(_write_grant(user_id)) as session:
        pending = await session.call_tool("ask_gaia", {"message": "plan my week"})
        assert pending.structuredContent is not None
        assert pending.structuredContent["status"] == "pending"
        conversation_id = pending.structuredContent["conversation_id"]
        [logged] = await conversation_runtime.read_after(conversation_id, user_id, 0)
        assert isinstance(logged.entry, UserMessage)
        assert logged.entry.surface is ConversationSource.MCP
        await conversation_runtime.append(
            conversation_id,
            user_id,
            Reply(id="reply-1", reply_id="r1", attempt_id="a1", text="Your week is planned."),
        )
        await conversation_runtime.append(
            conversation_id,
            user_id,
            ReplySettled(
                id="settle-1",
                reply_id="r1",
                outcome=ReplyOutcome.ANSWERED,
                answers=(logged.entry.id,),
                through=logged.seq,
                quote_target=None,
            ),
        )
        done = await session.call_tool(
            "ask_gaia_status", {"conversation_id": conversation_id, "seq": logged.seq}
        )

    assert done.structuredContent == {
        "conversation_id": conversation_id,
        "seq": logged.seq,
        "reply": "Your week is planned.",
        "status": "replied",
    }
    stored = await conversation_repository.get(conversation_id, user_id=user_id)
    assert stored is not None
    assert stored.source == ConversationSource.MCP
    [event] = [call.args[1] for call in captured.call_args_list]
    assert isinstance(event, ChatMessageSubmitted)
    assert (event.source, event.is_new_conversation) == ("mcp", True)


async def test_another_users_conversation_is_refused_and_nothing_is_logged_there(
    conversation_runtime: MongoConversationLog, captured: MagicMock
) -> None:
    owner, other = str(ObjectId()), str(ObjectId())
    async with mcp_client_session(_write_grant(owner)) as session:
        mine = await session.call_tool("ask_gaia", {"message": "hi"})
    assert mine.structuredContent is not None
    conversation_id = mine.structuredContent["conversation_id"]

    async with mcp_client_session(_write_grant(other)) as session:
        sent = await session.call_tool(
            "ask_gaia", {"message": "what did they say?", "conversation_id": conversation_id}
        )
        read = await session.call_tool(
            "ask_gaia_status", {"conversation_id": conversation_id, "seq": 1}
        )

    for refused in (sent, read):
        assert refused.isError
        assert refused.structuredContent is not None
        assert refused.structuredContent["error"] == "unknown_conversation"
    assert len(await conversation_runtime.read_after(conversation_id, owner, 0)) == 1
