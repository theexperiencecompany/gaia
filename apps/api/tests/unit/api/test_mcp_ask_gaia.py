"""ask_gaia and ask_gaia_status, driven by the real MCP client over a conversation log double."""

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from unittest.mock import AsyncMock, patch

from mcp.types import CallToolResult, TextContent
import pytest

from app.api import mcp_server
from app.constants.chat import ConversationSource
from app.models.connected_app import ConnectedAppScope
from app.models.conversation_log_models import Entry, Reply, UserMessage
from app.models.conversation_send_models import MessageAccepted, SendMessageRequest
from app.models.user_models import AuthenticatedUser
from app.services.connected_apps.access import ConnectedAppPrincipal
from app.services.conversation import ask as ask_service
from app.utils.errors import ConversationNotFoundError
from shared.py.conversation_wire import ReplyOutcome
from tests.connected_app_mcp import mcp_client_session
from tests.unit.services.conversation.log_helpers import asked, settled, started
from tests.unit.services.conversation.runtime_doubles import Runtime

pytestmark = pytest.mark.unit

USER_ID = "507f1f77bcf86cd799439011"
_WAIT_SECONDS = 0.05


def _grant(*scopes: ConnectedAppScope) -> ConnectedAppPrincipal:
    return ConnectedAppPrincipal(
        grant_id="grant-1", user_id=USER_ID, client_id="client-1", scopes=frozenset(scopes)
    )


READ_GRANT = _grant(ConnectedAppScope.READ)
WRITE_GRANT = _grant(ConnectedAppScope.READ, ConnectedAppScope.WRITE)


def _reply(
    message_id: str, text: str, outcome: ReplyOutcome = ReplyOutcome.ANSWERED
) -> list[Entry]:
    return [
        Reply(id=f"{message_id}-reply", reply_id="r1", attempt_id="a1", text=text),
        settled(f"{message_id}-settle", [message_id], 1, outcome=outcome),
    ]


@dataclass
class _Chat:
    """The send path on the log double: each message is logged, then the scripted turn's entries."""

    runtime: Runtime
    turn: Callable[[str], list[Entry]] = lambda _message_id: []
    sent: list[tuple[str, AuthenticatedUser, SendMessageRequest, ConversationSource]] = field(
        default_factory=list
    )

    async def submit(
        self,
        conversation_id: str,
        user: AuthenticatedUser,
        body: SendMessageRequest,
        surface: ConversationSource,
    ) -> MessageAccepted:
        self.sent.append((conversation_id, user, body, surface))
        log = self.runtime.log
        appended = await log.append(
            conversation_id,
            user.user_id,
            UserMessage(id=body.message_id, text=body.text, surface=surface),
        )
        for entry in self.turn(body.message_id):
            await log.append(conversation_id, user.user_id, entry)
        return MessageAccepted(
            conversation_id=conversation_id, message_id=body.message_id, seq=appended.logged.seq
        )


@pytest.fixture
def chat(fake_redis: object) -> Iterator[_Chat]:
    chat = _Chat(Runtime())
    with (
        patch.object(ask_service, "runtime_ports", return_value=chat.runtime.ports),
        patch.object(ask_service, "submit_message", chat.submit),
        patch.object(mcp_server, "ASK_GAIA_WAIT_SECONDS", _WAIT_SECONDS),
        patch.object(mcp_server, "ASK_GAIA_STATUS_WAIT_SECONDS", _WAIT_SECONDS),
    ):
        yield chat


def _text(result: CallToolResult) -> str:
    [block] = result.content
    assert isinstance(block, TextContent)
    return block.text


async def test_the_ask_tools_are_listed_and_only_the_status_read_is_read_only() -> None:
    async with mcp_client_session(READ_GRANT) as session:
        listed = {tool.name: tool for tool in (await session.list_tools()).tools}

    assert listed["ask_gaia"].annotations is None
    assert listed["ask_gaia"].inputSchema["required"] == ["message"]
    assert listed["ask_gaia_status"].annotations.readOnlyHint is True
    assert listed["ask_gaia_status"].inputSchema["required"] == ["conversation_id", "seq"]


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("ask_gaia", {"message": "clear my inbox"}),
        ("ask_gaia_status", {"conversation_id": "c1", "seq": 1}),
    ],
)
async def test_a_read_grant_is_refused_and_nothing_is_sent(
    chat: _Chat, tool: str, arguments: dict[str, object]
) -> None:
    async with mcp_client_session(READ_GRANT) as session:
        result = await session.call_tool(tool, arguments)

    assert result.isError
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == "read_only"
    assert chat.sent == []


