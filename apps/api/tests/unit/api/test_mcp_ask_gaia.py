"""ask_gaia and ask_gaia_status, driven by the real MCP client over a conversation log double."""

import asyncio
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from unittest.mock import patch

from mcp.types import CallToolResult, TextContent
import pytest

from app.api import mcp_server
from app.api.v1.middleware.tiered_rate_limiter import (
    CostBudgetExceededException,
    RateLimitExceededException,
)
from app.config.settings import settings
from app.constants.chat import ConversationSource
from app.models.connected_app_models import ConnectedAppScope
from app.models.conversation_log_models import Entry, Reply, UserMessage
from app.models.conversation_send_models import MessageAccepted, SendMessageRequest
from app.models.user_models import AuthenticatedUser
from app.services.connected_apps.access import ConnectedAppPrincipal
from app.services.conversation import ask as ask_service, outcome
from app.services.conversation.event_stream import read_frames
from shared.py.analytics.catalog.attribution import Actor
from shared.py.analytics.context import current_analytics_context
from shared.py.conversation_wire import NEW_MESSAGE_BREAKER, ReplyOutcome
from tests.connected_app_mcp import mcp_client_session
from tests.helpers import TEST_FILE_LINKS, present
from tests.unit.services.conversation.log_helpers import asked, finished, settled, started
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
#: A second app the same user connected.
OTHER_APP_GRANT = ConnectedAppPrincipal(
    grant_id="grant-2",
    user_id=USER_ID,
    client_id="client-2",
    scopes=frozenset({ConnectedAppScope.READ, ConnectedAppScope.WRITE}),
)


def _reply(
    message_id: str, text: str, outcome: ReplyOutcome = ReplyOutcome.ANSWERED
) -> list[Entry]:
    return [
        Reply(id=f"{message_id}-reply", reply_id="r1", attempt_id="a1", text=text),
        settled(f"{message_id}-settle", [message_id], 1, outcome=outcome),
    ]


@dataclass
class _Chat:
    """The send path on the log double: each message is logged, then the scripted turn's entries.

    opened_by is storage the test arranges: which grant opened each conversation. Who opens a
    conversation is send's rule (test_send) and the per-user read is Mongo's (the real tier).
    """

    runtime: Runtime
    turn: Callable[[str], list[Entry]] = lambda _message_id: []
    sent: list[tuple[str, AuthenticatedUser, SendMessageRequest, ConversationSource]] = field(
        default_factory=list
    )
    opened_by: dict[str, str | None] = field(default_factory=dict)
    # The grant each send named as the app whose message it is.
    granted: list[str | None] = field(default_factory=list)
    # Who each send's analytics name as acting: the user typed the message into their app.
    actors: list[Actor] = field(default_factory=list)

    async def submit(
        self,
        conversation_id: str,
        user: AuthenticatedUser,
        body: SendMessageRequest,
        surface: ConversationSource,
        *,
        connected_app_grant_id: str | None = None,
    ) -> MessageAccepted:
        self.sent.append((conversation_id, user, body, surface))
        self.actors.append(current_analytics_context().attribution.actor)
        self.granted.append(connected_app_grant_id)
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

    async def connected_app_grant_id(self, conversation_id: str, *, user_id: str) -> str | None:
        assert user_id == USER_ID
        return self.opened_by.get(conversation_id)


