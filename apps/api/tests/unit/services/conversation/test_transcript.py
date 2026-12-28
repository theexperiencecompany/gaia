"""A stored chat as the exact text GAIA reads: every kind of entry, the cuts, and the pages."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
import time_machine

from app.constants.chat import ConversationSource
from app.models.conversation_log_models import (
    ApprovalDecided,
    ApprovalRequested,
    BargeIn,
    Entry,
    LoggedEntry,
    Notice,
    Reply,
    ReplySettled,
    StopBy,
    StopRequested,
    TodoWoke,
    UserMessage,
    WorkFinished,
    WorkOutcome,
    WorkStarted,
)
from app.models.hil_models import ApprovalDescription
from app.models.message_models import FileData
from app.services.conversation import transcript
from app.services.conversation.transcript import PageAsked, ago, calls_in, read_call, read_page
from app.utils.timezone import Timezone
from shared.py.approvals import ActionResult, ApprovalDecider, ApprovalOutcome
from shared.py.conversation_wire import FailureReason, ReplyOutcome, ToolDataEntry
from tests.unit.services.conversation.log_helpers import fired, todo_run, wait_met

USER, CHAT = "507f1f77bcf86cd799439011", "chat-1"
KOLKATA = Timezone.parse_strict("Asia/Kolkata")
AT = datetime(2026, 12, 28, 10, tzinfo=UTC)


def _call(name: str, call_id: str | None = "c1", **changes: object) -> dict[str, object]:
    return {"tool_name": name, "tool_call_id": call_id, "inputs": {"q": "ü"}, **changes}


def _card(*calls: dict[str, object]) -> ToolDataEntry:
    return ToolDataEntry(tool_name="tool_calls_data", data=list(calls))


def _group(calls: list[object], nested: list[object]) -> ToolDataEntry:
    data = {"tool_calls": calls, "nested_subagents": nested}
    return ToolDataEntry(tool_name="subagent_group", data=data)


async def _page(*entries: Entry, whole: bool = False) -> list[str]:
    log = [LoggedEntry(seq=n, at=AT, entry=entry) for n, entry in enumerate(entries, 1)]
    with patch.multiple(
        transcript.conversation_log_repository,
        log_head=AsyncMock(return_value=len(log)),
        read_log=AsyncMock(return_value=log),
    ):
        page = await read_page(USER, CHAT, KOLKATA, PageAsked(40, whole=whole))
    assert page is not None
    return page.lines


def _settled(outcome: ReplyOutcome, failure: FailureReason | None = None) -> ReplySettled:
    return ReplySettled(
        id="s",
        reply_id="r",
        outcome=outcome,
        answers=("m",),
        through=1,
        quote_target=None,
        failure=failure,
    )


@pytest.mark.parametrize(
    ("entry", "said"),
    [
        (
            UserMessage(id="m", text="hi  there\n", surface=ConversationSource.WHATSAPP),
            ["USER (whatsapp): hi there"],
        ),
        (Reply(id="r", reply_id="r", attempt_id="a", text="Done"), ["GAIA: Done"]),
        (Notice(id="n", text="Your brief", origin="brief"), ["GAIA (brief): Your brief"]),
        (_settled(ReplyOutcome.STOPPED), ["-- the reply stopped"]),
        (
            _settled(ReplyOutcome.FAILED, FailureReason.STEP_LIMIT),
            ["-- the reply failed (step_limit)"],
        ),
        (WorkStarted(id="w", task_id="t1", cause_through=1), ["-- background work started [t1]"]),
        (
            WorkFinished(id="f", task_id="t1", outcome=WorkOutcome.DONE, report="Booked"),
            ["-- background work done [t1]: Booked"],
        ),
        (fired("f1"), ['-- the workflow "Morning brief" fired']),
        (TodoWoke(id="t", run=todo_run()), ['-- the todo "Watch the Acme thread" woke (schedule)']),
        (StopRequested(id="x", by=StopBy.USER), ["-- stopped by user"]),
        (wait_met("w"), ["-- the user did what was waited on: Gmail"]),
    ],
    ids=lambda value: value.kind.value if hasattr(value, "kind") else "",
)
async def test_every_kind_of_entry_in_its_own_words(entry: Entry, said: list[str]) -> None:
    first, *rest = said
    assert await _page(entry) == [f"#1 Dec 28 15:30 {first}", *rest]


@pytest.mark.parametrize(
    "entry", [_settled(ReplyOutcome.ANSWERED), BargeIn(id="b", reply_id="r", heard_through=3)]
)
async def test_what_the_reply_already_shows_is_no_line_and_the_rest_keep_their_numbers(
    entry: Entry,
) -> None:
    said = UserMessage(id="m", text="hi", surface=ConversationSource.WEB)
    assert await _page(entry, said) == ["#2 Dec 28 15:30 USER (web): hi"]


async def test_attached_files_are_named() -> None:
    files = tuple(FileData(fileId=name, url="", filename=name) for name in ("a.pdf", "b.png"))
    two_files = UserMessage(id="m", text="see these", surface=ConversationSource.WEB, files=files)
    assert await _page(two_files) == [
        "#1 Dec 28 15:30 USER (web): see these [attached: a.pdf, b.png]"
    ]


async def test_an_approval_says_what_was_asked_who_answered_and_what_came_of_it() -> None:
    asked = ApprovalRequested(
        id="q",
        task_id="t",
        approval_id="a",
        description=ApprovalDescription(
            action="Send an email", headline="Send an email to Bob", details=[]
        ),
    )
    approved = ApprovalDecided(
        id="y",
        approval_id="a",
        outcome=ApprovalOutcome.APPROVED,
        decider=ApprovalDecider.USER,
        action=ActionResult.EXECUTED,
    )
    expired = ApprovalDecided(id="e", approval_id="a", outcome=ApprovalOutcome.EXPIRED)
    assert await _page(asked, approved, expired) == [
        "#1 Dec 28 15:30 -- asked the user to allow: Send an email to Bob",
        "#2 Dec 28 15:30 -- that was approved by user, then executed",
        "#3 Dec 28 15:30 -- that was expired",
    ]


async def test_a_replys_calls_follow_it_with_how_to_open_each() -> None:
    reply = Reply(
        id="r",
        reply_id="r",
        attempt_id="a",
        tool_data=(
            _card(
                _call("search", output="two  hits"),
                _call("reasoning", output="hidden"),
                _call("send", None, inputs=None, failed=True),
            ),
        ),
    )
    lines = await _page(reply)
    assert lines == [
        '#1 Dec 28 15:30    used search({"q": "ü"}) ok: two hits [call=c1]',
        "   used send() FAILED: nothing kept",
    ]


async def test_background_works_calls_follow_its_report() -> None:
    work = WorkFinished(
        id="f",
        task_id="t1",
        outcome=WorkOutcome.DONE,
        report="Booked",
        tool_data=(_card(_call("book", output="ok")),),
    )
    assert await _page(work) == [
        "#1 Dec 28 15:30 -- background work done [t1]: Booked",
        '   used book({"q": "ü"}) ok: ok [call=c1]',
    ]


async def test_a_long_message_is_cut_with_its_length_and_whole_on_request() -> None:
    def said(length: int) -> UserMessage:
        return UserMessage(id="m", text="x" * length, surface=ConversationSource.WEB)

    head = "#1 Dec 28 15:30 USER (web): "
    assert await _page(said(700)) == [head + "x" * 700]
    assert await _page(said(701)) == [head + "x" * 700 + "... (701 characters)"]
    assert await _page(said(701), whole=True) == [head + "x" * 701]


def test_a_subagents_calls_are_found_however_deep_and_past_what_is_not_a_call() -> None:
    inner = {"tool_calls": [_call("inner")], "nested_subagents": []}
    cards = [
        _card(_call("first")),
        ToolDataEntry(tool_name="weather_data", data={"tool_calls": [_call("no")]}),
        _group(["not a call", _call("outer")], [inner]),
        ToolDataEntry(tool_name="tool_calls_data", data=_call("single")),
    ]
    assert [call.tool_name for call in calls_in(cards)] == ["first", "outer", "inner", "single"]


@pytest.mark.parametrize(
    ("asked", "start", "end"),
    [
        (PageAsked(40), 61, 100),
        (PageAsked(40, before=61), 21, 60),
        (PageAsked(40, before=10), 1, 9),
        (PageAsked(40, before=500), 61, 100),
        (PageAsked(40, after=20), 21, 60),
        (PageAsked(40, after=90), 91, 100),
    ],
)
async def test_a_page_is_where_it_was_asked_for(asked: PageAsked, start: int, end: int) -> None:
    head, read = AsyncMock(return_value=100), AsyncMock(return_value=[])
    with patch.multiple(transcript.conversation_log_repository, log_head=head, read_log=read):
        page = await read_page(USER, CHAT, KOLKATA, asked)
    head.assert_awaited_once_with(CHAT, user_id=USER)
    read.assert_awaited_once_with(CHAT, user_id=USER, after_seq=start - 1, through_seq=end)
    assert page is not None
    assert (page.first_seq, page.last_seq, page.head) == (start, end, 100)


async def test_a_chat_that_is_not_theirs_has_no_page() -> None:
    with patch.multiple(
        transcript.conversation_log_repository,
        log_head=AsyncMock(return_value=0),
        read_log=AsyncMock(return_value=None),
    ):
        assert await read_page(USER, CHAT, KOLKATA, PageAsked(40)) is None


async def _opened(call_id: str, *entries: Entry) -> str | None:
    log = [LoggedEntry(seq=n, at=AT, entry=entry) for n, entry in enumerate(entries, 1)]
    read = AsyncMock(return_value=log)
    with patch.object(transcript.conversation_log_repository, "read_log", read):
        opened = await read_call(USER, CHAT, call_id)
    read.assert_awaited_once_with(CHAT, user_id=USER)
    return opened


async def test_one_call_opens_whole_and_says_when_only_its_start_was_kept() -> None:
    reply = Reply(
        id="r",
        reply_id="r",
        attempt_id="a",
        tool_data=(
            _card(
                _call("search", output="token=abc hits", output_original_length=900),
                _call("send", "c2", failed=True),
                _call("send", "c3", output="y" * 8001),
            ),
        ),
    )
    said = UserMessage(id="m", text="hi", surface=ConversationSource.WEB)
    assert await _opened("c1", said, reply) == (
        'search, ok, in #2\ngiven: {"q": "ü"}\nreturned (the first 19 of 900 characters it'
        " returned): token=[hidden] hits"
    )
    assert await _opened("c2", said, reply) == (
        'send, FAILED, in #2\ngiven: {"q": "ü"}\nreturned: nothing kept'
    )
    assert str(await _opened("c3", said, reply)).endswith("returned: " + "y" * 8000)
    assert await _opened("c9", said, reply) is None


@pytest.mark.parametrize(
    ("past", "said"),
    [
        (timedelta(seconds=59), "just now"),
        (timedelta(seconds=60), "1m ago"),
        (timedelta(minutes=59, seconds=59), "59m ago"),
        (timedelta(hours=1), "1h ago"),
        (timedelta(hours=23, minutes=59), "23h ago"),
        (timedelta(days=1), "1d ago"),
        (timedelta(days=3, hours=5), "3d ago"),
    ],
)
def test_how_long_ago_in_its_largest_unit(past: timedelta, said: str) -> None:
    with time_machine.travel(AT, tick=False):
        assert ago(AT - past) == said
    assert ago(None) == "never"
