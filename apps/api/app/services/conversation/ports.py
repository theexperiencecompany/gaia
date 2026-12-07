"""The interfaces the conversation step runs against: the log, the comms run, frames, effects, approvals."""

from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol, TypeAlias

from langchain_core.messages import AnyMessage, RemoveMessage

from app.models.conversation_frame_models import OutputFrame, StreamPayload
from app.models.conversation_log_models import (
    Batch,
    CancelWork,
    CommsPhase,
    ConversationState,
    Effect,
    Entry,
    LoggedEntry,
    PreemptHint,
    RejectReason,
    Reply,
    ScreenWindow,
    StepClaim,
    UserMessage,
    WithdrawApprovals,
)
from app.models.message_models import MessageDict
from app.models.work_cancel_models import WorkCancelled
from app.utils.file_links import FileLinks
from shared.py.analytics import Dedupe
from shared.py.analytics.catalog.chat import (
    ChatBackgroundUpdateResolved,
    ChatMessageCancelled,
    ChatMessageCompleted,
    ChatTurnReacted,
)
from shared.py.analytics.context import AnalyticsContext
from shared.py.conversation_wire import ToolDataEntry


class EntryRejected(Exception):
    """reduce refused the entry, so nothing was stored."""

    def __init__(self, reason: RejectReason) -> None:
        super().__init__(reason.value)
        self.reason = reason


class ClaimLost(Exception):
    """The claim is no longer the conversation's current epoch, so the write was refused."""


@dataclass(frozen=True)
class Appended:
    """An entry at its seq, the states either side of it, and the effects its append must run."""

    logged: LoggedEntry
    previous: ConversationState
    state: ConversationState
    effects: tuple[Effect, ...]
    duplicate: bool


@dataclass(frozen=True)
class Unsettled:
    """The state at one head, and every entry after what it settled or stopped, through that head."""

    state: ConversationState
    entries: Sequence[LoggedEntry]


# A write the new entry names, made in the entry's transaction and only when it is not a duplicate.
Alongside: TypeAlias = Callable[[], Awaitable[None]]


class ConversationLog(Protocol):
    """One conversation's ordered record, its folded state, and the step's claim on it."""

    async def append(
        self,
        conversation_id: str,
        user_id: str,
        entry: Entry,
        *,
        alongside: Alongside | None = None,
    ) -> Appended:
        """Store entry at the next seq; the same id again returns the stored entry as a duplicate, with the current state and no effects."""
        ...

    async def append_fenced(self, claim: StepClaim, entry: Entry) -> Appended:
        """Append only while claim holds the current epoch; raise ClaimLost otherwise."""
        ...

    async def amend(self, claim: StepClaim, entry: Reply | UserMessage) -> LoggedEntry:
        """Replace the stored entry with entry's id in place with the next revision, fenced; never a state change."""
        ...

    async def read_after(
        self, conversation_id: str, user_id: str, seq: int
    ) -> Sequence[LoggedEntry]:
        """Return the entries after seq in order, with their current content."""
        ...

    async def read_screen(
        self, conversation_id: str, user_id: str, *, after: int | None, limit: int
    ) -> ScreenWindow:
        """Return the entries after after (the newest limit when None) that a screen projects from.

        The run reaches back to the newest user message, to the opener of every span it holds and
        of running work and the reply being written, and carries the entries its items read beside them.
        """
        ...

    async def state(self, conversation_id: str, user_id: str) -> ConversationState:
        """Return the conversation's current state."""
        ...

    async def pinned(self, conversation_id: str, user_id: str) -> Sequence[LoggedEntry]:
        """Return the user messages and replies the user pinned, in order."""
        ...

    async def unsettled(self, conversation_id: str, user_id: str) -> Unsettled:
        """Return the current state and the entries after max(settled_through, stopped_through), in one read of the head."""
        ...

    async def claim(self, conversation_id: str, user_id: str) -> StepClaim | None:
        """Take the step with a new epoch, or None while another holder is alive."""
        ...

    async def release_if_caught_up(self, claim: StepClaim) -> bool:
        """Release when nothing waking is unsettled; atomic with append; ClaimLost on a stale epoch."""
        ...

    async def set_comms(self, claim: StepClaim, phase: CommsPhase) -> ConversationState:
        """Write the comms phase, fenced, and return the new state."""
        ...

    async def hint(self, conversation_id: str, user_id: str) -> PreemptHint:
        """Return the cheap preempt view; barge_reply_id is set only while that reply is open."""
        ...

    async def beat(self, claim: StepClaim) -> bool:
        """Renew the claim's liveness; False means it is lost."""
        ...


