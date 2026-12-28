"""What GAIA asks its timeline and chat tools, and what each question becomes underneath."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

from langchain_core.runnables import RunnableConfig
import pytest
import time_machine

from app.agents.tools import chat_tool, timeline_tool
from app.constants.chat import ConversationSource
from app.constants.timeline import Result, Why
from app.db.repositories.timeline_entries import TimelineFilter
from app.models.conversation_models import ChatListed
from app.services.conversation.transcript import ChatPage, PageAsked
from app.utils.timezone import Timezone
from tests.tool_helpers import tool_coroutine

USER = "507f1f77bcf86cd799439011"
CONFIG: RunnableConfig = {"configurable": {"user_id": USER}}
KOLKATA = Timezone.parse_strict("Asia/Kolkata")
NOW = datetime(2026, 12, 28, 10, tzinfo=UTC)


async def _timeline(**asked: object) -> tuple[str, dict[str, AsyncMock]]:
    reads = {
        name: AsyncMock(return_value=name) for name in ("chain", "counted", "listed", "overview")
    }
    zone = AsyncMock(return_value=KOLKATA)
    with (
        patch.multiple(timeline_tool, resolve_user_timezone=zone, **reads),
        time_machine.travel(NOW, tick=False),
    ):
        said = str(await timeline_tool.timeline.ainvoke(asked, CONFIG))
    zone.assert_awaited_once_with(USER)
    return said, reads


def _only(reads: dict[str, AsyncMock], name: str) -> tuple[object, ...]:
    assert [other for other, read in reads.items() if read.await_count] == [name]
    [call] = reads[name].await_args_list
    return call.args


async def test_asked_nothing_it_says_how_things_stand_since_yesterday() -> None:
    said, reads = await _timeline()
    assert (said, _only(reads, "overview")) == (
        "overview",
        (USER, NOW - timedelta(days=1), KOLKATA),
    )
    _, reads = await _timeline(since="2026-12-28T09:00")
    assert _only(reads, "overview")[1] == datetime(2026, 12, 28, 3, 30, tzinfo=UTC)


async def test_an_entry_opens_whatever_else_was_asked() -> None:
    _, reads = await _timeline(entry=512, since="nonsense")
    assert _only(reads, "chain") == (USER, 512, KOLKATA)


@pytest.mark.parametrize(
    ("asked", "kept"),
    [
        ({"what": ["workflow.ran", "todo.*"]}, {"what": ("workflow.ran", "todo.*")}),
        ({"on": "Report"}, {"on": "Report"}),
        ({"result": "failed"}, {"results": (Result.FAILED,)}),
        (
            {"result": "problems"},
            {
                "results": (
                    Result.DIED,
                    Result.FAILED,
                    Result.MISSED,
                    Result.REFUSED,
                    Result.UNCONFIRMED,
                )
            },
        ),
        ({"why": "not_connected"}, {"why": Why.NOT_CONNECTED}),
    ],
)
async def test_each_question_narrows_the_list_by_itself_and_counts_the_same_when_asked(
    asked: dict[str, object], kept: dict[str, object]
) -> None:
    wanted = TimelineFilter.model_validate({"since": NOW - timedelta(days=1), **kept})
    _, reads = await _timeline(**asked)
    assert _only(reads, "listed") == (USER, wanted, KOLKATA)
    _, reads = await _timeline(**asked, count=True)
    assert _only(reads, "counted") == (USER, wanted, KOLKATA)


async def test_a_list_and_short_messages_are_what_it_gets_unless_it_asks() -> None:
    zone = AsyncMock(return_value=KOLKATA)
    listed, page = AsyncMock(return_value="listed"), AsyncMock(return_value=None)
    with (
        patch.multiple(timeline_tool, resolve_user_timezone=zone, listed=listed),
        patch.multiple(chat_tool, resolve_user_timezone=zone, read_page=page),
    ):
        assert await tool_coroutine(timeline_tool.timeline, str)(CONFIG, on="Report") == "listed"
        await tool_coroutine(chat_tool.read_chat, str)(CONFIG, chat="c1")
    page.assert_awaited_once_with(USER, "c1", KOLKATA, PageAsked(40, None, None, False))


async def test_a_question_it_cannot_read_is_answered_with_what_it_can() -> None:
    said, _ = await _timeline(since="last tuesday")
    assert said.startswith("since='last tuesday' is neither how long ago (2h, 3d, 1w)")
    said, _ = await _timeline(why="tired")
    assert said == f"No reason is called tired. They are: {', '.join(Why)}."
    said, _ = await _timeline(what=["workflow.runs"])
    assert said.startswith("No kind is called workflow.runs.")


async def test_a_run_for_nobody_has_no_timeline() -> None:
    said = await timeline_tool.timeline.ainvoke({}, {"configurable": {}})
    assert said == "No user is behind this run, so there is no timeline to read."


def _chat(**changes: object) -> ChatListed:
    return ChatListed.model_validate(
        {
            "conversation_id": "c1",
            "description": "Trip",
            "source": ConversationSource.WEB,
            "log_head": 7,
            "activity_at": NOW - timedelta(hours=2),
            **changes,
        }
    )


@pytest.mark.parametrize(
    ("changes", "where"),
    [
        ({}, "(web), 7 entries, last used 2h ago"),
        ({"todo_id": "t"}, "(web, todo), 7 entries, last used 2h ago"),
        ({"workflow_id": "w"}, "(web, workflow), 7 entries, last used 2h ago"),
        (
            {"log_head": None, "activity_at": None, "source": ConversationSource.SLACK},
            "(slack), 0 entries, last used never",
        ),
    ],
)
async def test_a_listed_chat_says_what_it_is_and_when_it_was_used(
    changes: dict[str, object], where: str
) -> None:
    listed = AsyncMock(return_value=[_chat(**changes), _chat(conversation_id="c2")])
    with (
        patch.object(chat_tool.conversation_repository, "list_for_reading", listed),
        time_machine.travel(NOW, tick=False),
    ):
        said = await chat_tool.read_chat.ainvoke({"find": "trip", "app": "web"}, CONFIG)
    listed.assert_awaited_once_with(USER, title="trip", source=ConversationSource.WEB, limit=30)
    assert said == f'c1 "Trip" {where}\nc2 "Trip" (web), 7 entries, last used 2h ago'


@pytest.mark.parametrize(
    ("first", "last", "tail"),
    [
        (1, 9, ""),
        (2, 9, "\n(more with before=2)"),
        (1, 8, "\n(more with after=8)"),
        (2, 8, "\n(more with before=2 or after=8)"),
    ],
)
async def test_a_page_says_how_to_read_on(first: int, last: int, tail: str) -> None:
    page = AsyncMock(return_value=ChatPage(["one", "two"], first, last, 9))
    zone = AsyncMock(return_value=KOLKATA)
    with patch.multiple(chat_tool, read_page=page, resolve_user_timezone=zone):
        said = await chat_tool.read_chat.ainvoke({"chat": "c1", "before": 5}, CONFIG)
    zone.assert_awaited_once_with(USER)
    page.assert_awaited_once_with(USER, "c1", KOLKATA, PageAsked(40, 5, None, False))
    assert said == f"one\ntwo{tail}"


async def test_what_is_not_there_is_said_to_be_missing() -> None:
    async def read(answer: object, **asked: object) -> str:
        with patch.multiple(
            chat_tool,
            read_page=AsyncMock(return_value=answer),
            read_call=AsyncMock(return_value=answer),
            resolve_user_timezone=AsyncMock(return_value=KOLKATA),
        ):
            return str(await chat_tool.read_chat.ainvoke({"chat": "c1", **asked}, CONFIG))

    assert await read(None) == "This user has no chat c1."
    assert await read(ChatPage([], 1, 9, 9)) == "Nothing there: the chat has entries #1 to #9."
    assert await read(None, call="x") == "Chat c1 holds no tool call x."
    assert await read("the call", call="x") == "the call"
    with patch.object(
        chat_tool.conversation_repository, "list_for_reading", AsyncMock(return_value=[])
    ):
        assert await chat_tool.read_chat.ainvoke({}, CONFIG) == "No chat matches that."
