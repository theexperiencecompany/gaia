"""What each entry of a conversation's log tells the timeline, whole."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, patch

import pytest
import time_machine

from app.constants.chat import ConversationSource
from app.constants.delivery_alerts import DeliveryFailureKind
from app.constants.timeline import Kind, Result, Who, Why
from app.db.timeline_context import caused_by
from app.models.conversation_log_models import (
    Entry,
    LoggedEntry,
    Notice,
    ReplySettled,
    StopBy,
    StopRequested,
    TodoWoke,
    UserMessage,
    WorkFinished,
    WorkOutcome,
    WorkStarted,
)
from app.models.timeline_models import Attempt, Outcome, done, failed, nothing
from app.schemas.delivery_failures import DeliveryFailure
from app.services.timeline import chat
from shared.py.conversation_wire import FailureReason, ReplyOutcome
from tests.unit.services.conversation.log_helpers import todo_run
from tests.unit.services.timeline.doors import Call, calls_to_writer

USER = "507f1f77bcf86cd799439011"
CHAT = "chat-1"
NOW = datetime(2026, 12, 28, 10, tzinfo=UTC)
WEB, WHATSAPP = ConversationSource.WEB, ConversationSource.WHATSAPP


@pytest.fixture(autouse=True)
def _at_ten() -> Iterator[None]:
    with time_machine.travel(NOW, tick=False):
        yield


async def _tells(
    entry: Entry, *, source: ConversationSource = WHATSAPP, cause: str | None = None
) -> list[Call]:
    with calls_to_writer(chat) as calls, caused_by(cause):
        await chat.record_logged(CHAT, USER, source, LoggedEntry(seq=7, at=NOW, entry=entry))
    return calls


def _settled(outcome: ReplyOutcome, failure: FailureReason | None = None) -> ReplySettled:
    return ReplySettled(
        id="s1",
        reply_id="r1",
        outcome=outcome,
        answers=("m1", "m2"),
        through=6,
        quote_target=None,
        failure=failure,
    )


def _sent(message_id: str, source: ConversationSource, origin: str, cause: str | None) -> Attempt:
    return Attempt(
        what=Kind.MESSAGE_SENT,
        key=f"message.sent:chat-1:{message_id}",
        who=Who.GAIA,
        on_id=CHAT,
        on_name=source.value,
        cause=cause,
        ends_by=NOW + timedelta(minutes=10),
        about={"seq": 7, "origin": origin},
    )


async def test_a_message_opens_and_must_be_answered_within_a_quarter_of_an_hour() -> None:
    opened = Attempt(
        what=Kind.MESSAGE_ANSWERED,
        key="log:m1",
        who=Who.USER,
        on_id=CHAT,
        on_name="whatsapp",
        ends_by=NOW + timedelta(minutes=15),
        about={"seq": 7, "surface": "whatsapp"},
    )
    said = UserMessage(id="m1", text="hi", surface=WHATSAPP)
    assert await _tells(said) == [("start", (USER, opened))]


@pytest.mark.parametrize(
    "entry",
    [
        UserMessage(id="m1", text="hi", surface=WEB, imported=True),
        UserMessage(id="m1", text="hi", surface=WEB, first_contact=True),
        StopRequested(id="x", by=StopBy.USER),
    ],
    ids=["brought in from elsewhere", "a bot's first hello", "a stop"],
)
async def test_what_nobody_waits_on_is_not_told(entry: Entry) -> None:
    assert await _tells(entry) == []


@pytest.mark.parametrize(
    ("outcome", "failure", "ended"),
    [
        (ReplyOutcome.TRUNCATED, None, done()),
        (ReplyOutcome.STOPPED, None, nothing(Why.STOPPED_BY_USER)),
        (ReplyOutcome.SILENT, None, nothing(Why.NOTHING_NEW)),
        (
            ReplyOutcome.FAILED,
            FailureReason.STEP_LIMIT,
            failed(Why.LIMIT_REACHED, code="step_limit"),
        ),
        (
            ReplyOutcome.FAILED,
            FailureReason.MODEL_ERROR,
            failed(Why.MODEL_FAILED, code="model_error"),
        ),
        (
            ReplyOutcome.FAILED,
            FailureReason.SERVER_RESTART,
            failed(Why.SERVER_RESTARTED, code="server_restart"),
        ),
    ],
)
async def test_a_reply_that_is_not_an_answer_ends_every_message_it_was_for_and_sends_nothing(
    outcome: ReplyOutcome, failure: FailureReason | None, ended: Outcome
) -> None:
    assert await _tells(_settled(outcome, failure)) == [
        ("end", (USER, Kind.MESSAGE_ANSWERED, "log:m1", ended)),
        ("end", (USER, Kind.MESSAGE_ANSWERED, "log:m2", ended)),
    ]


async def test_a_reply_still_being_worked_on_ends_nothing() -> None:
    assert await _tells(_settled(ReplyOutcome.INTERIM)) == []


ANSWERED = [
    ("end", (USER, Kind.MESSAGE_ANSWERED, "log:m1", done())),
    ("end", (USER, Kind.MESSAGE_ANSWERED, "log:m2", done())),
]


async def test_an_answer_is_open_until_the_chat_app_shows_it_and_is_caused_by_what_it_answers() -> (
    None
):
    assert await _tells(_settled(ReplyOutcome.ANSWERED)) == [
        *ANSWERED,
        ("start", (USER, _sent("s1", WHATSAPP, "reply", "log:m2"))),
    ]


@pytest.mark.parametrize("cause", [None, "log:m1"])
async def test_an_answer_on_gaias_own_screen_is_not_told_twice(cause: str | None) -> None:
    assert await _tells(_settled(ReplyOutcome.ANSWERED), source=WEB, cause=cause) == ANSWERED


async def test_an_answer_a_job_waits_on_is_told_even_there_as_already_shown() -> None:
    told = await _tells(_settled(ReplyOutcome.ANSWERED), source=WEB, cause="result.told:9")
    assert told == [*ANSWERED, ("tell", (USER, _sent("s1", WEB, "reply", "result.told:9"), done()))]


async def test_a_notice_is_sent_under_its_own_origin() -> None:
    notice = Notice(id="n1", text="Your brief", origin="brief")
    sent = _sent("n1", WHATSAPP, "brief", "brief.sent:3")
    assert await _tells(notice, cause="brief.sent:3") == [("start", (USER, sent))]


@pytest.mark.parametrize(
    ("answers", "bound", "cause"),
    [(("m1",), None, "log:m1"), (("m1",), "log:m9", "log:m9"), ((), None, None)],
)
async def test_background_work_opens_for_an_hour_caused_by_what_asked_for_it(
    answers: tuple[str, ...], bound: str | None, cause: str | None
) -> None:
    opened = Attempt(
        what=Kind.WORK_RAN,
        key="log:work:t1",
        who=Who.GAIA,
        on_id=CHAT,
        cause=cause,
        ends_by=NOW + timedelta(hours=1),
        about={"seq": 7},
    )
    started = WorkStarted(id="work:t1", task_id="t1", cause_through=1, answers=answers)
    assert await _tells(started, cause=bound) == [("start", (USER, opened))]


@pytest.mark.parametrize(
    ("outcome", "flags", "ended"),
    [
        (WorkOutcome.DONE, {"nothing_for_user": True}, nothing(Why.NOTHING_NEW)),
        (WorkOutcome.DONE, {"awaits_decision": True}, done(waits_for_user=True)),
        (WorkOutcome.DONE, {}, done()),
        (WorkOutcome.FAILED, {}, failed(Why.MODEL_FAILED, "said token=[hidden]")),
        (
            WorkOutcome.CANCELLED,
            {"interrupted": True},
            Outcome(Result.DIED, Why.SERVER_RESTARTED),
        ),
        (WorkOutcome.CANCELLED, {}, nothing(Why.STOPPED_BY_USER)),
        (WorkOutcome.LOST, {}, Outcome(Result.DIED, Why.LOST)),
    ],
)
async def test_every_way_work_ends(
    outcome: WorkOutcome, flags: dict[str, bool], ended: Outcome
) -> None:
    finished = WorkFinished.model_validate(
        {"id": "f1", "task_id": "t1", "outcome": outcome, "report": "said token=abc123", **flags}
    )
    assert await _tells(finished) == [("end", (USER, Kind.WORK_RAN, "log:work:t1", ended))]


async def test_a_todos_run_opens_with_what_woke_it() -> None:
    run = todo_run()
    opened = Attempt(
        what=Kind.TODO_RAN,
        key="log:w1",
        who=Who.SYSTEM,
        on_id=run.todo_id,
        on_name=run.title,
        cause="event:1",
        ends_by=NOW + timedelta(hours=1),
        about={"conversation_id": CHAT, "woken_by": run.wake.kind.value},
    )
    with patch.object(chat, "who_started", return_value=Who.SYSTEM):
        told = await _tells(TodoWoke(id="w1", run=run), cause="event:1")
    assert told == [("start", (USER, opened))]


@pytest.mark.parametrize(
    ("reason", "code", "words", "ended"),
    [
        (
            "destination_blocked",
            "130497",
            "Restricted. token=abc",
            failed(Why.SERVICE_REJECTED, "Restricted. token=[hidden]", code="130497"),
        ),
        ("timeout", None, None, failed(Why.TIMED_OUT, code="timeout")),
        ("never_seen_before", None, None, failed(Why.UNKNOWN, code="never_seen_before")),
    ],
)
async def test_a_message_the_app_refused_ends_with_the_apps_own_words(
    reason: str, code: str | None, words: str | None, ended: Outcome
) -> None:
    refused = _refusal(reason=reason, error_code=code, error_message=words)
    fail = AsyncMock()
    with patch.object(chat.timeline_entries_repository, "fail_newest_message", fail):
        await chat.record_undelivered(refused)
    fail.assert_awaited_once_with("whatsapp", "1555", ended)


@pytest.mark.parametrize("lost", [{"destination_id": None}, {"is_channel": True}])
async def test_a_message_lost_to_nobody_in_particular_is_nobodys_entry(
    lost: dict[str, object],
) -> None:
    fail = AsyncMock()
    with patch.object(chat.timeline_entries_repository, "fail_newest_message", fail):
        await chat.record_undelivered(_refusal(**lost))
    fail.assert_not_awaited()


def _refusal(**changes: object) -> DeliveryFailure:
    return DeliveryFailure.model_validate(
        {
            "platform": WHATSAPP,
            "kind": DeliveryFailureKind.PLATFORM_REJECTED,
            "reason": "timeout",
            "destination_id": "1555",
            "reporter": "whatsapp-bot",
            **changes,
        }
    )
