"""What became of one waking entry, read off the log: the reply that last answered it and the work it caused.

A producer that must know how its input ended (a workflow fire's job) appends it, then
awaits its outcome here instead of waiting on the run that answers it.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass

from app.core.shutdown_signal import shutdown_requested
from app.models.conversation_frame_models import EntryFrame, EntryUpdatedFrame, StateFrame
from app.models.conversation_log_models import (
    ConversationState,
    LoggedEntry,
    Reply,
    ReplySettled,
    WorkFinished,
    WorkOutcome,
    WorkStarted,
)
from app.services.conversation.event_stream import (
    UnreadableFrames,
    latest_frame_id,
    read_frames,
)
from app.services.conversation.ports import ConversationLog
from shared.py.conversation_wire import ReplyOutcome

#: A Stop dropped the entry, or the work it caused, before it was answered.
STOPPED = "stopped"


@dataclass(frozen=True)
class EntryOutcome:
    """How an entry ended: the last settle that answered it, that settle's reply, its work's ends, and all it was told."""

    # None when a Stop dropped the entry before any reply answered it.
    settled: ReplySettled | None
    reply: Reply | None
    work: tuple[WorkFinished, ...]
    #: Every reply to it in order, those given while its work still ran too.
    said: tuple[Reply, ...] = ()
    # A Stop dropped work it caused before that work's run logged its own end.
    work_cut_off: bool = False

    @property
    def stopped(self) -> bool:
        """Whether the user's Stop ended it: the entry itself, or the work it handed off; never a server going down."""
        return (
            self.settled is None
            or self.settled.outcome is ReplyOutcome.STOPPED
            or self.work_cut_off
            or any(
                work.outcome is WorkOutcome.CANCELLED and not work.interrupted for work in self.work
            )
        )

    @property
    def failure(self) -> str | None:
        """Return why the entry was not carried out, with what its unfinished work reported; None when it was."""
        if self.settled is None or self.settled.outcome is ReplyOutcome.STOPPED:
            return STOPPED
        if self.settled.failure is not None:
            return self.settled.failure.value
        if self.work_cut_off:
            return STOPPED
        unfinished = [work for work in self.work if work.outcome is not WorkOutcome.DONE]
        if not unfinished:
            return None
        return f"work {unfinished[0].outcome.value}: {unfinished[0].report}"

    @property
    def text(self) -> str:
        """Return what the last answering reply said."""
        return self.reply.text if self.reply is not None else ""


def entry_outcome(
    entry_id: str, seq: int, entries: Sequence[LoggedEntry], state: ConversationState
) -> EntryOutcome | None:
    """Return the entry's outcome once nothing it caused is still running or unanswered; else None.

    entries are the log after seq, with their current content: all that answers the entry.
    """
    if seq in state.unsettled_waking or entry_id in state.owed_answers:
        return None
    started = [e.entry for e in entries if isinstance(e.entry, WorkStarted)]
    tasks = {work.joins or work.task_id for work in started if entry_id in work.answers}
    finished = tuple(
        e.entry for e in entries if isinstance(e.entry, WorkFinished) and e.entry.task_id in tasks
    )
    settled, reply = last_answer(entry_id, entries)
    # No longer live, so work without an end logged was dropped by a Stop, whose run ends later.
    ended = {work.task_id for work in finished}
    return EntryOutcome(
        settled=settled,
        reply=reply,
        work=finished,
        said=said_to(entry_id, seq, entries),
        work_cut_off=tasks != ended,
    )


def said_to(entry_id: str, seq: int, entries: Sequence[LoggedEntry]) -> tuple[Reply, ...]:
    """Return, in order, the settled replies to the entry, and those its attempts gave that name no message.

    A reply still being written is left out: the log holds only how it opened.
    """
    replies = {e.entry.reply_id: e.entry for e in entries if isinstance(e.entry, Reply)}
    settles = [
        e.entry
        for e in entries
        if isinstance(e.entry, ReplySettled) and e.entry.reply_id in replies
    ]
    # A stopped reply answers no message, and keeps the seqs of those it was for.
    to_it = {s.reply_id for s in settles if entry_id in s.answers or seq in (s.answered_seqs or ())}
    attempts = {replies[reply_id].run_id for reply_id in to_it}
    beside = {
        s.reply_id
        for s in settles
        if not (s.answers or s.answered_seqs) and replies[s.reply_id].run_id in attempts
    }
    return tuple(reply for reply in replies.values() if reply.reply_id in to_it | beside)


def last_answer(
    entry_id: str, entries: Sequence[LoggedEntry]
) -> tuple[ReplySettled | None, Reply | None]:
    """Return the last settle in entries that answered the entry, and that settle's reply."""
    settles = [
        e.entry
        for e in entries
        if isinstance(e.entry, ReplySettled) and entry_id in e.entry.answers
    ]
    if not settles:
        return None, None
    last = settles[-1]
    replies = [
        e.entry for e in entries if isinstance(e.entry, Reply) and e.entry.reply_id == last.reply_id
    ]
    return last, replies[-1] if replies else None


async def await_outcome(
    log: ConversationLog, conversation_id: str, user_id: str, logged: LoggedEntry, timeout: float
) -> EntryOutcome:
    """Wait until the appended entry's outcome is final; TimeoutError after timeout seconds.

    The log decides; the conversation's frames only say when to read it again.
    """
    cursor = await latest_frame_id(conversation_id)
    async with asyncio.timeout(timeout):
        while True:
            # State before entries: whatever the state says has settled, the entries read after it hold.
            state = await log.state(conversation_id, user_id)
            entries = await log.read_after(conversation_id, user_id, logged.seq)
            outcome = entry_outcome(logged.entry.id, logged.seq, entries, state)
            if outcome is not None:
                return outcome
            cursor = await _until_the_log_moves(conversation_id, cursor)


class ProcessStopping(TimeoutError):
    """The process was asked to stop before the outcome was final: another process must wait for it."""


async def await_outcome_here(
    log: ConversationLog, conversation_id: str, user_id: str, logged: LoggedEntry, timeout: float
) -> EntryOutcome:
    """await_outcome for a job that hands its wait on: ProcessStopping ends it as a stop request arrives."""
    outcome = asyncio.ensure_future(await_outcome(log, conversation_id, user_id, logged, timeout))
    stopping = asyncio.ensure_future(shutdown_requested().wait())
    try:
        await asyncio.wait({outcome, stopping}, return_when=asyncio.FIRST_COMPLETED)
        if outcome.done():
            return outcome.result()
        raise ProcessStopping
    finally:
        stopping.cancel()
        outcome.cancel()
        await asyncio.wait({outcome, stopping})


async def _until_the_log_moves(conversation_id: str, cursor: str) -> str:
    """Return the cursor after the next entry or state frame, or after a block that saw none."""
    while True:
        try:
            frames = await read_frames(conversation_id, cursor)
        except UnreadableFrames as unreadable:
            return unreadable.through  # it may be the entry waited on; the caller rereads the log
        if not frames:
            return cursor
        cursor = next((f.stream_id for f in reversed(frames) if f.stream_id is not None), cursor)
        if any(isinstance(f.frame, EntryFrame | EntryUpdatedFrame | StateFrame) for f in frames):
            return cursor
