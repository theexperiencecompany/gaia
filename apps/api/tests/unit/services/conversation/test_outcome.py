"""entry_outcome: an entry's outcome is final only once nothing it caused is running or unanswered."""

import asyncio
from collections.abc import Sequence

import pytest

from app.models.conversation_frame_models import EntryFrame
from app.models.conversation_log_models import Entry, LoggedEntry, Reply, WorkOutcome, WorkStarted
from app.services.conversation import outcome as outcome_module
from app.services.conversation.event_stream import StreamedFrame, UnreadableFrames
from app.services.conversation.outcome import (
    STOPPED,
    EntryOutcome,
    ProcessStopping,
    await_outcome,
    await_outcome_here,
    entry_outcome,
    said_to,
)
from shared.py.conversation_wire import BubbleTextDelta, ReplyDeltaFrame, ReplyOutcome
from tests._harness.waits import quiet
from tests.unit.services.conversation.log_helpers import (
    finished,
    fired,
    fold,
    logged,
    opened,
    settled,
    stop,
    user,
)
from tests.unit.services.conversation.runtime_doubles import (
    CONVERSATION,
    USER,
    FakeClock,
    InMemoryConversationLog,
)


def _work(entry_id: str, task_id: str, cause_through: int, answers: Sequence[str]) -> WorkStarted:
    return WorkStarted(
        id=entry_id, task_id=task_id, cause_through=cause_through, answers=tuple(answers)
    )


def _reply(entry_id: str, reply_id: str, text: str) -> Reply:
    return Reply(id=entry_id, reply_id=reply_id, attempt_id=f"a-{reply_id}", text=text)


def _outcome(entries: Sequence[Entry]) -> EntryOutcome | None:
    state, _ = fold(entries)
    log: list[LoggedEntry] = [logged(seq, entry) for seq, entry in enumerate(entries, start=1)]
    return entry_outcome("wf", 1, log, state)


def test_an_entry_answered_with_no_work_is_final_with_its_reply() -> None:
    outcome = _outcome([fired("wf"), _reply("o1", "r1", "your brief"), settled("s1", ["wf"], 1)])
    assert outcome is not None
    assert (outcome.failure, outcome.text) == (None, "your brief")


def test_an_entry_is_not_final_while_the_work_it_caused_runs() -> None:
    entries: list[Entry] = [
        fired("wf"),
        _work("w1", "t1", 1, ["wf"]),
        _reply("o1", "r1", "on it"),
        settled("s1", ["wf"], 1),
    ]
    assert _outcome(entries) is None


def test_an_entry_is_not_final_while_its_finished_work_awaits_its_reply() -> None:
    entries: list[Entry] = [
        fired("wf"),
        _work("w1", "t1", 1, ["wf"]),
        _reply("o1", "r1", "on it"),
        settled("s1", ["wf"], 1),
        finished("f1", "t1"),
    ]
    assert _outcome(entries) is None


def test_the_work_reply_that_answers_it_last_is_its_outcome() -> None:
    entries: list[Entry] = [
        fired("wf"),
        _work("w1", "t1", 1, ["wf"]),
        _reply("o1", "r1", "on it"),
        settled("s1", ["wf"], 1),
        finished("f1", "t1"),
        _reply("o2", "t1", "here are your emails"),
        settled("s2", ["f1", "wf"], 6, reply_id="t1"),
    ]
    outcome = _outcome(entries)
    assert outcome is not None
    assert (outcome.failure, outcome.text) == (None, "here are your emails")
    assert [work.task_id for work in outcome.work] == ["t1"]


def test_an_entry_was_told_all_its_attempts_said_and_nothing_said_to_another_message() -> None:
    entries: list[Entry] = [
        fired("wf"),
        Reply(id="o1", reply_id="r1", attempt_id="1.1", text="on it"),
        settled("s1", ["wf"], 1),
        Reply(id="o2", reply_id="r2", attempt_id="1.1/1", text="the first half"),
        settled("s2", [], 0, reply_id="r2", outcome=ReplyOutcome.INTERIM),
        user("u2"),
        Reply(id="o3", reply_id="r3", attempt_id="1.2", text="to someone else"),
        settled("s3", ["u2"], 6, reply_id="r3"),
        Reply(id="o4", reply_id="r4", attempt_id="1.2/1", text="and more to them"),
        settled("s4", [], 0, reply_id="r4", outcome=ReplyOutcome.INTERIM),
    ]
    outcome = _outcome(entries)
    assert outcome is not None
    assert [reply.text for reply in outcome.said] == ["on it", "the first half"]


