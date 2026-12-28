"""GAIA reading a chat back on real Postgres: everything that happened in it, in order, and only its owner's."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine
from tests.contracts.postgres.conftest import MakeUser

from app.agents.tools.chat_tool import read_chat
from app.constants.chat import TOOL_CALLS_CARD, ConversationSource
from app.constants.conversation import CHAT_PAGE_ENTRIES
from app.db.repositories.conversation_log import conversation_log_repository
from app.models.conversation_log_models import (
    Reply,
    ReplySettled,
    UserMessage,
    WorkFinished,
    WorkOutcome,
    WorkStarted,
    work_entry_id,
)
from app.services.conversation.log_store import ConversationLogStore
from shared.py.conversation_wire import FailureReason, ReplyOutcome, ToolDataEntry

USER = "6812f0b3c9a14e2b7d5a9e01"
OTHER = "6812f0b3c9a14e2b7d5a9e02"
CHAT = "c-read"


@pytest.fixture
async def chat(pg_engine: AsyncEngine, make_user: MakeUser) -> ConversationLogStore:
    """Return the log over a WhatsApp chat of USER's called Travel plans."""
    await make_user(USER)
    await make_user(OTHER)
    async with pg_engine.begin() as connection:
        await connection.execute(
            text(
                "INSERT INTO conversations (conversation_id, user_id, source, description)"
                " VALUES (:id, :user, 'whatsapp', 'Travel plans')"
            ),
            {"id": CHAT, "user": USER},
        )
    return ConversationLogStore(conversation_log_repository, lambda: datetime.now(UTC))


async def _read(user_id: str = USER, /, **arguments: object) -> str:
    return str(await read_chat.ainvoke(arguments, {"configurable": {"user_id": user_id}}))


def _say(number: int, words: str = "hello") -> UserMessage:
    return UserMessage(id=f"m{number}", text=words, surface=ConversationSource.WHATSAPP)


def _calls(*calls: dict[str, object]) -> tuple[ToolDataEntry, ...]:
    return ({"tool_name": TOOL_CALLS_CARD, "data": list(calls)},)


async def test_a_chat_reads_as_it_happened(chat: ConversationLogStore) -> None:
    await chat.append(CHAT, USER, _say(1, "Did you send the email?"))
    await chat.append(
        CHAT,
        USER,
        WorkStarted(id=work_entry_id("t1"), task_id="t1", cause_through=1, answers=("m1",)),
    )
    await chat.append(
        CHAT,
        USER,
        WorkFinished(
            id="f1",
            task_id="t1",
            outcome=WorkOutcome.FAILED,
            report="Gmail refused it",
            tool_data=_calls(
                {
                    "tool_name": "GMAIL_SEND_EMAIL",
                    "tool_call_id": "call-1",
                    "inputs": {"to": "bob@example.com"},
                    "output": "x" * 500,
                    "failed": True,
                },
                {"tool_name": "reasoning", "reasoning": "private thoughts"},
            ),
        ),
    )
    await chat.append(CHAT, USER, Reply(id="r1", reply_id="r1", attempt_id="a", text="It failed."))
    await chat.append(
        CHAT,
        USER,
        ReplySettled(
            id="s1",
            reply_id="r1",
            outcome=ReplyOutcome.FAILED,
            answers=("m1",),
            through=1,
            quote_target=None,
            failure=FailureReason.MODEL_ERROR,
        ),
    )

    said = await _read(chat=CHAT)

    order = [
        "USER (whatsapp): Did you send the email?",
        "background work started [t1]",
        "background work failed [t1]: Gmail refused it",
        'used GMAIL_SEND_EMAIL({"to": "bob@example.com"}) FAILED: xxx',
        "GAIA: It failed.",
        "the reply failed (model_error)",
    ]
    places = [said.index(words) for words in order]
    assert places == sorted(places)
    assert "private thoughts" not in said
    assert "x" * 200 not in said, "a line shows only the start of what a call returned"
    assert "x" * 500 in await _read(chat=CHAT, call="call-1")


async def test_a_long_chat_is_read_a_page_at_a_time_and_every_entry_is_reachable(
    chat: ConversationLogStore,
) -> None:
    count = CHAT_PAGE_ENTRIES * 2 + 5
    for number in range(1, count + 1):
        await chat.append(CHAT, USER, _say(number, f"message {number}."))

    newest = await _read(chat=CHAT)
    assert f"message {count}." in newest
    assert "message 1." not in newest

    seen: set[int] = set()
    before: int | None = None
    while before is None or before > 1:
        page = await _read(chat=CHAT, **({} if before is None else {"before": before}))
        numbers = [int(line[1:].split(" ")[0]) for line in page.splitlines() if line[0] == "#"]
        assert not seen & set(numbers), "no entry is read twice"
        seen |= set(numbers)
        before = min(numbers)
    assert seen == set(range(1, count + 1))
    assert f"message {CHAT_PAGE_ENTRIES + 1}." in await _read(chat=CHAT, after=CHAT_PAGE_ENTRIES)


async def test_chats_are_listed_by_title_and_app(chat: ConversationLogStore) -> None:
    await chat.append(CHAT, USER, _say(1))
    assert f'{CHAT} "Travel plans" (whatsapp), 1 entries, last used just now' == await _read()
    assert CHAT in await _read(find="travel")
    assert CHAT in await _read(app="whatsapp")
    assert await _read(app="telegram") == "No chat matches that."
    assert await _read(find="100%") == "No chat matches that.", (
        "a % is a percent sign, not a wildcard"
    )


async def test_another_users_chat_is_not_there(chat: ConversationLogStore) -> None:
    await chat.append(CHAT, USER, _say(1, "my secret"))
    assert await _read(OTHER, chat=CHAT) == f"This user has no chat {CHAT}."
    assert "secret" not in await _read(OTHER, chat=CHAT, call="call-1")
    assert await _read(OTHER) == "No chat matches that."


async def test_a_long_message_is_cut_unless_the_whole_is_asked_for(
    chat: ConversationLogStore,
) -> None:
    await chat.append(CHAT, USER, _say(1, "word " * 400 + "END"))
    assert "END" not in await _read(chat=CHAT)
    assert "END" in await _read(chat=CHAT, whole=True)