async def test_an_ask_opens_a_conversation_on_the_mcp_surface_and_returns_gaias_reply(
    chat: _Chat,
) -> None:
    chat.turn = lambda message_id: _reply(message_id, "You have two meetings today.")

    async with mcp_client_session(WRITE_GRANT) as session:
        result = await session.call_tool("ask_gaia", {"message": "what's on today?"})

    [(conversation_id, user, body, surface)] = chat.sent
    assert (user.user_id, body.text, surface) == (
        USER_ID,
        "what's on today?",
        ConversationSource.MCP,
    )
    assert not result.isError
    assert _text(result) == "You have two meetings today."
    assert result.structuredContent == {
        "conversation_id": conversation_id,
        "seq": 1,
        "reply": "You have two meetings today.",
        "status": "replied",
    }


async def test_an_ask_that_outlives_its_wait_is_pending_and_the_status_call_reads_the_reply(
    chat: _Chat,
) -> None:
    async with mcp_client_session(WRITE_GRANT) as session:
        pending = await session.call_tool("ask_gaia", {"message": "plan my week"})
        [(conversation_id, _, body, _)] = chat.sent
        assert pending.structuredContent == {
            "conversation_id": conversation_id,
            "seq": 1,
            "reply": "",
            "status": "pending",
            "awaiting_approval": False,
        }
        assert conversation_id in _text(pending)
        for entry in _reply(body.message_id, "Your week is planned."):
            await chat.runtime.log.append(conversation_id, USER_ID, entry)
        done = await session.call_tool(
            "ask_gaia_status", {"conversation_id": conversation_id, "seq": 1}
        )

    assert not done.isError
    assert _text(done) == "Your week is planned."
    assert done.structuredContent is not None
    assert done.structuredContent["status"] == "replied"


async def test_work_waiting_on_approval_is_pending_with_what_gaia_said_about_it(
    chat: _Chat,
) -> None:
    chat.turn = lambda message_id: [
        started("w1", "task-1", 1).model_copy(update={"answers": (message_id,)}),
        asked("ask-1", "task-1", "ap-1"),
        *_reply(message_id, "Approve the email in GAIA and I'll send it."),
    ]

    async with mcp_client_session(WRITE_GRANT) as session:
        result = await session.call_tool("ask_gaia", {"message": "email sam the Q3 numbers"})

    assert not result.isError
    assert result.structuredContent is not None
    assert result.structuredContent["status"] == "pending"
    assert result.structuredContent["awaiting_approval"] is True
    assert result.structuredContent["reply"] == "Approve the email in GAIA and I'll send it."
    assert "approve" in _text(result)


async def test_a_failed_turn_says_why(chat: _Chat) -> None:
    chat.turn = lambda message_id: _reply(message_id, "", ReplyOutcome.FAILED)

    async with mcp_client_session(WRITE_GRANT) as session:
        result = await session.call_tool("ask_gaia", {"message": "summarise my inbox"})

    assert result.structuredContent is not None
    assert result.structuredContent["status"] == "failed"
    assert result.structuredContent["failure"] == "server_restart"


async def test_a_conversation_the_user_does_not_own_is_refused_and_nothing_is_sent(
    chat: _Chat,
) -> None:
    missing = ConversationNotFoundError(message="conversation c-other does not exist for this user")
    with patch.object(chat.runtime.log, "state", AsyncMock(side_effect=missing)):
        async with mcp_client_session(WRITE_GRANT) as session:
            result = await session.call_tool(
                "ask_gaia", {"message": "hi", "conversation_id": "c-other"}
            )

    assert result.isError
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == "unknown_conversation"
    assert chat.sent == []


async def test_the_status_of_a_message_no_app_asked_is_refused(chat: _Chat) -> None:
    await chat.runtime.log.append(
        "c-web", USER_ID, UserMessage(id="m1", text="hi", surface=ConversationSource.WEB)
    )

    async with mcp_client_session(WRITE_GRANT) as session:
        result = await session.call_tool("ask_gaia_status", {"conversation_id": "c-web", "seq": 1})

    assert result.isError
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == "unknown_message"