def test_a_reply_one_attempt_gave_another_message_is_not_said_to_this_one() -> None:
    entries: list[Entry] = [
        fired("wf"),
        user("u2"),
        Reply(id="o1", reply_id="r1", attempt_id="1.1", text="for the second"),
        settled("s1", ["u2"], 0),
        Reply(id="o2", reply_id="r2", attempt_id="1.1/1", text="for the first"),
        settled("s2", ["wf"], 2, reply_id="r2"),
    ]
    outcome = _outcome(entries)
    assert outcome is not None
    assert [reply.text for reply in outcome.said] == ["for the first"]


def test_a_stopped_reply_was_said_to_the_message_it_was_for() -> None:
    stopped = settled("s1", [], 0, outcome=ReplyOutcome.STOPPED)
    entries: list[Entry] = [
        fired("wf"),
        Reply(id="o1", reply_id="r1", attempt_id="1.1", text="Half an ans"),
        stop("x"),
        stopped.model_copy(update={"answered_seqs": (1,)}),
    ]
    outcome = _outcome(entries)
    assert outcome is not None
    assert [reply.text for reply in outcome.said] == ["Half an ans"]


def test_a_reply_still_being_written_is_not_said_yet() -> None:
    entries: list[Entry] = [
        _reply("o1", "r1", "on it"),
        settled("s1", ["wf"], 1),
        Reply(id="o2", reply_id="r2", attempt_id="a-r1/1", text="D"),
    ]
    log = [logged(seq, entry) for seq, entry in enumerate(entries, start=2)]
    assert [reply.text for reply in said_to("wf", 1, log)] == ["on it"]


def test_failed_work_fails_the_entry_even_when_its_reply_answered() -> None:
    entries: list[Entry] = [
        fired("wf"),
        _work("w1", "t1", 1, ["wf"]),
        _reply("o1", "r1", "on it"),
        settled("s1", ["wf"], 1),
        finished("f1", "t1", WorkOutcome.FAILED),
        _reply("o2", "t1", "it failed"),
        settled("s2", ["f1", "wf"], 5, reply_id="t1"),
    ]
    outcome = _outcome(entries)
    assert outcome is not None
    assert outcome.failure == "work failed: report"
    assert not outcome.stopped


@pytest.mark.regression
def test_work_a_stop_dropped_is_stopped_before_its_run_logs_its_end() -> None:
    """Regression: a workflow stopped mid-run sent the user its "on it" as the result, and counted as a success."""
    entries: list[Entry] = [
        fired("wf"),
        _work("w1", "t1", 1, ["wf"]),
        _reply("o1", "r1", "on it"),
        settled("s1", ["wf"], 1),
        stop("s"),
    ]
    outcome = _outcome(entries)
    assert outcome is not None
    assert outcome.stopped
    assert outcome.failure == STOPPED


def test_a_failed_reply_fails_the_entry() -> None:
    entries: list[Entry] = [
        fired("wf"),
        _reply("o1", "r1", ""),
        settled("s1", ["wf"], 1, outcome=ReplyOutcome.FAILED),
    ]
    outcome = _outcome(entries)
    assert outcome is not None
    assert outcome.failure == "server_restart"
    assert not outcome.stopped


def test_a_stop_before_any_reply_ends_the_entry_as_stopped() -> None:
    outcome = _outcome([fired("wf"), stop("x")])
    assert outcome is not None
    assert (outcome.failure, outcome.settled) == (STOPPED, None)
    assert outcome.stopped


def test_a_reply_the_user_stopped_ends_the_entry_as_stopped() -> None:
    entries: list[Entry] = [
        fired("wf"),
        _reply("o1", "r1", "on"),
        settled("s1", ["wf"], 1, outcome=ReplyOutcome.STOPPED),
    ]
    outcome = _outcome(entries)
    assert outcome is not None
    assert outcome.stopped


def test_an_entry_whose_work_the_user_cancelled_was_stopped() -> None:
    entries: list[Entry] = [
        fired("wf"),
        _work("w1", "t1", 1, ["wf"]),
        _reply("o1", "r1", "on it"),
        settled("s1", ["wf"], 1),
        finished("f1", "t1", WorkOutcome.CANCELLED),
        _reply("o2", "t1", "stopped"),
        settled("s2", ["f1", "wf"], 5, reply_id="t1"),
    ]
    outcome = _outcome(entries)
    assert outcome is not None
    assert outcome.stopped