class StepLimitReached(Exception):
    """A comms run used every model step it was allowed without finishing."""


class CancelReason(StrEnum):
    """Why the step cancels a comms run, which decides what the run leaves in model memory."""

    RESTART = "restart"
    STOP = "stop"
    TRUNCATE = "truncate"
    LOST = "lost"


@dataclass(frozen=True)
class Streamed:
    """A visible delta of the reply: text, reasoning or a tool card."""

    payload: StreamPayload
    # False for what a running tool shows: it belongs beside its call, above inputs absorbed since.
    by_model: bool = True


@dataclass(frozen=True)
class Summarized:
    """The summarization call ran; it shows nothing, but the attempt must not be paid for twice."""


@dataclass(frozen=True)
class ModelOutput:
    """The comms model node returned."""

    has_tool_calls: bool


@dataclass(frozen=True)
class Replied:
    """The run ended with a reply; saved only when it streamed nothing, else the shown deltas are."""

    text: str
    tool_data: tuple[ToolDataEntry, ...] = ()
    follow_up_actions: tuple[str, ...] = ()


@dataclass(frozen=True)
class Reacted:
    """The run ended with a reaction on the newest covered user message instead of words."""

    emoji: str


@dataclass(frozen=True)
class Silent:
    """The run ended with nothing to say."""


RunOutcome = Replied | Reacted | Silent


@dataclass(frozen=True)
class Answered:
    """The model's answer is final; the run only adds follow-up suggestions after it, so the step settles now."""

    outcome: RunOutcome


@dataclass(frozen=True)
class Finished:
    """The run is done; yielded only once the run task has exited."""

    outcome: RunOutcome


RunEvent = Streamed | Summarized | ModelOutput | Answered | Finished


class CommsRun(Protocol):
    """One running comms attempt."""

    def events(self) -> AsyncIterator[RunEvent]:
        """Yield the run's events; Finished is last, and a failed run raises."""
        ...

    async def absorb(self, entries: Sequence[LoggedEntry]) -> None:
        """Give the run more waking entries to include before its next model call."""
        ...

    async def cancel(self, reason: CancelReason) -> None:
        """Cancel the run and return only once it is certainly dead."""
        ...


@dataclass(frozen=True)
class Kept:
    """What history summarization never folds: inputs still owed an answer, and what the user pinned."""

    owed: frozenset[str] = frozenset()
    pinned: Sequence[LoggedEntry] = ()


NOTHING_KEPT = Kept()

#: Reads what a fold keeps; called only once the thread is past its budget.
KeptReader: TypeAlias = Callable[[], Awaitable[Kept]]


@dataclass(frozen=True)
class FoldPlan:
    """A history fold computed off the reply path: the thread it read, and its summary update."""

    thread: tuple[str | None, ...]
    messages: tuple[AnyMessage | RemoveMessage, ...]