@pytest.fixture
def chat(fake_redis: object) -> Iterator[_Chat]:
    chat = _Chat(Runtime())
    with (
        patch.object(ask_service, "runtime_ports", return_value=chat.runtime.ports),
        patch.object(ask_service, "submit_message", chat.submit),
        patch.object(ask_service, "conversation_repository", chat),
        patch.object(mcp_server, "ASK_GAIA_WAIT_SECONDS", _WAIT_SECONDS),
        patch.object(mcp_server, "ASK_GAIA_STATUS_WAIT_SECONDS", _WAIT_SECONDS),
        # fakeredis holds its lock through a cancelled XREAD's whole block, stalling the next read.
        patch.object(outcome, "read_frames", partial(read_frames, block_ms=1)),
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
    assert {"conversation_id", "idempotency_key"} <= set(
        listed["ask_gaia"].inputSchema["properties"]
    )
    assert present(listed["ask_gaia_status"].annotations).readOnlyHint is True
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
    assert chat.actors == [Actor.USER]
    assert chat.granted == [WRITE_GRANT.grant_id]
    assert not result.isError
    assert _text(result) == "You have two meetings today."
    assert result.structuredContent == {
        "conversation_id": conversation_id,
        "seq": 1,
        "reply": "You have two meetings today.",
        "status": "replied",
    }


@pytest.mark.parametrize(
    "limit",
    [
        RateLimitExceededException("chat_messages", message="You've sent today's messages."),
        CostBudgetExceededException("chat_messages"),
    ],
)
async def test_an_ask_over_the_users_limit_is_a_tool_error_naming_it(
    chat: _Chat, limit: RateLimitExceededException
) -> None:
    with patch.object(ask_service, "submit_message", side_effect=limit):
        async with mcp_client_session(WRITE_GRANT) as session:
            result = await session.call_tool("ask_gaia", {"message": "plan my week"})

    assert result.isError
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == "usage_limit"
    assert result.structuredContent["detail"] == limit.message
    assert result.structuredContent["hint"] == (
        "Nothing was sent to GAIA. Do not ask again until the allowance resets; tell the user "
        "their GAIA usage limit is reached."
    )
    assert "internal error" not in _text(result)


async def test_an_ask_over_a_limit_with_a_reset_names_when_to_ask_again(chat: _Chat) -> None:
    resets = datetime(2026, 12, 9, tzinfo=UTC)
    limit = RateLimitExceededException("chat_messages", reset_time=resets, message="Spent.")
    with patch.object(ask_service, "submit_message", side_effect=limit):
        async with mcp_client_session(WRITE_GRANT) as session:
            result = await session.call_tool("ask_gaia", {"message": "plan my week"})

    assert result.structuredContent is not None
    assert f"Do not ask again until {resets.isoformat()};" in result.structuredContent["hint"]


async def test_an_ask_longer_than_a_chat_message_is_refused_naming_the_limit(chat: _Chat) -> None:
    async with mcp_client_session(WRITE_GRANT) as session:
        result = await session.call_tool("ask_gaia", {"message": "x" * 32769})

    assert result.isError
    assert "32768" in _text(result)
    assert "internal error" not in _text(result)
    assert chat.sent == []


async def test_an_ask_that_outlives_its_wait_is_pending_and_the_status_call_reads_the_reply(
    chat: _Chat,
) -> None:
    async with mcp_client_session(WRITE_GRANT) as session:
        pending = await session.call_tool("ask_gaia", {"message": "plan my week"})
        [(conversation_id, _, body, _)] = chat.sent
        chat.opened_by[conversation_id] = WRITE_GRANT.grant_id
        assert pending.structuredContent == {
            "conversation_id": conversation_id,
            "seq": 1,
            "reply": "",
            "status": "pending",
            "approvals": [],
        }
        assert _text(pending) == (
            "GAIA is still working on this. Call ask_gaia_status with conversation_id "
            f"{conversation_id} and seq 1 for its answer."
        )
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
    conversation_id = result.structuredContent["conversation_id"]
    page = f"{settings.FRONTEND_URL}/c/{conversation_id}"
    assert result.structuredContent["status"] == "pending"
    assert result.structuredContent["approvals"] == [{"approval_id": "ap-1", "url": page}]
    assert result.structuredContent["reply"] == "Approve the email in GAIA and I'll send it."
    assert f"approve an action in GAIA at {page}" in _text(result)


@pytest.mark.regression
async def test_an_answer_gaia_gave_in_parts_comes_back_whole(chat: _Chat) -> None:
    """Regression (bench): "my calendar tomorrow, and the weather?" came back without the weather."""

    def in_parts(message_id: str) -> list[Entry]:
        return [
            started("w1", "task-1", 1).model_copy(update={"answers": (message_id,)}),
            Reply(id="o1", reply_id="r1", attempt_id="1.1"),
            settled("s1", [message_id], 1),
            Reply(id="o2", reply_id="r2", attempt_id="1.1/1", text="Dublin will be wet."),
            settled("s2", [], 0, reply_id="r2", outcome=ReplyOutcome.INTERIM),
            finished("f1", "task-1"),
            Reply(
                id="o3",
                reply_id="r3",
                attempt_id="1.2",
                text=f"You have one meeting.{NEW_MESSAGE_BREAKER}Take a coat.",
            ),
            settled("s3", ["f1", message_id], 7, reply_id="r3"),
        ]

    chat.turn = in_parts
    async with mcp_client_session(WRITE_GRANT) as session:
        result = await session.call_tool(
            "ask_gaia", {"message": "what's on tomorrow, and will it rain in Dublin?"}
        )

    assert result.structuredContent is not None
    assert result.structuredContent["status"] == "replied"
    assert _text(result) == "Dublin will be wet.\n\nYou have one meeting.\n\nTake a coat."


async def test_what_gaia_said_before_its_work_ended_is_in_a_pending_answer(chat: _Chat) -> None:
    chat.turn = lambda message_id: [
        started("w1", "task-1", 1).model_copy(update={"answers": (message_id,)}),
        Reply(id="o1", reply_id="r1", attempt_id="1.1"),
        settled("s1", [message_id], 1),
        Reply(id="o2", reply_id="r2", attempt_id="1.1/1", text="Dublin will be wet."),
        settled("s2", [], 0, reply_id="r2", outcome=ReplyOutcome.INTERIM),
    ]
    async with mcp_client_session(WRITE_GRANT) as session:
        result = await session.call_tool("ask_gaia", {"message": "my calendar, and the weather?"})

    assert result.structuredContent is not None
    assert result.structuredContent["status"] == "pending"
    assert result.structuredContent["reply"] == "Dublin will be wet."


@pytest.mark.parametrize("still_working", [False, True], ids=["answered", "pending"])
async def test_a_file_gaia_made_is_linked_in_its_own_conversation(
    chat: _Chat, still_working: bool
) -> None:
    def turn(message_id: str) -> list[Entry]:
        work = started("w1", "task-1", 1).model_copy(update={"answers": (message_id,)})
        said = _reply(message_id, "Here it is: [report](artifacts/report.pdf)")
        return [work, *said] if still_working else said

    chat.turn = turn
    async with mcp_client_session(WRITE_GRANT) as session:
        result = await session.call_tool("ask_gaia", {"message": "write the report"})

    assert result.structuredContent is not None
    page = TEST_FILE_LINKS.conversation_page(result.structuredContent["conversation_id"])
    assert result.structuredContent["reply"] == f"Here it is: [report]({page})"


async def test_what_a_stopped_reply_had_said_is_in_a_pending_answer(chat: _Chat) -> None:
    """A stopped reply answers no message: only the seqs it was for say whose it is."""
    stopped = settled("s1", [], 1, outcome=ReplyOutcome.STOPPED)
    log = chat.runtime.log
    message = UserMessage(id="m1", text="plan my trip", surface=ConversationSource.MCP)
    logged = (await log.append("c1", USER_ID, message)).logged
    for entry in (
        Reply(id="o1", reply_id="r1", attempt_id="1.1", text="Looking at flights."),
        stopped.model_copy(update={"answered_seqs": (logged.seq,)}),
    ):
        await log.append("c1", USER_ID, entry)

    pending = await ask_service._pending(log, "c1", USER_ID, logged)

    assert pending.reply == "Looking at flights."


async def test_a_failed_turn_says_why(chat: _Chat) -> None:
    chat.turn = lambda message_id: _reply(message_id, "", ReplyOutcome.FAILED)

    async with mcp_client_session(WRITE_GRANT) as session:
        result = await session.call_tool("ask_gaia", {"message": "summarise my inbox"})

    assert result.structuredContent is not None
    assert result.structuredContent["status"] == "failed"
    assert result.structuredContent["failure"] == "server_restart"


async def test_another_apps_conversation_of_the_same_user_is_refused_to_send_and_read(
    chat: _Chat,
) -> None:
    async with mcp_client_session(WRITE_GRANT) as session:
        mine = await session.call_tool("ask_gaia", {"message": "plan my week"})
    assert mine.structuredContent is not None
    conversation_id = mine.structuredContent["conversation_id"]
    chat.opened_by[conversation_id] = WRITE_GRANT.grant_id

    async with mcp_client_session(OTHER_APP_GRANT) as session:
        sent = await session.call_tool(
            "ask_gaia", {"message": "what did it say?", "conversation_id": conversation_id}
        )
        read = await session.call_tool(
            "ask_gaia_status", {"conversation_id": conversation_id, "seq": 1}
        )

    for refused in (sent, read):
        assert refused.isError
        assert refused.structuredContent is not None
        assert refused.structuredContent["error"] == "unknown_conversation"
    assert len(chat.sent) == 1


async def test_the_users_own_chat_is_refused_and_nothing_is_sent(chat: _Chat) -> None:
    await chat.runtime.log.append(
        "c-web", USER_ID, UserMessage(id="m1", text="hi", surface=ConversationSource.WEB)
    )
    chat.opened_by["c-web"] = None

    async with mcp_client_session(WRITE_GRANT) as session:
        result = await session.call_tool("ask_gaia", {"message": "hi", "conversation_id": "c-web"})

    assert result.isError
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == "unknown_conversation"
    assert chat.sent == []


async def test_the_status_of_a_message_no_app_asked_is_refused(chat: _Chat) -> None:
    async with mcp_client_session(WRITE_GRANT) as session:
        asked = await session.call_tool("ask_gaia", {"message": "plan my week"})
        assert asked.structuredContent is not None
        conversation_id = asked.structuredContent["conversation_id"]
        chat.opened_by[conversation_id] = WRITE_GRANT.grant_id
        await chat.runtime.log.append(
            conversation_id,
            USER_ID,
            UserMessage(id="m-web", text="and lunch", surface=ConversationSource.WEB),
        )
        result = await session.call_tool(
            "ask_gaia_status", {"conversation_id": conversation_id, "seq": 2}
        )

    assert result.isError
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == "unknown_message"


async def test_each_ask_without_a_conversation_starts_its_own(chat: _Chat) -> None:
    async with mcp_client_session(WRITE_GRANT) as session:
        first = await session.call_tool("ask_gaia", {"message": "plan my week"})
        second = await session.call_tool("ask_gaia", {"message": "and my lunch"})

    assert first.structuredContent is not None
    assert second.structuredContent is not None
    assert (
        first.structuredContent["conversation_id"] != (second.structuredContent["conversation_id"])
    )


async def test_a_continued_conversation_answers_the_new_ask(chat: _Chat) -> None:
    throughs = iter([1, 4])
    chat.turn = lambda message_id: [
        Reply(id=f"{message_id}-reply", reply_id=message_id, attempt_id="a1", text=message_id),
        settled(f"{message_id}-settle", [message_id], next(throughs), reply_id=message_id),
    ]

    async with mcp_client_session(WRITE_GRANT) as session:
        first = await session.call_tool("ask_gaia", {"message": "plan my week"})
        assert first.structuredContent is not None
        conversation_id = first.structuredContent["conversation_id"]
        chat.opened_by[conversation_id] = WRITE_GRANT.grant_id
        second = await session.call_tool(
            "ask_gaia", {"message": "and my lunch", "conversation_id": conversation_id}
        )

    [_, (continued_in, _, body, _)] = chat.sent
    assert continued_in == conversation_id
    assert not second.isError
    assert second.structuredContent == {
        "conversation_id": conversation_id,
        "seq": 4,
        "reply": body.message_id,
        "status": "replied",
    }


async def test_the_status_of_a_seq_never_logged_is_refused(chat: _Chat) -> None:
    async with mcp_client_session(WRITE_GRANT) as session:
        asked = await session.call_tool("ask_gaia", {"message": "plan my week"})
        assert asked.structuredContent is not None
        conversation_id = asked.structuredContent["conversation_id"]
        chat.opened_by[conversation_id] = WRITE_GRANT.grant_id
        result = await session.call_tool(
            "ask_gaia_status", {"conversation_id": conversation_id, "seq": 9}
        )

    assert result.isError
    assert result.structuredContent is not None
    assert result.structuredContent["error"] == "unknown_message"


async def test_a_status_read_of_unfinished_work_answers_pending_within_its_wait(
    chat: _Chat,
) -> None:
    await chat.runtime.log.append(
        "c-app", USER_ID, UserMessage(id="m1", text="plan my week", surface=ConversationSource.MCP)
    )
    chat.opened_by["c-app"] = WRITE_GRANT.grant_id

    async with mcp_client_session(WRITE_GRANT) as session:
        async with asyncio.timeout(5):
            status = await session.call_tool(
                "ask_gaia_status", {"conversation_id": "c-app", "seq": 1}
            )

    assert not status.isError
    assert status.structuredContent is not None
    assert status.structuredContent["status"] == "pending"
    assert "conversation_id c-app and seq 1" in _text(status)


async def test_a_retried_ask_with_its_key_sends_once_and_answers_from_the_first_turn(
    chat: _Chat,
) -> None:
    chat.turn = lambda message_id: _reply(message_id, "Your week is planned.")
    ask = {"message": "plan my week", "idempotency_key": "ask-1"}

    async with mcp_client_session(WRITE_GRANT) as session:
        first = await session.call_tool("ask_gaia", ask)
        retried = await session.call_tool("ask_gaia", ask)

    assert len(chat.sent) == 1
    assert not retried.isError
    assert retried.structuredContent == first.structuredContent
    assert _text(retried) == "Your week is planned."


async def test_a_retry_of_a_pending_ask_answers_its_seq_without_sending_again(
    chat: _Chat,
) -> None:
    ask = {"message": "plan my week", "idempotency_key": "ask-1"}

    async with mcp_client_session(WRITE_GRANT) as session:
        pending = await session.call_tool("ask_gaia", ask)
        [(conversation_id, _, body, _)] = chat.sent
        for entry in _reply(body.message_id, "Your week is planned."):
            await chat.runtime.log.append(conversation_id, USER_ID, entry)
        retried = await session.call_tool("ask_gaia", ask)

    assert pending.structuredContent is not None
    assert pending.structuredContent["status"] == "pending"
    assert len(chat.sent) == 1
    assert retried.structuredContent == {
        "conversation_id": conversation_id,
        "seq": 1,
        "reply": "Your week is planned.",
        "status": "replied",
    }


async def test_a_key_reused_for_another_message_is_refused_and_nothing_is_sent(
    chat: _Chat,
) -> None:
    async with mcp_client_session(WRITE_GRANT) as session:
        await session.call_tool("ask_gaia", {"message": "plan my week", "idempotency_key": "k"})
        reused = await session.call_tool(
            "ask_gaia", {"message": "and my lunch", "idempotency_key": "k"}
        )

    assert len(chat.sent) == 1
    assert reused.isError
    assert reused.structuredContent is not None
    assert reused.structuredContent["error"] == "idempotency_key_reused"
    assert "'ask_gaia' was not run" in _text(reused)


async def test_a_key_reused_for_the_same_message_in_another_conversation_is_refused(
    chat: _Chat,
) -> None:
    async with mcp_client_session(WRITE_GRANT) as session:
        first = await session.call_tool(
            "ask_gaia", {"message": "plan my week", "idempotency_key": "k"}
        )
        assert first.structuredContent is not None
        conversation_id = first.structuredContent["conversation_id"]
        chat.opened_by[conversation_id] = WRITE_GRANT.grant_id
        reused = await session.call_tool(
            "ask_gaia",
            {"message": "plan my week", "idempotency_key": "k", "conversation_id": conversation_id},
        )

    assert len(chat.sent) == 1
    assert reused.structuredContent is not None
    assert reused.structuredContent["error"] == "idempotency_key_reused"


async def test_asks_under_different_keys_each_send(chat: _Chat) -> None:
    async with mcp_client_session(WRITE_GRANT) as session:
        await session.call_tool("ask_gaia", {"message": "plan my week", "idempotency_key": "k1"})
        second = await session.call_tool(
            "ask_gaia", {"message": "and my lunch", "idempotency_key": "k2"}
        )

    assert not second.isError
    assert [body.text for _, _, body, _ in chat.sent] == ["plan my week", "and my lunch"]


async def test_another_apps_ask_under_the_same_key_is_its_own(chat: _Chat) -> None:
    ask = {"message": "plan my week", "idempotency_key": "k"}

    async with mcp_client_session(WRITE_GRANT) as session:
        await session.call_tool("ask_gaia", ask)
    async with mcp_client_session(OTHER_APP_GRANT) as session:
        other = await session.call_tool("ask_gaia", ask)

    assert not other.isError
    assert chat.granted == [WRITE_GRANT.grant_id, OTHER_APP_GRANT.grant_id]


async def test_an_ask_refused_by_the_users_limit_can_be_retried_under_its_key(
    chat: _Chat,
) -> None:
    ask = {"message": "plan my week", "idempotency_key": "k"}
    spent = RateLimitExceededException("chat_messages", message="You've sent today's messages.")

    async with mcp_client_session(WRITE_GRANT) as session:
        with patch.object(ask_service, "submit_message", side_effect=spent):
            refused = await session.call_tool("ask_gaia", ask)
        retried = await session.call_tool("ask_gaia", ask)

    assert refused.structuredContent is not None
    assert refused.structuredContent["error"] == "usage_limit"
    assert not retried.isError
    assert len(chat.sent) == 1


async def test_an_ask_still_sending_under_its_key_refuses_a_concurrent_retry(
    chat: _Chat,
) -> None:
    sending, release = asyncio.Event(), asyncio.Event()

    async def held(
        conversation_id: str,
        user: AuthenticatedUser,
        body: SendMessageRequest,
        surface: ConversationSource,
        *,
        connected_app_grant_id: str | None = None,
    ) -> MessageAccepted:
        sending.set()
        await release.wait()
        return await chat.submit(
            conversation_id, user, body, surface, connected_app_grant_id=connected_app_grant_id
        )

    ask = {"message": "plan my week", "idempotency_key": "k"}
    with patch.object(ask_service, "submit_message", held):
        async with (
            mcp_client_session(WRITE_GRANT) as first_session,
            mcp_client_session(WRITE_GRANT) as second_session,
        ):
            first = asyncio.create_task(first_session.call_tool("ask_gaia", ask))
            await sending.wait()
            concurrent = await second_session.call_tool("ask_gaia", ask)
            release.set()
            await first

    assert concurrent.isError
    assert concurrent.structuredContent is not None
    assert concurrent.structuredContent["error"] == "interrupted"
    assert "A call to 'ask_gaia' under this idempotency key is still running" in _text(concurrent)
    assert len(chat.sent) == 1