def test_work_its_server_cut_off_was_not_stopped_by_anyone() -> None:
    cut_off = finished("f1", "t1", WorkOutcome.CANCELLED).model_copy(update={"interrupted": True})
    entries: list[Entry] = [
        fired("wf"),
        _work("w1", "t1", 1, ["wf"]),
        _reply("o1", "r1", "on it"),
        settled("s1", ["wf"], 1),
        cut_off,
    ]
    outcome = _outcome(entries)
    assert outcome is not None
    assert not outcome.stopped
    assert outcome.failure == "work cancelled: report"


def test_a_reply_to_another_input_does_not_finish_the_entry() -> None:
    entries: list[Entry] = [
        user("u1"),
        fired("wf"),
        _reply("o1", "r1", "hi"),
        settled("s1", ["u1"], 1),
    ]
    state, _ = fold(entries)
    log = [logged(seq, entry) for seq, entry in enumerate(entries, start=1)]
    assert entry_outcome("wf", 2, log, state) is None


@pytest.mark.usefixtures("fake_redis")
async def test_an_outcome_read_while_the_reply_settles_still_sees_the_settle() -> None:
    log = InMemoryConversationLog(FakeClock())
    first = await log.append(CONVERSATION, USER, user("u1"))
    claim = await log.claim(CONVERSATION, USER)
    assert claim is not None
    await log.append_fenced(claim, opened("o1"))
    settling = [settled("s1", ["u1"], 1)]

    async def settle_mid_read(point: str) -> None:
        if point == "state" and settling:
            await log.append_fenced(claim, settling.pop())

    log.pause = settle_mid_read
    outcome = await await_outcome(log, CONVERSATION, USER, first.logged, timeout=1)

    assert outcome.settled is not None
    assert outcome.settled.outcome is ReplyOutcome.ANSWERED


def test_an_entry_stopped_after_its_work_ended_keeps_that_works_end() -> None:
    work = _work("w1", "t1", 1, ["wf"])
    done = finished("f1", "t1", WorkOutcome.FAILED)
    outcome = _outcome([fired("wf"), work, done, stop("x")])
    assert outcome is not None
    assert (outcome.failure, outcome.work) == (STOPPED, (done,))


class _Stream:
    """The conversation's frame stream as await_outcome reads it: frames after a cursor, or a wait."""

    def __init__(self) -> None:
        self.frames: list[StreamedFrame] = []
        self.reads = 0
        self._moved = asyncio.Event()

    def publish(self, frame: EntryFrame | ReplyDeltaFrame) -> None:
        self.frames.append(StreamedFrame(stream_id=f"{len(self.frames) + 1}-0", frame=frame))
        self._moved.set()

    async def latest(self, conversation_id: str) -> str:
        assert conversation_id == CONVERSATION
        return self.frames[-1].stream_id or "" if self.frames else "0-0"

    async def read(self, conversation_id: str, cursor: str) -> list[StreamedFrame]:
        assert conversation_id == CONVERSATION
        self.reads += 1
        await asyncio.sleep(0)
        after = [f for f in self.frames if (f.stream_id or "") > cursor]
        if after:
            return after
        self._moved.clear()
        await self._moved.wait()
        return [f for f in self.frames if (f.stream_id or "") > cursor]


@pytest.fixture
def stream(monkeypatch: pytest.MonkeyPatch) -> _Stream:
    frames = _Stream()
    monkeypatch.setattr(outcome_module, "latest_frame_id", frames.latest)
    monkeypatch.setattr(outcome_module, "read_frames", frames.read)
    return frames