class CommsRunner(Protocol):
    """Starts comms runs."""

    async def start(
        self,
        claim: StepClaim,
        batch: Batch,
        context: Sequence[LoggedEntry],
        ledger: str,
        note: str | None = None,
        *,
        kept: Kept = NOTHING_KEPT,
    ) -> CommsRun:
        """Start a run on batch whose closing tools write ledger; context is every entry since the last settled input the batch does not carry, given again on a restart.

        A note is said after the batch: the attempt goes on in this run, so it is not counted as a new one.
        kept outlives history summarization word for word, beside the batch.
        """
        ...

    async def plan_fold(
        self, conversation_id: str, user_id: str, kept: KeptReader
    ) -> FoldPlan | None:
        """Summarize the settled thread's oldest turns past its budget without writing; None under it, reading kept only past it."""
        ...

    async def apply_fold(self, claim: StepClaim, plan: FoldPlan) -> bool:
        """Write plan into the thread under the step's claim; False when a turn wrote the thread since."""
        ...


class Frames(Protocol):
    """The conversation's output stream to clients."""

    async def publish(self, conversation_id: str, *frames: OutputFrame) -> None:
        """Publish frames in order, in one round trip."""
        ...


class Effects(Protocol):
    """The side effects an append asks for."""

    async def kick(self, conversation_id: str, user_id: str) -> None:
        """Make sure a step runs for the conversation."""
        ...

    async def cancel_work(
        self, conversation_id: str, user_id: str, cancel: CancelWork
    ) -> WorkCancelled:
        """Cancel exactly the effect's tasks and close its approvals; return what that came to."""
        ...

    async def stop_browser(self, conversation_id: str, user_id: str) -> WorkCancelled:
        """Release the conversation's browser when no run drives it; return whether it was closed."""
        ...

    async def withdraw_approvals(
        self, conversation_id: str, user_id: str, withdraw: WithdrawApprovals
    ) -> None:
        """Close the effect's approvals as withdrawn, so no later decision is carried out on them."""
        ...

    async def start_ack(self, conversation_id: str, user_id: str, message_id: str) -> None:
        """React to a just-accepted user message."""
        ...

    async def reset_workflow_threads(self, conversation_id: str) -> None:
        """Start a workflow fire's run from clean threads; called by the step under its claim."""
        ...

    async def fold_history(self, conversation_id: str, user_id: str) -> None:
        """Fold the settled comms thread past its budget beside the step, one fold per conversation at a time."""
        ...


@dataclass(frozen=True)
class ApprovalAnswer:
    """A typed reply that answered pending approvals; ack is None when the work's re-ask is the reply."""

    ack: str | None


class ApprovalReplies(Protocol):
    """Reads a typed reply on a button-less surface as an answer to pending approvals, or to a question sent there."""

    async def awaits_answer(self, conversation_id: str, user_id: str) -> bool:
        """Return whether a question GAIA's background work sent to this bot chat is open."""
        ...

    async def resolve(
        self, conversation_id: str, user_id: str, message_text: str, history: list[MessageDict]
    ) -> ApprovalAnswer | None:
        """Return the answer the message gives, read against the turns before it; None when it is not one."""
        ...


#: What the step counts about a turn: how its reply ended, or the reaction it resolved to.
ConversationAnalyticsEvent: TypeAlias = (
    ChatMessageCompleted | ChatMessageCancelled | ChatTurnReacted | ChatBackgroundUpdateResolved
)


class TurnAnalytics(Protocol):
    """Counts what a turn came to, under the context of the user message it answered."""

    def capture(
        self,
        user_id: str,
        event: ConversationAnalyticsEvent,
        context: AnalyticsContext,
        dedupe: Dedupe,
    ) -> None:
        """Send the event once; a resend with the same dedupe is the same row."""
        ...


@dataclass(frozen=True)
class RuntimePorts:
    """Everything accept and advance touch outside their own logic."""

    log: ConversationLog
    runner: CommsRunner
    frames: Frames
    effects: Effects
    approvals: ApprovalReplies
    analytics: TurnAnalytics
    clock: Callable[[], datetime]
    tick: Callable[[], Awaitable[None]]
    links: FileLinks