async def test_an_outcome_not_yet_final_is_read_again_only_once_a_frame_says_the_log_moved(
    stream: _Stream,
) -> None:
    log = InMemoryConversationLog(FakeClock())
    first = await log.append(CONVERSATION, USER, user("u1"))
    # A frame from before the wait began never wakes it.
    stream.publish(EntryFrame(seq=1, at=first.logged.at, entry=user("u1")))
    reads: list[str] = []

    async def count_reads(point: str) -> None:
        if point == "state":
            reads.append(point)

    log.pause = count_reads
    waiting = asyncio.create_task(await_outcome(log, CONVERSATION, USER, first.logged, timeout=5))
    await quiet()
    assert (waiting.done(), len(reads)) == (False, 1)
    claim = await log.claim(CONVERSATION, USER)
    assert claim is not None
    # A delta moves no entry: the wait reads past it without reading the log again.
    stream.publish(
        ReplyDeltaFrame(
            attempt_id="a1", reply_id="r1", index=0, payload=BubbleTextDelta(bubble=0, text="he")
        )
    )
    await quiet()
    assert (waiting.done(), len(reads), stream.reads) == (False, 1, 2)
    await log.append_fenced(claim, _reply("o1", "r1", "hello"))
    answered = await log.append_fenced(claim, settled("s1", ["u1"], 1))
    stream.publish(
        EntryFrame(seq=answered.logged.seq, at=answered.logged.at, entry=answered.logged.entry)
    )
    outcome = await asyncio.wait_for(waiting, timeout=2)
    assert (outcome.text, len(reads), stream.reads) == ("hello", 2, 2)


async def test_an_outcome_that_never_settles_times_out(stream: _Stream) -> None:
    log = InMemoryConversationLog(FakeClock())
    first = await log.append(CONVERSATION, USER, user("u1"))
    with pytest.raises(TimeoutError):
        await await_outcome(log, CONVERSATION, USER, first.logged, timeout=0.05)


async def test_a_stop_request_ends_a_jobs_wait_so_the_next_process_takes_it(
    stream: _Stream, monkeypatch: pytest.MonkeyPatch
) -> None:
    stopping = asyncio.Event()
    monkeypatch.setattr(outcome_module, "shutdown_requested", lambda: stopping)
    log = InMemoryConversationLog(FakeClock())
    first = await log.append(CONVERSATION, USER, user("u1"))
    waiting = asyncio.create_task(
        await_outcome_here(log, CONVERSATION, USER, first.logged, timeout=5)
    )
    await quiet()
    assert not waiting.done()

    stopping.set()
    with pytest.raises(ProcessStopping):
        await asyncio.wait_for(waiting, timeout=1)


async def test_an_outcome_already_final_is_returned_by_a_stopping_process_too(
    stream: _Stream, monkeypatch: pytest.MonkeyPatch
) -> None:
    stopping = asyncio.Event()
    monkeypatch.setattr(outcome_module, "shutdown_requested", lambda: stopping)
    log = InMemoryConversationLog(FakeClock())
    first = await log.append(CONVERSATION, USER, user("u1"))
    claim = await log.claim(CONVERSATION, USER)
    assert claim is not None
    await log.append_fenced(claim, _reply("o1", "r1", "hello"))
    await log.append_fenced(claim, settled("s1", ["u1"], 1))

    waiting = asyncio.create_task(
        await_outcome_here(log, CONVERSATION, USER, first.logged, timeout=5)
    )
    await quiet()
    stopping.set()
    assert (await waiting).text == "hello"


async def test_a_jobs_wait_ends_at_its_own_limit(stream: _Stream) -> None:
    log = InMemoryConversationLog(FakeClock())
    first = await log.append(CONVERSATION, USER, user("u1"))
    waiting = asyncio.create_task(
        await_outcome_here(log, CONVERSATION, USER, first.logged, timeout=0.05)
    )
    done, _ = await asyncio.wait({waiting}, timeout=5)
    assert done == {waiting}
    assert type(waiting.exception()) is TimeoutError


async def test_a_block_of_replayed_frames_keeps_the_wait_at_its_cursor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delta = ReplyDeltaFrame(
        attempt_id="a1", reply_id="r1", index=0, payload=BubbleTextDelta(bubble=0, text="he")
    )
    blocks = [[StreamedFrame(stream_id=None, frame=delta)], []]
    cursors: list[str] = []

    async def read(conversation_id: str, cursor: str) -> list[StreamedFrame]:
        cursors.append(cursor)
        return blocks.pop(0)

    monkeypatch.setattr(outcome_module, "read_frames", read)
    assert await outcome_module._until_the_log_moves(CONVERSATION, "7-0") == "7-0"
    assert cursors == ["7-0", "7-0"]


async def test_an_unreadable_frame_ends_the_wait_after_it_so_the_log_is_reread(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def read(conversation_id: str, cursor: str) -> list[StreamedFrame]:
        raise UnreadableFrames(conversation_id, "9-0")

    monkeypatch.setattr(outcome_module, "read_frames", read)
    assert await outcome_module._until_the_log_moves(CONVERSATION, "7-0") == "9-0"
